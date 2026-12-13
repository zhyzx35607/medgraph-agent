import json
from datetime import date

from fastapi.testclient import TestClient

from medgraph_agent.visit_question_lists import VisitQuestionListStore
from medgraph_agent.web.app import create_app


def test_store_follow_up_candidates_include_answered_and_unanswered_but_not_resolved(
    tmp_path,
):
    store = VisitQuestionListStore(tmp_path / "visit-questions.json")
    source = store.create("demo", date(2026, 12, 12), "复诊准备")
    source_id = source["id"]

    answered = store.add_question("demo", source_id, "持续头痛时要如何处理？")
    unanswered = store.add_question("demo", source_id, "复查前要注意什么？")
    resolved = store.add_question("demo", source_id, "已解决的问题不应继续跟进？")
    answered_id = answered["questions"][0]["id"]
    unanswered_id = unanswered["questions"][1]["id"]
    resolved_id = resolved["questions"][2]["id"]

    store.update_question("demo", source_id, answered_id, {"answer": "医生答复：观察一周。"})
    store.update_question(
        "demo",
        source_id,
        resolved_id,
        {"answer": "已得到明确答复。", "resolved": True},
    )

    candidates = store.follow_up_candidates("demo", before_date=date(2026, 12, 20))

    assert {item["question_id"] for item in candidates} == {answered_id, unanswered_id}
    by_id = {item["question_id"]: item for item in candidates}
    assert by_id[answered_id]["answer"] == "医生答复：观察一周。"
    assert by_id[answered_id]["answer_date"] == "2026-12-12"
    assert by_id[unanswered_id]["answer"] == ""
    assert all(item["visit_date"] == "2026-12-12" for item in candidates)


def test_undated_list_created_after_requested_date_is_not_a_candidate(tmp_path):
    database = tmp_path / "visit-questions.json"
    store = VisitQuestionListStore(database)
    source = store.create("demo", None, "未注明日期的清单")
    store.add_question("demo", source["id"], "未来清单中的问题？")
    content = json.loads(database.read_text(encoding="utf-8"))
    content[0]["created_at"] = "2027-01-02T12:00:00+00:00"
    database.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")

    assert store.follow_up_candidates("demo", before_date=date(2026, 12, 31)) == []


def test_list_on_requested_visit_date_is_not_a_prior_candidate(tmp_path):
    store = VisitQuestionListStore(tmp_path / "visit-questions.json")
    source = store.create("demo", date(2026, 12, 20), "同日清单")
    store.add_question("demo", source["id"], "同日清单中的问题？")

    assert store.follow_up_candidates("demo", before_date=date(2026, 12, 20)) == []


def test_list_without_any_effective_date_is_not_a_prior_candidate(tmp_path):
    database = tmp_path / "visit-questions.json"
    store = VisitQuestionListStore(database)
    source = store.create("demo", None, "缺少日期的清单")
    store.add_question("demo", source["id"], "日期不明的问题？")
    content = json.loads(database.read_text(encoding="utf-8"))
    content[0].pop("created_at")
    database.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")

    assert store.follow_up_candidates("demo", before_date=date(2026, 12, 31)) == []


def test_carried_answer_keeps_its_original_recorded_date(tmp_path):
    store = VisitQuestionListStore(tmp_path / "visit-questions.json")
    source = store.create("demo", date(2026, 12, 12), "首次就诊")
    source = store.add_question("demo", source["id"], "需要继续咨询的问题？")
    question_id = source["questions"][0]["id"]
    store.update_question("demo", source["id"], question_id, {"answer": "医生答复"})

    follow_up = store.create("demo", date(2026, 12, 20), "复诊", [question_id])
    carried_question = follow_up["questions"][0]
    candidates = store.follow_up_candidates("demo", before_date=date(2027, 1, 1))

    assert len(candidates) == 1
    assert candidates[0]["question_id"] == carried_question["id"]
    assert candidates[0]["visit_date"] == "2026-12-20"
    assert candidates[0]["answer_date"] == "2026-12-12"


def test_api_follow_up_snapshot_is_independent_persistent_and_printable(tmp_path):
    database = tmp_path / "visit-questions.json"
    patient_id = "demo-linlan"
    app = create_app(visit_question_lists_path=database)

    with TestClient(app) as client:
        source_response = client.post(
            "/api/visit-question-lists",
            json={"patient_id": patient_id, "visit_date": "2026-12-12", "topic": "上次复诊"},
        )
        assert source_response.status_code == 200
        source_id = source_response.json()["list"]["id"]

        answered = client.post(
            f"/api/visit-question-lists/{source_id}/questions",
            json={"patient_id": patient_id, "text": "持续头痛时要如何处理？"},
        )
        unanswered = client.post(
            f"/api/visit-question-lists/{source_id}/questions",
            json={"patient_id": patient_id, "text": "复查前要注意什么？"},
        )
        resolved = client.post(
            f"/api/visit-question-lists/{source_id}/questions",
            json={"patient_id": patient_id, "text": "已解决的问题不应继续跟进？"},
        )
        assert answered.status_code == unanswered.status_code == resolved.status_code == 200
        answered_id = answered.json()["list"]["questions"][0]["id"]
        unanswered_id = unanswered.json()["list"]["questions"][1]["id"]
        resolved_id = resolved.json()["list"]["questions"][2]["id"]

        answer = "医生答复：如果持续头痛，请提前联系门诊。"
        edited = client.patch(
            f"/api/visit-question-lists/{source_id}/questions/{answered_id}",
            params={"patient_id": patient_id},
            json={"answer": answer},
        )
        assert edited.status_code == 200
        edited_resolved = client.patch(
            f"/api/visit-question-lists/{source_id}/questions/{resolved_id}",
            params={"patient_id": patient_id},
            json={"answer": "已解决答复，不应带入。", "resolved": True},
        )
        assert edited_resolved.status_code == 200

        candidates_response = client.get(
            "/api/visit-question-lists/follow-up-candidates",
            params={"patient_id": patient_id, "before_date": "2026-12-20"},
        )
        assert candidates_response.status_code == 200
        candidates = candidates_response.json()["questions"]
        assert {item["question_id"] for item in candidates} == {answered_id, unanswered_id}
        assert next(item for item in candidates if item["question_id"] == answered_id)["answer"] == answer
        assert next(item for item in candidates if item["question_id"] == answered_id)["answer_date"] == "2026-12-12"
        assert next(item for item in candidates if item["question_id"] == unanswered_id)["answer"] == ""

        source_before = client.get(
            f"/api/visit-question-lists/{source_id}", params={"patient_id": patient_id}
        ).json()["list"]
        created = client.post(
            "/api/visit-question-lists",
            json={
                "patient_id": patient_id,
                "visit_date": "2026-12-20",
                "topic": "本次复诊",
                "follow_up_question_ids": [answered_id],
            },
        )
        assert created.status_code == 200
        follow_up_list = created.json()["list"]
        follow_up_list_id = follow_up_list["id"]
        assert len(follow_up_list["questions"]) == 1
        snapshot = follow_up_list["questions"][0]
        assert snapshot["id"] != answered_id
        assert snapshot["lineage_id"] == answered_id
        assert snapshot["text"] == "持续头痛时要如何处理？"
        assert snapshot["answer"] == ""
        assert snapshot["follow_up"] == {
            "visit_date": "2026-12-12",
            "answer": answer,
            "answer_date": "2026-12-12",
        }

        source_after = client.get(
            f"/api/visit-question-lists/{source_id}", params={"patient_id": patient_id}
        ).json()["list"]
        assert source_after == source_before

    with TestClient(create_app(visit_question_lists_path=database)) as reopened_client:
        reopened = reopened_client.get(
            f"/api/visit-question-lists/{follow_up_list_id}",
            params={"patient_id": patient_id},
        )
        assert reopened.status_code == 200
        persisted_snapshot = reopened.json()["list"]["questions"][0]
        assert persisted_snapshot["follow_up"] == {
            "visit_date": "2026-12-12",
            "answer": answer,
            "answer_date": "2026-12-12",
        }

        printed = reopened_client.get(
            f"/api/visit-question-lists/{follow_up_list_id}/print",
            params={"patient_id": patient_id},
        )
        assert printed.status_code == 200
        assert "2026-12-12" in printed.text
        assert answer in printed.text
        assert "已解决的问题不应继续跟进？" not in printed.text
        assert "已解决答复，不应带入。" not in printed.text
        assert "复查前要注意什么？" not in printed.text
