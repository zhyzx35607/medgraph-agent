"""Assemble editable visit summaries from selected, source-linked patient records."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from medgraph_agent.treatment_timeline import extract_timeline

_SECTION_SPECS = (
    ("reason_for_visit", "就诊原因"),
    ("timeline_highlights", "就诊时间线"),
    ("current_medications", "用药记录"),
    ("recent_results", "检查结果"),
    ("allergies", "过敏信息"),
    ("relevant_history", "相关病史"),
    ("questions", "想咨询的问题"),
)

_NOTE_LABELS = {
    "reason for visit": ("reason_for_visit", "记录中的就诊原因"),
    "chief complaint": ("reason_for_visit", "记录中的就诊原因"),
    "就诊原因": ("reason_for_visit", "记录中的就诊原因"),
    "主诉": ("reason_for_visit", "记录中的就诊原因"),
    "allergy": ("allergies", "记录中的过敏信息"),
    "allergies": ("allergies", "记录中的过敏信息"),
    "过敏史": ("allergies", "记录中的过敏信息"),
    "past history": ("relevant_history", "记录中的相关病史"),
    "medical history": ("relevant_history", "记录中的相关病史"),
    "relevant history": ("relevant_history", "记录中的相关病史"),
    "history": ("relevant_history", "记录中的相关病史"),
    "既往史": ("relevant_history", "记录中的相关病史"),
    "相关病史": ("relevant_history", "记录中的相关病史"),
    "病史": ("relevant_history", "记录中的相关病史"),
    "question": ("questions", "记录中的待咨询问题"),
    "questions": ("questions", "记录中的待咨询问题"),
    "问题": ("questions", "记录中的待咨询问题"),
    "想咨询的问题": ("questions", "记录中的待咨询问题"),
}
_LABEL_LINE = re.compile(r"^\s*(?:[-*•]\s*)?([^:：]+?)\s*[:：]\s*(.*?)\s*$")
_DATE_IN_TEXT = re.compile(r"(?<!\d)(?:19|20)\d{2}-\d{2}-\d{2}(?!\d)")

_PATIENT_RECORD_KINDS = {
    "visit": "个人就诊记录",
    "exam": "个人检查记录",
    "treatment": "个人治疗记录",
    "symptom": "个人症状记录",
    "metric": "健康指标记录",
}
_MARKDOWN_URL_SAFE = ":/?#[]@!$&'()*+,;=%-._~"


def _safe_source_url(value: object) -> str:
    """Return absolute HTTP(S) source links without control or whitespace characters."""
    url = str(value or "")
    if not url or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url):
        return ""
    try:
        parsed = urlsplit(url)
        if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
            return ""
        _ = parsed.port
    except ValueError:
        return ""
    if "\\" in url:
        return ""
    return url


def _record_text(record: Mapping[str, Any]) -> str:
    """Return the record's own text, including structured timeline entries."""
    text = str(record.get("text") or "").strip()
    if text:
        return text
    title = str(record.get("title") or "").strip()
    summary = str(record.get("summary") or "").strip()
    if title and summary:
        return f"{title}：{summary}"
    return title or summary


def _record_date(value: object) -> str:
    text = str(value or "").strip()
    if not text or text.casefold() in {"unknown", "undated", "none", "n/a", "not recorded"}:
        return "Unknown"
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        datetime_text = f"{text[:-1]}+00:00" if text.endswith(("Z", "z")) else text
        try:
            return datetime.fromisoformat(datetime_text).date().isoformat()
        except ValueError:
            return "Unknown"


def _display_date(value: object) -> str:
    text = str(value or "")
    return "日期未记录" if text == "Unknown" else text


def _range_date(value: date | str | None, name: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO date (YYYY-MM-DD)") from exc


def _anchor_id(record_id: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", record_id).strip("-") or "record"
    suffix = hashlib.sha1(record_id.encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{suffix}"


def _fact(
    text: str,
    kind: str,
    record_id: str,
    source: str,
    date_text: str,
    quote: str,
) -> dict[str, Any]:
    anchor = _anchor_id(record_id)
    return {
        "text": text,
        "kind": kind,
        "citation": {
            "record_id": record_id,
            "source": source,
            "date": date_text,
            "quote": quote,
            "href": f"#source-{anchor}",
        },
    }


def _in_range(value: str, start: date | None, end: date | None) -> bool:
    # Undated source material stays visible and is labeled as undated rather than assigned a date.
    if value == "Unknown":
        return True
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return True
    return (start is None or day >= start) and (end is None or day <= end)


def _note_facts(record: Mapping[str, Any], start: date | None, end: date | None) -> list[tuple[str, dict[str, Any]]]:
    record_id = str(record.get("id") or record.get("source") or "record")
    source = str(record.get("source") or record.get("id") or "临床记录")
    record_day = _record_date(record.get("date"))
    text = str(record.get("text") or "")
    facts: list[tuple[str, dict[str, Any]]] = []

    for event in extract_timeline(text, source=source):
        event_day = _record_date(event.date)
        if event_day == "Unknown":
            event_day = record_day
        if _in_range(event_day, start, end):
            facts.append(("timeline_highlights", _fact(
                event.source_quote,
                "记录摘录" if event_day != "Unknown" else "记录摘录（未记录日期）",
                record_id,
                source,
                event_day,
                event.source_quote,
            )))

    active_section: tuple[str, str] | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip().lstrip("#").strip()
        if not line:
            active_section = None
            continue

        heading = line.rstrip(":：").strip().casefold()
        if heading in _NOTE_LABELS:
            active_section = _NOTE_LABELS[heading]
            continue

        match = _LABEL_LINE.match(line)
        if match:
            label, value = match.groups()
            active_section = _NOTE_LABELS.get(label.strip().casefold())
            if active_section and value:
                quote = line
                day_match = _DATE_IN_TEXT.search(line)
                fact_day = _record_date(day_match[0] if day_match else record_day)
                if _in_range(fact_day, start, end):
                    section_id, kind = active_section
                    facts.append((section_id, _fact(value, kind, record_id, source, fact_day, quote)))
                active_section = None
            continue

        if active_section:
            day_match = _DATE_IN_TEXT.search(line)
            fact_day = _record_date(day_match[0] if day_match else record_day)
            if _in_range(fact_day, start, end):
                section_id, kind = active_section
                facts.append((section_id, _fact(line, kind, record_id, source, fact_day, line)))

    return facts


def assemble_visit_summary(
    records: Sequence[Mapping[str, Any]],
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    edits: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build the packet from selected source records and separate user-authored edits.

    Record mappings use ``{id, kind, date, source, text}`` or the patient-detail shape
    ``{id, kind, date, source, title, summary}``. Facts are copied from their source and
    carry a link to a source excerpt in both exports. ``edits`` keys are section IDs and
    are stored as ``user_notes`` without becoming cited facts.
    """
    start = _range_date(start_date, "start_date")
    end = _range_date(end_date, "end_date")
    if start and end and start > end:
        raise ValueError("start_date must not be after end_date")

    section_facts: dict[str, list[dict[str, Any]]] = {section_id: [] for section_id, _ in _SECTION_SPECS}
    records_by_id: dict[str, Mapping[str, Any]] = {}
    for record in records:
        kind = str(record.get("kind", "")).casefold()
        if kind not in {"note", "lab", "medication", "medication_list", *_PATIENT_RECORD_KINDS}:
            raise ValueError(f"unsupported source record kind: {kind or '(empty)'}")
        source = str(record.get("source") or record.get("id") or "个人记录")
        record_id = str(record.get("id") or source)
        if record_id in records_by_id:
            raise ValueError(f"source record IDs must be unique: {record_id}")
        records_by_id[record_id] = record
        record_day = _record_date(record.get("date"))
        if kind == "note":
            for section_id, fact in _note_facts(record, start, end):
                section_facts[section_id].append(fact)
            continue
        if not _in_range(record_day, start, end):
            continue

        quote = _record_text(record)
        if not quote:
            continue
        if kind == "lab":
            section_id, fact_kind = "recent_results", "检查记录"
        elif kind in {"medication", "medication_list"}:
            section_id = "current_medications"
            fact_kind = "个人用药清单（本人记录）" if kind == "medication_list" else "用药记录"
        else:
            section_id, fact_kind = "timeline_highlights", _PATIENT_RECORD_KINDS[kind]
        section_facts[section_id].append(_fact(quote, fact_kind, record_id, source, record_day, quote))

    for facts in section_facts.values():
        facts.sort(
            key=lambda fact: (
                fact["citation"]["date"] == "Unknown",
                fact["citation"]["date"],
                fact["citation"]["record_id"],
            )
        )

    edits = edits or {}
    sections = []
    for section_id, title in _SECTION_SPECS:
        sections.append({
            "id": section_id,
            "title": title,
            "facts": section_facts[section_id],
            "user_notes": str(edits.get(section_id, "") or ""),
        })

    cited_record_ids: dict[str, None] = {}
    for section in sections:
        for fact in section["facts"]:
            citation = fact["citation"]
            cited_record_ids.setdefault(citation["record_id"], None)
    sources = []
    for record_id in cited_record_ids:
        record = records_by_id[record_id]
        source = {
            "id": record_id,
            "anchor_id": _anchor_id(record_id),
            "source": str(record.get("source") or record_id),
            "date": _record_date(record.get("date")),
            "quote": _record_text(record),
        }
        source_url = _safe_source_url(record.get("source_url"))
        if source_url:
            source["source_url"] = source_url
        sources.append(source)

    return {
        "title": "就诊摘要",
        "start_date": start.isoformat() if start else "",
        "end_date": end.isoformat() if end else "",
        "sections": sections,
        "sources": sources,
    }


def discover_records(workspace_path: str | Path) -> list[dict[str, str]]:
    """Load individual JSON source records from a visit-summary workspace directory."""
    root = Path(workspace_path)
    if not root.is_dir():
        raise ValueError(f"workspace directory not found: {root}")
    records = []
    record_ids: set[str] = set()
    for path in sorted(root.rglob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise TypeError(f"{path}: source record must be a JSON object")
        missing = {"kind", "date", "source", "text"} - data.keys()
        if missing:
            raise ValueError(f"{path}: source record is missing {', '.join(sorted(missing))}")
        kind = str(data["kind"]).casefold()
        if kind not in {"note", "lab", "medication"}:
            raise ValueError(f"{path}: kind must be note, lab, or medication")
        record = {
            "id": str(data.get("id") or path.stem),
            "kind": kind,
            "date": str(data.get("date") or "Unknown"),
            "source": str(data.get("source") or path.name),
            "text": str(data.get("text") or ""),
        }
        source_url = _safe_source_url(data.get("source_url"))
        if source_url:
            record["source_url"] = source_url
        if record["id"] in record_ids:
            raise ValueError(f"{path}: duplicate source record ID {record['id']!r}")
        record_ids.add(record["id"])
        records.append(record)
    return records


def render_markdown(packet: Mapping[str, Any]) -> str:
    """Render a Markdown packet with linked citations and a source excerpt index."""
    date_range = " – ".join(value for value in (packet.get("start_date"), packet.get("end_date")) if value)
    lines = [f"# {packet.get('title', '就诊摘要')}"]
    if date_range:
        lines.extend((f"\n记录日期范围：{date_range}", ""))
    lines.extend(("供就诊沟通参考。来源记录与本人补充内容分别标注。", ""))
    for section in packet.get("sections", []):
        lines.extend((f"## {section['title']}", ""))
        for fact in section.get("facts", []):
            citation = fact["citation"]
            link = (
                f"[{citation['source']} · {_display_date(citation['date'])}]"
                f"(#source-{_anchor_id(str(citation['record_id']))})"
            )
            lines.append(f"- **{fact['kind']}:** {fact['text']} — {link}")
        if section.get("user_notes", "").strip():
            lines.extend(("", "**本人补充：**", "", section["user_notes"].strip()))
        if not section.get("facts") and not section.get("user_notes", "").strip():
            lines.append("- 未选择相关记录。")
        lines.append("")

    lines.extend(("## 来源记录", ""))
    if packet.get("sources"):
        for source in packet["sources"]:
            lines.extend((
                f"### {source['source']} · {_display_date(source['date'])} <a id=\"source-{source['anchor_id']}\"></a>",
                "",
            ))
            source_url = _safe_source_url(source.get("source_url"))
            if source_url:
                markdown_url = quote(source_url, safe=_MARKDOWN_URL_SAFE)
                lines.extend((f"[打开原始记录](<{markdown_url}>)", ""))
            lines.extend(f"> {line}" for line in str(source["quote"]).splitlines())
            lines.append("")
    else:
        lines.extend(("尚未选择带来源的记录。", ""))
    return "\n".join(lines).rstrip() + "\n"


def render_html(packet: Mapping[str, Any]) -> str:
    """Render a self-contained, print-friendly HTML packet with source links."""
    title = escape(str(packet.get("title", "就诊摘要")))
    date_range = " – ".join(value for value in (packet.get("start_date"), packet.get("end_date")) if value)
    range_html = f"<p class=\"range\">记录日期范围：{escape(date_range)}</p>" if date_range else ""
    sections_html: list[str] = []
    for section in packet.get("sections", []):
        items = []
        for fact in section.get("facts", []):
            citation = fact["citation"]
            href = escape(
                f"#source-{_anchor_id(str(citation['record_id']))}",
                quote=True,
            )
            items.append(
                f'<li><strong>{escape(str(fact["kind"]))}:</strong> {escape(str(fact["text"]))} '
                f'<a href="{href}">{escape(str(citation["source"]))} · '
                f'{escape(_display_date(citation["date"]))}</a></li>'
            )
        user_notes = str(section.get("user_notes", "")).strip()
        if user_notes:
            items.append(f'<li class="user-note"><strong>本人补充：</strong><br>{escape(user_notes).replace(chr(10), "<br>")}</li>')
        if not items:
            items.append('<li class="empty">未选择相关记录。</li>')
        sections_html.append(f'<section><h2>{escape(str(section["title"]))}</h2><ul>{"".join(items)}</ul></section>')

    source_html = []
    for source in packet.get("sources", []):
        source_url = _safe_source_url(source.get("source_url"))
        source_link = (
            f'<p><a href="{escape(source_url, quote=True)}">打开原始记录</a></p>'
            if source_url else ""
        )
        source_html.append(
            f'<article id="source-{escape(str(source["anchor_id"]), quote=True)}">'
            f'<h3>{escape(str(source["source"]))} · {escape(_display_date(source["date"]))}</h3>'
            f'{source_link}<blockquote>{escape(str(source["quote"]))}</blockquote></article>'
        )
    if not source_html:
        source_html.append("<p>尚未选择带来源的记录。</p>")

    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{title}</title><style>'
        'body{font:16px/1.5 system-ui,sans-serif;color:#17212b;max-width:850px;margin:2rem auto;padding:0 1rem}'
        'h1{font-size:2rem}h2{border-bottom:1px solid #ccd5dc;padding-bottom:.35rem;margin-top:2rem}'
        'li{margin:.65rem 0}.user-note{background:#f3f6f8;padding:.7rem;list-style:none}'
        '.empty{color:#697780}a{color:#145a80}blockquote{margin:.5rem 0;padding-left:1rem;border-left:3px solid #bac8d1}'
        '@media print{body{margin:0;max-width:none}.print-control{display:none}a{color:inherit;text-decoration:none}section,article{break-inside:avoid}}'
        '</style></head><body><button class="print-control" onclick="window.print()">打印 / 保存为 PDF</button>'
        f'<h1>{title}</h1>{range_html}'
        '<p>供就诊沟通参考。来源记录与本人补充内容分别标注。</p>'
        f'{"".join(sections_html)}<section><h2>来源记录</h2>{"".join(source_html)}</section>'
        '</body></html>'
    )
