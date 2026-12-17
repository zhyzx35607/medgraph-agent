"""Tests for merging confirmed duplicate records in the local PubMed library."""

import json
import sqlite3
from pathlib import Path

import pytest

from medgraph_agent.pubmed_nbib import EvidenceLibrary


def _seed_records(
    database_path: Path,
    rows: list[tuple[str, str | None, str | None, str | None, str, list[str], int | None, str | None, str | None]],
) -> EvidenceLibrary:
    library = EvidenceLibrary(database_path)
    with sqlite3.connect(database_path) as connection:
        connection.executemany(
            """
            INSERT INTO publications (
                record_id, pmid, doi, doi_normalized, title, authors, year, journal, abstract
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (*row[:5], json.dumps(row[5], ensure_ascii=False), *row[6:])
                for row in rows
            ],
        )
    return library


def test_merge_duplicates_fills_missing_metadata_and_preserves_notes_and_reading_state(
    tmp_path: Path,
):
    doi = "10.1234/shared"
    library = _seed_records(
        tmp_path / "evidence.sqlite3",
        [
            ("PMID:101", "101", doi, doi, "Shared study", [], None, None, None),
            (
                "LOCAL:102",
                None,
                "https://doi.org/10.1234/shared",
                doi,
                "Shared study",
                ["Example Author"],
                2022,
                "Example Journal",
                None,
            ),
        ],
    )
    library.set_note("PMID:101", "Keeper note")
    library.set_note("LOCAL:102", "Duplicate note")
    library.set_reading_status("PMID:101", "阅读中")
    library.set_reading_status("LOCAL:102", "已读")

    library.merge_duplicates("PMID:101", ["LOCAL:102"])

    records = library.list_records()
    assert [record.record_id for record in records] == ["PMID:101"]
    merged = library.get_record("PMID:101")
    assert merged.pmid == "101"
    assert merged.doi == doi
    assert merged.title == "Shared study"
    assert merged.authors == ["Example Author"]
    assert merged.year == 2022
    assert merged.journal == "Example Journal"
    assert merged.abstract is None
    assert merged.note == "Keeper note\nDuplicate note"
    assert merged.reading_status == "已读"
    with pytest.raises(ValueError, match="找不到文献 ID：LOCAL:102"):
        library.get_record("LOCAL:102")


@pytest.mark.parametrize(
    "rows",
    [
        [
            ("PMID:101", "101", "10.1234/one", "10.1234/one", "First study", [], 2020, None, None),
            ("PMID:102", "102", "10.1234/two", "10.1234/two", "Second study", [], 2020, None, None),
        ],
        [
            ("PMID:101", "101", "10.1234/one", "10.1234/one", "Same title", [], 2020, None, None),
            ("PMID:102", "102", "10.1234/two", "10.1234/two", "Same title", [], 2020, None, None),
        ],
    ],
    ids=["unrelated-records", "same-title-different-doi"],
)
def test_merge_duplicates_rejects_records_that_are_not_a_duplicate_pair(
    tmp_path: Path, rows: list[tuple]
):
    library = _seed_records(tmp_path / "evidence.sqlite3", rows)
    before = library.list_records()

    with pytest.raises(ValueError):
        library.merge_duplicates("PMID:101", ["PMID:102"])

    assert library.list_records() == before


@pytest.mark.parametrize(
    ("keep_id", "remove_ids"),
    [
        ("PMID:missing", ["LOCAL:102"]),
        ("PMID:101", ["LOCAL:missing"]),
        ("PMID:101", []),
        ("PMID:101", ["PMID:101"]),
        ("PMID:101", ["  "]),
    ],
    ids=["missing-keeper", "missing-removal", "no-removals", "keeper-among-removals", "blank-removal"],
)
def test_merge_duplicates_rejects_invalid_or_missing_ids(
    tmp_path: Path, keep_id: str, remove_ids: list[str]
):
    doi = "10.1234/shared"
    library = _seed_records(
        tmp_path / "evidence.sqlite3",
        [
            ("PMID:101", "101", doi, doi, "Shared study", [], None, None, None),
            ("LOCAL:102", None, doi, doi, "Shared study", [], None, None, None),
        ],
    )
    before = library.list_records()

    with pytest.raises(ValueError):
        library.merge_duplicates(keep_id, remove_ids)

    assert library.list_records() == before
