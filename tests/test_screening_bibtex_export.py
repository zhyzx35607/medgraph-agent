"""Tests for exporting selected literature from a completed screening worksheet."""

import csv
from io import StringIO
from pathlib import Path

import pytest

from medgraph_agent import cli
from medgraph_agent.pubmed_nbib import EvidenceLibrary, Publication

_COLUMNS = ["文献 ID", "题名", "是否纳入", "排除理由"]


def _create_library(database_path: Path) -> EvidenceLibrary:
    library = EvidenceLibrary(database_path)
    library.import_records(
        [
            Publication(
                title="Included study",
                authors=["Alice Example"],
                year=2024,
                journal="Example Journal",
                doi="10.1234/included",
                pmid="100",
                record_id="PMID:100",
            ),
            Publication(title="Excluded study", pmid="200", record_id="PMID:200"),
            Publication(title="Unreviewed study", pmid="300", record_id="PMID:300"),
            Publication(title="Second included study", pmid="400", record_id="PMID:400"),
        ]
    )
    return library


def _write_screening_csv(path: Path, rows: list[dict[str, str]]) -> None:
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=_COLUMNS, lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    path.write_text("\ufeff" + output.getvalue(), encoding="utf-8")


def _export(
    database_path: Path,
    input_path: Path,
    output_path: Path,
    format_name: str = "bibtex",
) -> int:
    return cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "export-screening",
            str(input_path),
            "--format",
            format_name,
            "--output",
            str(output_path),
        ]
    )


@pytest.mark.parametrize(
    ("format_name", "suffix", "entry_marker", "selected_markers"),
    [
        ("bibtex", ".bib", "@article{", ("title = {Second included study}", "title = {Included study}")),
        ("ris", ".ris", "TY  - GEN", ("TI  - Second included study", "TI  - Included study")),
    ],
)
def test_export_screening_uses_csv_decisions_for_bibtex_and_ris(
    tmp_path: Path,
    capsys,
    format_name: str,
    suffix: str,
    entry_marker: str,
    selected_markers: tuple[str, str],
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    input_path = tmp_path / "screening.csv"
    output_path = tmp_path / f"selected{suffix}"
    _write_screening_csv(
        input_path,
        [
            {"文献 ID": "PMID:400", "题名": "Second worksheet title", "是否纳入": "是"},
            {"文献 ID": " PMID:100 ", "题名": "Worksheet title", "是否纳入": " 是 "},
            {"文献 ID": "PMID:200", "题名": "Excluded study", "是否纳入": "否"},
            {"文献 ID": "PMID:300", "题名": "Unreviewed study", "是否纳入": ""},
            {"文献 ID": "PMID:100", "题名": "Duplicate same decision", "是否纳入": "是"},
        ],
    )

    exit_code = _export(database_path, input_path, output_path, format_name)
    rendered = output_path.read_text(encoding="utf-8")

    assert exit_code == 0
    assert rendered.count(entry_marker) == 2
    assert all(marker in rendered for marker in selected_markers)
    assert rendered.index(selected_markers[0]) < rendered.index(selected_markers[1])
    assert "Excluded study" not in rendered
    assert "Unreviewed study" not in rendered
    assert "共 2 条" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("rows", "error"),
    [
        ([{"文献 ID": "PMID:100", "是否纳入": "maybe"}], "必须填写“是”或“否”"),
        (
            [
                {"文献 ID": "PMID:100", "是否纳入": "是"},
                {"文献 ID": "PMID:100", "是否纳入": "否"},
            ],
            "冲突的纳入决定",
        ),
        ([{"文献 ID": "", "题名": "Missing identifier", "是否纳入": "是"}], "缺少文献 ID"),
    ],
)
def test_export_screening_bibtex_rejects_invalid_decisions_before_writing(
    tmp_path: Path, capsys, rows: list[dict[str, str]], error: str
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    input_path = tmp_path / "screening.csv"
    output_path = tmp_path / "selected.bib"
    _write_screening_csv(input_path, rows)

    exit_code = _export(database_path, input_path, output_path)

    assert exit_code == 2
    assert error in capsys.readouterr().err
    assert not output_path.exists()


def test_export_screening_bibtex_fails_if_an_included_id_is_not_in_library(
    tmp_path: Path, capsys
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    input_path = tmp_path / "screening.csv"
    output_path = tmp_path / "selected.bib"
    _write_screening_csv(
        input_path,
        [{"文献 ID": "PMID:missing", "题名": "Not canonical", "是否纳入": "是"}],
    )

    exit_code = _export(database_path, input_path, output_path)

    assert exit_code == 2
    assert "找不到所选文献 ID：PMID:missing" in capsys.readouterr().err
    assert not output_path.exists()


@pytest.mark.parametrize(
    ("format_name", "suffix", "expected"),
    [
        ("bibtex", ".bib", "% 文献筛选工作表中没有标记为“是”的文献。\n"),
        ("ris", ".ris", ""),
    ],
)
def test_export_screening_writes_explicit_empty_result_when_none_are_included(
    tmp_path: Path, capsys, format_name: str, suffix: str, expected: str
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    input_path = tmp_path / "screening.csv"
    output_path = tmp_path / f"selected{suffix}"
    _write_screening_csv(
        input_path,
        [
            {"文献 ID": "PMID:200", "是否纳入": "否"},
            {"文献 ID": "PMID:300", "是否纳入": ""},
        ],
    )

    exit_code = _export(database_path, input_path, output_path, format_name)

    assert exit_code == 0
    assert output_path.read_text(encoding="utf-8") == expected
    assert "没有标记为“是”" in capsys.readouterr().out


def test_export_screening_bibtex_legacy_command_remains_supported(tmp_path: Path):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    input_path = tmp_path / "screening.csv"
    output_path = tmp_path / "selected.bib"
    _write_screening_csv(input_path, [{"文献 ID": "PMID:100", "是否纳入": "是"}])

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "export-screening-bibtex",
            str(input_path),
            "--output",
            str(output_path),
        ]
    )

    assert exit_code == 0
    assert "title = {Included study}" in output_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(("format_name", "suffix"), [("bibtex", ".bib"), ("ris", ".ris")])
def test_export_screening_rejects_output_overwriting_input(
    tmp_path: Path, capsys, format_name: str, suffix: str
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    input_path = tmp_path / "screening.csv"
    _write_screening_csv(input_path, [{"文献 ID": "PMID:100", "是否纳入": "是"}])
    before = input_path.read_bytes()

    output_alias = input_path.parent / "nested" / ".." / input_path.name
    assert output_alias.suffix == ".csv"
    assert output_alias.name == input_path.name
    assert suffix in (".bib", ".ris")
    exit_code = _export(database_path, input_path, output_alias, format_name)

    assert exit_code == 2
    assert "路径不能相同" in capsys.readouterr().err
    assert input_path.read_bytes() == before
