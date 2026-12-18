"""Tests for filtering and exporting the local PubMed evidence checklist."""

from pathlib import Path

from medgraph_agent import cli
from medgraph_agent.pubmed_nbib import (
    EvidenceLibrary,
    Publication,
    parse_nbib,
    render_evidence_checklist_markdown,
    render_publications_markdown,
)


def _create_library(database_path: Path) -> tuple[EvidenceLibrary, str]:
    publications, issues = parse_nbib(
        "PMID- 304\n"
        "TI  - Glaucoma alpha\n"
        "AB  - A complete glaucoma study\n"
        "DP  - 2022\n"
        "JT  - Journal Alpha\n"
        "AID - 10.1234/glaucoma-alpha [doi]\n"
        "\n"
        "PMID- 301\n"
        "TI  - Glaucoma beta\n"
        "DP  - 2022\n"
        "JT  - Journal Beta\n"
        "\n"
        "PMID- 302\n"
        "TI  - Glaucoma old\n"
        "DP  - 2019\n"
        "JT  - Journal Old\n"
        "\n"
        "PMID- 303\n"
        "TI  - Cataract study\n"
        "DP  - 2022\n"
        "JT  - Journal Cataract\n"
        "\n"
        "TI  - Glaucoma local incomplete\n"
    )
    assert issues == []
    local_record_id = publications[-1].record_id
    library = EvidenceLibrary(database_path)
    library.import_records(publications)
    return library, local_record_id


def _markdown_cells(row: str) -> list[str]:
    return [cell.strip() for cell in row.strip().strip("|").split("|")]


def test_filter_records_keeps_stable_order_and_record_ids(tmp_path: Path):
    library, local_record_id = _create_library(tmp_path / "evidence.sqlite3")

    all_records = library.filter_records()
    filtered = library.filter_records(query="glaucoma", year_from=2019, year_to=2022)

    assert [record.record_id for record in all_records] == [
        "PMID:303",
        "PMID:304",
        "PMID:301",
        "PMID:302",
        local_record_id,
    ]
    assert [record.record_id for record in filtered] == [
        "PMID:304",
        "PMID:301",
        "PMID:302",
    ]
    assert [record.record_id for record in library.filter_records(query="glaucoma")] == [
        "PMID:304",
        "PMID:301",
        "PMID:302",
        local_record_id,
    ]


def test_checklist_marks_only_actually_missing_metadata(tmp_path: Path):
    library, local_record_id = _create_library(tmp_path / "evidence.sqlite3")
    library.set_note(local_record_id, "manual review note")
    records = library.select_records(["PMID:304", local_record_id])

    markdown = render_evidence_checklist_markdown(records)
    complete_row = next(line for line in markdown.splitlines() if "PMID:304" in line)
    incomplete_row = next(line for line in markdown.splitlines() if local_record_id in line)
    missing_fields = _markdown_cells(incomplete_row)[-1]
    complete_missing_fields = _markdown_cells(complete_row)[-1]

    assert all(
        heading in markdown
        for heading in ("文献 ID", "题名", "PMID", "DOI", "年份", "期刊", "缺失字段")
    )
    assert "Glaucoma alpha" in complete_row
    assert "10.1234/glaucoma-alpha" in complete_row
    assert all(field in missing_fields for field in ("PMID", "DOI", "年份", "期刊"))
    assert not any(
        field in missing_fields for field in ("作者", "备注", "authors", "note")
    )
    assert "manual review note" not in missing_fields
    assert not any(
        field in complete_missing_fields for field in ("PMID", "DOI", "年份", "期刊")
    )
    assert local_record_id in incomplete_row


def test_citation_markdown_omits_missing_fields_and_preserves_record_order():
    publications = [
        Publication(
            title="First [trial] | result",
            authors=["Smith J", "Doe A"],
            year=2024,
            journal="Journal *One*",
            doi="https://doi.org/10.5555/example(2024) [doi]",
            pmid="12345",
            record_id="PMID:12345",
            abstract="Abstract is not part of the citation",
            note="Researcher note is not part of the citation",
        ),
        Publication(
            title="Second study",
            record_id="LOCAL:second",
            abstract="This abstract is also omitted",
        ),
    ]

    markdown = render_publications_markdown(publications)
    lines = markdown.splitlines()

    assert len(lines) == 2
    assert lines[0].startswith("- Smith J, Doe A. (2024). First \\[trial\\] \\| result.")
    assert "*Journal \\*One\\**." in lines[0]
    assert "[10\\.5555/example\\(2024\\)](https://doi.org/10.5555/example%282024%29)" in lines[0]
    assert "PMID: 12345." in lines[0]
    assert "Record ID: PMID:12345." in lines[0]
    assert lines[1] == "- Second study. Record ID: LOCAL:second."
    assert "DOI:" not in lines[1]
    assert "PMID:" not in lines[1]
    assert "未提供" not in markdown
    assert "Abstract" not in markdown
    assert "Researcher note" not in markdown


def test_citation_markdown_returns_empty_text_without_publications():
    assert render_publications_markdown([]) == ""


def test_pubmed_list_cli_exports_filtered_checklist_markdown(
    tmp_path: Path, capsys
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    output_path = tmp_path / "checklist.md"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            "--query",
            "glaucoma",
            "--year-from",
            "2019",
            "--year-to",
            "2022",
            "--export-markdown",
            str(output_path),
        ]
    )
    captured = capsys.readouterr()
    markdown = output_path.read_text(encoding="utf-8")

    assert exit_code == 0
    assert "PMID:304" in markdown
    assert "PMID:301" in markdown
    assert "PMID:302" in markdown
    assert "PMID:303" not in markdown
    assert "Glaucoma local incomplete" not in markdown
    assert "已导出" in captured.out


def test_pubmed_list_cli_exports_filtered_ris_and_empty_result(
    tmp_path: Path, capsys
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    output_path = tmp_path / "nested" / "filtered.ris"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            "--query",
            "glaucoma",
            "--year-from",
            "2022",
            "--year-to",
            "2022",
            "--export-ris",
            str(output_path),
        ]
    )
    records = output_path.read_text(encoding="utf-8").strip().split("\n\n")

    assert exit_code == 0
    assert records == [
        (
            "TY  - GEN\nID  - PMID:304\nAN  - 304\nTI  - Glaucoma alpha\n"
            "JO  - Journal Alpha\nPY  - 2022\nDO  - 10.1234/glaucoma-alpha\n"
            "AB  - A complete glaucoma study\nUR  - https://pubmed.ncbi.nlm.nih.gov/304/\nER  -"
        ),
        (
            "TY  - GEN\nID  - PMID:301\nAN  - 301\nTI  - Glaucoma beta\n"
            "JO  - Journal Beta\nPY  - 2022\nUR  - https://pubmed.ncbi.nlm.nih.gov/301/\nER  -"
        ),
    ]
    assert "已导出本地文献 RIS" in capsys.readouterr().out

    empty_path = tmp_path / "empty.ris"
    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            "--query",
            "no matching publication",
            "--export-ris",
            str(empty_path),
        ]
    )
    output = capsys.readouterr().out

    assert exit_code == 0
    assert empty_path.read_text(encoding="utf-8") == ""
    assert "没有匹配记录" in output
    assert "已生成 RIS 空结果文件" in output


def test_pubmed_list_cli_rejects_reversed_year_range(
    tmp_path: Path, capsys
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            "--year-from",
            "2023",
            "--year-to",
            "2019",
        ]
    )
    captured = capsys.readouterr()

    assert exit_code == 2
    assert "年份" in captured.err


def test_pubmed_list_cli_preserves_empty_unfiltered_message(tmp_path: Path, capsys):
    database_path = tmp_path / "evidence.sqlite3"
    EvidenceLibrary(database_path)

    exit_code = cli.main(["pubmed", "--store", str(database_path), "list"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "本地证据清单为空。" in captured.out
