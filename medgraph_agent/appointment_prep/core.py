"""Build appointment-preparation summaries from patient-entered questions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def build_appointment_prep_summary(
    question_list: Mapping[str, Any], *, include_resolved: bool = False
) -> dict[str, Any]:
    """Project patient-entered questions and answers without generating medical content.

    Questions not yet marked as communicated are exposed separately as items to
    confirm at the appointment. Resolved questions are omitted unless requested.
    """
    if not isinstance(include_resolved, bool):
        raise TypeError("include_resolved must be a boolean")

    list_topic = question_list.get("topic")
    topic = list_topic if isinstance(list_topic, str) else ""
    visit_date = question_list.get("visit_date")
    visit_date_text = visit_date if isinstance(visit_date, str) else ""
    questions: list[dict[str, Any]] = []
    pending_confirmation: list[dict[str, Any]] = []

    rows = question_list.get("questions", [])
    if not isinstance(rows, list):
        rows = []

    for row in rows:
        if not isinstance(row, Mapping):
            continue
        text = row.get("text")
        if not isinstance(text, str) or not text.strip():
            continue

        resolved = row.get("resolved") is True
        if resolved and not include_resolved:
            continue

        question = {
            "id": str(row.get("id") or ""),
            "topic": row.get("topic") if isinstance(row.get("topic"), str) else topic,
            "text": text,
            "answer": row.get("answer") if isinstance(row.get("answer"), str) else "",
            "communicated": row.get("communicated") is True,
            "carried": row.get("carried") is True,
            "resolved": resolved,
        }
        questions.append(question)
        if not question["communicated"] and not resolved:
            pending_confirmation.append(
                {
                    "id": question["id"],
                    "topic": question["topic"],
                    "text": question["text"],
                    "answer": question["answer"],
                }
            )

    return {
        "visit_date": visit_date_text,
        "topic": topic,
        "questions": questions,
        "pending_confirmation": pending_confirmation,
    }
