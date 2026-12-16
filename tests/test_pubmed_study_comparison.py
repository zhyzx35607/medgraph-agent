"""Tests for filtered PubMed study-comparison Markdown exports."""

from pathlib import Path

from medgraph_agent import cli
from medgraph_agent.pubmed_nbib import EvidenceLibrary, parse_nbib


def _create_library(database_path: Path, nbib_path: Path) -> tuple[EvidenceLibrary, int, int]:
    nbib_text = (
        "PMID- 51001\n"
        "TI  - Glaucoma randomized trial\n"
        "AB  - Methods: This randomized controlled trial enrolled 120 adults with glaucoma.\n"
        "      Participants received Drug X compared with placebo.\n"
        "      Primary outcome was intraocular pressure at 12 weeks.\n"
        "      Results: Drug X reduced intraocular pressure compared with placebo.\n"
        "DP  - 2022\n"
        "JT  - Journal Alpha\n"
        "AID - 10.1234/glaucoma-trial [doi]\n"
        "\n"
        "TI  - Glaucoma sparse study\n"
        "DP  - 2023\n"
    )
    nbib_path.write_text(nbib_text, encoding="utf-8")
    publications, issues = parse_nbib(nbib_text)
    assert issues == []
    library = EvidenceLibrary(database_path)
    library.import_records(publications, source_name=nbib_path.name)
    lines = nbib_text.splitlines()
    return library, lines.index("PMID- 51001") + 1, lines.index("TI  - Glaucoma sparse study") + 1


def test_pubmed_compare_cli_filters_and_exports_study_comparison_markdown(
    tmp_path: Path, capsys
):
    database_path = tmp_path / "evidence.sqlite3"
    nbib_path = tmp_path / "glaucoma-studies.nbib"
    library, complete_source_line, sparse_source_line = _create_library(database_path, nbib_path)
    sparse_record_id = next(
        publication.record_id
        for publication in library.list_records()
        if publication.title == "Glaucoma sparse study"
    )
    output_path = tmp_path / "nested" / "study-comparison.md"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "compare",
            "--query",
            "glaucoma",
            "--year-from",
            "2022",
            "--year-to",
            "2023",
            "--export-markdown",
            str(output_path),
        ]
    )
    captured = capsys.readouterr()
    markdown = output_path.read_text(encoding="utf-8")

    assert exit_code == 0
    assert "已导出文献对照 Markdown" in captured.out
    assert "文献并列比较表" in markdown
    assert "PMID:51001" in markdown
    assert "Glaucoma randomized trial" in markdown
    assert "PMID：51001" in markdown
    assert r"DOI：10\.1234/glaucoma\-trial" in markdown
    assert "record_id | 题名 | PMID-DOI | 研究设计 | 样本 | 干预 | 对照 | 结局或结果 | 来源出处 | 缺失提示" in markdown
    assert "randomized controlled trial" in markdown
    assert "120 adults" in markdown
    assert "received Drug X" in markdown
    assert "placebo" in markdown
    assert "Primary outcome was intraocular pressure at 12 weeks" in markdown
    assert "Drug X reduced intraocular pressure" in markdown
    assert (
        f"source_name：glaucoma\\-studies\\.nbib；source_line：{complete_source_line}"
        in markdown
    )
    assert (
        f"source_name：glaucoma\\-studies\\.nbib；source_line：{sparse_source_line}"
        in markdown
    )
    assert sparse_record_id in markdown
    assert "Glaucoma sparse study" in markdown
    assert "摘要未提供" in markdown
    assert "PMID、DOI、研究设计、样本、干预、对照、结局或结果" in markdown

