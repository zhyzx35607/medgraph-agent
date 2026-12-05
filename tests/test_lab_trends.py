import json
from pathlib import Path

import pytest

from medgraph_agent.lab_trends.cli import main
from medgraph_agent.lab_trends.core import group_trends, load_results
from medgraph_agent.lab_trends.render import render_report

SAMPLE = Path(__file__).parents[1] / "examples/lab_trends/sample-labs.csv"


def test_csv_trend_keeps_missing_gap_and_change_markers():
    results = load_results(SAMPLE)
    hemoglobin = group_trends(results)["Hemoglobin"]

    assert [point.value for point in hemoglobin] == [13.8, 13.4, None, 12.2]
    assert hemoglobin[-1].change == pytest.approx(-1.2)
    assert hemoglobin[0].result.source_row == "HGB-001"

    report = render_report(results)
    assert 'class="reference-band"' in report
    assert 'class="missing-mark"' in report
    assert "HGB-001" in report and "FER-004" in report
    assert "https://example.org/records/labs#hemoglobin-2025-01-10" in report


def test_structured_json_import_preserves_reference_range_and_source(tmp_path):
    path = tmp_path / "labs.json"
    path.write_text(json.dumps({"results": [{
        "date": "2025-03-01", "analyte": "Sodium", "value": 140,
        "unit": "mmol/L", "reference_range": {"low": 135, "high": 145},
        "source": "https://example.org/lab/1", "source_row": "Na-1",
    }]}), encoding="utf-8")

    result = load_results(path)[0]
    assert (result.reference_low, result.reference_high, result.status) == (135, 145, "in_range")
    assert result.source_row == "Na-1"


def test_import_rejects_non_finite_result_values(tmp_path):
    path = tmp_path / "labs.json"
    path.write_text(json.dumps([{
        "date": "2025-03-01", "analyte": "Sodium", "value": "NaN",
        "unit": "mmol/L", "reference_low": 135, "reference_high": 145,
    }]), encoding="utf-8")

    with pytest.raises(ValueError, match="must be finite"):
        load_results(path)


def test_cli_exports_selectable_printable_discussion_sheet(tmp_path):
    output = tmp_path / "report.html"

    assert main([
        "--input", str(SAMPLE), "--export", str(output), "--analyte", "Ferritin",
        "--question", "Should we discuss the change?",
    ]) == 0
    report = output.read_text(encoding="utf-8")
    assert "Should we discuss the change?" in report
    assert "Print discussion sheet" in report
    assert "This sheet does not provide a diagnosis." in report
    assert 'data-analyte="Ferritin"' in report
    assert "Change -10 ng/mL" in report
    assert "Reference 15–150" in report
