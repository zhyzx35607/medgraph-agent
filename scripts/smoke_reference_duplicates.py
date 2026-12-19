"""Smoke-test duplicate auditing and explicit reference merging through the PubMed CLI."""

from __future__ import annotations

import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

KEEP_ID = "PMID:73000001"
REMOVE_ID = "PMID:73000002"
UNRELATED_ID = "PMID:73000003"
DOI = "10.5555/reference-merge.2026"

RECORDS = (
    {
        "record_id": KEEP_ID,
        "pmid": "73000001",
        "doi": DOI,
        "doi_normalized": DOI,
        "title": "Keeper curated title",
        "authors": ["Keeper Author"],
        "year": 2026,
        "journal": None,
        "abstract": None,
        "note": "Keeper note",
        "reading_status": "已读",
    },
    {
        "record_id": REMOVE_ID,
        "pmid": "73000002",
        "doi": DOI,
        "doi_normalized": DOI,
        "title": "Duplicate-only fallback title",
        "authors": ["Duplicate Author"],
        "year": 2024,
        "journal": "Journal supplied by duplicate",
        "abstract": "Abstract supplied by duplicate.",
        "note": "Duplicate note",
        "reading_status": "阅读中",
    },
    {
        "record_id": UNRELATED_ID,
        "pmid": "73000003",
        "doi": "10.5555/reference-merge-unrelated.2026",
        "doi_normalized": "10.5555/reference-merge-unrelated.2026",
        "title": "Unrelated record stays unchanged",
        "authors": ["Unrelated Author"],
        "year": 2023,
        "journal": "Unrelated Journal",
        "abstract": "Unrelated abstract.",
        "note": "Unrelated note",
        "reading_status": "待读",
    },
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _seed_store(store: Path) -> None:
    from medgraph_agent.pubmed_nbib import EvidenceLibrary

    EvidenceLibrary(store)
    with sqlite3.connect(store) as connection:
        for record in RECORDS:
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
        f"CLI command failed: {result.stderr.strip() or result.stdout.strip() or 'no diagnostic'}",
    )
    return result.stdout


def _row(connection: sqlite3.Connection, record_id: str) -> tuple[object, ...] | None:
    return connection.execute(
        """
        SELECT record_id, pmid, doi, doi_normalized, title, authors, year, journal,
               abstract, note, reading_status
        FROM publications WHERE record_id = ?
        """,
        (record_id,),
    ).fetchone()


def _validate_merge(store: Path, list_output: str, detail_output: str) -> None:
    _require(KEEP_ID in list_output, "list did not show the keeper record")
    _require(UNRELATED_ID in list_output, "list did not show the unrelated record")
    _require(REMOVE_ID not in list_output, "list still shows the removed duplicate")
    _require(f"文献 ID：{KEEP_ID}" in detail_output, "detail did not resolve the keeper")
    _require("标题：Keeper curated title" in detail_output, "keeper title was not retained")
    _require("作者：Keeper Author" in detail_output, "keeper authors were not retained")
    _require("年份：2026" in detail_output, "keeper year was not retained")
    _require(
        "期刊：Journal supplied by duplicate" in detail_output,
        "missing keeper journal was not filled from the duplicate",
    )
    _require(
        "摘要：\nAbstract supplied by duplicate." in detail_output,
        "missing keeper abstract was not filled from the duplicate",
    )
    _require("人工备注：Keeper note" in detail_output, "keeper note was not retained")

    with sqlite3.connect(store) as connection:
        _require(_row(connection, REMOVE_ID) is None, "removed duplicate remains in SQLite")
        keeper = _row(connection, KEEP_ID)
        _require(keeper is not None, "keeper is missing from SQLite")
        _require(
            keeper
            == (
                KEEP_ID,
                "73000001",
                DOI,
                DOI,
                "Keeper curated title",
                '["Keeper Author", "Duplicate Author"]',
                2026,
                "Journal supplied by duplicate",
                "Abstract supplied by duplicate.",
                "Keeper note\nDuplicate note",
                "已读",
            ),
            f"keeper row does not contain keeper metadata plus duplicate fallback fields: {keeper!r}",
        )
        unrelated = _row(connection, UNRELATED_ID)
        _require(unrelated is not None, "unrelated record is missing from SQLite")
        _require(
            unrelated
            == (
                UNRELATED_ID,
                "73000003",
                "10.5555/reference-merge-unrelated.2026",
                "10.5555/reference-merge-unrelated.2026",
                "Unrelated record stays unchanged",
                '["Unrelated Author"]',
                2023,
                "Unrelated Journal",
                "Unrelated abstract.",
                "Unrelated note",
                "待读",
            ),
            f"unrelated record changed: {unrelated!r}",
        )
        count = connection.execute("SELECT COUNT(*) FROM publications").fetchone()[0]
        _require(count == 2, f"expected two remaining records, found {count}")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-reference-duplicates-") as temporary:
            store = Path(temporary) / "library.sqlite3"
            _seed_store(store)

            audit_output = _run_cli(store, "duplicate-audit")
            _require("匹配依据：DOI" in audit_output, "audit did not explain DOI match reason")
            _require(f"匹配值：{DOI}" in audit_output, "audit did not show the matched DOI")
            _require(KEEP_ID in audit_output, "audit did not show the keeper in its duplicate group")
            _require(REMOVE_ID in audit_output, "audit did not show the duplicate in its group")

            _run_cli(store, "duplicate-merge", "--keep", KEEP_ID, "--remove", REMOVE_ID, "--yes")
            list_output = _run_cli(store, "list")
            detail_output = _run_cli(store, "detail", KEEP_ID)
            _validate_merge(store, list_output, detail_output)
    except (
        AssertionError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"Reference duplicate smoke failed: {error}", file=sys.stderr)
        return 1

    print(
        "Reference duplicate smoke passed: audit identifies the DOI group; explicit merge removes "
        "only the selected duplicate, preserves keeper metadata, fills missing fields, and leaves "
        "the unrelated record untouched."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
