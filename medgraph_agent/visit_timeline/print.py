"""Render a printable summary from a patient's own visit-history entries."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, is_dataclass
from datetime import date
from html import escape
from typing import Any

_KIND_LABELS = {"visit": "就诊", "exam": "检查", "treatment": "治疗"}


def _mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError("history entries must be mappings or dataclasses")


def _date_key(value: Any) -> tuple[bool, str]:
    try:
        return False, date.fromisoformat(str(value)[:10]).isoformat()
    except (TypeError, ValueError):
        return True, ""


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _html_text(value: Any) -> str:
    return escape(_text(value)).replace("\n", "<br>")


def _association_map(values: Iterable[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    if isinstance(values, Mapping):
        return {str(key): _mapping(value) for key, value in values.items()}
    return {str(value.get("id") or ""): _mapping(value) for value in values}


def _field(label: str, value: Any) -> str:
    text = _text(value)
    if not text:
        return ""
    return f"<p><strong>{escape(label)}</strong>{_html_text(text)}</p>"


def _medication_content(item: Mapping[str, Any]) -> str:
    name = _text(item.get("medication_name"))
    if not name:
        return ""
    fields = [f"<strong>{escape(name)}</strong>"]
    start_date = _text(item.get("start_date"))
    if start_date:
        fields.append(f"<span>本人记录的开始日期：{escape(start_date)}</span>")
    note = _text(item.get("notes"))
    if note:
        fields.append(f"<span>本人备注：{_html_text(note)}</span>")
    return "<li>" + "<br>".join(fields) + "</li>"


def _question_list_content(item: Mapping[str, Any]) -> str:
    title = _text(item.get("topic")) or "就诊问题清单"
    parts = [f"<strong>{escape(title)}</strong>"]
    visit_date = _text(item.get("visit_date"))
    if visit_date:
        parts.append(f"<span>本人记录的日期：{escape(visit_date)}</span>")
    questions = []
    for question in item.get("questions", []):
        if not isinstance(question, Mapping):
            continue
        text = _text(question.get("text"))
        if not text:
            continue
        answer = _text(question.get("answer"))
        answer_html = f"<br><span>本人记录的答复：{_html_text(answer)}</span>" if answer else ""
        questions.append(f"<li>{_html_text(text)}{answer_html}</li>")
    if questions:
        parts.append("<ul>" + "".join(questions) + "</ul>")
    return "<li>" + "<br>".join(parts) + "</li>"


def render_personal_history_html(
    patient_name: str,
    entries: Iterable[Mapping[str, Any] | Any],
    *,
    medications: Iterable[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]] = (),
    question_lists: Iterable[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]] = (),
    selected_ids: Iterable[str] | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
) -> str:
    """Build a print page from personal entries and their explicit associations only."""
    selected = {str(value) for value in selected_ids} if selected_ids is not None else None
    start = date.fromisoformat(str(start_date)) if start_date else None
    end = date.fromisoformat(str(end_date)) if end_date else None
    if start and end and start > end:
        raise ValueError("start_date must not be after end_date")

    visible: list[Mapping[str, Any]] = []
    for value in entries:
        item = _mapping(value)
        item_id = str(item.get("id") or "")
        if selected is not None and item_id not in selected:
            continue
        item_day = _date_key(item.get("date"))
        if item_day[0] and (start or end):
            continue
        if start and item_day[1] < start.isoformat():
            continue
        if end and item_day[1] > end.isoformat():
            continue
        visible.append(item)
    visible.sort(key=lambda item: (*_date_key(item.get("date")), str(item.get("id") or "")))

    medication_by_id = _association_map(medications)
    question_list_by_id = _association_map(question_lists)
    cards: list[str] = []
    for item in visible:
        kind = _KIND_LABELS.get(_text(item.get("kind")), "")
        fields = [
            _field("记录类型", kind),
            _field("机构", item.get("institution")),
            _field("科室", item.get("department")),
            _field("主要问题 / 事项", item.get("title")),
            _field("补充经过", item.get("summary")),
            _field("个人备注", item.get("notes")),
        ]
        medication_items = [
            content
            for record_id in item.get("medication_entry_ids", [])
            if (content := _medication_content(medication_by_id.get(str(record_id), {})))
        ]
        question_items = [
            content
            for record_id in item.get("visit_question_list_ids", [])
            if (content := _question_list_content(question_list_by_id.get(str(record_id), {})))
        ]
        if medication_items:
            fields.append('<div><strong>关联的个人用药记录</strong><ul>' + "".join(medication_items) + "</ul></div>")
        if question_items:
            fields.append('<div><strong>关联的就诊问题清单</strong><ul>' + "".join(question_items) + "</ul></div>")
        content = "".join(field for field in fields if field)
        cards.append(
            '<article class="entry">'
            f'<h2>{escape(_text(item.get("date")) or "日期未记录")}</h2>'
            f"{content}</article>"
        )

    range_text = "至".join(str(value) for value in (start_date, end_date) if value) or "全部日期"
    body = "".join(cards) if cards else "<p>所选范围内没有个人就诊记录。</p>"
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(patient_name)}的就诊历史摘要</title><style>"
        "body{font-family:Arial,'Noto Sans CJK SC',sans-serif;color:#202a35;margin:2rem auto;max-width:820px;padding:0 1.25rem;line-height:1.55}"
        "h1{font-size:1.6rem;margin-bottom:.3rem}.meta{color:#52606d;margin-top:0}.entry{border-top:1px solid #cbd5df;padding:.35rem 0 1rem;break-inside:avoid}"
        ".entry h2{font-size:1.05rem;color:#425d76}.entry p{margin:.4rem 0;white-space:pre-wrap}.entry ul{margin:.4rem 0;padding-left:1.4rem}.entry li{margin:.3rem 0}"
        "button{font:inherit;padding:.5rem .85rem;margin:.5rem 0;border:1px solid #9aa7b8;border-radius:6px;background:#f4f7fa;color:#202a35;cursor:pointer}"
        "@media print{body{margin:0;max-width:none;padding:0}button{display:none}}</style></head><body>"
        f"<h1>{escape(patient_name)}的就诊历史摘要</h1><button type=\"button\" onclick=\"window.print()\">打印</button>"
        f'<p class="meta">日期范围：{escape(range_text)}　记录数：{len(visible)}</p>{body}'
        "</body></html>"
    )
