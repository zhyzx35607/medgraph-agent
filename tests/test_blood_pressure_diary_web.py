"""家庭血压日记的精简 Web 端到端验收。"""

from fastapi.testclient import TestClient

from medgraph_agent.web.app import create_app


def test_blood_pressure_diary_trends_export_and_patient_scoped_persistence(tmp_path):
    database = tmp_path / "blood-pressure.sqlite3"
    patient_id = "demo-linlan"

    with TestClient(create_app(blood_pressure_diary_path=database)) as client:
        def add(patient, recorded_at, systolic, diastolic, pulse, notes):
            response = client.post(
                "/api/blood-pressure/entries",
                json={
                    "patient_id": patient,
                    "recorded_at": recorded_at,
                    "systolic": systolic,
                    "diastolic": diastolic,
                    "pulse": pulse,
                    "notes": notes,
                },
            )
            assert response.status_code == 200, response.text
            return response.json()["entry"]

        before_range = add(patient_id, "2026-03-31T20:00:00Z", 118, 78, 64, "范围外")
        morning = add(patient_id, "2026-04-01T07:10:00Z", 120, 80, 65, "晨间测量")
        evening = add(patient_id, "2026-04-01T19:20:00Z", 140, 90, 75, "待修订备注")
        third_day = add(patient_id, "2026-04-03T08:15:00Z", 126, 82, 68, "第三日记录")
        after_range = add(patient_id, "2026-04-04T08:15:00Z", 124, 80, 66, "范围外")
        other_patient = add("demo-zhoucen", "2026-04-02T08:00:00Z", 110, 70, 60, "另一位虚构患者")

        edited = client.patch(
            f"/api/blood-pressure/entries/{evening['id']}",
            params={"patient_id": patient_id},
            json={"systolic": 142, "diastolic": 92, "pulse": 76, "notes": "晚间备注（修订）"},
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["entry"]["notes"] == "晚间备注（修订）"

        query = {
            "patient_id": patient_id,
            "start_date": "2026-04-01",
            "end_date": "2026-04-03",
        }
        listed = client.get("/api/blood-pressure/entries", params=query)
        assert listed.status_code == 200
        assert {entry["id"] for entry in listed.json()["entries"]} == {
            morning["id"], evening["id"], third_day["id"]
        }
        assert client.get(
            f"/api/blood-pressure/entries/{other_patient['id']}",
            params={"patient_id": patient_id},
        ).status_code == 404

        trend_response = client.get("/api/blood-pressure", params=query)
        assert trend_response.status_code == 200
        summary = trend_response.json()["daily_summary"]
        assert [day["date"] for day in summary] == [
            "2026-04-01", "2026-04-02", "2026-04-03"
        ]
        assert [day["count"] for day in summary] == [2, 0, 1]
        assert [day["systolic_mean"] for day in summary] == [131.0, None, 126.0]
        assert [day["diastolic_mean"] for day in summary] == [86.0, None, 82.0]
        assert [day["pulse_mean"] for day in summary] == [70.5, None, 68.0]
        assert summary[1]["readings"] == []

        printed = client.get("/api/blood-pressure/print", params=query)
        assert printed.status_code == 200
        assert "@media print" in printed.text
        assert "2026-04-02" in printed.text and "无测量记录" in printed.text
        assert "mmHg" in printed.text and "次/分" in printed.text
        assert "2026-04-01T19:20:00+00:00" in printed.text
        assert "晚间备注（修订）" in printed.text
        assert "2026-04-04" not in printed.text
        assert "另一位虚构患者" not in printed.text
        assert "不提供诊断或用药建议" in printed.text

        exported = client.get("/api/blood-pressure/export.csv", params=query)
        assert exported.status_code == 200
        csv_text = exported.content.decode("utf-8")
        assert "收缩压（mmHg）" in csv_text and "脉搏（次/分）" in csv_text
        assert "2026-04-02,,,,,,0,,," in csv_text
        assert "晚间备注（修订）" in csv_text
        assert "2026-04-04" not in csv_text
        assert "另一位虚构患者" not in csv_text

        assert client.delete(
            f"/api/blood-pressure/entries/{after_range['id']}",
            params={"patient_id": patient_id},
        ).status_code == 204
        assert client.delete(
            f"/api/blood-pressure/entries/{other_patient['id']}",
            params={"patient_id": patient_id},
        ).status_code == 404

    with TestClient(create_app(blood_pressure_diary_path=database)) as reopened_client:
        reopened = reopened_client.get(
            "/api/blood-pressure/entries", params={"patient_id": patient_id}
        )
        assert reopened.status_code == 200
        entries = reopened.json()["entries"]
        assert {entry["id"] for entry in entries} == {
            before_range["id"], morning["id"], evening["id"], third_day["id"]
        }
        assert next(entry for entry in entries if entry["id"] == evening["id"])["notes"] == "晚间备注（修订）"
        other_entries = reopened_client.get(
            "/api/blood-pressure/entries", params={"patient_id": "demo-zhoucen"}
        ).json()["entries"]
        assert [entry["id"] for entry in other_entries] == [other_patient["id"]]
