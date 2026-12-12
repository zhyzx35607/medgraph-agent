"""用药清单 Web 接口的端到端功能验证。"""

import pytest
from fastapi.testclient import TestClient

from medgraph_agent.medication_list.core import MedicationListStore
from medgraph_agent.web.app import create_app


def test_medication_list_persists_edits_deactivates_and_prints_user_entries(tmp_path):
    database = tmp_path / "medication-list.sqlite3"
    app = create_app(medication_list_path=database)
    patient_id = "demo-linlan"

    with TestClient(app) as client:
        created = client.post(
            "/api/medication-list",
            json={
                "patient_id": patient_id,
                "medication_name": "二甲双胍",
                "dose": "500 毫克",
                "frequency": "每日两次",
                "start_date": "2024-10-01",
                "notes": "早餐和晚餐后",
            },
        )
        assert created.status_code == 200
        entry = created.json()["entry"]
        assert entry["start_date"] == "2024-10-01"

        historical = client.post(
            "/api/medication-list",
            json={
                "patient_id": patient_id,
                "medication_name": "氨氯地平",
                "dose": "5 毫克",
                "frequency": "每日一次",
                "start_date": "2023-05-02",
                "end_date": "2024-09-20",
                "active": False,
                "notes": "历史记录备注",
            },
        )
        assert historical.status_code == 200
        historical_entry = historical.json()["entry"]
        assert historical_entry["active"] is False

        saved = client.get("/api/medication-list", params={"patient_id": patient_id})
        assert saved.status_code == 200
        assert saved.json()["entries"] == [entry, historical_entry]

        current_only = client.get(
            "/api/medication-list",
            params={"patient_id": patient_id, "active_only": "true"},
        )
        assert current_only.status_code == 200
        assert current_only.json()["entries"] == [entry]

        edited = client.patch(
            f"/api/medication-list/entries/{entry['id']}",
            params={"patient_id": patient_id},
            json={"dose": "850 毫克", "start_date": "2024-10-02", "notes": "早餐和晚餐后，已核对包装"},
        )
        assert edited.status_code == 200
        updated = edited.json()["entry"]
        assert updated["dose"] == "850 毫克"
        assert updated["start_date"] == "2024-10-02"
        assert updated["notes"] == "早餐和晚餐后，已核对包装"
        assert updated["updated_at"] >= entry["updated_at"]

        printed = client.get("/api/medication-list/print", params={"patient_id": patient_id})
        assert printed.status_code == 200
        assert "@media print" in printed.text
        assert "以下为用户自行录入的信息，供就诊时核对。" in printed.text
        assert "信息更新时间" in printed.text
        assert "清单生成日期" in printed.text
        assert "当前用药" in printed.text
        assert "历史用药" in printed.text
        assert "二甲双胍" in printed.text
        assert "850 毫克" in printed.text
        assert "每日两次" in printed.text
        assert "2024-10-02" in printed.text
        assert "早餐和晚餐后，已核对包装" in printed.text
        assert "氨氯地平" in printed.text
        assert "2023-05-02" in printed.text
        assert "2024-09-20" in printed.text
        assert "历史记录备注" in printed.text
        assert "建议服用" not in printed.text
        assert "请调整剂量" not in printed.text

        deactivated = client.post(
            f"/api/medication-list/entries/{entry['id']}/deactivate",
            params={"patient_id": patient_id},
        )
        assert deactivated.status_code == 200
        assert deactivated.json()["entry"]["active"] is False
        assert deactivated.json()["entry"]["end_date"]

    reopened_app = create_app(medication_list_path=database)
    with TestClient(reopened_app) as reopened_client:
        reopened = reopened_client.get(
            "/api/medication-list", params={"patient_id": patient_id}
        )
        assert reopened.status_code == 200
        entries = reopened.json()["entries"]
        assert len(entries) == 2
        assert all(entry["active"] is False for entry in entries)
        assert {entry["medication_name"] for entry in entries} == {"二甲双胍", "氨氯地平"}

        active_only = reopened_client.get(
            "/api/medication-list",
            params={"patient_id": patient_id, "active_only": "true"},
        )
        assert active_only.status_code == 200
        assert active_only.json()["entries"] == []

        printed = reopened_client.get(
            "/api/medication-list/print", params={"patient_id": patient_id}
        )
        assert printed.status_code == 200
        assert "二甲双胍" in printed.text
        assert "氨氯地平" in printed.text


def test_medication_list_delete_is_patient_scoped(tmp_path):
    app = create_app(medication_list_path=tmp_path / "medication-list.sqlite3")
    patient_id = "demo-linlan"
    other_patient_id = next(
        patient["patient_id"]
        for patient in app.state.medication_patients
        if patient["patient_id"] != patient_id
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/medication-list",
            json={
                "patient_id": patient_id,
                "medication_name": "虚构测试药品",
                "dose": "每次 1 片",
                "frequency": "晚间",
            },
        )
        assert created.status_code == 200
        entry_id = created.json()["entry"]["id"]

        wrong_patient_delete = client.delete(
            f"/api/medication-list/entries/{entry_id}",
            params={"patient_id": other_patient_id},
        )
        assert wrong_patient_delete.status_code == 404
        assert client.get(
            "/api/medication-list", params={"patient_id": patient_id}
        ).json()["entries"]

        deleted = client.delete(
            f"/api/medication-list/entries/{entry_id}",
            params={"patient_id": patient_id},
        )
        assert deleted.status_code == 200
        assert deleted.json()["entry"]["medication_name"] == "虚构测试药品"
        assert client.get(
            "/api/medication-list", params={"patient_id": patient_id}
        ).json()["entries"] == []


def test_medication_list_store_rejects_non_boolean_active(tmp_path):
    store = MedicationListStore(tmp_path / "medication-list.sqlite3")

    with pytest.raises(TypeError, match="active must be a boolean"):
        store.create_entry(
            patient_id="demo-linlan",
            medication_name="虚构测试药品",
            dose="每次 1 片",
            frequency="每日一次",
            active="false",
        )
