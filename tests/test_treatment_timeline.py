"""Exercise the documented treatment timeline through the CLI and workbench."""

import csv
from io import StringIO
from pathlib import Path

from fastapi.testclient import TestClient

from medgraph_agent.cli import main as cli_main
from medgraph_agent.web.app import app

SAMPLE = Path(__file__).resolve().parents[1] / "docs" / "sample-treatment-note.txt"


def test_documented_cli_exports_chronology_and_verbatim_sources(tmp_path, capsys):
    csv_path = tmp_path / "timeline.csv"
    assert cli_main(["timeline", str(SAMPLE), "--format", "csv", "--output", str(csv_path)]) == 0
    with csv_path.open(encoding="utf-8", newline="") as exported:
        rows = list(csv.DictReader(exported))

    assert [row["date"] for row in rows] == ["2023-12", "2024-01-02", "2024-02-16", "2024-03-10", "Unknown"]
    aspirin, therapy, stopped, improved, undated = rows
    assert "aspirin" in aspirin["treatment"].lower()
    assert "started physical therapy" in therapy["treatment"]
    assert "stopped aspirin" in stopped["treatment"]
    assert improved["treatment"] == ""
    assert '"mild, intermittent | grade 1"' in improved["outcome"]
    assert "received physical therapy" in undated["treatment"]

    lines = SAMPLE.read_text(encoding="utf-8").splitlines()
    for row, line_number in zip(rows, [7, 5, 5, 2, 3]):
        assert row["source_reference"].startswith(SAMPLE.name)
        assert row["source_reference"].endswith(f"line {line_number}")
        assert row["source_quote"] and row["source_quote"] in lines[line_number - 1]
    assert [row["source_quote"] for row in (aspirin, improved, undated)] == [lines[6], lines[1], lines[2]]
    assert "started physical therapy" in therapy["source_quote"]
    assert "stopped aspirin" in stopped["source_quote"]
    assert "Follow-up" in improved["source_reference"]

    assert cli_main(["timeline", str(SAMPLE)]) == 0
    table = capsys.readouterr().out.splitlines()
    assert len(table) == 2 + len(rows)
    for line, row in zip(table[2:], rows):
        assert line.startswith(f"| {row['date']} |")
        assert row["source_quote"].replace("|", r"\|") in line


def test_workbench_returns_source_linked_events_and_matching_downloads():
    quote = "On 2024-04-01, started aspirin and chest pain improved."
    response = TestClient(app).post(
        "/api/treatment-timeline", json={"text": quote, "source": "Clinical course"}
    )

    assert response.status_code == 200
    result = response.json()
    event, = result["events"]
    assert event["source_quote"] == quote
    assert event["source_reference"].startswith("Clinical course")
    assert "chest pain improved" in event["outcome"]
    assert event == next(csv.DictReader(StringIO(result["csv"])))
    assert quote in result["markdown"]
