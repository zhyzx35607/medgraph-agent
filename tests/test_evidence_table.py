"""Functional checks for local paper extraction and evidence-table exports."""

import csv
import io
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from medgraph_agent.evidence_table import compare_directory, to_csv, to_markdown
from medgraph_agent.web.app import app

PAPERS = Path(__file__).parents[1] / "examples" / "evidence-papers"


def test_examples_keep_absent_and_conflicting_evidence_source_linked():
    table = compare_directory(PAPERS)
    first, second, third = table.studies

    assert first.outcome and second.outcome
    assert first.outcome.text == "Primary outcome: fatigue score measured at week eight."
    assert second.outcome.text == first.outcome.text
    assert third.outcome is None
    assert not third.reported_findings
    findings = [claim.text for study in (first, second) for claim in study.reported_findings]
    assert any("decreased by 4 points" in finding for finding in findings)
    assert any("showed no change" in finding for finding in findings)

    source_text = {path.name: path.read_text(encoding="utf-8") for path in PAPERS.glob("*.md")}
    for study in table.studies:
        claims = [study.population, study.intervention, study.outcome]
        claims += list(study.reported_findings) + list(study.interpretations)
        for claim in filter(None, claims):
            assert claim.text == claim.quote
            assert claim.quote in source_text[study.filename]
            assert claim.section
    assert first.interpretations and first.interpretations[0].kind == "interpretation"
    assert "encouraging" not in " ".join(findings)

    markdown = to_markdown(table)
    assert "#quote-" in markdown and "> " + first.reported_findings[0].quote in markdown
    assert "Blank cells mean no matching text was extracted." in markdown
    rows = list(csv.DictReader(io.StringIO(to_csv(table))))
    assert rows[2]["outcome"] == ""
    assert first.reported_findings[0].quote in rows[0]["reported_findings_source"]


def test_module_cli_writes_markdown_comparison(tmp_path):
    output = tmp_path / "evidence-table.md"
    subprocess.run(
        [sys.executable, "-m", "medgraph_agent.evidence_table", "compare", str(PAPERS), "--output", str(output)],
        check=True,
    )
    rendered = output.read_text(encoding="utf-8")
    assert "01-guided-walking.md" in rendered
    assert "02-guided-walking.md" in rendered
    third_row = next(line for line in rendered.splitlines() if line.startswith("| 03-hydration-pilot.md |"))
    assert [cell.strip() for cell in third_row.strip("|").split("|")][3:] == ["", "", ""]
    assert "treatment recommendations" in rendered

    csv_output = tmp_path / "evidence-table.csv"
    subprocess.run(
        [sys.executable, "-m", "medgraph_agent.evidence_table", "compare", str(PAPERS), "--output", str(csv_output)],
        check=True,
    )
    csv_rendered = csv_output.read_text(encoding="utf-8")
    assert "reported_findings_source" in csv_rendered
    assert "decreased by 4 points" in csv_rendered


def test_web_compare_returns_click_through_quote_and_section():
    response = TestClient(app).post(
        "/api/evidence-table/compare",
        json={"papers": [{
            "filename": "synthetic.md",
            "text": "## Results\n\nThe primary outcome decreased by 2 points.",
        }]},
    )
    assert response.status_code == 200
    study = response.json()["studies"][0]
    claim = study["reported_findings"][0]
    assert claim["quote"] == "The primary outcome decreased by 2 points."
    assert claim["section"] == "Results"


def test_directory_imports_plain_text_papers(tmp_path):
    (tmp_path / "study.txt").write_text(
        "Methods\nPopulation: 12 synthetic adults.\nResults\nThe outcome improved by 2 points.",
        encoding="utf-8",
    )
    study = compare_directory(tmp_path).studies[0]
    assert study.filename == "study.txt"
    assert study.population and study.population.section == "Methods"
    assert study.population.quote == "Population: 12 synthetic adults."
    assert study.reported_findings[0].quote == "The outcome improved by 2 points."
