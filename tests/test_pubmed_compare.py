"""Tests for selecting and comparing locally stored PubMed records."""

from pathlib import Path

import pytest

from medgraph_agent import cli
from medgraph_agent.pubmed_nbib import EvidenceLibrary, parse_nbib


def _create_library(database_path: Path) -> EvidenceLibrary:
    publications, issues = parse_nbib(
        "PMID- 101\n"
        "TI  - Complete study\n"
        "AB  - Study | abstract\n"
        "      Second abstract line\n"
        "DP  - 2020\n"
        "JT  - Journal A\n"
        "AID - 10.1234/first-study [doi]\n"
        "\n"
        "PMID- 202\n"
        "TI  - Sparse study\n"
    )
    assert issues == []
    library = EvidenceLibrary(database_path)
    library.import_records(publications)
    return library


def test_selection_trims_ids_deduplicates_and_preserves_input_order(tmp_path: Path):
    library = _create_library(tmp_path / "evidence.sqlite3")

    selected = library.select_records([" PMID:202 ", "PMID:101", "PMID:202"])

    assert [publication.record_id for publication in selected] == ["PMID:202", "PMID:101"]


def test_comparison_reports_fields_and_ordered_missing_metadata(tmp_path: Path):
    library = _create_library(tmp_path / "evidence.sqlite3")

    comparison = library.compare_records(["PMID:202", "PMID:101", "PMID:202"])

    assert [record.record_id for record in comparison.records] == ["PMID:202", "PMID:101"]
    assert comparison.records[0].missing_fields == (
        "abstract",
        "year",
        "journal",
        "doi",
    )
    assert comparison.records[1].missing_fields == ()
    assert comparison.records[1].to_dict() == {
        "record_id": "PMID:101",
        "title": "Complete study",
        "abstract": "Study | abstract\nSecond abstract line",
        "year": 2020,
        "journal": "Journal A",
        "pmid": "101",
        "doi": "10.1234/first-study",
        "missing_fields": [],
    }
    assert comparison.to_dict() == {"records": [record.to_dict() for record in comparison.records]}


@pytest.mark.parametrize("identifiers", [[], ["  "]])
def test_selection_rejects_empty_identifiers(tmp_path: Path, identifiers: list[str]):
    library = _create_library(tmp_path / "evidence.sqlite3")

    with pytest.raises(ValueError, match="至少指定一个非空文献 ID"):
        library.select_records(identifiers)


def test_selection_reports_unknown_ids(tmp_path: Path):
    library = _create_library(tmp_path / "evidence.sqlite3")

    with pytest.raises(ValueError, match="找不到所选文献 ID：PMID:999"):
        library.select_records(["PMID:101", " PMID:999 "])


def test_pubmed_compare_cli_renders_selected_records_in_order(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "compare",
            "--select",
            "PMID:202",
            "--select",
            "PMID:101",
            "--select",
            "PMID:202",
        ]
    )
    output = capsys.readouterr().out

    assert exit_code == 0
    assert output.index("文献 ID：PMID:202") < output.index("文献 ID：PMID:101")
    assert "| 字段 | 文献 ID：PMID:202 | 文献 ID：PMID:101 |" in output
    assert "| 标题 | Sparse study | Complete study |" in output
    output_lines = output.splitlines()
    abstract_row = next(line for line in output_lines if line.startswith("| 摘要 |"))
    assert "Study \\| abstract" in abstract_row
    assert "Second abstract line" in abstract_row
    table_lines = [line for line in output_lines if line.startswith("|")]
    assert len(table_lines) == 15
    assert "| 期刊 | 未提供期刊 | Journal A |" in output
    assert "| 年份 | 未提供年份 | 2020 |" in output
    assert "| PMID | 202 | 101 |" in output


def test_pubmed_compare_cli_rejects_fewer_than_two_distinct_ids(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "compare",
            "--select",
            "PMID:101",
            "--select",
            "PMID:101",
        ]
    )
    captured = capsys.readouterr()

    assert exit_code == 2
    assert captured.out == ""
    assert "至少需要选择两篇不同的文献进行对照" in captured.err


def test_export_ris_keeps_selected_order_and_deduplicates_ids(tmp_path: Path):
    library = _create_library(tmp_path / "evidence.sqlite3")

    rendered = library.export_ris(["PMID:202", "PMID:101", "PMID:202"])

    record_ids = [
        next(line.removeprefix("ID  - ") for line in block.splitlines() if line.startswith("ID  - "))
        for block in rendered.split("\n\n")
    ]
    assert record_ids == ["PMID:202", "PMID:101"]


def test_pubmed_export_ris_cli_exports_multiple_unique_records_with_missing_fields(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    output_path = tmp_path / "nested" / "selected.ris"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "export-ris",
            "--select",
            "PMID:202",
            "--select",
            "PMID:101",
            "--select",
            "PMID:202",
            "--output",
            str(output_path),
        ]
    )
    entries = output_path.read_text(encoding="utf-8").strip().split("\n\n")

    assert exit_code == 0
    assert "已导出所选文献 RIS" in capsys.readouterr().out
    assert len(entries) == 2
    assert entries[0] == "TY  - JOUR\nID  - PMID:202\nAN  - 202\nTI  - Sparse study\nER  -"
    assert entries[1].startswith("TY  - JOUR\nID  - PMID:101\nAN  - 101\nTI  - Complete study\n")
    assert entries[1].endswith("ER  -")
