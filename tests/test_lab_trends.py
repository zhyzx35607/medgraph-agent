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
    assert 'lang="zh-CN"' in report
    assert "范围状态" in report and "低于参考范围" in report


def test_group_trends_separates_units_and_calculates_changes_independently(tmp_path):
    path = tmp_path / "labs.json"
    path.write_text(json.dumps({"results": [
        {
            "date": "2025-03-01", "analyte": "Hemoglobin", "value": 12,
            "unit": "g/dL", "reference_low": 11.5, "reference_high": 15,
        },
        {
            "date": "2025-02-01", "analyte": "Hemoglobin", "value": 130,
            "unit": "g/L", "reference_low": 120, "reference_high": 160,
        },
        {
            "date": "2025-01-01", "analyte": "Hemoglobin", "value": 14,
            "unit": "g/dL", "reference_low": 12, "reference_high": 16,
        },
    ]}), encoding="utf-8")

    trends = group_trends(load_results(path))

    assert set(trends) == {"Hemoglobin（g/dL）", "Hemoglobin（g/L）"}
    per_dl = trends["Hemoglobin（g/dL）"]
    assert [point.date for point in per_dl] == ["2025-01-01", "2025-03-01"]
    assert [(point.reference_low, point.reference_high) for point in per_dl] == [
        (12, 16), (11.5, 15)
    ]
    assert [point.change for point in per_dl] == [None, -2]
    per_liter = trends["Hemoglobin（g/L）"]
    assert [(point.date, point.change, point.reference_low, point.reference_high) for point in per_liter] == [
        ("2025-02-01", None, 120, 160)
    ]


def test_empty_report_is_localized():
    report = render_report([])

    assert 'lang="zh-CN"' in report
    assert "未找到带日期的检验结果。" in report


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


def test_cli_help_is_simplified_chinese(capsys):
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    assert exc_info.value.code == 0
    output = capsys.readouterr().out
    assert "用法：" in output
    assert "选项：" in output
    assert "CSV 或 JSON 格式的检验结果文件" in output
    assert "显示此帮助信息并退出" in output
    assert not any(
        title in output
        for title in ("usage:", "positional arguments:", "optional arguments:", "options:")
    )


def test_cli_exports_selectable_printable_discussion_sheet(tmp_path):
    output = tmp_path / "report.html"

    assert main([
        "--input", str(SAMPLE), "--export", str(output), "--analyte", "Ferritin",
        "--question", "Should we discuss the change?",
    ]) == 0
    report = output.read_text(encoding="utf-8")
    assert "Should we discuss the change?" in report
    assert "打印讨论清单" in report
    assert "本清单不提供诊断。" in report
    assert 'data-analyte="Ferritin"' in report
    assert "变化 -10 ng/mL" in report
    assert "参考范围 15–150" in report
