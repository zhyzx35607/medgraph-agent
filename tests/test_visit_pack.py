from datetime import date
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from medgraph_agent.visit_pack import build_visit_pack
from medgraph_agent.web.app import create_app


def test_build_visit_pack_selects_only_user_records_for_printing():
    visits = [
        {"id": "v1", "date": "2025-02-10", "title": "复诊", "detail_url": "/visit/v1"},
        {"id": "v2", "date": "2025-01-01", "title": "旧记录"},
    ]
    medications = [
        {"id": "m1", "medication_name": "记录中的药物", "active": True},
        {"id": "m2", "medication_name": "已停用药物", "active": False},
    ]
    question_lists = [{
        "id": "l1",
        "visit_date": "2025-03-01",
        "topic": "复诊问题",
        "detail_url": "/questions/l1",
        "questions": [
            {"id": "q1", "text": "尚待询问的问题", "communicated": False},
            {"id": "q2", "text": "已经沟通的问题", "communicated": True},
        ],
    }]

    pack = build_visit_pack(
        "示例患者", visits, medications, question_lists,
        start_date="2025-02-01", end_date="2025-02-28",
        visit_ids=["v1"], medication_ids=["m1"], question_ids=["q1"],
        generated_on=date(2025, 4, 5),
    )

    assert pack["generated_on"] == "2025-04-05"
    assert [item["id"] for item in pack["visits"]] == ["v1"]
    assert pack["visits"][0]["detail_url"] == "/visit/v1"
    assert [item["medication_name"] for item in pack["medications"]] == ["记录中的药物"]
    assert [(item["id"], item["list_id"], item["detail_url"]) for item in pack["questions"]] == [
        ("q1", "l1", "/questions/l1")
    ]


def test_build_visit_pack_allows_empty_sections_and_rejects_reversed_range():
    empty = build_visit_pack("患者", [], [], [], visit_ids=[], medication_ids=[], question_ids=[])
    assert empty["visits"] == empty["medications"] == empty["questions"] == []
    with pytest.raises(ValueError, match="开始日期不能晚于结束日期"):
        build_visit_pack("患者", [], [], [], start_date="2025-02-01", end_date="2025-01-01")


def test_visit_pack_api_uses_selected_saved_records_and_links_to_their_details(tmp_path):
    patient_id = "demo-linlan"
    app = create_app(
        visit_timeline_path=tmp_path / "timeline.sqlite3",
        medication_list_path=tmp_path / "medications.sqlite3",
        visit_question_lists_path=tmp_path / "questions.json",
    )

    with TestClient(app) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert 'id="openVisitPackBtn"' in page.text

        selected_visit = client.post(
            "/api/visit-timeline/entries",
            json={
                "patient_id": patient_id,
                "date": "2024-03-08",
                "kind": "visit",
                "title": "已保存的复诊",
                "summary": "本人记录的复诊摘要",
                "notes": "本人补充的备注",
            },
        ).json()["entry"]
        excluded_visit = client.post(
            "/api/visit-timeline/entries",
            json={
                "patient_id": patient_id,
                "date": "2024-04-02",
                "kind": "exam",
                "title": "日期范围外的检查",
            },
        ).json()["entry"]

        selected_medication = client.post(
            "/api/medication-list",
            json={
                "patient_id": patient_id,
                "medication_name": "已保存的当前用药",
                "dose": "每次1片",
                "frequency": "每日1次",
                "start_date": "2024-03-01",
                "active": True,
                "notes": "本人记录的用药备注",
            },
        ).json()["entry"]
        excluded_medication = client.post(
            "/api/medication-list",
            json={
                "patient_id": patient_id,
                "medication_name": "未选择的当前用药",
                "dose": "每次1片",
                "frequency": "每日1次",
                "active": True,
            },
        ).json()["entry"]

        question_list = client.post(
            "/api/visit-question-lists",
            json={
                "patient_id": patient_id,
                "visit_date": "2024-03-20",
                "topic": "复诊准备",
            },
        ).json()["list"]
        question_list_id = question_list["id"]
        selected_question = client.post(
            f"/api/visit-question-lists/{question_list_id}/questions",
            json={"patient_id": patient_id, "text": "已保存的待问问题"},
        ).json()["list"]["questions"][0]
        excluded_question = client.post(
            f"/api/visit-question-lists/{question_list_id}/questions",
            json={"patient_id": patient_id, "text": "未选择的待问问题"},
        ).json()["list"]["questions"][1]

        timeline_options = client.get(
            "/api/visit-timeline/entries", params={"patient_id": patient_id}
        ).json()["entries"]
        medication_options = client.get(
            "/api/medication-list",
            params={"patient_id": patient_id, "active_only": True},
        ).json()["entries"]
        question_options = client.get(
            f"/api/visit-question-lists/{question_list_id}",
            params={"patient_id": patient_id},
        ).json()["list"]["questions"]
        assert {item["id"] for item in timeline_options} == {
            selected_visit["id"], excluded_visit["id"]
        }
        assert {item["id"] for item in medication_options} == {
            selected_medication["id"], excluded_medication["id"]
        }
        assert {item["id"] for item in question_options} == {
            selected_question["id"], excluded_question["id"]
        }

        preview = client.post(
            "/api/visit-pack/print-preview",
            json={
                "patient_id": patient_id,
                "start_date": "2024-03-01",
                "end_date": "2024-03-31",
                "visit_ids": [selected_visit["id"]],
                "medication_ids": [selected_medication["id"]],
                "question_ids": [selected_question["id"]],
            },
        )
        assert preview.status_code == 200
        assert "text/html" in preview.headers["content-type"]
        html = preview.text
        assert "资料生成日期：" in html and "window.print()" in html
        assert "近期记录" in html and "当前用药" in html and "问题清单" in html
        assert "已保存的复诊" in html and "本人记录的复诊摘要" in html
        assert "已保存的当前用药" in html and "本人记录的用药备注" in html
        assert "已保存的待问问题" in html
        assert all(
            value not in html
            for value in ("日期范围外的检查", "未选择的当前用药", "未选择的待问问题")
        )

        source_urls = [
            f"/api/visit-timeline/entries/{selected_visit['id']}?patient_id={patient_id}",
            f"/api/medication-list/entries/{selected_medication['id']}?patient_id={patient_id}",
            f"/api/visit-question-lists/{question_list_id}?patient_id={patient_id}",
        ]
        for source_url in source_urls:
            assert f'href="{source_url}"' in html
            parsed = urlparse(source_url)
            response = client.get(parsed.path + "?" + parsed.query)
            assert response.status_code == 200
