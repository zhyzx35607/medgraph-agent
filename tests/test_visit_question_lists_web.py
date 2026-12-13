"""Exercise the complete visit-question workflow with fictional records."""

from fastapi.testclient import TestClient

from medgraph_agent.visit_question_lists import VisitQuestionListStore
from medgraph_agent.web.app import app, create_app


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
    assert first_item["carried"] is False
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
            "carried": True,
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
    assert saved_question["carried"] is True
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


def test_appointment_questions_edit_delete_topic_sort_patient_scope_and_reopen(tmp_path):
    database = tmp_path / "appointment-questions.json"
    application = create_app(visit_question_lists_path=database)
    patient_id = "demo-linlan"
    other_patient_id = next(
        patient["patient_id"]
        for patient in application.state.medication_patients
        if patient["patient_id"] != patient_id
    )

    with TestClient(application) as client:
        created = client.post(
            "/api/visit-question-lists",
            json={"patient_id": patient_id, "visit_date": "2026-12-12", "topic": "复诊准备"},
        )
        assert created.status_code == 200
        list_id = created.json()["list"]["id"]

        later_topic = client.post(
            f"/api/visit-question-lists/{list_id}/questions",
            json={
                "patient_id": patient_id,
                "text": "待修改的问题",
                "topic": "乙主题",
            },
        )
        first_topic = client.post(
            f"/api/visit-question-lists/{list_id}/questions",
            json={"patient_id": patient_id, "text": "甲主题问题", "topic": "甲主题"},
        )
        removable = client.post(
            f"/api/visit-question-lists/{list_id}/questions",
            json={"patient_id": patient_id, "text": "应删除的问题", "topic": "丙主题"},
        )
        assert later_topic.status_code == first_topic.status_code == removable.status_code == 200
        later_id = later_topic.json()["list"]["questions"][0]["id"]
        first_id = first_topic.json()["list"]["questions"][1]["id"]
        removable_id = removable.json()["list"]["questions"][2]["id"]

        edited = client.patch(
            f"/api/visit-question-lists/{list_id}/questions/{later_id}",
            params={"patient_id": patient_id},
            json={
                "text": "修改后的乙主题问题",
                "topic": "乙主题",
                "communicated": True,
                "carried": True,
            },
        )
        assert edited.status_code == 200
        assert edited.json()["list"]["questions"][0]["text"] == "修改后的乙主题问题"

        deleted = client.delete(
            f"/api/visit-question-lists/{list_id}/questions/{removable_id}",
            params={"patient_id": patient_id},
        )
        assert deleted.status_code == 200
        assert all(
            question["id"] != removable_id
            for question in deleted.json()["list"]["questions"]
        )
        assert client.get(
            f"/api/visit-question-lists/{list_id}", params={"patient_id": other_patient_id}
        ).status_code == 404

        printed = client.get(
            f"/api/visit-question-lists/{list_id}/print", params={"patient_id": patient_id}
        )
        assert printed.status_code == 200
        html = printed.text
        first_heading = '<h2 class="topic">乙主题</h2>'
        second_heading = '<h2 class="topic">甲主题</h2>'
        assert html.index(first_heading) < html.index("修改后的乙主题问题") < html.index(second_heading)
        assert html.index(second_heading) < html.index("甲主题问题")
        assert "已沟通" in html and "待沟通" in html
        assert "待修改的问题" not in html and "应删除的问题" not in html
        assert "window.print()" in html and "@media print" in html

    with TestClient(create_app(visit_question_lists_path=database)) as reopened_client:
        reopened = reopened_client.get(
            f"/api/visit-question-lists/{list_id}", params={"patient_id": patient_id}
        )
        assert reopened.status_code == 200
        questions = reopened.json()["list"]["questions"]
        assert [question["id"] for question in questions] == [later_id, first_id]
        saved = next(question for question in questions if question["id"] == later_id)
        assert saved["text"] == "修改后的乙主题问题"
        assert (
            saved["topic"] == "乙主题"
            and saved["communicated"] is True
            and saved["carried"] is True
        )


def test_long_list_topic_can_be_used_and_edited_as_question_topic(tmp_path):
    patient_id = "demo-linlan"
    long_topic = "复诊" + "甲" * 198
    client = TestClient(create_app(visit_question_lists_path=tmp_path / "long-topics.json"))

    created = client.post(
        "/api/visit-question-lists",
        json={"patient_id": patient_id, "topic": long_topic},
    )
    assert created.status_code == 200
    list_id = created.json()["list"]["id"]

    added = client.post(
        f"/api/visit-question-lists/{list_id}/questions",
        json={"patient_id": patient_id, "text": "检查前需要准备什么？"},
    )
    assert added.status_code == 200
    question = added.json()["list"]["questions"][0]
    assert question["topic"] == long_topic

    edited_topic = "检查结果" + "乙" * 196
    edited = client.patch(
        f"/api/visit-question-lists/{list_id}/questions/{question['id']}",
        params={"patient_id": patient_id},
        json={"topic": edited_topic},
    )
    assert edited.status_code == 200
    assert edited.json()["list"]["questions"][0]["topic"] == edited_topic


def test_appointment_prep_summary_api_filters_resolved_and_exports_only_entered_content(tmp_path):
    application = create_app(visit_question_lists_path=tmp_path / "appointment-summary.json")
    patient_id = "demo-linlan"

    with TestClient(application) as client:
        records = client.get(
            "/api/lab-result-trends", params={"patient_id": patient_id}
        ).json()["records"]
        source_record = next(row for row in records if row["source_row"] == "HGB-003")
        created = client.post(
            "/api/visit-question-lists",
            json={"patient_id": patient_id, "visit_date": "2026-12-20", "topic": "复诊准备"},
        )
        list_id = created.json()["list"]["id"]
        resolved = client.post(
            f"/api/visit-question-lists/{list_id}/questions",
            json={
                "patient_id": patient_id,
                "text": "已解决的问题？",
                "source_kind": "lab",
                "source_record_id": source_record["record_id"],
            },
        )
        pending = client.post(
            f"/api/visit-question-lists/{list_id}/questions",
            json={"patient_id": patient_id, "text": "仍待确认的问题？"},
        )
        assert created.status_code == resolved.status_code == pending.status_code == 200
        resolved_id = resolved.json()["list"]["questions"][0]["id"]
        marked_resolved = client.patch(
            f"/api/visit-question-lists/{list_id}/questions/{resolved_id}",
            params={"patient_id": patient_id},
            json={"answer": "本人记录的已解决答复。", "resolved": True},
        )
        assert marked_resolved.status_code == 200

        default = client.get(
            f"/api/visit-question-lists/{list_id}/summary",
            params={"patient_id": patient_id},
        )
        inclusive = client.get(
            f"/api/visit-question-lists/{list_id}/summary",
            params={"patient_id": patient_id, "include_resolved": "true"},
        )
        assert default.status_code == inclusive.status_code == 200
        default_summary = default.json()["summary"]
        inclusive_summary = inclusive.json()["summary"]
        assert [item["text"] for item in default_summary["questions"]] == ["仍待确认的问题？"]
        assert [item["text"] for item in inclusive_summary["questions"]] == [
            "已解决的问题？",
            "仍待确认的问题？",
        ]
        assert [item["text"] for item in default_summary["pending_confirmation"]] == [
            "仍待确认的问题？"
        ]
        assert default_summary["pending_confirmation"][0]["answer"] == ""
        assert "source" not in inclusive_summary["questions"][0]

        for include_resolved, question_text in (
            (False, "仍待确认的问题？"),
            (True, "已解决的问题？"),
        ):
            params = {"patient_id": patient_id, "include_resolved": str(include_resolved).lower()}
            printed = client.get(
                f"/api/visit-question-lists/{list_id}/summary/print", params=params
            )
            downloaded = client.get(
                f"/api/visit-question-lists/{list_id}/summary/download", params=params
            )
            assert printed.status_code == downloaded.status_code == 200
            assert "window.print()" in printed.text
            assert 'attachment; filename="appointment-summary.html"' in downloaded.headers[
                "content-disposition"
            ]
            assert question_text in printed.text and question_text in downloaded.text
            assert "HGB-003" not in printed.text and "HGB-003" not in downloaded.text
            if include_resolved:
                assert "已解决的问题？" in printed.text and "已解决的问题？" in downloaded.text
                assert "本人记录的已解决答复。" in downloaded.text
            else:
                assert "已解决的问题？" not in printed.text and "已解决的问题？" not in downloaded.text

        for endpoint in ("summary", "summary/print", "summary/download"):
            missing_patient = client.get(
                f"/api/visit-question-lists/{list_id}/{endpoint}",
                params={"patient_id": "not-a-patient"},
            )
            assert missing_patient.status_code == 404
