"""Exercise offline literature RIS exports through the installed medgraph CLI."""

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
RICH_ID = "PMID:94000001"
RICH_DOI = "10.5555/glaucoma-ris.2026"
RICH_TITLE = "青光眼多中心随访：合成研究甲"
SPARSE_TITLE = "青光眼资料缺失：合成记录乙"
SAME_TITLE = "青光眼同题研究：合成记录丙"
SAME_PMID_ID = "PMID:94000003"
SAME_DOI = "10.5555/same-title.2024"
SAME_DOI_ID = f"DOI:{SAME_DOI}"
UNRELATED_ID = "PMID:94000004"
UNRELATED_TITLE = "白内障观察：未选择记录"
LEGACY_DOI_ID = "LOCAL:legacy-doi-variant"
LEGACY_PMID_ID = "LOCAL:legacy-pmid-duplicate"
NBIB = f"""PMID- 94000001
TI  - {RICH_TITLE}
AU  - 林明
AU  - Chen, Wei
AU  - 周岚
DP  - 2026 Mar 12
JT  - 中华合成眼科杂志
AID - {RICH_DOI} [doi]
AB  - 本摘要仅用于离线合成书目信息验证。

PMID- 94000002
TI  - 青光眼 DOI 重复：导入时应跳过
DO  - https://doi.org/10.5555/GLAUCOMA-RIS.2026.

PMID- 94000001
TI  - 青光眼 PMID 重复：导入时应跳过

TI  - {SPARSE_TITLE}

PMID- 94000003
TI  - {SAME_TITLE}
AU  - 张静
DP  - 2024
JT  - 同题研究甲刊

TI  - {SAME_TITLE}
AU  - 李华
DP  - 2024
JT  - 同题研究乙刊
DO  - {SAME_DOI}

PMID- 94000004
TI  - {UNRELATED_TITLE}
AU  - 王宁
DP  - 2023
JT  - 合成白内障期刊
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(store: Path, *arguments: str) -> str:
    command = ["medgraph", "pubmed", "--store", str(store), *arguments]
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
    _require(result.returncode == 0, f"CLI 命令失败：{shlex.join(command)}；详情见 cli.log")
    return result.stdout


def _database_snapshot(path: Path) -> tuple[tuple[object, ...], ...]:
    with sqlite3.connect(path) as connection:
        schema = connection.execute(
            """
            SELECT type, name, sql FROM sqlite_master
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


def _listing_ids(output: str) -> dict[str, str]:
    return {
        fields[0]: fields[1]
        for line in output.splitlines()
        if len(fields := line.split(" | ", 2)) == 3
        and fields[0].startswith(("PMID:", "DOI:", "LOCAL:"))
    }


def _seed_legacy_duplicates(store: Path) -> None:
    """Simulate a pre-existing library that still contains stable-ID duplicates."""
    duplicates = (
        (
            LEGACY_DOI_ID,
            None,
            "https://doi.org/10.5555/GLAUCOMA-RIS.2026.",
            RICH_DOI,
            "青光眼重复 DOI：旧库遗留条目",
        ),
        (LEGACY_PMID_ID, "94000001", None, None, "青光眼重复 PMID：旧库遗留条目"),
    )
    with sqlite3.connect(store) as connection:
        for duplicate in duplicates:
            cursor = connection.execute(
                """
                INSERT INTO publications
                    (record_id, pmid, doi, doi_normalized, title, authors,
                     year, journal, abstract, note, reading_status)
                SELECT ?, ?, ?, ?, ?, authors, 2020, journal, abstract, note, reading_status
                FROM publications WHERE record_id = ?
                """,
                (*duplicate, RICH_ID),
            )
            _require(cursor.rowcount == 1, "未能构造旧库重复记录")


def _values(record: dict[str, object], key: str) -> list[object]:
    value = record.get(key)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _expected_records(sparse_id: str) -> dict[str, dict[str, object]]:
    return {
        RICH_ID: {
            "title": RICH_TITLE,
            "authors": ["林明", "Chen, Wei", "周岚"],
            "accession_number": "94000001",
            "doi": RICH_DOI,
            "journal_name": "中华合成眼科杂志",
            "year": "2026",
            "abstract": "本摘要仅用于离线合成书目信息验证。",
            "urls": ["https://pubmed.ncbi.nlm.nih.gov/94000001/"],
        },
        sparse_id: {"title": SPARSE_TITLE},
        SAME_PMID_ID: {
            "title": SAME_TITLE,
            "authors": ["张静"],
            "accession_number": "94000003",
            "journal_name": "同题研究甲刊",
            "year": "2024",
            "urls": ["https://pubmed.ncbi.nlm.nih.gov/94000003/"],
        },
        SAME_DOI_ID: {
            "title": SAME_TITLE,
            "authors": ["李华"],
            "doi": SAME_DOI,
            "journal_name": "同题研究乙刊",
            "year": "2024",
            "urls": [f"https://doi.org/{SAME_DOI}"],
        },
        UNRELATED_ID: {
            "title": UNRELATED_TITLE,
            "authors": ["王宁"],
            "accession_number": "94000004",
            "journal_name": "合成白内障期刊",
            "year": "2023",
            "urls": ["https://pubmed.ncbi.nlm.nih.gov/94000004/"],
        },
    }


def _validate_export(
    path: Path,
    rispy: object,
    expected_ids: list[str],
    expected_records: dict[str, dict[str, object]],
    *,
    ordered: bool = False,
) -> None:
    _require(path.is_file(), f"未生成 RIS 文件：{path}")
    text = path.read_text(encoding="utf-8")
    _require("\ufffd" not in text, f"RIS 文件包含 Unicode 替换字符：{path}")
    records = rispy.loads(text)
    actual_ids = [record.get("id") for record in records]
    _require(len(records) == len(expected_ids), f"RIS 条数不符：{actual_ids!r}")
    _require(set(actual_ids) == set(expected_ids), f"RIS ID 不符或包含未选择记录：{actual_ids!r}")
    if ordered:
        _require(actual_ids == expected_ids, f"RIS 未保留首次选择顺序：{actual_ids!r}")
    for record in records:
        identifier = record["id"]
        _require(record.get("type_of_reference") == "GEN", f"文献类型被擅自推测：{identifier}")
        expected = expected_records[identifier]
        for key in (
            "title", "authors", "accession_number", "doi", "journal_name", "year", "abstract", "urls"
        ):
            _require(
                _values(record, key) == _values(expected, key),
                f"RIS 元数据不符：{identifier} {key}={record.get(key)!r}；预期 {expected.get(key)!r}",
            )


def _validate_notice(output: str, path: Path, count: int, *, selected: bool = False) -> None:
    if count:
        confirmation = "已导出所选文献 RIS" if selected else "已导出本地文献 RIS"
    else:
        confirmation = "已生成 RIS 空结果文件"
    _require(confirmation in output, f"CLI 缺少中文导出反馈：{confirmation}")
    _require(str(path) in output, "CLI 未报告 RIS 文件路径")
    _require(f"共 {count} 条" in output, f"CLI 未报告实际导出数量 {count}")


def main() -> int:
    try:
        import rispy
    except ImportError:
        print("RIS 烟测需要 rispy；请在当前 Python 环境安装开发依赖：pip install -e '.[dev]'", file=sys.stderr)
        return 2

    try:
        directory = Path(tempfile.mkdtemp(prefix="medgraph-literature-ris-"))
        print(f"烟测产物和完整命令日志保留于：{directory}", flush=True)
        store = directory / "evidence.sqlite3"
        input_path = directory / "synthetic.nbib"
        input_path.write_text(NBIB, encoding="utf-8")
        input_bytes = input_path.read_bytes()
        input_hash = hashlib.sha256(input_bytes).hexdigest()

        help_expectations = {
            (): ("文献",),
            ("import-nbib",): ("PubMed", ".nbib"),
            ("list",): ("筛选", "RIS"),
            ("export-ris",): ("导出", "RIS"),
        }
        for command, expected_terms in help_expectations.items():
            help_output = _run_cli(store, *command, "--help")
            _require(
                all(term in help_output for term in expected_terms),
                f"CLI 缺少中文文献帮助：{command!r}",
            )
        imported = _run_cli(store, "import-nbib", str(input_path))
        _require("导入完成：新增 5 条，跳过 2 条重复记录。" in imported, "NBIB 导入去重数量不符")
        _require("PMID:94000001" in imported and f"DOI:{RICH_DOI}" in imported, "未报告重复 PMID/DOI")
        _require(input_path.read_bytes() == input_bytes, "NBIB 导入修改了输入文件")

        imported_listing = _listing_ids(_run_cli(store, "list"))
        _require(len(imported_listing) == 5, f"导入后的唯一文献数量不符：{imported_listing!r}")
        sparse_ids = [identifier for identifier, title in imported_listing.items() if title == SPARSE_TITLE]
        _require(len(sparse_ids) == 1 and sparse_ids[0].startswith("LOCAL:"), "缺标识文献没有本地 ID")
        sparse_id = sparse_ids[0]
        expected_records = _expected_records(sparse_id)
        _require(set(imported_listing) == set(expected_records), "CLI 清单未保留同题不同文献")

        print("构造旧库重复 DOI/PMID，以独立验证导出阶段去重，而非仅依赖导入去重。", flush=True)
        _seed_legacy_duplicates(store)
        listing_before = _run_cli(store, "list")
        listed_ids = _listing_ids(listing_before)
        _require(len(listed_ids) == 7, "旧库重复项没有保留到导出前")
        _require({LEGACY_DOI_ID, LEGACY_PMID_ID}.issubset(listed_ids), "旧库缺少两种稳定标识重复项")
        snapshot_before = _database_snapshot(store)

        all_path = directory / "all.ris"
        all_notice = _run_cli(store, "list", "--export-ris", str(all_path))
        _validate_notice(all_notice, all_path, 5)
        _validate_export(all_path, rispy, list(expected_records), expected_records)

        filtered_ids = [RICH_ID, SAME_PMID_ID, SAME_DOI_ID, sparse_id]
        filtered_path = directory / "filtered.ris"
        filtered_notice = _run_cli(store, "list", "--query", QUERY, "--export-ris", str(filtered_path))
        _validate_notice(filtered_notice, filtered_path, 4)
        _require(UNRELATED_TITLE not in filtered_notice, "查询清单包含不匹配文献")
        _validate_export(filtered_path, rispy, filtered_ids, expected_records)

        selected_ids = [SAME_DOI_ID, RICH_ID, RICH_ID, LEGACY_DOI_ID, LEGACY_PMID_ID, sparse_id]
        _require(all(identifier in listed_ids for identifier in selected_ids), "未从 CLI 清单选择真实 ID")
        selected_path = directory / "nested" / "selected.ris"
        selected_notice = _run_cli(
            store,
            "export-ris",
            *(argument for identifier in selected_ids for argument in ("--select", identifier)),
            "--output",
            str(selected_path),
        )
        _validate_notice(selected_notice, selected_path, 3, selected=True)
        _validate_export(
            selected_path, rispy, [SAME_DOI_ID, RICH_ID, sparse_id], expected_records, ordered=True
        )

        empty_path = directory / "empty.ris"
        empty_notice = _run_cli(
            store, "list", "--query", "不存在的合成检索词", "--export-ris", str(empty_path)
        )
        _validate_notice(empty_notice, empty_path, 0)
        _require("没有符合条件的本地文献" in empty_notice, "空结果未报告无匹配文献")
        _validate_export(empty_path, rispy, [], expected_records)
        _require(empty_path.read_bytes() == b"", "空结果 RIS 文件包含多余内容")

        _require(_run_cli(store, "list") == listing_before, "RIS 导出修改了 CLI 文献清单")
        _require(_database_snapshot(store) == snapshot_before, "RIS 导出修改了 SQLite 内容或结构")
        _require(hashlib.sha256(input_path.read_bytes()).hexdigest() == input_hash, "NBIB 输入哈希变化")
        print(f"NBIB SHA-256 保持不变：{input_hash}", flush=True)
    except (
        AssertionError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
        TypeError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"文献 RIS 导出烟测失败：{error}", file=sys.stderr)
        return 1

    print(
        "文献 RIS 导出烟测通过：正式 CLI、中文与多作者顺序、独立 rispy 解析、缺失字段、"
        "导入及导出 DOI/PMID 去重、同题不同文献、编号选择、URL、空结果和只读检查。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
