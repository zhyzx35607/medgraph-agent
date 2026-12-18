"""Smoke-test installed PubMed CLI RIS export with an independent RIS parser."""

from __future__ import annotations

import hashlib
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERY = "青光眼"
NO_MATCH_QUERY = "不存在的合成检索词"
DOI_TITLE = "青光眼筛查研究：合成记录甲"
NO_DOI_TITLE = "青光眼治疗随访：合成记录乙"
UNMATCHED_TITLE = "白内障诊疗研究：合成记录丙"
FILTERED_TITLES = {DOI_TITLE, NO_DOI_TITLE}
NBIB = f"""PMID- 93000001
TI  - {DOI_TITLE}
AU  - 林明
AU  - Chen, Wei
DP  - 2024 Mar 12
JT  - 合成眼科研究
AID - 10.5555/glaucoma-smoke.2024 [doi]

PMID- 93000002
TI  - {NO_DOI_TITLE}
AU  - 周岚
AU  - Patel, Riya
DP  - 2023 Nov
JT  - 合成临床随访

PMID- 93000003
TI  - {UNMATCHED_TITLE}
AU  - 王宁
DP  - 2022 Jun
JT  - 合成眼科研究
AID - 10.5555/cataract-smoke.2022 [doi]
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(store: Path, *arguments: str) -> tuple[str, str]:
    command = [
        "medgraph",
        "pubmed",
        "--store",
        str(store),
        *arguments,
    ]
    environment = os.environ.copy()
    environment["MEDGRAPH_PUBMED_DB"] = str(store)
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    transcript = (
        f"\n$ {shlex.join(command)}\n[exit {result.returncode}]\n"
        f"[stdout]\n{result.stdout.rstrip() or '<empty>'}\n"
        f"[stderr]\n{result.stderr.rstrip() or '<empty>'}\n"
    )
    print(transcript, flush=True)
    with (store.parent / "cli.log").open("a", encoding="utf-8") as transcript_file:
        transcript_file.write(transcript)
    _require(
        result.returncode == 0,
        f"CLI 失败：{shlex.join(command)}\n"
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout, result.stderr


def _database_snapshot(path: Path) -> tuple[tuple[object, ...], ...]:
    with sqlite3.connect(path) as connection:
        schema = connection.execute(
            """
            SELECT type, name, sql
            FROM sqlite_master
            WHERE type IN ('table', 'index') AND name NOT LIKE 'sqlite_%'
            ORDER BY type, name
            """
        ).fetchall()
        tables = connection.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
            ORDER BY name
            """
        ).fetchall()
        rows_by_table = []
        for (table_name,) in tables:
            escaped_name = table_name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{escaped_name}"').fetchall()
            rows_by_table.append((table_name, tuple(sorted(rows, key=repr))))
    return (tuple(schema), *rows_by_table)


def _values(record: dict[str, object], key: str) -> list[object]:
    value = record.get(key)
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _validate_export(path: Path, rispy: object) -> None:
    _require(path.is_file(), "筛选后的 RIS 文件未生成")
    text = path.read_text(encoding="utf-8")
    _require(text.strip(), "筛选后的 RIS 文件为空")
    _require("\ufffd" not in text, "RIS 文件包含 Unicode 替换字符")

    records = rispy.loads(text)
    _require(len(records) == 2, f"应导出两条匹配记录，实际为 {len(records)}")
    by_title = {record.get("title"): record for record in records}
    _require(set(by_title) == FILTERED_TITLES, "RIS 题名与筛选结果不符")
    _require(
        all(record.get("type_of_reference") == "GEN" for record in records),
        "未提供文献类型时 RIS 不应推测为期刊论文",
    )

    with_doi = by_title[DOI_TITLE]
    _require(
        _values(with_doi, "authors") == ["林明", "Chen, Wei"],
        f"含 DOI 记录的作者顺序或值不符：{with_doi.get('authors')!r}",
    )
    _require(
        _values(with_doi, "doi") == ["10.5555/glaucoma-smoke.2024"],
        f"含 DOI 记录的 DOI 不符：{with_doi.get('doi')!r}",
    )
    _require(with_doi.get("id") == "PMID:93000001", "含 DOI 记录的本地 ID 未保留")
    _require(with_doi.get("accession_number") == "93000001", "含 DOI 记录的 PMID 未保留")
    _require(with_doi.get("journal_name") == "合成眼科研究", "中文期刊名称未保留")
    _require(with_doi.get("year") == "2024", "含 DOI 记录的年份未保留")
    _require(
        _values(with_doi, "urls") == ["https://pubmed.ncbi.nlm.nih.gov/93000001/"],
        "同时有 PMID 和 DOI 时未优先导出 PubMed URL",
    )

    without_doi = by_title[NO_DOI_TITLE]
    _require(
        _values(without_doi, "authors") == ["周岚", "Patel, Riya"],
        f"缺 DOI 记录的作者顺序或值不符：{without_doi.get('authors')!r}",
    )
    _require(not _values(without_doi, "doi"), "缺 DOI 记录被填入 DOI")
    _require(without_doi.get("id") == "PMID:93000002", "缺 DOI 记录的本地 ID 未保留")
    _require(without_doi.get("accession_number") == "93000002", "缺 DOI 记录的 PMID 未保留")
    _require(without_doi.get("journal_name") == "合成临床随访", "缺 DOI 记录的期刊未保留")
    _require(without_doi.get("year") == "2023", "缺 DOI 记录的年份未保留")
    _require(
        _values(without_doi, "urls") == ["https://pubmed.ncbi.nlm.nih.gov/93000002/"],
        "仅有 PMID 时未导出 PubMed URL",
    )


def _validate_year_export(path: Path, rispy: object) -> None:
    _require(path.is_file(), "年份筛选后的 RIS 文件未生成")
    text = path.read_text(encoding="utf-8")
    _require(text.strip(), "年份筛选后的 RIS 文件为空")
    _require("\ufffd" not in text, "RIS 文件包含 Unicode 替换字符")

    records = rispy.loads(text)
    _require(len(records) == 1, f"2024 年筛选应导出一条记录，实际为 {len(records)}")
    _require(
        records[0].get("title") == DOI_TITLE,
        f"2024 年筛选题名不符：{records[0].get('title')!r}",
    )
    _require("PY  - 2024" in text, "年份筛选后的 RIS 未保留 2024 年")


def main() -> int:
    try:
        import rispy
    except ImportError:
        print(
            "RIS 烟测需要独立解析器 rispy；请在当前 Python 环境运行："
            "python -m pip install rispy",
            file=sys.stderr,
        )
        return 2

    try:
        directory = Path(tempfile.mkdtemp(prefix="medgraph-reference-ris-"))
        print(f"烟测产物和完整命令日志保留于：{directory}", flush=True)
        store = directory / "evidence.sqlite3"
        input_path = directory / "synthetic.nbib"
        output_path = directory / "filtered.ris"
        year_output_path = directory / "year-filtered.ris"
        empty_output_path = directory / "empty.ris"
        input_path.write_text(NBIB, encoding="utf-8")
        input_bytes = input_path.read_bytes()
        input_hash = hashlib.sha256(input_bytes).hexdigest()

        help_output, _ = _run_cli(store, "list", "--help")
        _require("--export-ris" in help_output and "筛选" in help_output, "CLI 缺少中文 RIS 帮助")
        imported, _ = _run_cli(store, "import-nbib", str(input_path))
        _require("新增 3 条" in imported, "真实 CLI 未导入三条合成记录")
        _require(input_path.read_bytes() == input_bytes, "NBIB 导入修改了输入文件")

        listing_before, _ = _run_cli(store, "list")
        for title in (DOI_TITLE, NO_DOI_TITLE, UNMATCHED_TITLE):
            _require(title in listing_before, f"导出前 CLI 清单缺少记录：{title}")
        snapshot_before = _database_snapshot(store)

        filtered_export, _ = _run_cli(
            store,
            "list",
            "--query",
            QUERY,
            "--export-ris",
            str(output_path),
        )
        _require("已导出本地文献 RIS" in filtered_export, "CLI 未确认 RIS 导出")
        _require("共 2 条" in filtered_export, "CLI 未报告实际导出的两条记录")
        _require(UNMATCHED_TITLE not in filtered_export, "筛选清单包含不匹配记录")
        _validate_export(output_path, rispy)

        year_export, _ = _run_cli(
            store,
            "list",
            "--query",
            QUERY,
            "--year-from",
            "2024",
            "--year-to",
            "2024",
            "--export-ris",
            str(year_output_path),
        )
        _require("共 1 条" in year_export, "CLI 未报告年份筛选实际导出一条记录")
        _require(NO_DOI_TITLE not in year_export, "年份筛选清单包含 2023 年记录")
        _require(UNMATCHED_TITLE not in year_export, "年份筛选清单包含不匹配记录")
        _validate_year_export(year_output_path, rispy)

        empty_export, _ = _run_cli(
            store,
            "list",
            "--query",
            NO_MATCH_QUERY,
            "--export-ris",
            str(empty_output_path),
        )
        _require("没有符合条件的本地文献" in empty_export, "空筛选未报告无匹配文献")
        _require("已生成 RIS 空结果文件" in empty_export, "CLI 未确认空 RIS 文件")
        _require("共 0 条" in empty_export, "CLI 未报告空结果为零条记录")
        _require(empty_output_path.is_file(), "空筛选没有生成 RIS 文件")
        _require(empty_output_path.read_text(encoding="utf-8") == "", "空筛选 RIS 文件不为空")
        _require(rispy.loads(empty_output_path.read_text(encoding="utf-8")) == [], "空 RIS 解析不为空")

        listing_after, _ = _run_cli(store, "list")
        snapshot_after = _database_snapshot(store)
        _require(listing_after == listing_before, "RIS 导出前后 CLI 清单发生变化")
        _require(snapshot_after == snapshot_before, "RIS 导出前后 SQLite 数据快照发生变化")
        _require(hashlib.sha256(input_path.read_bytes()).hexdigest() == input_hash, "NBIB 输入哈希变化")
        print(f"NBIB SHA-256 保持不变：{input_hash}", flush=True)
    except (
        AssertionError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"PubMed RIS 导出烟测失败：{error}", file=sys.stderr)
        return 1

    print(
        "PubMed RIS 导出烟测通过：已安装的 medgraph CLI、中文 NBIB、关键词/年份筛选、"
        "独立 RIS 解析、PMID 优先 URL、空结果及只读验证。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
