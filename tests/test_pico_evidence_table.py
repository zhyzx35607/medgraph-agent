"""Regression checks for PICO comparison extraction and its exports."""

import re
import subprocess
import sys

from medgraph_agent.evidence_table import EvidenceTable, extract_paper, to_pico_markdown

COMPARISON_QUOTE = (
    "**Comparison/Control:** A matching fictional placebo tablet for four weeks."
)
COMPLETE_PAPER = f"""# Synthetic PICO example

## Methods
**Population/Participants:** 12 synthetic adults with blue-lantern syndrome.
**Intervention/Treatment:** Participants received a fictional calmleaf tablet for four weeks.
{COMPARISON_QUOTE}
**Outcome/Endpoint:** Comfort score measured at week four.
"""


def test_comparison_is_an_exact_source_linked_claim():
    study = extract_paper("complete.md", COMPLETE_PAPER)

    assert study.comparison is not None
    assert study.comparison.text == COMPARISON_QUOTE
    assert study.comparison.quote == COMPARISON_QUOTE
    assert study.comparison.section == "Methods"
    assert study.comparison.quote in COMPLETE_PAPER


def test_unreported_comparison_is_explicit_and_not_inferred():
    paper = """# Synthetic PICO example

## Methods
**Population/Participants:** 12 synthetic adults with blue-lantern syndrome.
**Intervention/Treatment:** Participants followed a fictional calmleaf routine for four weeks.
**Outcome/Endpoint:** Comfort score measured at week four.
"""
    study = extract_paper("missing-comparison.md", paper)

    assert study.comparison is None
    rendered = to_pico_markdown(EvidenceTable((study,)))
    assert "未报告" in rendered
    assert "placebo" not in rendered.casefold()


def test_markdown_comparison_cell_links_to_its_verbatim_quote():
    study = extract_paper("complete.md", COMPLETE_PAPER)
    rendered = to_pico_markdown(EvidenceTable((study,)))

    link = re.search(rf"\[{re.escape(COMPARISON_QUOTE)}\]\(#quote-(\d+)\)", rendered)
    assert link is not None
    anchor = link.group(1)
    assert f'<a id="quote-{anchor}"></a>' in rendered
    assert f"> {COMPARISON_QUOTE}" in rendered


def test_medgraph_cli_exports_an_evidence_table_subcommand(tmp_path):
    papers = tmp_path / "papers"
    papers.mkdir()
    (papers / "complete.md").write_text(COMPLETE_PAPER, encoding="utf-8")
    output = tmp_path / "comparison.md"

    subprocess.run(
        [
            sys.executable,
            "-m",
            "medgraph_agent.cli",
            "evidence-table",
            "compare",
            str(papers),
            "--output",
            str(output),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    rendered = output.read_text(encoding="utf-8")
    assert "complete.md" in rendered
    assert COMPARISON_QUOTE in rendered
