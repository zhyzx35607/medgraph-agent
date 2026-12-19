"""Smoke-test the read-only duplicate literature audit through the PubMed CLI."""

from __future__ import annotations

import csv
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DOI = "10.5555/smoke.doi.2026"
NORMALIZED_TITLE = "a title for normalized fallback 临床"
TITLE_A = "Ａ Title—for Normalized Fallback：临床"
TITLE_B = "  a\u00a0title,\tFOR   normalized fallback 临床  "
CSV_FIELDS = ("匹配依据", "匹配值", "文献 ID", "题名", "PMID", "DOI", "年份")

RECORDS = (
    {
        "record_id": "PMID:70000001",
        "pmid": "70000001",
        "doi": "10.5555/Smoke.DOI.2026",
        "doi_normalized": DOI,
        "title": "First DOI study title",
        "authors": ["First Author"],
        "year": 2026,
        "journal": "Smoke Journal",
        "abstract": "First DOI abstract.",
        "note": "Keep DOI note 1.",
        "reading_status": "已读",
    },
    {
        "record_id": "PMID:70000002",
        "pmid": "70000002",
        "doi": "10.5555/smoke.doi.2026.",
        "doi_normalized": DOI,
        "title": "Second DOI study title",
        "authors": ["Second Author"],
        "year": 2025,
        "journal": "Another Smoke Journal",
        "abstract": "Second DOI abstract.",
        "note": "Keep DOI note 2.",
        "reading_status": "阅读中",
    },
    {
        "record_id": "LOCAL:title-a",
        "pmid": None,
        "doi": None,
        "doi_normalized": None,
        "title": TITLE_A,
        "authors": ["Title Author A"],
        "year": 2024,
        "journal": "Title Journal A",
        "abstract": "First title fallback abstract.",
        "note": "Keep title note A.",
        "reading_status": "待读",
    },
    {
        "record_id": "LOCAL:title-b",
        "pmid": None,
        "doi": None,
        "doi_normalized": None,
        "title": TITLE_B,
        "authors": ["Title Author B"],
        "year": 2023,
        "journal": "Title Journal B",
        "abstract": "Second title fallback abstract.",
        "note": "Keep title note B.",
        "reading_status": "已读",
    },
    {
        "record_id": "LOCAL:unique",
        "pmid": None,
        "doi": None,
        "doi_normalized": None,
        "title": "A unique literature record",
        "authors": ["Unique Author"],
        "year": 2022,
        "journal": "Unique Journal",
        "abstract": "This record must not be audited as a duplicate.",
        "note": "Keep unique note.",
        "reading_status": "阅读中",
    },
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _seed_store(store: Path, records: tuple[dict[str, object], ...]) -> None:
    """Insert a fixture directly so duplicate rows survive normal import deduplication."""
    from medgraph_agent.pubmed_nbib import EvidenceLibrary

    EvidenceLibrary(store)
    with sqlite3.connect(store) as connection:
        for source_line, record in enumerate(records, start=1):
            connection.execute(
                """
                INSERT INTO publications
                (record_id, pmid, doi, doi_normalized, title, authors, year, journal,
                 abstract, note, reading_status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["record_id"],
                    record["pmid"],
                    record["doi"],
                    record["doi_normalized"],
                    record["title"],
                    json.dumps(record["authors"], ensure_ascii=False),
                    record["year"],
                    record["journal"],
                    record["abstract"],
                    record["note"],
                    record["reading_status"],
                ),
            )
            connection.execute(
                """
                INSERT INTO publication_sources
                (canonical_record_id, source_name, source_line, record_id, title, authors,
                 year, journal, abstract, pmid, doi)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["record_id"],
                    "duplicate-audit-smoke.nbib",
                    source_line,
                    record["record_id"],
                    record["title"],
                    json.dumps(record["authors"], ensure_ascii=False),
                    record["year"],
                    record["journal"],
                    record["abstract"],
                    record["pmid"],
                    record["doi"],
                ),
            )


def _seed_legacy_store(store: Path) -> None:
    with sqlite3.connect(store) as connection:
        connection.execute(
            """
            CREATE TABLE publications (
                record_id TEXT PRIMARY KEY,
                pmid TEXT,
                doi TEXT,
                title TEXT NOT NULL,
                authors TEXT NOT NULL,
                year INTEGER,
                journal TEXT,
                note TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.executemany(
            """
            INSERT INTO publications
            (record_id, pmid, doi, title, authors, year, journal, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                (
                    record["record_id"],
                    record["pmid"],
                    record["doi"],
                    record["title"],
                    json.dumps(record["authors"], ensure_ascii=False),
                    record["year"],
                    record["journal"],
                    record["note"],
                )
                for record in RECORDS
            ),
        )


def _database_snapshot(store: Path) -> tuple[object, object, object, object]:
    """Read schema, raw rows, and file bytes without initializing the library."""
    with sqlite3.connect(f"{store.as_uri()}?mode=ro", uri=True) as connection:
        schema_rows = tuple(
            tuple(row)
            for row in connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
            )
        )
        publication_rows = tuple(
            tuple(row)
            for row in connection.execute("SELECT * FROM publications ORDER BY record_id")
        )
        source_rows = (
            tuple(
                tuple(row)
                for row in connection.execute(
                    "SELECT * FROM publication_sources ORDER BY source_id"
                )
            )
            if any(row[0] == "table" and row[1] == "publication_sources" for row in schema_rows)
            else ()
        )
    return store.read_bytes(), schema_rows, publication_rows, source_rows


def _run_cli(store: Path, *arguments: str) -> str:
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
        f"重复文献审计 CLI 命令失败：{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout


def _validate_terminal_output(output: str) -> None:
    _require("发现 2 组重复项" in output, "终端未报告预期的两个重复组")
    _require("重复组中包含 4 条文献记录" in output, "终端未报告四条重复文献记录")
    group_headers = list(
        re.finditer(
            r"^第 (?P<number>\d+) 组 \| 匹配依据：(?P<match>.+?) \| 匹配值：(?P<identifier>.+)$",
            output,
            re.MULTILINE,
        )
    )
    _require(len(group_headers) == 2, "终端应显示两个匹配依据与匹配值")

    expected_groups = {
        ("DOI", DOI): {"PMID:70000001", "PMID:70000002"},
        ("规范化标题", NORMALIZED_TITLE): {"LOCAL:title-a", "LOCAL:title-b"},
    }
    observed_groups: dict[tuple[str, str], set[str]] = {}
    for index, header in enumerate(group_headers):
        end = group_headers[index + 1].start() if index + 1 < len(group_headers) else len(output)
        block = output[header.end() : end]
        identifiers = {
            line.split("|", 1)[0].strip()
            for line in block.splitlines()
            if line.startswith("  ") and "|" in line
        }
        observed_groups[(header.group("match"), header.group("identifier"))] = identifiers

    _require(
        observed_groups == expected_groups,
        f"终端的匹配依据、匹配值或记录 ID 不符：{observed_groups!r}",
    )
    for record in RECORDS[:4]:
        _require(str(record["title"]) in output, f"终端缺少记录题名：{record['title']}")


def _validate_csv(path: Path) -> None:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        _require(tuple(reader.fieldnames or ()) == CSV_FIELDS, "CSV 列名或顺序与审计契约不符")
        rows = list(reader)

    expected_rows = {
        ("DOI", DOI, "PMID:70000001", "First DOI study title", "70000001", "10.5555/Smoke.DOI.2026", "2026"),
        ("DOI", DOI, "PMID:70000002", "Second DOI study title", "70000002", "10.5555/smoke.doi.2026.", "2025"),
        ("标题", NORMALIZED_TITLE, "LOCAL:title-a", TITLE_A, "", "", "2024"),
        ("标题", NORMALIZED_TITLE, "LOCAL:title-b", TITLE_B, "", "", "2023"),
    }
    observed_rows = {
        (
            row["匹配依据"],
            row["匹配值"],
            row["文献 ID"],
            row["题名"],
            row["PMID"],
            row["DOI"],
            row["年份"],
        )
        for row in rows
    }
    _require(len(rows) == 4, f"CSV 应有四条重复文献记录，实际为 {len(rows)} 条")
    _require(observed_rows == expected_rows, f"CSV 内容与重复分组不符：{observed_rows!r}")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-duplicate-audit-") as temporary:
            directory = Path(temporary)
            store = directory / "duplicate-library.sqlite3"
            export_path = directory / "duplicate-audit.csv"
            _seed_store(store, RECORDS)

            before = _database_snapshot(store)
            output = _run_cli(
                store,
                "duplicate-audit",
                "--export-csv",
                str(export_path),
            )
            _validate_terminal_output(output)
            _validate_csv(export_path)
            after = _database_snapshot(store)
            _require(before == after, "重复文献审计改动了表结构、原有文献、来源记录或 SQLite 文件字节")

            legacy_store = directory / "legacy-library.sqlite3"
            legacy_export_path = directory / "legacy-duplicate-audit.csv"
            _seed_legacy_store(legacy_store)
            legacy_before = _database_snapshot(legacy_store)
            legacy_output = _run_cli(
                legacy_store,
                "duplicate-audit",
                "--export-csv",
                str(legacy_export_path),
            )
            _validate_terminal_output(legacy_output)
            _validate_csv(legacy_export_path)
            _require(
                legacy_before == _database_snapshot(legacy_store),
                "重复文献审计改动了旧库的表结构、原有文献或 SQLite 文件字节",
            )

            empty_store = directory / "empty-library.sqlite3"
            _seed_store(empty_store, ())
            empty_before = _database_snapshot(empty_store)
            empty_output = _run_cli(empty_store, "duplicate-audit")
            _require("本地文献库为空" in empty_output, "空库未显示空库提示")
            _require("未发现重复记录" not in empty_output, "空库提示与无重复记录提示混淆")
            _require(
                empty_before == _database_snapshot(empty_store),
                "重复文献审计改动了空库的表结构或 SQLite 文件字节",
            )

            missing_directory = directory / "never-created"
            missing_store = missing_directory / "nested" / "library.sqlite3"
            missing_output = _run_cli(missing_store, "duplicate-audit")
            _require("本地文献库为空" in missing_output, "缺失库未显示空库提示")
            _require("未发现重复记录" not in missing_output, "缺失库提示与无重复记录提示混淆")
            _require(not missing_store.exists(), "重复文献审计创建了原本不存在的数据库文件")
            _require(not missing_directory.exists(), "重复文献审计创建了原本不存在的目录")

            unique_store = directory / "unique-library.sqlite3"
            _seed_store(unique_store, (RECORDS[-1],))
            unique_before = _database_snapshot(unique_store)
            unique_output = _run_cli(unique_store, "duplicate-audit")
            _require("未发现重复记录" in unique_output, "非空但无重复的库未显示无重复提示")
            _require("匹配依据：" not in unique_output, "唯一记录库不应显示重复组")
            _require(
                unique_before == _database_snapshot(unique_store),
                "重复文献审计改动了无重复库的表结构、原有文献、来源记录或 SQLite 文件字节",
            )
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"重复文献审计冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("重复文献审计冒烟验证通过：DOI 匹配、规范化标题兜底、CSV 导出、旧库兼容、空库提示及缺失路径只读行为。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
