"""Coverage for research-only study evidence exports from local PubMed records."""

import re

from medgraph_agent import cli
from medgraph_agent.evidence_table import to_study_markdown
from medgraph_agent.pubmed_nbib import EvidenceLibrary, Publication, parse_nbib


def _publications() -> list[Publication]:
    publications, issues = parse_nbib(
        "PMID- 91001\n"
        "TI  - Randomized trial of a fictional migraine intervention\n"
        "AB  - Objective: To compare the intervention with placebo for reducing monthly migraine days.\n"
        "      Methods: We conducted a randomized, placebo-controlled trial.\n"
        "      Participants: We enrolled 120 adults with migraine.\n"
        "      Results: At week 12, the intervention group had 2.1 fewer monthly migraine days.\n"
        "\n"
        "PMID- 91002\n"
        "TI  - A sparse report with no abstract\n"
    )

    assert issues == []
    assert all(isinstance(publication, Publication) for publication in publications)
    return publications


def _assert_quote_has_exact_source_anchor(
    markdown: str, quote: str, section: str
) -> None:
    link = re.search(rf"\[{re.escape(quote)}\]\(#(?P<anchor>[^)]+)\)", markdown)
    assert link is not None

    anchor = link.group("anchor")
    anchor_marker = f'<a id="{anchor}"></a>'
    anchor_offset = markdown.find(anchor_marker)
    assert anchor_offset >= 0
    next_anchor = markdown.find('<a id="', anchor_offset + len(anchor_marker))
    source_reference = markdown[anchor_offset : next_anchor if next_anchor >= 0 else None]
    assert f"> {quote}" in source_reference
    assert "PMID:91001" in source_reference
    assert f"摘要定位：{section}" in source_reference


def test_study_markdown_extracts_verbatim_claims_with_source_anchors():
    publications = _publications()

    markdown = to_study_markdown(publications)

    assert "Randomized trial of a fictional migraine intervention" in markdown
    assert "PMID:91001" in markdown
    claims = (
        (
            "To compare the intervention with placebo for reducing monthly migraine days.",
            "Objective",
        ),
        ("We conducted a randomized, placebo-controlled trial.", "Methods"),
        ("We enrolled 120 adults with migraine.", "Participants"),
        ("At week 12, the intervention group had 2.1 fewer monthly migraine days.", "Results"),
    )
    for quote, section in claims:
        assert quote in markdown
        _assert_quote_has_exact_source_anchor(markdown, quote, section)
    assert "| 研究问题 |" in markdown.splitlines()[5]

    sparse_row = next(
        line for line in markdown.splitlines() if "A sparse report with no abstract" in line
    )
    sparse_cells = [cell.strip() for cell in sparse_row.strip().strip("|").split("|")]
    assert sparse_cells[2:] == ["未提供", "未提供", "未提供", "未提供"]
    assert re.search(r"不.{0,20}(?:诊断|治疗).{0,10}建议|not medical advice", markdown, re.IGNORECASE)


def test_pubmed_list_exports_only_filtered_studies_to_evidence_table(tmp_path, capsys):
    database_path = tmp_path / "evidence.sqlite3"
    publications = _publications()
    EvidenceLibrary(database_path).import_records(publications)
    output_path = tmp_path / "study-evidence.md"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            "--query",
            "fictional migraine intervention",
            "--export-evidence-table",
            str(output_path),
        ]
    )

    terminal_output = capsys.readouterr().out
    exported = output_path.read_text(encoding="utf-8")
    assert exit_code == 0
    assert "PMID:91001" in terminal_output
    assert "Randomized trial of a fictional migraine intervention" in exported
    assert "PMID:91001" in exported
    assert "A sparse report with no abstract" not in exported
    assert "PMID:91002" not in exported
