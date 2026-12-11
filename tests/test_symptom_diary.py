"""症状日记的精简 API 功能回归。"""

from fastapi.testclient import TestClient

from medgraph_agent.symptom_diary import SymptomDiary
from medgraph_agent.web.app import app


def test_diary_filters_edits_and_exports_patient_reported_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(app.state, "symptom_diary", SymptomDiary(tmp_path / "diary.sqlite3"))
    with TestClient(app) as client:
        def add(patient_id, symptom, date, severity, notes, time="08:30"):
            response = client.post("/api/symptom-diary/entries", json={
                "patient_id": patient_id,
                "symptom": symptom,
                "occurred_at": f"2026-04-{date:02d}T{time}:00Z",
                "severity": severity,
                "duration_minutes": 20,
                "notes": notes,
            })
            assert response.status_code == 200
            return response.json()["entry"]

        first = add("demo-linlan", "头痛", 1, 3, "上午轻微头痛。<script>alert(1)</script>")
        repeat = add("demo-linlan", "头痛", 1, 5, "晚上再次发作。", "20:30")
        other_symptom = add("demo-linlan", "眩晕", 2, 4, "起身时短暂发晕。")
        other_patient = add("demo-zhoucen", "头痛", 1, 9, "另一位虚构患者。")

        edit = client.patch(
            f"/api/symptom-diary/entries/{repeat['id']}?patient_id=demo-linlan",
            json={"severity": 6, "notes": "晚上再次发作，修正为六分。"},
        )
        assert edit.status_code == 200
        query = "patient_id=demo-linlan&start_date=2026-04-01&end_date=2026-04-02&symptom=%E5%A4%B4%E7%97%9B"
        result = client.get(f"/api/symptom-diary/entries?{query}")
        assert result.status_code == 200
        payload = result.json()
        assert {row["id"] for row in payload["entries"]} == {first["id"], repeat["id"]}
        assert other_symptom["id"] not in {row["id"] for row in payload["entries"]}
        assert other_patient["id"] not in {row["id"] for row in payload["entries"]}
        trend = next(item for item in payload["trends"] if item["symptom"] == "头痛")
        assert [(point["entry_id"], point["severity"]) for point in trend["points"]] == [
            (first["id"], 3), (repeat["id"], 6),
        ]

        csv = client.get(f"/api/symptom-diary/export?{query}&format=csv")
        assert csv.status_code == 200 and csv.content.startswith(b"\xef\xbb\xbf")
        csv_text = csv.content.decode("utf-8-sig")
        assert "用户自述" in csv_text and "晚上再次发作，修正为六分。" in csv_text
        assert "另一位虚构患者" not in csv_text
        printable = client.get(f"/api/symptom-diary/export?{query}&format=html")
        assert printable.status_code == 200
        assert "@media print" in printable.text and "上午轻微头痛。" in printable.text

        visit_page = client.get(f"/api/symptom-diary/export?{query}&format=visit")
        assert visit_page.status_code == 200
        visit_html = visit_page.text
        assert "症状日记就诊携带页" in visit_html and "@media print" in visit_html
        assert "按症状日记记录整理" in visit_html
        assert "上午轻微头痛。" in visit_html and "晚上再次发作，修正为六分。" in visit_html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in visit_html
        assert "<script>alert(1)</script>" not in visit_html
        assert "起身时短暂发晕。" not in visit_html and "另一位虚构患者。" not in visit_html
        assert "不构成诊断结论" in visit_html
