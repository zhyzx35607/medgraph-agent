"""High-signal mapping and source-link checks for the patient trend workbench."""

import csv
import io

from fastapi.testclient import TestClient

from medgraph_agent.web.app import app


def test_fictional_patient_trends_keep_units_gaps_qualitative_rows_and_sources():
    client = TestClient(app)
    assert "labResultTrendPanel" in client.get("/").text
    patient = client.get("/api/lab-result-trends/patients").json()["patients"][0]
    assert patient["patient_id"] == "demo-linlan"
    assert "虚构" in patient["name"]

    results = client.get("/api/lab-result-trends", params={"patient_id": patient["patient_id"]}).json()
    hemoglobin = [row for row in results["records"] if row["analyte"] == "血红蛋白"]
    by_unit = {unit: [row for row in hemoglobin if row["unit"] == unit] for unit in {row["unit"] for row in hemoglobin}}
    assert set(by_unit) == {"g/dL", "g/L"}
    assert [row["value"] for row in by_unit["g/dL"]] == [13.8, 13.2, None]
    assert by_unit["g/dL"][0]["reference_display"] != by_unit["g/dL"][1]["reference_display"]
    assert by_unit["g/dL"][2]["result_kind"] == "missing"

    source = client.get(by_unit["g/dL"][1]["source_url"])
    assert source.status_code == 200
    assert "HGB-003" in source.text and "2025-05-25" in source.text

    urine = client.get(
        "/api/lab-result-trends",
        params={"patient_id": patient["patient_id"], "analyte": "尿蛋白"},
    ).json()["records"]
    assert [(row["result_kind"], row["result_text"]) for row in urine] == [
        ("numeric", "0.10"),
        ("qualitative", "微量"),
        ("missing", "—"),
        ("numeric", "0.08"),
        ("qualitative", "阴性"),
    ]
    exported = client.get(
        "/api/lab-result-trends/export",
        params={"patient_id": patient["patient_id"], "analyte": "尿蛋白"},
    )
    rows = list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert list(rows[0]) == ["采样日期", "检验指标", "检验结果", "单位", "检验机构", "参考范围", "来源报告", "来源记录"]
    assert [row["检验结果"] for row in rows] == ["0.10", "微量", "", "0.08", "阴性"]
    assert rows[0]["参考范围"] != rows[3]["参考范围"]


def test_visit_summary_and_medication_patient_records_remain_readable():
    client = TestClient(app)
    fixture = client.get("/api/visit-summary/sample").json()["records"]
    summary = client.post(
        "/api/visit-summary",
        json={
            "records": fixture,
            "start_date": "2024-10-10",
            "end_date": "2024-10-13",
        },
    )
    assert summary.status_code == 200
    assert summary.json()["packet"]["sources"]
    assert client.get("/api/medication-timeline", params={"patient_id": "demo-linlan"}).json()["records"]
