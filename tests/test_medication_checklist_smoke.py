"""服药清单的真实 API、持久化与打印冒烟。"""

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from medgraph_agent.medication_checklist import MedicationChecklistStore
from medgraph_agent.web.app import app


def test_patient_checklist_persists_prints_seven_days_and_corrects_status(tmp_path, monkeypatch):
    database = tmp_path / "medication-checklist.sqlite3"
    monkeypatch.setattr(app.state, "medication_checklist", MedicationChecklistStore(database))
    end_date = datetime.now().astimezone().date()
    start_date = end_date - timedelta(days=6)
    prior_date = end_date - timedelta(days=1)

    with TestClient(app) as client:
        homepage = client.get("/")
        assert homepage.status_code == 200
        assert 'id="medicationChecklistPanel"' in homepage.text
        assert 'id="printChecklistBtn"' in homepage.text

        sources_response = client.get(
            "/api/medication-checklist/sources", params={"patient_id": "demo-linlan"}
        )
        assert sources_response.status_code == 200
        source = sources_response.json()["sources"][0]
        plan_response = client.post(
            "/api/medication-checklist/plans",
            json={
                "patient_id": "demo-linlan",
                "medication_name": "虚构药甲",
                "dose_text": "半片（按医嘱原文填写）",
                "daily_times": ["08:00", "20:00"],
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "source_id": source["id"],
            },
        )
        assert plan_response.status_code == 200
        plan = plan_response.json()["plan"]
        assert plan["source_id"] == source["id"]
        assert plan["source_label"] == source["label"]

        morning = client.post(
            "/api/medication-checklist/records",
            json={
                "patient_id": "demo-linlan",
                "plan_id": plan["id"],
                "scheduled_date": end_date.isoformat(),
                "scheduled_time": "08:00",
                "status": "taken",
                "taken_at": f"{end_date.isoformat()}T08:12:00+08:00",
                "notes": "早餐后记录。",
            },
        )
        skipped = client.post(
            "/api/medication-checklist/records",
            json={
                "patient_id": "demo-linlan",
                "plan_id": plan["id"],
                "scheduled_date": end_date.isoformat(),
                "scheduled_time": "20:00",
                "status": "skipped",
                "notes": "用户标记为跳过。",
            },
        )
        assert morning.status_code == skipped.status_code == 200
        assert morning.json()["item"]["status"] == "taken"
        assert skipped.json()["item"]["status"] == "skipped"

        # Re-open the same SQLite file, as a server restart would, then read through the API.
        app.state.medication_checklist = MedicationChecklistStore(database)
        day = client.get(
            "/api/medication-checklist",
            params={"patient_id": "demo-linlan", "on_date": end_date.isoformat()},
        )
        assert day.status_code == 200
        items = {item["scheduled_time"]: item for item in day.json()["items"]}
        assert items["08:00"]["status"] == "taken"
        assert items["08:00"]["taken_at"] == f"{end_date.isoformat()}T08:12:00+08:00"
        assert items["20:00"]["status"] == "skipped"
        assert items["20:00"]["notes"] == "用户标记为跳过。"
        previous_day = client.get(
            "/api/medication-checklist",
            params={"patient_id": "demo-linlan", "on_date": prior_date.isoformat()},
        )
        assert previous_day.status_code == 200
        assert {item["status"] for item in previous_day.json()["items"]} == {"unrecorded"}

        before_correction = client.get(
            "/api/medication-checklist/print",
            params={"patient_id": "demo-linlan", "end_date": end_date.isoformat()},
        )
        assert before_correction.status_code == 200
        assert "请以医嘱为准" in before_correction.text
        assert f"{start_date.isoformat()} 至 {end_date.isoformat()}" in before_correction.text
        for offset in range(7):
            assert (start_date + timedelta(days=offset)).isoformat() in before_correction.text
        assert "半片（按医嘱原文填写）" in before_correction.text
        assert source["label"] in before_correction.text
        assert "已服" in before_correction.text and "跳过" in before_correction.text
        assert "未记录" in before_correction.text
        assert "不代表未服药" in before_correction.text
        assert "漏服" not in before_correction.text

        correction = client.post(
            "/api/medication-checklist/records",
            json={
                "patient_id": "demo-linlan",
                "plan_id": plan["id"],
                "scheduled_date": end_date.isoformat(),
                "scheduled_time": "20:00",
                "status": "taken",
                "taken_at": f"{end_date.isoformat()}T20:35:00+08:00",
                "notes": "更正：确认已服。",
            },
        )
        assert correction.status_code == 200
        assert correction.json()["item"]["status"] == "taken"

        after_correction = client.get(
            "/api/medication-checklist/print",
            params={"patient_id": "demo-linlan", "end_date": end_date.isoformat()},
        )
        assert after_correction.status_code == 200
        assert "更正：确认已服。" in after_correction.text
        assert f"{end_date.isoformat()}T20:35:00+08:00" in after_correction.text
