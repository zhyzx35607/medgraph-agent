from datetime import date

import pytest

from medgraph_agent.visit_pack import build_visit_pack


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
