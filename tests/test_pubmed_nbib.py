"""Tests for parsing PubMed NBIB records and importing them safely."""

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
