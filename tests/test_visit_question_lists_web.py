"""Exercise the complete visit-question workflow with fictional records."""

from fastapi.testclient import TestClient

from medgraph_agent.visit_question_lists import VisitQuestionListStore
from medgraph_agent.web.app import app


def test_visit_question_list_keeps_lab_source_answers_order_and_printable_export(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        app.state,
        "visit_question_lists",
        VisitQuestionListStore(tmp_path / "visit-questions.json"),
    )
    client = TestClient(app)
    patient_id = "demo-linlan"
    records = client.get(
        "/api/lab-result-trends", params={"patient_id": patient_id}
    ).json()["records"]
    source_record = next(row for row in records if row["source_row"] == "HGB-003")
    source_detail = client.get(source_record["source_url"])
    assert source_detail.status_code == 200
    assert "完全虚构" in source_detail.text and "HGB-003" in source_detail.text

    created = client.post(
        "/api/visit-question-lists",
        json={"patient_id": patient_id, "visit_date": "2026-12-12", "topic": "复查准备"},
    )
    assert created.status_code == 200
    list_id = created.json()["list"]["id"]
    first = client.post(
        f"/api/visit-question-lists/{list_id}/questions",
        json={
            "patient_id": patient_id,
            "text": "这次血红蛋白结果与上次记录相比需要注意什么？",
            "source_record_id": source_record["record_id"],
        },
    )
    second = client.post(
        f"/api/visit-question-lists/{list_id}/questions",
        json={"patient_id": patient_id, "text": "下次复查前需要准备哪些资料？"},
    )
    assert first.status_code == second.status_code == 200
    first_item = first.json()["list"]["questions"][0]
    second_item = second.json()["list"]["questions"][1]
    assert first_item["source"]["record_id"] == source_record["record_id"]
    assert first_item["source"]["label"] == "2025-05-25 · 血红蛋白"

    ordered = client.put(
        f"/api/visit-question-lists/{list_id}/order",
        params={"patient_id": patient_id},
        json={"question_ids": [second_item["id"], first_item["id"]]},
    )
    assert ordered.status_code == 200
    edited = client.patch(
        f"/api/visit-question-lists/{list_id}/questions/{first_item['id']}",
        params={"patient_id": patient_id},
        json={
            "answer": "本人记录：医生建议结合复查结果再讨论。",
            "important": True,
            "communicated": True,
        },
    )
    assert edited.status_code == 200

    other_list = client.post(
        "/api/visit-question-lists",
        json={"patient_id": patient_id, "visit_date": "2026-12-20", "topic": "未选中的清单"},
    )
    other_list_id = other_list.json()["list"]["id"]
    unselected = client.post(
        f"/api/visit-question-lists/{other_list_id}/questions",
        json={"patient_id": patient_id, "text": "不应出现在当前提问单的导出中"},
    )
    assert unselected.status_code == 200

    saved = client.get(
        f"/api/visit-question-lists/{list_id}", params={"patient_id": patient_id}
    ).json()["list"]
    assert [item["id"] for item in saved["questions"]] == [second_item["id"], first_item["id"]]
    saved_question = saved["questions"][1]
    assert saved_question["source"]["url"] == first_item["source"]["url"]
    assert saved_question["important"] is True and saved_question["communicated"] is True
    assert saved_question["answer"].startswith("本人记录：")

    printed = client.get(
        f"/api/visit-question-lists/{list_id}/print", params={"patient_id": patient_id}
    )
    downloaded = client.get(
        f"/api/visit-question-lists/{list_id}/download", params={"patient_id": patient_id}
    )
    assert printed.status_code == downloaded.status_code == 200
    assert "window.print()" in printed.text
    assert "attachment; filename=\"visit-questions.html\"" in downloaded.headers["content-disposition"]
    assert "本人记录：医生建议结合复查结果再讨论。" in downloaded.text
    assert "已沟通" in downloaded.text and "重要" in downloaded.text
    assert "HGB-003" in downloaded.text and "打开来源原文" in downloaded.text
    for export in (printed.text, downloaded.text):
        assert "HGB-003" in export
        assert "不应出现在当前提问单的导出中" not in export
        assert all(
            record_id not in export
            for record_id in ("HGB-001", "HGB-002", "UP-001", "UP-002", "HGB-004", "UP-004", "UP-005")
        )
