"""从患者已有记录中筛选就诊资料，不生成或改写医疗内容。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any


def _rows(values: Iterable[Mapping[str, Any] | Any]) -> list[dict[str, Any]]:
    result = []
    for value in values:
        if isinstance(value, Mapping):
            result.append(dict(value))
        elif hasattr(value, "__dataclass_fields__"):
            from dataclasses import asdict

            result.append(asdict(value))
        else:
            raise TypeError("资料包记录必须是映射或数据类")
    return result


def _iso_date(value: date | str | None, field: str) -> str | None:
    if value is None or value == "":
        return None
    try:
        return value.isoformat() if isinstance(value, date) else date.fromisoformat(str(value)).isoformat()
    except ValueError as error:
        raise ValueError(f"{field} 必须使用 YYYY-MM-DD 日期") from error


def _selected(rows: list[dict[str, Any]], ids: Iterable[str] | None, field: str) -> list[dict[str, Any]]:
    if ids is None:
        return rows
    requested = {str(value) for value in ids}
    return [row for row in rows if str(row.get(field) or "") in requested]


def build_visit_pack(
    patient_name: str,
    visits: Iterable[Mapping[str, Any] | Any],
    medications: Iterable[Mapping[str, Any]],
    question_lists: Iterable[Mapping[str, Any]],
    *,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    visit_ids: Iterable[str] | None = None,
    medication_ids: Iterable[str] | None = None,
    question_ids: Iterable[str] | None = None,
    generated_on: date | str | None = None,
) -> dict[str, Any]:
    """构建可打印资料包数据。

    ``None`` 表示该分区默认全选，显式空列表表示不携带该分区内容。
    就诊日期范围只筛选就诊记录；用药只包含当前启用项，问题只包含尚未标记
    为已沟通的问题。可选 ``detail_url`` 字段由调用方从现有详情路由注入并原样保留。
    """
    start = _iso_date(start_date, "start_date")
    end = _iso_date(end_date, "end_date")
    if start and end and start > end:
        raise ValueError("开始日期不能晚于结束日期")
    generated = _iso_date(generated_on, "generated_on") or datetime.now().astimezone().date().isoformat()

    visit_rows = _rows(visits)
    if start or end:
        visit_rows = [
            row for row in visit_rows
            if (day := str(row.get("date") or "")[:10])
            and (start is None or day >= start)
            and (end is None or day <= end)
        ]
    selected_visits = _selected(visit_rows, visit_ids, "id")

    medication_rows = [row for row in _rows(medications) if row.get("active") is True]
    selected_medications = _selected(medication_rows, medication_ids, "id")

    question_rows: list[dict[str, Any]] = []
    for question_list in _rows(question_lists):
        for question in question_list.get("questions", []):
            if not isinstance(question, Mapping) or question.get("communicated") is True:
                continue
            question_rows.append(
                {
                    **dict(question),
                    "list_id": str(question_list.get("id") or ""),
                    "visit_date": str(question_list.get("visit_date") or ""),
                    "topic": str(question.get("topic") or question_list.get("topic") or ""),
                    "detail_url": question_list.get("detail_url", ""),
                }
            )
    selected_questions = _selected(question_rows, question_ids, "id")

    return {
        "patient_name": str(patient_name),
        "generated_on": generated,
        "start_date": start or "",
        "end_date": end or "",
        "visits": selected_visits,
        "medications": selected_medications,
        "questions": selected_questions,
    }
