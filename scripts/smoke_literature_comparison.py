"""Smoke-test local literature comparison through the public PubMed CLI."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FIRST_ID = "PMID:11110001"
SECOND_ID = "PMID:22220002"
SPARSE_ID = "PMID:33330003"
LOCAL_TITLE = "A Synthetic Study without a PMID or DOI"

FIRST_TITLE = "A Synthetic First Study for Literature Comparison"
SECOND_TITLE = "A Synthetic Second Study with a DOI"
SPARSE_TITLE = "A Sparse Synthetic Study with Missing Metadata"

FIRST_ABSTRACT = "First synthetic abstract for comparison smoke testing."
SECOND_ABSTRACT = "Second synthetic abstract for comparison smoke testing."
FIRST_DOI = "10.5555/compare.first"
SECOND_DOI = "10.5555/compare.second"

NBIB = f"""PMID- 11110001
TI  - {FIRST_TITLE}
AB  - {FIRST_ABSTRACT}
DP  - 2024 Jan 15
JT  - Journal of Synthetic Comparison
AID - {FIRST_DOI} [doi]

PMID- 22220002
TI  - {SECOND_TITLE}
AB  - {SECOND_ABSTRACT}
DP  - 2022 Oct
JT  - Synthetic Research Reports
AID - {SECOND_DOI} [doi]

PMID- 33330003
TI  - {SPARSE_TITLE}

TI  - {LOCAL_TITLE}
"""

STUDY_FIELDS = ("研究类型", "研究对象", "样本量", "主要结局")
COMPARISON_FIELDS = (
    "标题",
    "摘要",
    "期刊",
    "年份",
    "PMID",
    "DOI",
    *STUDY_FIELDS,
    "来源出处",
    "原文链接",
    "缺失提示",
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(
    store: Path, *arguments: str, expected_exit_code: int = 0
) -> tuple[str, str]:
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
    print(f"[exit {result.returncode}]", flush=True)
    print("[stdout]", flush=True)
    print(result.stdout.rstrip() or "<empty>", flush=True)
    print("[stderr]", flush=True)
    print(result.stderr.rstrip() or "<empty>", flush=True)
    _require(
        result.returncode == expected_exit_code,
        f"CLI command exited with {result.returncode}, expected {expected_exit_code}: "
        f"{result.stderr.strip() or result.stdout.strip() or 'no diagnostic output'}",
    )
    return result.stdout, result.stderr


def _markdown_cells(line: str) -> list[str]:
    """Split one simple Markdown table row, honoring escaped pipe characters."""
    stripped = line.strip()
    _require(stripped.startswith("|") and stripped.endswith("|"), f"not a Markdown row: {line!r}")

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


def _comparison_rows(markdown: str, local_id: str) -> dict[str, list[str]]:
    lines = [line.strip() for line in markdown.splitlines() if line.strip().startswith("|")]
    _require(len(lines) >= len(COMPARISON_FIELDS) + 2, "comparison table has too few rows")

    header = _markdown_cells(lines[0])
    _require(header[0] == "字段", f"unexpected first comparison column: {header[0]!r}")
    expected_header = [
        "字段",
        f"文献 ID：{SECOND_ID}",
        f"文献 ID：{SPARSE_ID}",
        f"文献 ID：{local_id}",
        f"文献 ID：{FIRST_ID}",
    ]
    _require(header == expected_header, f"comparison columns or selection order differ: {header!r}")

    separator = _markdown_cells(lines[1])
    _require(len(separator) == len(header), "comparison table separator has the wrong number of columns")

    rows: dict[str, list[str]] = {}
    for line in lines[2:]:
        cells = _markdown_cells(line)
        _require(len(cells) == len(header), f"comparison row has an unexpected shape: {cells!r}")
        rows[cells[0]] = cells[1:]
    _require(tuple(rows) == COMPARISON_FIELDS, f"comparison field order differs: {tuple(rows)!r}")
    return rows


def _validate_comparison(markdown: str, local_id: str) -> None:
    rows = _comparison_rows(markdown, local_id)
    _require(
        rows["标题"] == [SECOND_TITLE, SPARSE_TITLE, LOCAL_TITLE, FIRST_TITLE],
        "comparison titles do not match their selected source records",
    )
    _require(
        SECOND_ABSTRACT in rows["摘要"][0] and FIRST_ABSTRACT in rows["摘要"][3],
        "comparison omitted an imported abstract",
    )
    _require(rows["期刊"] == ["Synthetic Research Reports", "未提供期刊", "未提供期刊", "Journal of Synthetic Comparison"],
             "comparison journal values or missing-field marker are incorrect")
    _require(rows["年份"] == ["2022", "未提供年份", "未提供年份", "2024"],
             "comparison year values or missing-field marker are incorrect")
    _require(rows["PMID"] == ["22220002", "33330003", "未提供 PMID", "11110001"],
             "comparison PMID values do not trace back to the selected records")
    _require(rows["DOI"] == [SECOND_DOI, "未提供 DOI", "未提供 DOI", FIRST_DOI],
             "comparison DOI values or missing-field marker are incorrect")
    _require(
        rows["摘要"][1:3] == ["未提供摘要", "未提供摘要"],
        "missing abstract is not marked as unreported",
    )
    for field in STUDY_FIELDS:
        _require(
            rows[field] == ["未提取（本地记录无结构化字段）"] * 4,
            f"{field} 未在所有本地记录中标记为未提取",
        )
        _require(
            all(field in missing for missing in rows["缺失提示"]),
            f"缺失提示未标记尚未提取的{field}字段",
        )

    source_starts = (
        "PMID- 22220002",
        "PMID- 33330003",
        f"TI  - {LOCAL_TITLE}",
        "PMID- 11110001",
    )
    _require(
        rows["来源出处"] == [
            f"source_name：synthetic.nbib；source_line：{NBIB.splitlines().index(start) + 1}"
            for start in source_starts
        ],
        "对照表中的来源文件名或 NBIB 起始行号与所选记录不一致",
    )
    for index, identifier in ((0, SECOND_ID), (1, SPARSE_ID), (3, FIRST_ID)):
        _require(
            rows["原文链接"][index] == (
                "[原文链接（PubMed）]"
                f"(https://pubmed.ncbi.nlm.nih.gov/{identifier.removeprefix('PMID:')}/)"
            ),
            f"对照表的原文链接未指向文献 {identifier}",
        )
    _require("未提供" in rows["原文链接"][2],
             "无 PMID/DOI 的记录未标记原文链接缺失")
    for index in (1, 2):
        for field in ("摘要", "期刊", "年份", "DOI"):
            _require(field in rows["缺失提示"][index],
                     f"稀疏记录的缺失提示未标记{field}")
    _require("PMID" in rows["缺失提示"][2],
             "无 PMID/DOI 的记录未标记 PMID 缺失")
    _require("原文链接" in rows["缺失提示"][2],
             "无 PMID/DOI 的记录未在缺失提示中标记原文链接")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-literature-comparison-") as temporary:
            temporary_path = Path(temporary)
            store = temporary_path / "evidence.sqlite3"
            input_path = temporary_path / "synthetic.nbib"
            input_path.write_text(NBIB, encoding="utf-8")

            imported, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("新增 4 条" in imported, "synthetic NBIB import did not add all four records")
            _require(
                all(title in imported for title in (FIRST_TITLE, SECOND_TITLE, SPARSE_TITLE, LOCAL_TITLE)),
                "NBIB import preview did not include all synthetic titles",
            )

            listing, _ = _run_cli(store, "list")
            _require(
                all(identifier in listing for identifier in (FIRST_ID, SECOND_ID, SPARSE_ID)),
                "local manifest does not list all PMID-based imported record IDs",
            )
            local_lines = [line for line in listing.splitlines() if LOCAL_TITLE in line]
            _require(len(local_lines) == 1, "local manifest does not list the PMID/DOI-free record")
            local_id = local_lines[0].split(" | ", 1)[0]
            _require(
                re.fullmatch(r"LOCAL:[0-9a-f]{16}", local_id) is not None,
                f"PMID/DOI-free record does not retain a stable local ID: {local_id!r}",
            )

            comparison, _ = _run_cli(
                store,
                "compare",
                "--select",
                SECOND_ID,
                "--select",
                SPARSE_ID,
                "--select",
                local_id,
                "--select",
                FIRST_ID,
            )
            _validate_comparison(comparison, local_id)

            _, invalid_diagnostics = _run_cli(
                store,
                "compare",
                "--select",
                FIRST_ID,
                "--select",
                "PMID:99999999",
                expected_exit_code=2,
            )
            _require(
                "PMID:99999999" in invalid_diagnostics,
                "unknown comparison ID error did not identify the missing source record",
            )
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError, ValueError) as error:
        print(f"Literature comparison smoke failed: {error}", file=sys.stderr)
        return 1

    print(
        "Literature comparison CLI smoke passed: NBIB import, local manifest, ordered "
        "multi-record comparison, missing metadata markers, PMID/DOI and LOCAL ID traceability, "
        "and invalid ID handling."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
