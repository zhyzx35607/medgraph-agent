"""Smoke-test filtered local-reference CSV export through the real PubMed CLI."""

from __future__ import annotations

import csv
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERY = "Reference Comparison CSV"

COMPLETE_ID = "PMID:98000201"
COMPLETE_TITLE = 'Reference Comparison CSV: "Complete", Primary Record'
SPARSE_ID = "PMID:98000202"
SPARSE_TITLE = "Reference Comparison CSV: Sparse Record"
NONMATCHING_ID = "PMID:98000203"
NONMATCHING_TITLE = "Unrelated Synthetic Control Study"
COMPLETE_DOI = "10.5555/reference-comparison-csv.complete"
COMPLETE_ABSTRACT = 'Abstract with comma, quote "round trip", and Chinese: 验证编码。'

NBIB = f"""PMID- 98000201
TI  - {COMPLETE_TITLE}
AU  - Alex Example
AU  - Blair Sample
DP  - 2024 Apr 12
JT  - Journal of Synthetic CSV Tests
AID - {COMPLETE_DOI} [doi]
AB  - {COMPLETE_ABSTRACT}

PMID- 98000202
TI  - {SPARSE_TITLE}

PMID- 98000203
TI  - {NONMATCHING_TITLE}
AU  - Casey Control
DP  - 2024 May
JT  - Unrelated Clinical Journal
AID - 10.5555/reference-comparison-csv.control [doi]
AB  - This nonmatching synthetic record must not appear in the export.
"""

CSV_HEADER = ["文献 ID", "题名", "作者", "年份", "期刊", "PMID", "DOI", "摘要", "来源记录"]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(store: Path, *arguments: str, expected_returncode: int = 0) -> tuple[str, str]:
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
        result.returncode == expected_returncode,
        f"real PubMed CLI exited with {result.returncode}, expected {expected_returncode}: "
        f"{result.stderr.strip() or result.stdout.strip() or '(no diagnostic output)' }",
    )
    return result.stdout, result.stderr


def _source_line(record_id: str) -> int:
    marker = f"PMID- {record_id.removeprefix('PMID:')}"
    return NBIB.splitlines().index(marker) + 1


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    _require(path.is_file(), f"PubMed CLI did not create the CSV file: {path}")
    raw = path.read_bytes()
    _require(raw.startswith(b"\xef\xbb\xbf"), "CSV must use a UTF-8 BOM for spreadsheet compatibility")
    text = raw.decode("utf-8-sig", errors="strict")
    _require("\ufffd" not in text, "CSV contains a Unicode replacement character")
    with path.open(encoding="utf-8-sig", newline="") as csv_file:
        reader = csv.DictReader(csv_file)
        _require(reader.fieldnames is not None, "CSV is missing its header row")
        rows = list(reader)
        return reader.fieldnames, rows


def _validate_export(output: str, fieldnames: list[str], rows: list[dict[str, str]], input_name: str) -> None:
    _require("已导出本地文献 CSV：" in output, "CLI did not report a successful CSV export")
    _require(fieldnames == CSV_HEADER, f"CSV columns or column order are incorrect: {fieldnames!r}")

    rows_by_id = {row["文献 ID"]: row for row in rows}
    expected_ids = {COMPLETE_ID, SPARSE_ID}
    _require(set(rows_by_id) == expected_ids, f"CSV IDs differ from the filtered records: {set(rows_by_id)!r}")
    _require(len(rows) == len(expected_ids), "CSV contains duplicate or extra records")

    complete = rows_by_id[COMPLETE_ID]
    expected_complete = {
        "文献 ID": COMPLETE_ID,
        "题名": COMPLETE_TITLE,
        "作者": "Alex Example；Blair Sample",
        "年份": "2024",
        "期刊": "Journal of Synthetic CSV Tests",
        "PMID": "98000201",
        "DOI": COMPLETE_DOI,
        "摘要": COMPLETE_ABSTRACT,
        "来源记录": (
            f"{input_name}（第 {_source_line(COMPLETE_ID)} 行；记录 ID：{COMPLETE_ID}）"
        ),
    }
    _require(complete == expected_complete, f"complete reference CSV row is incorrect: {complete!r}")

    sparse = rows_by_id[SPARSE_ID]
    expected_sparse = {
        "文献 ID": SPARSE_ID,
        "题名": SPARSE_TITLE,
        "作者": "",
        "年份": "",
        "期刊": "",
        "PMID": "98000202",
        "DOI": "",
        "摘要": "",
        "来源记录": f"{input_name}（第 {_source_line(SPARSE_ID)} 行；记录 ID：{SPARSE_ID}）",
    }
    _require(sparse == expected_sparse, f"sparse reference CSV row is incorrect: {sparse!r}")
    _require(NONMATCHING_ID not in rows_by_id, "nonmatching local record leaked into the filtered CSV")
    _require(NONMATCHING_TITLE not in {row["题名"] for row in rows}, "nonmatching title leaked into the CSV")


def _validate_empty_export(output: str, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    _require("没有匹配记录；已生成仅含表头的 CSV 空结果文件：" in output, "CLI did not report an empty CSV export")
    _require(fieldnames == CSV_HEADER, f"empty CSV columns or column order are incorrect: {fieldnames!r}")
    _require(rows == [], f"empty CSV unexpectedly contains records: {rows!r}")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-reference-comparison-csv-") as temporary:
            directory = Path(temporary)
            store = directory / "literature.sqlite3"
            nbib_input = directory / "synthetic-references.nbib"
            csv_output = directory / "filtered-references.csv"
            nbib_input.write_text(NBIB, encoding="utf-8")

            imported, _ = _run_cli(store, "import-nbib", str(nbib_input))
            _require("导入完成：新增 3 条" in imported, "synthetic NBIB fixture did not add all three local records")

            output, _ = _run_cli(
                store,
                "list",
                "--query",
                QUERY,
                "--export-csv",
                str(csv_output),
            )
            fieldnames, rows = _read_csv(csv_output)
            _validate_export(output, fieldnames, rows, nbib_input.name)

            empty_csv_output = directory / "empty-references.csv"
            empty_result, _ = _run_cli(
                store,
                "list",
                "--query",
                "No matching synthetic reference",
                "--export-csv",
                str(empty_csv_output),
            )
            empty_fieldnames, empty_rows = _read_csv(empty_csv_output)
            _validate_empty_export(empty_result, empty_fieldnames, empty_rows)

            failed_csv_output = directory / "csv-output-is-a-directory"
            failed_csv_output.mkdir()
            _, failure_error = _run_cli(
                store,
                "list",
                "--query",
                QUERY,
                "--export-csv",
                str(failed_csv_output),
                expected_returncode=2,
            )
            _require("CSV 导出失败" in failure_error, "CLI did not report a failed CSV write")
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError, csv.Error, ValueError) as error:
        print(f"Reference-comparison CSV CLI smoke failed / 参考文献筛选 CSV 冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "Reference-comparison CSV CLI smoke passed / 参考文献筛选 CSV 冒烟验证通过："
        "filtered CSV values, UTF-8 BOM, columns, local provenance, empty results, write failure, "
        "and nonmatching-record exclusion verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
