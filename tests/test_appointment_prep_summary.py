from copy import deepcopy

from medgraph_agent.appointment_prep import (
    build_appointment_prep_summary,
    render_summary_html,
)


def test_summary_projects_patient_entered_questions_answers_and_pending_items():
    question_list = {
        "visit_date": "2026-12-20",
        "topic": "复诊准备",
        "questions": [
            {
                "id": "q1",
                "topic": "症状",
                "text": "我需要确认的问题？",
                "answer": "本人记录的答复",
                "communicated": False,
                "carried": True,
                "resolved": False,
                "source": {"summary": "不应进入摘要"},
            },
            {
                "id": "q2",
                "text": "已经沟通的问题？",
                "answer": "已记录的答复",
                "communicated": True,
                "carried": True,
                "resolved": False,
            },
            {"id": "q3", "text": "   ", "answer": "孤立答复"},
            {"id": "q4", "text": 42, "answer": "不符合数据结构"},
            None,
        ],
    }

    result = build_appointment_prep_summary(question_list)

    assert result == {
        "visit_date": "2026-12-20",
        "topic": "复诊准备",
        "questions": [
            {
                "id": "q1",
                "topic": "症状",
                "text": "我需要确认的问题？",
                "answer": "本人记录的答复",
                "communicated": False,
                "carried": True,
                "resolved": False,
            },
            {
                "id": "q2",
                "topic": "复诊准备",
                "text": "已经沟通的问题？",
                "answer": "已记录的答复",
                "communicated": True,
                "carried": True,
                "resolved": False,
            },
        ],
        "pending_confirmation": [
            {
                "id": "q1",
                "topic": "症状",
                "text": "我需要确认的问题？",
                "answer": "本人记录的答复",
            }
        ],
    }


def test_summary_excludes_resolved_questions_unless_requested():
    question_list = {
        "questions": [
            {"id": "open", "text": "待跟进的问题？", "answer": "", "resolved": False},
            {"id": "done", "text": "已解决的问题？", "answer": "已记录答复", "resolved": True},
        ]
    }

    default_result = build_appointment_prep_summary(question_list)
    inclusive_result = build_appointment_prep_summary(question_list, include_resolved=True)

    assert [item["id"] for item in default_result["questions"]] == ["open"]
    assert [item["id"] for item in default_result["pending_confirmation"]] == ["open"]
    assert [item["id"] for item in inclusive_result["questions"]] == ["open", "done"]
    assert [item["id"] for item in inclusive_result["pending_confirmation"]] == ["open"]


def test_summary_does_not_mutate_question_list():
    question_list = {
        "topic": "复诊",
        "questions": [{"id": "q1", "text": "原始问题？", "answer": "原始答复"}],
    }
    original = deepcopy(question_list)

    build_appointment_prep_summary(question_list)

    assert question_list == original


def test_render_summary_html_shows_patient_entries_without_source_records():
    summary = build_appointment_prep_summary({
        "topic": "复诊准备",
        "questions": [
            {
                "id": "open",
                "text": "待跟进的问题？",
                "answer": "本人记录的答复",
                "communicated": False,
                "carried": True,
                "resolved": False,
                "source": {"summary": "不可导出的来源信息"},
            },
            {"id": "done", "text": "已解决的问题？", "answer": "已记录答复", "resolved": True},
        ],
    })

    default_html = render_summary_html(summary, "测试患者")
    inclusive_summary = build_appointment_prep_summary(
        {
            "topic": "复诊准备",
            "questions": [
                {"id": "open", "text": "待跟进的问题？", "resolved": False},
                {"id": "done", "text": "已解决的问题？", "resolved": True},
            ],
        },
        include_resolved=True,
    )
    inclusive_html = render_summary_html(inclusive_summary, "测试患者")

    assert "待跟进的问题？" in default_html
    assert "已解决的问题？" not in default_html
    assert "已解决的问题？" in inclusive_html
    assert "本人记录的答复" in default_html
    assert "不可导出的来源信息" not in inclusive_html
    assert "待确认事项" in default_html
    assert "window.print()" in default_html
