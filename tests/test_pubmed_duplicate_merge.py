"""Tests for merging confirmed duplicate records in the local PubMed library."""

import json
import sqlite3
from pathlib import Path

import pytest

from medgraph_agent.pubmed_nbib import EvidenceLibrary, Publication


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
    ("first", "second"),
    [
        (
            Publication(title="Original title", pmid="12345", record_id="LOCAL:first"),
            Publication(title="Changed title", pmid="12345", record_id="LOCAL:second"),
        ),
        (
            Publication(
                title="Original title",
                doi="https://doi.org/10.1234/Example.1",
                record_id="LOCAL:first",
            ),
            Publication(
                title="Changed title",
                doi="10.1234/example.1",
                record_id="LOCAL:second",
            ),
        ),
    ],
    ids=["same-pmid", "normalized-doi"],
)
def test_import_records_matches_stable_identifiers_before_titles(
    tmp_path: Path, first: Publication, second: Publication
):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")

    library.import_records([first])
    library.import_records([second])

    records = library.list_records()
    assert len(records) == 1
    assert records[0].record_id == "LOCAL:first"
    assert records[0].title == "Original title"


def test_import_records_matches_normalized_titles_without_stable_identifiers_and_keeps_sources(
    tmp_path: Path,
):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    first = Publication(
        title="Ａ  STUDY—OF: COVID-19",
        authors=["First Author"],
        year=2020,
        journal="First Journal",
        abstract="First abstract",
        source_line=3,
        record_id="LOCAL:first",
    )
    second = Publication(
        title="a study of covid 19",
        authors=["Second Author"],
        year=2021,
        journal="Second Journal",
        abstract="Second abstract",
        source_line=12,
        record_id="LOCAL:second",
    )

    library.import_records([first], source_name="first-export.nbib")
    library.import_records([second], source_name="second-export.nbib")

    records = library.list_records()
    assert len(records) == 1
    assert records[0].record_id == "LOCAL:first"
    assert [
        (
            source.source_name,
            source.source_line,
            source.record_id,
            source.title,
            source.authors,
            source.year,
            source.journal,
            source.abstract,
            source.pmid,
            source.doi,
        )
        for source in records[0].sources
    ] == [
        (
            "first-export.nbib",
            3,
            "LOCAL:first",
            "Ａ  STUDY—OF: COVID-19",
            ["First Author"],
            2020,
            "First Journal",
            "First abstract",
            None,
            None,
        ),
        (
            "second-export.nbib",
            12,
            "LOCAL:second",
            "a study of covid 19",
            ["Second Author"],
            2021,
            "Second Journal",
            "Second abstract",
            None,
            None,
        ),
    ]


def test_import_records_does_not_merge_identical_titles_with_distinct_stable_identifiers(
    tmp_path: Path,
):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    first = Publication(
        title="Same study title",
        pmid="101",
        doi="10.1234/first",
        record_id="PMID:101",
    )
    second = Publication(
        title="Same study title",
        pmid="202",
        doi="10.1234/second",
        record_id="PMID:202",
    )

    library.import_records([first, second])

    records = library.list_records()
    assert len(records) == 2
    assert {(record.pmid, record.doi) for record in records} == {
        ("101", "10.1234/first"),
        ("202", "10.1234/second"),
    }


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
