"""End-to-end API coverage for patient-entered medication lists."""

from fastapi.testclient import TestClient

from medgraph_agent.web.app import create_app


def test_patient_medication_list_survives_app_restart_and_exports_only_that_patient(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDGRAPH_SYMPTOM_DIARY_DB", str(tmp_path / "symptoms.sqlite3"))
    monkeypatch.setenv("MEDGRAPH_MEDICATION_TIMELINE_NOTES", str(tmp_path / "timeline-notes.json"))
    database = tmp_path / "medication-lists.sqlite3"
    app = create_app(medication_lists_path=database)
    with TestClient(app) as client:
        page = client.get("/").text
        assert 'id="currentMedicationListPanel"' in page
        assert "我的当前用药清单" in page and "也不提供用药建议" in page
        assert client.get("/api/symptom-diary/entries", params={"patient_id": "demo-linlan"}).status_code == 200
        first = client.post(
            "/api/medication-lists",
            json={
                "patient_id": "demo-linlan",
                "medication_name": "虚构药甲",
                "single_dose": "半片（12.5 mg）",
                "frequency": "需要时，一天最多两次",
                "start_date": "2026年3月",
            },
        ).json()["record"]
        client.post(
            "/api/medication-lists",
            json={
                "patient_id": "demo-linlan",
                "medication_name": "虚构药乙",
                "single_dose": "3 滴",
                "frequency": "睡前",
                "start_date": "2026-02-01",
            },
        ).json()["record"]
        stopped = client.post(
            "/api/medication-lists",
            json={
                "patient_id": "demo-linlan",
                "medication_name": "虚构药丙",
                "single_dose": "1 粒",
                "frequency": "每日一次",
            },
        ).json()["record"]
        assert client.patch(
            f"/api/medication-lists/{first['id']}",
            json={"patient_id": "demo-linlan", "single_dose": "四分之一片（6.25 mg）"},
        ).status_code == 200
        assert client.post(
            f"/api/medication-lists/{stopped['id']}/discontinue",
            json={"patient_id": "demo-linlan"},
        ).status_code == 200
        client.post(
            "/api/medication-lists",
            json={
                "patient_id": "demo-zhoucen",
                "medication_name": "另一患者药物",
                "single_dose": "1 片",
                "frequency": "每日一次",
            },
        )

    restarted = create_app(medication_lists_path=database)
    with TestClient(restarted) as client:
        records = client.get("/api/medication-lists", params={"patient_id": "demo-linlan"}).json()["records"]
        assert [record["medication_name"] for record in records] == ["虚构药甲", "虚构药乙", "虚构药丙"]
        assert records[0]["single_dose"] == "四分之一片（6.25 mg）"
        assert records[0]["frequency"] == "需要时，一天最多两次"
        assert records[0]["updated_at"]
        assert records[2]["discontinued_at"]
        printed = client.get("/api/medication-lists/print", params={"patient_id": "demo-linlan"}).text
        csv_export = client.get("/api/medication-lists/export.csv", params={"patient_id": "demo-linlan"}).content.decode("utf-8-sig")
        assert "当前使用" in printed and "已停用" in printed and "请与医生核对" in printed
        assert "另一患者药物" not in printed and "另一患者药物" not in csv_export
        assert "四分之一片（6.25 mg）" in csv_export
