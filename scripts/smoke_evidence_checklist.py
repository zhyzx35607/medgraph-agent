"""Smoke-test filtering and Markdown export for the local PubMed checklist."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

COMPLETE_ID = "PMID:98765432"
COMPLETE_DOI = "10.5555/checklist.complete"
COMPLETE_TITLE = "Evidence Checklist Smoke Test Complete Record"
COMPLETE_AUTHOR = "Checklist Smoke Author"
COMPLETE_JOURNAL = "Journal of Checklist Smoke Tests"

SPARSE_TITLE = "Evidence Checklist Smoke Test Sparse Record"
SPARSE_AUTHOR = "Sparse Checklist Author"
SPARSE_ABSTRACT = "Synthetic abstract retained for checklist smoke testing."
OUT_OF_RANGE_TITLE = "Evidence Checklist Smoke Test Out of Range Record"
OUT_OF_RANGE_ID = "PMID:98765433"

NBIB = f"""PMID- 98765432
TI  - {COMPLETE_TITLE}
AU  - {COMPLETE_AUTHOR}
DP  - 2024 Jan 15
JT  - {COMPLETE_JOURNAL}
AID - {COMPLETE_DOI} [doi]
AB  - Synthetic complete abstract for checklist smoke testing.

TI  - {SPARSE_TITLE}
AU  - {SPARSE_AUTHOR}
AB  - {SPARSE_ABSTRACT}

PMID- 98765433
TI  - {OUT_OF_RANGE_TITLE}
AU  - Out of Range Checklist Author
DP  - 2022 Oct
JT  - Journal of Checklist Smoke Tests
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(store: Path, *arguments: str) -> tuple[str, str]:
    command = [
        sys.executable,
        "-m",
        "medgraph_agent.cli",
        "pubmed",
        "--store",
        str(store),
        *arguments,
    ]
    environment = os.environ.copy()
    python_paths = [str(ROOT), str(ROOT / "src")]
    if environment.get("PYTHONPATH"):
        python_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(python_paths)
    environment["PYTHONHASHSEED"] = "0"
    environment["MEDGRAPH_PUBMED_DB"] = str(store)

    print(f"\n$ {shlex.join(command)}", flush=True)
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
    print(f"[退出码 {result.returncode}]", flush=True)
    print("[标准输出]", flush=True)
    print(result.stdout.rstrip() or "（空）", flush=True)
    print("[标准错误]", flush=True)
    print(result.stderr.rstrip() or "（空）", flush=True)
    _require(
        result.returncode == 0,
        f"CLI 命令失败（退出码 {result.returncode}）："
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout, result.stderr


def _markdown_cells(line: str) -> list[str]:
    """Split a Markdown table row while honoring escaped pipe characters."""
    stripped = line.strip()
    _require(stripped.startswith("|") and stripped.endswith("|"), f"表格行格式错误：{line!r}")

    cells: list[str] = []
    cell: list[str] = []
    escaped = False
    for character in stripped[1:-1]:
        if escaped:
            cell.append(character)
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == "|":
            cells.append("".join(cell).strip())
            cell = []
        else:
            cell.append(character)
    if escaped:
        cell.append("\\")
    cells.append("".join(cell).strip())
    return cells


def _listing_records(text: str) -> dict[str, tuple[str, list[str]]]:
    records: dict[str, tuple[str, list[str]]] = {}
    for line in text.splitlines():
        record_id, separator, fields = line.partition(" | ")
        if not separator:
            continue
        values = fields.split(" | ")
        if len(values) >= 4 and values[0]:
            records[values[0]] = (record_id, values)
    return records


def _record_id_for_title(text: str, title: str) -> str:
    matches = [
        record_id
        for record_id, values in _listing_records(text).values()
        if values[0] == title
    ]
    _require(len(matches) == 1, f"清单中未找到唯一标题对应的文献 ID：{title}")
    return matches[0]


def _validate_markdown(text: str, sparse_record_id: str) -> None:
    table_lines = [line for line in text.splitlines() if line.strip().startswith("|")]
    _require(len(table_lines) == 5, f"Markdown 表格应有表头和三条记录，实际 {len(table_lines)} 行")

    header = _markdown_cells(table_lines[0])
    expected_header = ["文献 ID", "题名", "作者", "PMID", "DOI", "年份", "期刊", "缺失字段"]
    _require(header == expected_header, f"Markdown 表头不符：{header!r}")
    _require(len(_markdown_cells(table_lines[1])) == len(header), "Markdown 分隔行列数不符")

    rows: dict[str, list[str]] = {}
    for line in table_lines[2:]:
        cells = _markdown_cells(line)
        _require(len(cells) == len(header), f"Markdown 记录列数不符：{cells!r}")
        rows[cells[1]] = cells

    _require(
        set(rows) == {COMPLETE_TITLE, SPARSE_TITLE, OUT_OF_RANGE_TITLE},
        f"Markdown 导出的标题集合不符：{set(rows)!r}",
    )

    complete = rows[COMPLETE_TITLE]
    _require(
        complete
        == [
            COMPLETE_ID,
            COMPLETE_TITLE,
            COMPLETE_AUTHOR,
            "98765432",
            COMPLETE_DOI,
            "2024",
            COMPLETE_JOURNAL,
            "无",
        ],
        f"完整记录的书目信息或缺失字段不符：{complete!r}",
    )

    sparse = rows[SPARSE_TITLE]
    _require(sparse[0] == sparse_record_id, "Markdown 未保留清单中的本地稳定 ID")
    _require(
        re.fullmatch(r"LOCAL:[0-9a-f]{16}", sparse[0]) is not None,
        f"无 PMID/DOI 记录的本地 ID 格式错误：{sparse[0]!r}",
    )
    _require(sparse[2] == SPARSE_AUTHOR, f"稀疏记录作者不符：{sparse[2]!r}")
    _require(
        sparse[3:7] == ["未提供", "未提供", "未提供", "未提供"],
        f"稀疏记录缺失书目字段未如实显示：{sparse[3:7]!r}",
    )
    missing_aliases = {
        "pmid": "pmid",
        "PMID": "pmid",
        "doi": "doi",
        "DOI": "doi",
        "year": "year",
        "年份": "year",
        "journal": "journal",
        "期刊": "journal",
    }
    missing_items = [item.strip() for item in sparse[7].split("、")]
    normalized_missing = [missing_aliases.get(item) for item in missing_items]
    _require(
        len(normalized_missing) == 4
        and set(normalized_missing) == {"pmid", "doi", "year", "journal"},
        f"稀疏记录缺失字段应恰为 PMID、DOI、年份和期刊：{sparse[7]!r}",
    )
    out_of_range = rows[OUT_OF_RANGE_TITLE]
    _require(
        out_of_range[0] == OUT_OF_RANGE_ID and out_of_range[5] == "2022",
        f"导出的范围外记录书目信息不符：{out_of_range!r}",
    )


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-evidence-checklist-") as temporary:
            temporary_path = Path(temporary)
            store = temporary_path / "evidence.sqlite3"
            input_path = temporary_path / "synthetic-checklist.nbib"
            output_path = temporary_path / "evidence-checklist.md"
            input_path.write_text(NBIB, encoding="utf-8")
            original_nbib = input_path.read_bytes()

            imported, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("新增 3 条" in imported, "NBIB 导入未报告新增三条记录")
            _require(
                all(title in imported for title in (COMPLETE_TITLE, SPARSE_TITLE, OUT_OF_RANGE_TITLE)),
                "NBIB 导入预览缺少合成记录",
            )
            _require(input_path.read_bytes() == original_nbib, "导入后 NBIB 原文件内容发生变化")
            original_store = store.read_bytes()

            query_listing, _ = _run_cli(store, "list", "--query", "checklist")
            query_records = _listing_records(query_listing)
            _require(
                {values[0] for _, values in query_records.values()}
                == {COMPLETE_TITLE, SPARSE_TITLE, OUT_OF_RANGE_TITLE},
                "关键词筛选未返回三条匹配的清单记录",
            )
            sparse_record_id = _record_id_for_title(query_listing, SPARSE_TITLE)
            _require(
                re.fullmatch(r"LOCAL:[0-9a-f]{16}", sparse_record_id) is not None,
                "本地记录 ID 格式不正确",
            )

            bounded_listing, _ = _run_cli(
                store,
                "list",
                "--query",
                "checklist",
                "--year-from",
                "2024",
                "--year-to",
                "2024",
            )
            bounded_titles = {values[0] for _, values in _listing_records(bounded_listing).values()}
            _require(
                bounded_titles == {COMPLETE_TITLE},
                f"含起止年份的筛选结果不符：{bounded_titles!r}",
            )

            export_output, _ = _run_cli(
                store,
                "list",
                "--query",
                "checklist",
                "--export-markdown",
                str(output_path),
            )
            _require("已导出本地文献核对清单" in export_output, "CLI 未确认 Markdown 导出")
            _require(output_path.is_file(), "Markdown 导出文件未生成")
            markdown = output_path.read_text(encoding="utf-8")
            _require(markdown.strip(), "Markdown 导出文件为空")
            _validate_markdown(markdown, sparse_record_id)

            detail, _ = _run_cli(store, "detail", sparse_record_id)
            _require(SPARSE_TITLE in detail, "本地稀疏记录详情缺少标题")
            _require(SPARSE_AUTHOR in detail, "本地稀疏记录详情缺少作者")
            _require(SPARSE_ABSTRACT in detail, "本地稀疏记录详情未保留摘要")
            _require("年份：未提供" in detail, "本地稀疏记录详情未标明缺少年份")
            _require("期刊：未提供" in detail, "本地稀疏记录详情未标明缺少期刊")
            _require("PMID：未提供" in detail, "本地稀疏记录详情未标明缺少 PMID")
            _require("DOI：未提供" in detail, "本地稀疏记录详情未标明缺少 DOI")
            _require(store.read_bytes() == original_store, "筛选、导出或详情读取修改了原始证据库")
            _require(input_path.read_bytes() == original_nbib, "筛选、导出或详情读取修改了 NBIB 原文件")
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"本地文献证据清单冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "本地文献证据清单冒烟验证通过：NBIB 导入、关键词与年份筛选、Markdown 书目信息及缺失字段、"
        "本地稳定 ID 和源文件不变。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
