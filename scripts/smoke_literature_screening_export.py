"""Smoke-test literature screening CSV export through the installed PubMed CLI."""

from __future__ import annotations

import csv
import os
import shlex
import subprocess
import sys
import tempfile
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV_HEADER = [
    "文献 ID",
    "题名",
    "作者",
    "年份",
    "期刊",
    "PMID",
    "DOI",
    "摘要",
    "检索来源",
    "是否纳入",
    "排除理由",
]
PMID = "98000301"
RECORD_ID = f"PMID:{PMID}"
TITLE = '合成文献筛选研究："双引号", 逗号和中文'
AUTHOR = 'Chen, "Wei"'
JOURNAL = '合成期刊, "CSV 验证"'
DOI = "10.5555/literature-screening.smoke"
ABSTRACT_FIRST_LINE = '合成摘要第一行, 包含 "双引号"。'
ABSTRACT_SECOND_LINE = "合成摘要第二行：保留换行和中文。"
ABSTRACT = f"{ABSTRACT_FIRST_LINE}\n{ABSTRACT_SECOND_LINE}"
PRIMARY_NBIB = f"""PMID- {PMID}
TI  - {TITLE}
AU  - {AUTHOR}
AU  - 林明
DP  - 2024 Apr 12
JT  - {JOURNAL}
AID - {DOI} [doi]
AB  - {ABSTRACT_FIRST_LINE}
      {ABSTRACT_SECOND_LINE}
"""
SECONDARY_NBIB = f"""PMID- {PMID}
TI  - 第二个检索来源中的同 PMID 合成文献
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(store: Path, *arguments: str) -> str:
    command = ["medgraph", "pubmed", "--store", str(store), *arguments]
    environment = os.environ.copy()
    python_paths = [str(ROOT), str(ROOT / "src")]
    if environment.get("PYTHONPATH"):
        python_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(python_paths)
    environment["MEDGRAPH_PUBMED_DB"] = str(store)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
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
    print(f"[stdout]\n{result.stdout.rstrip() or '<empty>'}", flush=True)
    print(f"[stderr]\n{result.stderr.rstrip() or '<empty>'}", flush=True)
    _require(
        result.returncode == 0,
        f"installed PubMed CLI failed: {result.stderr.strip() or result.stdout.strip() or 'no diagnostic output'}",
    )
    return result.stdout


def _read_csv(path: Path) -> tuple[str, list[dict[str, str]]]:
    _require(path.is_file(), f"screening CSV was not created: {path}")
    raw = path.read_bytes()
    _require(raw.startswith(b"\xef\xbb\xbf"), "screening CSV must start with a UTF-8 BOM")
    text = raw.decode("utf-8-sig", errors="strict")
    _require("\ufffd" not in text, "screening CSV contains a Unicode replacement character")
    reader = csv.DictReader(StringIO(text, newline=""), strict=True)
    _require(reader.fieldnames == CSV_HEADER, f"incorrect screening CSV columns: {reader.fieldnames!r}")
    return text, list(reader)


def _validate_export(path: Path, primary_input: Path, secondary_input: Path) -> None:
    text, rows = _read_csv(path)
    _require(len(rows) == 1, f"duplicate PMID must produce exactly one CSV row: {rows!r}")
    expected = {
        "文献 ID": RECORD_ID,
        "题名": TITLE,
        "作者": f"{AUTHOR}；林明",
        "年份": "2024",
        "期刊": JOURNAL,
        "PMID": PMID,
        "DOI": DOI,
        "摘要": ABSTRACT,
        "检索来源": (
            f"{primary_input.name}（第 1 行；记录 ID：{RECORD_ID}）；"
            f"{secondary_input.name}（第 1 行；记录 ID：{RECORD_ID}）"
        ),
        "是否纳入": "",
        "排除理由": "",
    }
    _require(rows[0] == expected, f"screening CSV did not round-trip all fields: {rows[0]!r}")
    for field in (TITLE, expected["作者"], JOURNAL, ABSTRACT, expected["检索来源"]):
        escaped = '"' + field.replace('"', '""') + '"'
        _require(escaped in text, f"CSV did not quote or escape the field correctly: {field!r}")


def _validate_empty_export(path: Path) -> None:
    text, rows = _read_csv(path)
    _require(rows == [], f"empty screening CSV unexpectedly contains records: {rows!r}")
    _require(
        text.splitlines() == [",".join(CSV_HEADER)], "empty screening CSV must contain only its header"
    )


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-literature-screening-export-") as temporary:
            directory = Path(temporary)
            store = directory / "literature.sqlite3"
            primary_input = directory / 'screening-primary, "甲".nbib'
            secondary_input = directory / "screening-secondary-乙.nbib"
            primary_input.write_text(PRIMARY_NBIB, encoding="utf-8")
            secondary_input.write_text(SECONDARY_NBIB, encoding="utf-8")

            imported = _run_cli(store, "import-nbib", str(primary_input))
            _require("导入完成：新增 1 条" in imported, "primary NBIB fixture was not imported")
            duplicated = _run_cli(store, "import-nbib", str(secondary_input))
            _require("新增 0 条，跳过 1 条重复记录" in duplicated, "secondary PMID was not deduplicated")

            csv_output = directory / "exports" / "screening.csv"
            _run_cli(store, "list", "--export-screening-csv", str(csv_output))
            _validate_export(csv_output, primary_input, secondary_input)

            filtered_csv = directory / "empty-filter.csv"
            _run_cli(
                store,
                "list",
                "--query",
                "不存在的合成筛选关键词-no-match-98000301",
                "--export-screening-csv",
                str(filtered_csv),
            )
            _validate_empty_export(filtered_csv)

            empty_store = directory / "empty-library.sqlite3"
            empty_csv = directory / "empty-library.csv"
            _run_cli(empty_store, "list", "--export-screening-csv", str(empty_csv))
            _validate_empty_export(empty_csv)
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        csv.Error,
        ValueError,
    ) as error:
        print(f"文献筛选工作表 CSV 冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("文献筛选工作表 CSV 冒烟验证通过：BOM、中文和多行字段、人工空列、重复来源及空结果。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
