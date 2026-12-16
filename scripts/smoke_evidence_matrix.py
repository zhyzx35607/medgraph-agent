"""Smoke-test grouped evidence-matrix export through the real PubMed CLI."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERY = "Evidence Matrix Smoke"
YEAR_RANGE = ("--year-from", "2024", "--year-to", "2025")
GROUP_ALPHA = "To evaluate whether Drug A improves Condition Z outcomes."
GROUP_BETA = "To assess whether Drug B prevents Condition Y complications."
MANUAL_QUESTION = "Does the evidence support the clinic's combined intervention pathway?"

ALPHA_FIRST_ID = "PMID:76543101"
ALPHA_SECOND_DOI = "10.9999/synthetic.matrix.2025.002"
BETA_ID = "PMID:76543103"
ALPHA_FIRST_TITLE = "Synthetic Evidence Matrix Smoke: Drug A Trial One"
ALPHA_SECOND_TITLE = "Synthetic Evidence Matrix Smoke: Drug A Trial Two"
BETA_TITLE = "Synthetic Evidence Matrix Smoke: Drug B Prevention Study"
SPARSE_TITLE = "Synthetic Evidence Matrix Smoke: Sparse Local Record"
OUT_OF_RANGE_TITLE = "Synthetic Evidence Matrix Smoke: Out-of-Range Study"
UNMATCHED_TITLE = "Synthetic Unmatched Reference for Matrix Smoke"
RESULT_QUOTE = "Drug A reduced symptom scores by 3 points at week 8."
CONCLUSION_QUOTE = "Drug A may improve reported symptoms."
AUTOMATIC_GROUPS = {
    GROUP_ALPHA: {ALPHA_FIRST_TITLE, ALPHA_SECOND_TITLE},
    GROUP_BETA: {BETA_TITLE},
}
INCLUDED_TITLES = {ALPHA_FIRST_TITLE, ALPHA_SECOND_TITLE, BETA_TITLE}
EXCLUDED_TITLES = {SPARSE_TITLE, OUT_OF_RANGE_TITLE, UNMATCHED_TITLE}
COLUMNS = (
    "LOCAL/PMID/DOI ID",
    "题名",
    "作者",
    "年份",
    "期刊",
    "研究问题",
    "研究设计",
    "样本信息",
    "结果/结论",
    "出处",
)
RECORD_TITLES = (
    ALPHA_FIRST_TITLE,
    ALPHA_SECOND_TITLE,
    BETA_TITLE,
    SPARSE_TITLE,
    OUT_OF_RANGE_TITLE,
    UNMATCHED_TITLE,
)
SOURCE_LINES = {
    ALPHA_FIRST_TITLE: 1,
    ALPHA_SECOND_TITLE: 12,
    BETA_TITLE: 19,
    SPARSE_TITLE: 28,
}
NBIB = f"""PMID- 76543101
TI  - {ALPHA_FIRST_TITLE}
AU  - Synthetic Matrix Author One
DP  - 2024 Jan
JT  - Synthetic Matrix Journal
AID - 10.9999/synthetic.matrix.2024.001 [doi]
AB  - Objective: {GROUP_ALPHA}
      Methods: We conducted a randomized parallel-group trial.
      Results: {RESULT_QUOTE}
      Conclusions: {CONCLUSION_QUOTE}

TI  - {ALPHA_SECOND_TITLE}
DP  - 2025 Mar
JT  - Synthetic Matrix Journal
AID - {ALPHA_SECOND_DOI} [doi]
AB  - Objective: {GROUP_ALPHA}
      Results: A second trial reported a 2-point improvement.

PMID- 76543103
TI  - {BETA_TITLE}
AU  - Synthetic Matrix Author Three
DP  - 2024 Jun
JT  - Synthetic Prevention Reports
AB  - Objective: {GROUP_BETA}
      Results: Drug B reduced the number of Condition Y complications.
      Conclusions: Drug B may prevent Condition Y complications.

TI  - {SPARSE_TITLE}
AU  - Sparse Matrix Author

PMID- 76543105
TI  - {OUT_OF_RANGE_TITLE}
DP  - 2026 Jan
AB  - Objective: This record is outside the requested year range.

PMID- 76543106
TI  - {UNMATCHED_TITLE}
DP  - 2024 Oct
AB  - This in-range record does not contain the requested keyword.
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(
    store: Path,
    *arguments: str,
    expected_returncode: int = 0,
    expected_error: str | None = None,
) -> str:
    executable = shutil.which("medgraph")
    if executable is None:
        raise AssertionError("installed medgraph CLI entry point was not found on PATH")
    command = [executable, "pubmed", "--store", str(store), *arguments]
    environment = os.environ.copy()
    python_paths = [".", "src"]
    if environment.get("PYTHONPATH"):
        python_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(python_paths)
    environment["PYTHONHASHSEED"] = "0"
    environment["MEDGRAPH_PUBMED_DB"] = str(store)

    print(f"$ {shlex.join(command)}", flush=True)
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
    if result.stdout.strip():
        print(result.stdout.rstrip(), flush=True)
    if result.stderr.strip():
        print(result.stderr.rstrip(), file=sys.stderr, flush=True)
    diagnostic = result.stderr.strip() or result.stdout.strip() or "(no diagnostic output)"
    _require(
        result.returncode == expected_returncode,
        f"real PubMed CLI exited with {result.returncode}, expected {expected_returncode}: {diagnostic}",
    )
    if expected_error is not None:
        _require(
            expected_error in result.stderr + result.stdout,
            f"real PubMed CLI did not report {expected_error!r}: {diagnostic}",
        )
    return result.stdout


def _find_local_record_id(listing: str) -> str:
    for line in listing.splitlines():
        if SPARSE_TITLE in line:
            match = re.match(r"(LOCAL:[0-9a-f]{16})\s+\|", line)
            if match:
                return match.group(1)
    raise AssertionError("CLI listing did not assign the sparse record a stable LOCAL ID")


def _matrix_rows(markdown: str) -> dict[str, list[list[str]]]:
    groups: dict[str, list[list[str]]] = {}
    question = None
    for line in markdown.splitlines():
        if line.startswith("## 研究问题："):
            question = _unescape_markdown(line.removeprefix("## 研究问题："))
            groups[question] = []
        elif question and line.startswith("|"):
            cells = [_unescape_markdown(cell.strip()) for cell in line[1:-1].split("|")]
            if len(cells) == len(COLUMNS) and cells[0] != COLUMNS[0] and not cells[0].startswith("---"):
                groups[question].append(cells)
    return groups


def _unescape_markdown(value: str) -> str:
    return re.sub(r"\\([\\`*_{}\[\]()#+\-.!|~])", r"\1", value)


def _title_in_cell(cell: str) -> str | None:
    return next((title for title in RECORD_TITLES if title in cell), None)


def _validate_groups(markdown: str, expected: dict[str, set[str]]) -> dict[str, list[list[str]]]:
    rows = _matrix_rows(markdown)
    _require(set(rows) == set(expected), f"unexpected research-question headings: {set(rows)!r}")
    titles_by_group = {
        question: [_title_in_cell(row[1]) for row in group_rows]
        for question, group_rows in rows.items()
    }
    for question, titles in expected.items():
        _require(
            set(titles_by_group[question]) == titles and len(titles_by_group[question]) == len(titles),
            f"wrong studies in research-question group {question!r}: {titles_by_group[question]!r}",
        )
    return rows


def _validate_linked_quote(markdown: str, row: list[str], quote: str, locator: str) -> None:
    link = re.search(rf"\[{re.escape(quote)}\]\(#(quote-\d+)\)", row[8])
    _require(link is not None, f"results cell does not link the exact quote {quote!r}")
    anchor = link.group(1)
    reference = re.search(
        rf'<a id="{re.escape(anchor)}"></a>\n([^\n]+)\n\n> ([^\n]+)',
        markdown,
    )
    _require(reference is not None, f"results-cell link #{anchor} has no matching quote anchor")
    metadata, rendered_quote = reference.groups()
    metadata = _unescape_markdown(metadata)
    rendered_quote = _unescape_markdown(rendered_quote)
    _require(
        f"来源 ID：{ALPHA_FIRST_ID}" in metadata
        and "字段：结果/结论" in metadata
        and f"摘要定位：{locator}" in metadata
        and (
            f"来源文件：synthetic.nbib（第 {SOURCE_LINES[ALPHA_FIRST_TITLE]} 行；"
            "摘要快照匹配当前摘要）"
        ) in metadata,
        f"quote anchor #{anchor} has incorrect PMID, field, locator, or source metadata",
    )
    _require(rendered_quote == quote, f"quote anchor #{anchor} contains {rendered_quote!r}, expected {quote!r}")


def _validate_included_rows(rows: dict[str, list[list[str]]], markdown: str) -> None:
    row_by_title = {
        _title_in_cell(row[1]): row
        for group_rows in rows.values()
        for row in group_rows
    }
    expected_ids = {
        ALPHA_FIRST_TITLE: (
            "[PMID:76543101](https://pubmed.ncbi.nlm.nih.gov/76543101/)"
            "<br>[DOI: 10.9999/synthetic.matrix.2024.001]("
            "https://doi.org/10.9999/synthetic.matrix.2024.001)"
        ),
        ALPHA_SECOND_TITLE: (
            f"[DOI:{ALPHA_SECOND_DOI}](https://doi.org/{ALPHA_SECOND_DOI})"
        ),
        BETA_TITLE: "[PMID:76543103](https://pubmed.ncbi.nlm.nih.gov/76543103/)",
    }
    for title, identifier in expected_ids.items():
        row = row_by_title[title]
        _require(row[0] == identifier, f"identifier link for {title!r} was {row[0]!r}")
        source = f"来源文件：synthetic.nbib · 行号：{SOURCE_LINES[title]}"
        _require(source in row[9], f"matrix row for {title!r} is missing {source!r}")
    first_row = row_by_title[ALPHA_FIRST_TITLE]
    _validate_linked_quote(markdown, first_row, RESULT_QUOTE, "Results第 1 句；摘要第 3 句")
    _validate_linked_quote(markdown, first_row, CONCLUSION_QUOTE, "Conclusions第 1 句；摘要第 4 句")


def _validate_sparse_row(markdown: str, local_id: str) -> None:
    groups = _matrix_rows(markdown)
    rows = [
        row
        for group_rows in groups.values()
        for row in group_rows
        if SPARSE_TITLE in row[1]
    ]
    _require(len(rows) == 1, "sparse local record must have exactly one matrix row")
    row = rows[0]
    _require(row[0] == local_id, "sparse row does not contain the CLI-assigned LOCAL ID")
    for index, field in ((3, "year"), (4, "journal"), (5, "research question"), (6, "design"), (7, "sample"), (8, "results")):
        _require(row[index] == "未提供", f"sparse row does not mark its {field} as 未提供")
    _require("PMID/DOI：未提供" in row[9], "sparse row does not mark PMID and DOI as missing")
    _require(
        "来源文件：synthetic.nbib" in row[9]
        and f"行号：{SOURCE_LINES[SPARSE_TITLE]}" in row[9]
        and "来源摘要未提供" in row[9],
        "sparse row does not retain its NBIB source line and empty-abstract status",
    )
    _require("#quote-" not in markdown and '<a id="quote-' not in markdown, "sparse row unexpectedly has quote anchors")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="evidence-matrix-smoke-") as temporary:
            directory = Path(temporary)
            store = directory / "evidence.sqlite3"
            input_path = directory / "synthetic.nbib"
            matrix_path = directory / "evidence-matrix.md"
            sparse_matrix_path = directory / "sparse-evidence-matrix.md"
            manual_matrix_path = directory / "manual-evidence-matrix.md"
            empty_matrix_path = directory / "empty-evidence-matrix.md"
            input_path.write_text(NBIB, encoding="utf-8")

            imported = _run_cli(store, "import-nbib", str(input_path))
            preview_lines = imported.split("导入完成：", 1)[0].splitlines()
            for title in RECORD_TITLES:
                _require(
                    any(
                        re.match(rf"\d+\. {re.escape(title)} \|", line)
                        for line in preview_lines
                    ),
                    f"NBIB import preview omitted {title!r}",
                )

            listing = _run_cli(
                store,
                "list",
                "--query",
                QUERY,
                *YEAR_RANGE,
                "--export-evidence-matrix",
                str(matrix_path),
            )
            _require(
                {title for title in RECORD_TITLES if title in listing} == INCLUDED_TITLES,
                "keyword/year-filtered CLI listing returned the wrong studies",
            )
            _require(matrix_path.is_file(), "PubMed CLI did not create the evidence-matrix Markdown file")
            markdown = matrix_path.read_text(encoding="utf-8")
            _require(
                not any(title in markdown for title in EXCLUDED_TITLES),
                "filtered matrix included a sparse, out-of-range, or keyword-unmatched study",
            )
            rows = _validate_groups(markdown, AUTOMATIC_GROUPS)
            _validate_included_rows(rows, markdown)

            sparse_listing = _run_cli(
                store,
                "list",
                "--query",
                "Sparse Local Record",
                "--export-evidence-matrix",
                str(sparse_matrix_path),
            )
            _require(SPARSE_TITLE in sparse_listing, "unbounded query omitted the sparse local record")
            local_id = _find_local_record_id(sparse_listing)
            sparse_markdown = sparse_matrix_path.read_text(encoding="utf-8")
            _validate_groups(sparse_markdown, {"未提供研究问题": {SPARSE_TITLE}})
            _validate_sparse_row(sparse_markdown, local_id)

            manual_listing = _run_cli(
                store,
                "list",
                "--query",
                QUERY,
                *YEAR_RANGE,
                "--export-evidence-matrix",
                str(manual_matrix_path),
                "--research-question",
                MANUAL_QUESTION,
            )
            _require(
                {title for title in RECORD_TITLES if title in manual_listing} == INCLUDED_TITLES,
                "manual year-bounded listing returned the wrong studies",
            )
            _validate_groups(manual_matrix_path.read_text(encoding="utf-8"), {
                MANUAL_QUESTION: INCLUDED_TITLES,
            })

            manual_empty_matrix_path = directory / "manual-empty-evidence-matrix.md"
            _run_cli(
                store,
                "list",
                "--query",
                "No Matching Manual Evidence Matrix Record",
                *YEAR_RANGE,
                "--export-evidence-matrix",
                str(manual_empty_matrix_path),
                "--research-question",
                MANUAL_QUESTION,
            )
            _require(
                manual_empty_matrix_path.is_file(),
                "PubMed CLI did not create a Markdown file for an empty manual matrix",
            )
            manual_empty_markdown = manual_empty_matrix_path.read_text(encoding="utf-8")
            _require(
                "未提供文献。" in manual_empty_markdown,
                "empty manual evidence matrix did not report that no publications were provided",
            )
            _require(
                "## 研究问题：" not in manual_empty_markdown
                and not _matrix_rows(manual_empty_markdown)
                and not any(
                    line.startswith("| LOCAL/PMID/DOI ID |")
                    for line in manual_empty_markdown.splitlines()
                ),
                "empty manual evidence matrix unexpectedly contains a research-question group or table header",
            )

            duplicate_matrix_path = directory / "duplicate-evidence-matrix.md"
            _run_cli(
                store,
                "list",
                "--query",
                QUERY,
                *YEAR_RANGE,
                "--export-evidence-matrix",
                str(duplicate_matrix_path),
                "--research-question",
                MANUAL_QUESTION,
                "--research-question",
                MANUAL_QUESTION,
                expected_returncode=2,
                expected_error="--research-question 至多只能指定一次",
            )
            _require(
                not duplicate_matrix_path.exists(),
                "CLI wrote an evidence matrix after rejecting duplicate research questions",
            )

            empty_listing = _run_cli(
                store,
                "list",
                "--query",
                "No Matching Evidence Matrix Record",
                *YEAR_RANGE,
                "--export-evidence-matrix",
                str(empty_matrix_path),
            )
            _require("没有符合条件" in empty_listing, "empty-result CLI listing did not report that no studies matched")
            _require(empty_matrix_path.is_file(), "PubMed CLI did not create a Markdown file for an empty matrix")
            empty_markdown = empty_matrix_path.read_text(encoding="utf-8")
            _require(
                not _matrix_rows(empty_markdown)
                and not any(title in empty_markdown for title in RECORD_TITLES),
                "empty evidence matrix unexpectedly contains a group or imported study",
            )
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"Evidence-matrix smoke failed: {error}", file=sys.stderr)
        return 1

    print(
        "Evidence-matrix CLI smoke passed: NBIB import, keyword/year filtering, "
        "research-question groups, manual grouping, identifiers, source file/line locators, "
        "missing metadata, and automatic/manual empty results verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
