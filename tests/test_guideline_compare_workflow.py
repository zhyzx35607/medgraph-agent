"""Run the local synthetic guideline comparison workflow end to end."""

import csv
from io import StringIO
from pathlib import Path

from medgraph_agent.cli import main as cli_main
from medgraph_agent.guideline_compare import compare_guidelines, to_csv, to_markdown

SAMPLES = Path(__file__).resolve().parents[1] / "examples" / "guideline-compare"
GUIDELINES = (SAMPLES / "guideline-alpha.md", SAMPLES / "guideline-beta.txt")
TOPICS = ["early mobilization"]


def _load_sources():
    return [(path.name, path.read_text(encoding="utf-8")) for path in GUIDELINES]


def test_extraction_keeps_conflicting_recommendations_and_source_locations():
    board = compare_guidelines(_load_sources(), TOPICS)

    assert len(board.rows) == 2
    alpha, beta = board.rows
    assert alpha.conflict and beta.conflict
    assert beta.guideline == "Synthetic Acute Stroke Care Guideline"
    assert (alpha.publication_date, beta.publication_date) == ("2024-05-10", "2025-01-15")
    assert alpha.recommendation.endswith("within 24 hours after symptom onset.")
    assert "recommend against" in beta.recommendation
    assert "Adults hospitalized with acute ischemic stroke" in alpha.population
    assert "mobilization" in alpha.intervention
    assert "Moderate-certainty evidence" in alpha.evidence_wording
    assert "Low-certainty evidence" in beta.evidence_wording
    assert (alpha.source_filename, alpha.section, alpha.line_number) == (
        "guideline-alpha.md", "Recommendations", 11
    )
    assert (beta.source_filename, beta.section, beta.line_number) == (
        "guideline-beta.txt", "Recommendations", 9
    )
    assert alpha.source_quote == GUIDELINES[0].read_text(encoding="utf-8").splitlines()[10]
    assert beta.source_quote == GUIDELINES[1].read_text(encoding="utf-8").splitlines()[8]

    markdown = to_markdown(board)
    assert "early mobilization" in markdown.lower()
    assert alpha.source_quote in markdown and beta.source_quote in markdown
    filtered = list(csv.DictReader(StringIO(to_csv(board, guideline_filter="guideline-beta.txt"))))
    assert len(filtered) == 1
    assert filtered[0]["source_quote"] == beta.source_quote
    assert filtered[0]["conflict"].lower() in {"true", "yes", "1"}


def test_cli_writes_markdown_board_and_filtered_csv(tmp_path):
    markdown_path = tmp_path / "board.md"
    assert cli_main([
        "guideline-compare", *(str(path) for path in GUIDELINES),
        "--topic", TOPICS[0], "--output", str(markdown_path),
    ]) == 0
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "guideline-alpha.md" in markdown and "guideline-beta.txt" in markdown
    assert "conflict" in markdown.lower()
    assert "guideline-alpha.md · line 11" in markdown
    assert "guideline-beta.txt · line 9" in markdown

    csv_path = tmp_path / "board.csv"
    assert cli_main([
        "guideline-compare", *(str(path) for path in GUIDELINES),
        "--topic", TOPICS[0], "--format", "csv", "--output", str(csv_path),
        "--filter-guideline", "guideline-beta.txt",
    ]) == 0
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8", newline="")))
    assert len(rows) == 1
    assert rows[0]["guideline"] == "Synthetic Acute Stroke Care Guideline"
    assert rows[0]["source_filename"] == "guideline-beta.txt"
    assert rows[0]["section"] == "Recommendations"
    assert rows[0]["line_number"] == "9"
    assert "recommend against" in rows[0]["source_quote"]
