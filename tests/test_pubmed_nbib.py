"""Tests for parsing PubMed NBIB records and importing them safely."""

import sqlite3
from pathlib import Path

import pytest

from medgraph_agent.pubmed_nbib import EvidenceLibrary, parse_nbib


def test_parse_nbib_joins_indented_title_continuation_lines():
    publications, issues = parse_nbib(
        "PMID- 12345\n"
        "TI  - A title with a wrapped\n"
        "      continuation line\n"
        "AU  - Smith J\n"
    )

    assert issues == []
    assert len(publications) == 1
    assert publications[0].title == "A title with a wrapped continuation line"
    assert publications[0].pmid == "12345"
    assert publications[0].authors == ["Smith J"]
    assert publications[0].source_line == 1


def test_parse_nbib_preserves_multiline_abstract_text():
    publications, issues = parse_nbib(
        "PMID- 12345\n"
        "TI  - Article with abstract\n"
        "AB  - First abstract line\n"
        "      Second abstract line\n"
        "\n"
        "      A separate abstract paragraph\n"
    )

    assert issues == []
    assert publications[0].abstract == (
        "First abstract line\nSecond abstract line\n\nA separate abstract paragraph"
    )


def test_legacy_database_migrates_abstract_without_losing_researcher_note(tmp_path: Path):
    database_path = tmp_path / "legacy-evidence.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE publications (
                record_id TEXT PRIMARY KEY,
                pmid TEXT,
                doi TEXT,
                doi_normalized TEXT,
                title TEXT NOT NULL,
                authors TEXT NOT NULL,
                year INTEGER,
                journal TEXT,
                note TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.execute(
            """
            INSERT INTO publications
            (record_id, pmid, doi, doi_normalized, title, authors, year, journal, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "PMID:12345",
                "12345",
                None,
                None,
                "Legacy article",
                '["Legacy Author"]',
                2020,
                "Legacy Journal",
                "迁移前的人工备注",
            ),
        )

    library = EvidenceLibrary(database_path)
    migrated = library.get_record("PMID:12345")
    with sqlite3.connect(database_path) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(publications)")}

    assert "abstract" in columns
    assert "reading_status" in columns
    assert migrated.abstract is None
    assert migrated.reading_status == "待读"
    assert migrated.note == "迁移前的人工备注"
    assert migrated.title == "Legacy article"

    publications, issues = parse_nbib(
        "PMID- 12345\nTI  - Legacy article\nAB  - 补充旧记录缺失的摘要\n"
    )
    summary = library.import_records(publications)

    assert issues == []
    assert (summary.inserted, summary.updated, summary.unchanged) == (0, 1, 0)
    assert library.get_record("PMID:12345").abstract == "补充旧记录缺失的摘要"
    assert library.get_record("PMID:12345").note == "迁移前的人工备注"


def test_abstract_does_not_change_local_record_identity(tmp_path: Path):
    publications, issues = parse_nbib(
        "TI  - Article without external identifiers\n"
        "AB  - First abstract\n"
        "\n"
        "TI  - Article without external identifiers\n"
        "AB  - Different abstract\n"
    )
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")

    summary = library.import_records(publications)

    assert issues == []
    assert len(publications) == 2
    assert publications[0].record_id.startswith("LOCAL:")
    assert publications[0].record_id == publications[1].record_id
    assert (summary.inserted, summary.updated, summary.unchanged) == (1, 0, 1)
    assert len(library.list_records()) == 1


def test_parse_nbib_allows_missing_optional_bibliographic_fields():
    publications, issues = parse_nbib("TI  - Title with no optional metadata\n")

    assert issues == []
    assert len(publications) == 1
    publication = publications[0]
    assert publication.title == "Title with no optional metadata"
    assert publication.pmid is None
    assert publication.doi is None
    assert publication.authors == []
    assert publication.year is None
    assert publication.journal is None


def test_parse_nbib_reports_record_number_and_source_line_for_issues():
    publications, issues = parse_nbib(
        "TI  - Valid title\n"
        "\n"
        "TI  - Title with invalid PMID\n"
        "PMID- not-a-number\n"
        "\n"
        "AU  - Record without a title\n"
    )

    assert len(publications) == 2
    assert [(issue.record_number, issue.source_line, issue.message) for issue in issues] == [
        (2, 4, "PMID 格式无效：not-a-number；改用其他书目字段识别"),
        (3, 6, "缺少标题，记录未导入"),
    ]


@pytest.mark.parametrize(
    ("nbib", "expected_record_id"),
    [
        (
            "PMID- 12345\nTI  - Same article\n\nPMID- 12345\nTI  - Same article\n",
            "PMID:12345",
        ),
        (
            (
                "AID - 10.1234/Example.1.\nTI  - Same article\n\n"
                "DO  - 10.1234/example.1\nTI  - Same article\n"
            ),
            "DOI:10.1234/example.1",
        ),
    ],
)
def test_import_nbib_deduplicates_by_pmid_or_normalized_doi(
    tmp_path: Path, nbib: str, expected_record_id: str
):
    publications, issues = parse_nbib(nbib)
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")

    summary = library.import_records(publications)

    assert issues == []
    assert (summary.inserted, summary.updated, summary.unchanged) == (1, 0, 1)
    assert len(library.list_records()) == 1
    assert library.list_records()[0].record_id == expected_record_id


def test_skip_existing_reports_saved_and_same_batch_identifiers(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    saved, saved_issues = parse_nbib(
        "PMID- 12345\n"
        "TI  - Saved PMID article\n"
        "\n"
        "AID - 10.1234/Example.1. [doi]\n"
        "TI  - Saved DOI article\n"
    )
    initial_summary = library.import_records(saved)
    incoming, issues = parse_nbib(
        "PMID- 12345\n"
        "TI  - Changed PMID title\n"
        "\n"
        "DO  - https://doi.org/10.1234/EXAMPLE.1\n"
        "TI  - Changed DOI title\n"
        "\n"
        "PMID- 67890\n"
        "TI  - New PMID article\n"
        "\n"
        "PMID- 67890\n"
        "TI  - Repeated new PMID article\n"
        "\n"
        "TI  - New article without external identifiers\n"
    )

    summary = library.import_records(incoming, skip_existing=True)

    assert saved_issues == []
    assert issues == []
    assert initial_summary.inserted == 2
    assert (summary.inserted, summary.updated, summary.unchanged, summary.skipped) == (
        2,
        0,
        0,
        3,
    )
    assert [
        (duplicate.source_line, duplicate.identifier, duplicate.record_id)
        for duplicate in summary.duplicates
    ] == [
        (1, "PMID:12345", "PMID:12345"),
        (4, "DOI:10.1234/example.1", "DOI:10.1234/example.1"),
        (10, "PMID:67890", "PMID:67890"),
    ]
    assert [record.record_id for record in summary.records] == [
        "PMID:12345",
        "DOI:10.1234/example.1",
        "PMID:67890",
        "PMID:67890",
        incoming[4].record_id,
    ]
    assert summary.records[0].title == "Saved PMID article"
    assert summary.records[1].title == "Saved DOI article"
    assert summary.records[4].pmid is None
    assert summary.records[4].doi is None
    assert summary.records[4].record_id.startswith("LOCAL:")
    assert len(library.list_records()) == 4


def test_skip_existing_still_imports_new_records_without_external_identifiers(
    tmp_path: Path,
):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    publications, issues = parse_nbib(
        "TI  - Article without PMID or DOI\n"
        "AU  - Local Author\n"
    )

    summary = library.import_records(publications, skip_existing=True)

    assert issues == []
    assert len(summary.records) == 1
    assert (summary.inserted, summary.updated, summary.unchanged, summary.skipped) == (
        1,
        0,
        0,
        0,
    )
    assert summary.duplicates == []
    assert summary.records[0].pmid is None
    assert summary.records[0].doi is None
    assert summary.records[0].record_id.startswith("LOCAL:")
    assert library.get_record(summary.records[0].record_id) == summary.records[0]


def test_skip_existing_skips_saved_local_id_without_backfilling_fields(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    saved, saved_issues = parse_nbib(
        "TI  - Article without external identifiers\n"
        "AU  - Local Author\n"
    )
    initial_summary = library.import_records(saved)
    incoming, incoming_issues = parse_nbib(
        "TI  - Article without external identifiers\n"
        "AU  - Local Author\n"
        "JT  - Added Journal\n"
        "AB  - Added abstract\n"
    )

    summary = library.import_records(incoming, skip_existing=True)

    local_id = saved[0].record_id
    assert saved_issues == []
    assert incoming_issues == []
    assert initial_summary.inserted == 1
    assert incoming[0].record_id == local_id
    assert (summary.inserted, summary.updated, summary.unchanged, summary.skipped) == (
        0,
        0,
        0,
        1,
    )
    assert [
        (duplicate.source_line, duplicate.identifier, duplicate.record_id)
        for duplicate in summary.duplicates
    ] == [(1, local_id, local_id)]
    stored = library.get_record(local_id)
    assert stored.journal is None
    assert stored.abstract is None


def test_skip_existing_skips_same_batch_local_id(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    publications, issues = parse_nbib(
        "TI  - Repeated local article\n"
        "AU  - Local Author\n"
        "\n"
        "TI  - Repeated local article\n"
        "AU  - Local Author\n"
        "JT  - Added Journal\n"
        "AB  - Added abstract\n"
    )

    summary = library.import_records(publications, skip_existing=True)

    local_id = publications[0].record_id
    assert issues == []
    assert publications[1].record_id == local_id
    assert (summary.inserted, summary.updated, summary.unchanged, summary.skipped) == (
        1,
        0,
        0,
        1,
    )
    assert [
        (duplicate.source_line, duplicate.identifier, duplicate.record_id)
        for duplicate in summary.duplicates
    ] == [(4, local_id, local_id)]
    stored = library.get_record(local_id)
    assert stored.journal is None
    assert stored.abstract is None


def test_reimport_preserves_researcher_note(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    initial, initial_issues = parse_nbib("PMID- 12345\nTI  - Same article\n")
    imported = library.import_records(initial)
    noted = library.set_note(imported.records[0].record_id, "保留这条人工备注")
    refreshed, refreshed_issues = parse_nbib(
        "PMID- 12345\nTI  - Same article\nAU  - Smith J\nJT  - Example Journal\n"
    )

    summary = library.import_records(refreshed)

    assert initial_issues == []
    assert refreshed_issues == []
    assert noted.note == "保留这条人工备注"
    assert (summary.inserted, summary.updated, summary.unchanged) == (0, 1, 0)
    assert summary.records[0].authors == ["Smith J"]
    assert summary.records[0].journal == "Example Journal"
    assert summary.records[0].note == "保留这条人工备注"
    assert library.list_records()[0].note == "保留这条人工备注"


def test_reading_status_persists_filters_and_survives_reimport(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    publications, issues = parse_nbib("PMID- 12345\nTI  - Article to read\n")

    summary = library.import_records(publications)
    record_id = summary.records[0].record_id
    assert summary.records[0].reading_status == "待读"

    library.set_note(record_id, "独立保存的人工备注")
    updated = library.set_reading_status(record_id, "阅读中")
    assert updated.reading_status == "阅读中"
    assert updated.note == "独立保存的人工备注"

    refreshed, refreshed_issues = parse_nbib("PMID- 12345\nTI  - Article to read\nAU  - Smith J\n")
    reimported = library.import_records(refreshed)
    reopened = EvidenceLibrary(library.path)

    assert issues == []
    assert refreshed_issues == []
    assert reimported.records[0].reading_status == "阅读中"
    assert reimported.records[0].note == "独立保存的人工备注"
    assert [record.record_id for record in reopened.filter_records(reading_status="阅读中")] == [
        record_id
    ]
    assert reopened.filter_records(reading_status="待读") == []


def test_reading_status_rejects_unknown_status_values(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    publications, _ = parse_nbib("PMID- 12345\nTI  - Article to read\n")
    record_id = library.import_records(publications).records[0].record_id

    with pytest.raises(ValueError, match="阅读状态必须为：待读、阅读中、已读"):
        library.set_reading_status(record_id, "稍后")
    with pytest.raises(ValueError, match="阅读状态必须为：待读、阅读中、已读"):
        library.filter_records(reading_status="稍后")


def test_detail_lookup_returns_abstract_and_rejects_unknown_id(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    publications, issues = parse_nbib(
        "PMID- 12345\nTI  - Article with abstract\nAB  - Abstract text\n"
    )
    library.import_records(publications)

    assert issues == []
    assert library.get_record("PMID:12345").abstract == "Abstract text"
    with pytest.raises(ValueError, match="找不到文献 ID：PMID:99999"):
        library.get_record("PMID:99999")


def test_reimport_without_abstract_preserves_existing_abstract_and_note(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    initial, initial_issues = parse_nbib(
        "TI  - Article without external identifiers\n"
        "AU  - Smith J\n"
        "AB  - First complete abstract line\n"
        "      Second complete abstract line\n"
    )
    imported = library.import_records(initial)
    expected_abstract = "First complete abstract line\nSecond complete abstract line"
    library.set_note(imported.records[0].record_id, "人工备注不可丢失")
    refreshed, refreshed_issues = parse_nbib(
        "TI  - Article without external identifiers\n"
        "AU  - Smith J\n"
    )

    summary = library.import_records(refreshed)

    assert initial_issues == []
    assert refreshed_issues == []
    assert refreshed[0].record_id == imported.records[0].record_id
    assert refreshed[0].abstract is None
    assert (summary.inserted, summary.updated, summary.unchanged) == (0, 0, 1)
    assert summary.records[0].abstract == expected_abstract
    assert summary.records[0].note == "人工备注不可丢失"
    assert library.get_record(imported.records[0].record_id).abstract == expected_abstract
    assert library.get_record(imported.records[0].record_id).note == "人工备注不可丢失"


def test_import_merges_records_linked_by_pmid_and_doi_without_losing_notes(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    pmid_record, _ = parse_nbib("PMID- 12345\nTI  - Same article\n")
    doi_record, _ = parse_nbib("AID - 10.1234/example.1 [doi]\nTI  - Same article\n")

    pmid_import = library.import_records(pmid_record)
    doi_import = library.import_records(doi_record)
    library.set_note(pmid_import.records[0].record_id, "PMID 记录备注")
    library.set_note(doi_import.records[0].record_id, "DOI 记录备注")
    linked_record, issues = parse_nbib(
        "PMID- 12345\nTI  - Same article\nAID - 10.1234/example.1 [doi]\n"
    )

    summary = library.import_records(linked_record)
    records = library.list_records()

    assert issues == []
    assert (summary.inserted, summary.updated, summary.unchanged) == (0, 1, 0)
    assert len(records) == 1
    assert records[0].record_id == "PMID:12345"
    assert records[0].doi == "10.1234/example.1"
    assert records[0].note == "PMID 记录备注\nDOI 记录备注"
