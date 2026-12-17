"""Tests for read-only reports on citation metadata completeness."""

import csv
from dataclasses import replace
from pathlib import Path

import pytest

from medgraph_agent import cli
from medgraph_agent.pubmed_nbib import EvidenceLibrary, Publication, render_citation_completeness_csv


def _complete_publication() -> Publication:
    return Publication(
        title="Complete citation",
        pmid="12345",
        doi="10.1234/complete",
        authors=["Example Author"],
        year=2024,
        journal="Example Journal",
        record_id="PMID:12345",
    )


def _create_library(database_path: Path) -> EvidenceLibrary:
    library = EvidenceLibrary(database_path)
    library.import_records(
        [
            _complete_publication(),
            Publication(
                title="Citation with missing fields",
                authors=["   "],
                record_id="LOCAL:missing-fields",
            ),
        ]
    )
    return library


def test_report_uses_only_author_year_journal_and_doi_fields(tmp_path: Path):
    library = _create_library(tmp_path / "evidence.sqlite3")

    records = library.citation_completeness_report()

    by_id = {record.record_id: record for record in records}
    assert len(records) == 2
    assert by_id["PMID:12345"].missing_fields == ()
    assert by_id["LOCAL:missing-fields"].missing_fields == (
        "作者",
        "年份",
        "期刊",
        "DOI",
    )
    assert by_id["LOCAL:missing-fields"].title == "Citation with missing fields"


@pytest.mark.parametrize(
    ("missing_value", "expected_field"),
    [
        ({"authors": []}, "作者"),
        ({"year": None}, "年份"),
        ({"journal": "  "}, "期刊"),
        ({"doi": None}, "DOI"),
    ],
    ids=["authors", "year", "journal", "doi"],
)
def test_report_identifies_each_missing_field_independently(
    tmp_path: Path, missing_value: dict, expected_field: str
):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    library.import_records([replace(_complete_publication(), **missing_value)])

    (record,) = library.citation_completeness_report()

    assert record.missing_fields == (expected_field,)


def test_empty_library_report_and_csv_have_no_records(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "empty.sqlite3")

    records = library.citation_completeness_report()

    assert records == ()
    assert render_citation_completeness_csv(records) == "文献 ID,题名,缺失字段,完整度\n"


def test_cli_reports_all_publications_complete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    database_path = tmp_path / "evidence.sqlite3"
    library = EvidenceLibrary(database_path)
    library.import_records([_complete_publication()])

    result = cli.main(["pubmed", "--store", str(database_path), "completeness-report"])

    assert result == 0
    assert capsys.readouterr().out == "所有 1 条文献引用信息完整。\n"


def test_cli_exports_all_records_without_modifying_local_publications(
    tmp_path: Path,
):
    database_path = tmp_path / "evidence.sqlite3"
    output_path = tmp_path / "citation-completeness.csv"
    library = _create_library(database_path)
    library.set_note("PMID:12345", "Keep this researcher note")
    library.set_reading_status("PMID:12345", "已读")
    before = library.list_records()

    result = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "completeness-report",
            "--export-csv",
            str(output_path),
        ]
    )

    assert result == 0
    assert library.list_records() == before
    with output_path.open(encoding="utf-8", newline="") as csv_file:
        rows = list(csv.DictReader(csv_file))
    rows_by_id = {row["文献 ID"]: row for row in rows}
    assert [row["文献 ID"] for row in rows] == [record.record_id for record in before]
    assert rows_by_id["LOCAL:missing-fields"] == {
        "文献 ID": "LOCAL:missing-fields",
        "题名": "Citation with missing fields",
        "缺失字段": "作者、年份、期刊、DOI",
        "完整度": "缺少信息",
    }
    assert rows_by_id["PMID:12345"] == {
        "文献 ID": "PMID:12345",
        "题名": "Complete citation",
        "缺失字段": "",
        "完整度": "完整",
    }
