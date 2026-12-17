"""Smoke-test the PubMed citation-completeness report and CSV through the real CLI."""

from __future__ import annotations

import csv
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

COMPLETE_ID = "PMID:98000101"
COMPLETE_TITLE = 'Citation Completeness Smoke, "Complete" Record'
SPARSE_ID = "PMID:98000102"
SPARSE_TITLE = "Citation Completeness Smoke: Missing Citation Fields"
MISSING_CITATION_FIELDS = "作者、年份、期刊、DOI"

NBIB = f"""PMID- 98000101
TI  - {COMPLETE_TITLE}
AU  - Citation Smoke Author
DP  - 2024 Mar
JT  - Journal of Citation Completeness Smoke Tests
AID - 10.5555/citation-completeness.complete [doi]

PMID- 98000102
TI  - {SPARSE_TITLE}
"""

CSV_HEADER = ["文献 ID", "题名", "缺失字段", "完整度"]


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
    print(f"[exit {result.returncode}]", flush=True)
    print("[stdout]", flush=True)
    print(result.stdout.rstrip() or "<empty>", flush=True)
    print("[stderr]", flush=True)
    print(result.stderr.rstrip() or "<empty>", flush=True)
    _require(
        result.returncode == 0,
        "real PubMed CLI exited with "
        f"{result.returncode}: {result.stderr.strip() or result.stdout.strip() or '(no diagnostic output)'}",
    )
    return result.stdout, result.stderr


def _read_csv(path: Path) -> list[list[str]]:
    _require(path.is_file(), f"PubMed CLI did not create the CSV file: {path}")
    with path.open(encoding="utf-8", newline="") as csv_file:
        return list(csv.reader(csv_file))


def _validate_populated_report(text: str, rows: list[list[str]]) -> None:
    _require(SPARSE_ID in text, "CLI report omitted the incomplete citation ID")
    _require(SPARSE_TITLE in text, "CLI report omitted the citation with missing fields")
    _require(
        MISSING_CITATION_FIELDS in text,
        "CLI report did not enumerate all four missing citation fields in the expected order",
    )

    _require(bool(rows), "CSV output is empty")
    _require(rows[0] == CSV_HEADER, f"CSV header is incorrect: {rows[0]!r}")
    _require(len(rows) == 3, f"CSV should contain two citations, got {len(rows) - 1}")
    _require(
        rows[1] == [COMPLETE_ID, COMPLETE_TITLE, "", "完整"],
        f"complete citation CSV row is incorrect: {rows[1]!r}",
    )
    _require(
        rows[2] == [SPARSE_ID, SPARSE_TITLE, MISSING_CITATION_FIELDS, "缺少信息"],
        f"incomplete citation CSV row is incorrect: {rows[2]!r}",
    )


def _validate_empty_report(text: str, rows: list[list[str]]) -> None:
    _require("文献库为空" in text, "CLI report did not distinguish the empty-library case")
    _require(COMPLETE_TITLE not in text and SPARSE_TITLE not in text, "empty-library report included a citation")
    _require(
        rows == [CSV_HEADER],
        f"empty-library CSV should contain only its header: {rows!r}",
    )


def main() -> int:
    try:
        temporary_root = os.environ.get("TMPDIR") or None
        with tempfile.TemporaryDirectory(
            prefix="medgraph-citation-completeness-", dir=temporary_root
        ) as temporary:
            directory = Path(temporary)
            complete_store = directory / "complete.sqlite3"
            populated_store = directory / "populated.sqlite3"
            empty_store = directory / "empty.sqlite3"
            nbib_input = directory / "synthetic-citations.nbib"
            populated_csv = directory / "citation-completeness.csv"
            empty_csv = directory / "empty-citation-completeness.csv"

            nbib_input.write_text(NBIB.partition("\n\n")[0] + "\n", encoding="utf-8")
            _run_cli(complete_store, "import-nbib", str(nbib_input))
            complete_output, _ = _run_cli(complete_store, "completeness-report")
            _require("所有 1 条文献引用信息完整" in complete_output, "CLI omitted the all-complete result")
            _require("文献库为空" not in complete_output, "CLI treated a complete library as empty")

            nbib_input.write_text(NBIB, encoding="utf-8")

            imported, _ = _run_cli(populated_store, "import-nbib", str(nbib_input))
            _require("新增 2 条" in imported, "NBIB import did not add both synthetic citations")
            _require(COMPLETE_TITLE in imported, "NBIB import preview omitted the complete citation")
            _require(SPARSE_TITLE in imported, "NBIB import preview omitted the incomplete citation")
            original_store = populated_store.read_bytes()

            populated_output, _ = _run_cli(
                populated_store,
                "completeness-report",
                "--export-csv",
                str(populated_csv),
            )
            _validate_populated_report(populated_output, _read_csv(populated_csv))
            _require(populated_store.read_bytes() == original_store, "CLI report modified the literature database")
            print("\n[exported populated CSV]", flush=True)
            print(populated_csv.read_text(encoding="utf-8").rstrip(), flush=True)

            empty_output, _ = _run_cli(
                empty_store,
                "completeness-report",
                "--export-csv",
                str(empty_csv),
            )
            _validate_empty_report(empty_output, _read_csv(empty_csv))
            print("\n[exported empty-library CSV]", flush=True)
            print(empty_csv.read_text(encoding="utf-8").rstrip(), flush=True)
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError, csv.Error) as error:
        print(f"Citation-completeness CLI smoke failed: {error}", file=sys.stderr)
        return 1

    print(
        "Citation-completeness CLI smoke passed: complete and incomplete citations, "
        "read-only CSV export, and all-complete/empty-library results verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
