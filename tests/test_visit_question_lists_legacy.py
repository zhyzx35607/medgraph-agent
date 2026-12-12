import json

from medgraph_agent.visit_question_lists import VisitQuestionListStore


def test_legacy_questions_default_to_not_carried(tmp_path):
    database = tmp_path / "visit-questions.json"
    database.write_text(
        json.dumps(
            [{"id": "list-1", "patient_id": "demo", "questions": [{"id": "q-1"}]}]
        ),
        encoding="utf-8",
    )

    saved = VisitQuestionListStore(database).get("demo", "list-1")

    assert saved["questions"][0]["carried"] is False
