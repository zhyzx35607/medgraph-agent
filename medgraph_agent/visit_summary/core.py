"""Assemble editable visit summaries from selected, source-linked patient records."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import date
from html import escape
from pathlib import Path
from typing import Any

from medgraph_agent.treatment_timeline import extract_timeline

_SECTION_SPECS = (
    ("reason_for_visit", "Reason for visit"),
    ("timeline_highlights", "Timeline highlights"),
    ("current_medications", "Current medications"),
    ("recent_results", "Recent results"),
    ("allergies", "Allergies"),
    ("relevant_history", "Relevant history"),
    ("questions", "Questions for the care team"),
)

_NOTE_LABELS = {
    "reason for visit": ("reason_for_visit", "Reason documented in source"),
    "chief complaint": ("reason_for_visit", "Reason documented in source"),
    "allergy": ("allergies", "Allergy documented in source"),
    "allergies": ("allergies", "Allergy documented in source"),
    "past history": ("relevant_history", "History documented in source"),
    "medical history": ("relevant_history", "History documented in source"),
    "relevant history": ("relevant_history", "History documented in source"),
    "history": ("relevant_history", "History documented in source"),
    "question": ("questions", "Question documented in source"),
    "questions": ("questions", "Question documented in source"),
}
_LABEL_LINE = re.compile(r"^\s*(?:[-*•]\s*)?([^:：]+?)\s*[:：]\s*(.*?)\s*$")
_DATE_IN_TEXT = re.compile(r"(?<!\d)(?:19|20)\d{2}-\d{2}-\d{2}(?!\d)")


def _record_date(value: object) -> str:
    text = str(value or "").strip()
    if not text or text.casefold() in {"unknown", "undated", "none", "n/a", "not recorded"}:
        return "Unknown"
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return "Unknown"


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
    source = str(record.get("source") or record.get("id") or "Clinical note")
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
                "Dated note excerpt" if event_day != "Unknown" else "Note excerpt; date not recorded",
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

    Record mappings use ``{id, kind, date, source, text}``. Supported kinds are ``note``,
    ``lab`` and ``medication``. Facts are copied from their source and carry a link to a
    source excerpt in both exports. ``edits`` keys are section IDs and are stored as
    ``user_notes`` without becoming cited facts.
    """
    start = _range_date(start_date, "start_date")
    end = _range_date(end_date, "end_date")
    if start and end and start > end:
        raise ValueError("start_date must not be after end_date")

    section_facts: dict[str, list[dict[str, Any]]] = {section_id: [] for section_id, _ in _SECTION_SPECS}
    records_by_id: dict[str, Mapping[str, Any]] = {}
    for record in records:
        kind = str(record.get("kind", "")).casefold()
        if kind not in {"note", "lab", "medication"}:
            raise ValueError(f"unsupported source record kind: {kind or '(empty)'}")
        source = str(record.get("source") or record.get("id") or "Patient record")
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

        quote = str(record.get("text") or "").strip()
        if not quote:
            continue
        if kind == "lab":
            section_id, fact_kind = "recent_results", "Lab result from record"
        else:
            section_id, fact_kind = "current_medications", "Medication record"
        section_facts[section_id].append(_fact(quote, fact_kind, record_id, source, record_day, quote))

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
        sources.append({
            "id": record_id,
            "anchor_id": _anchor_id(record_id),
            "source": str(record.get("source") or record_id),
            "date": _record_date(record.get("date")),
            "quote": str(record.get("text") or ""),
        })

    return {
        "title": "Patient Visit Summary",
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
        if record["id"] in record_ids:
            raise ValueError(f"{path}: duplicate source record ID {record['id']!r}")
        record_ids.add(record["id"])
        records.append(record)
    return records


def render_markdown(packet: Mapping[str, Any]) -> str:
    """Render a Markdown packet with linked citations and a source excerpt index."""
    date_range = " – ".join(value for value in (packet.get("start_date"), packet.get("end_date")) if value)
    lines = [f"# {packet.get('title', 'Patient Visit Summary')}"]
    if date_range:
        lines.extend((f"\nDate range: {date_range}", ""))
    lines.extend(("For discussion with the care team. Sourced facts and your notes are labeled separately.", ""))
    for section in packet.get("sections", []):
        lines.extend((f"## {section['title']}", ""))
        for fact in section.get("facts", []):
            citation = fact["citation"]
            link = (
                f"[{citation['source']} · {citation['date']}]"
                f"(#source-{_anchor_id(str(citation['record_id']))})"
            )
            lines.append(f"- **{fact['kind']}:** {fact['text']} — {link}")
        if section.get("user_notes", "").strip():
            lines.extend(("", "**Your note (user-entered):**", "", section["user_notes"].strip()))
        if not section.get("facts") and not section.get("user_notes", "").strip():
            lines.append("- No entries selected.")
        lines.append("")

    lines.extend(("## Source excerpts", ""))
    if packet.get("sources"):
        for source in packet["sources"]:
            lines.extend((
                f"### {source['source']} · {source['date']} <a id=\"source-{source['anchor_id']}\"></a>",
                "",
            ))
            lines.extend(f"> {line}" for line in str(source["quote"]).splitlines())
            lines.append("")
    else:
        lines.extend(("No sourced facts were selected.", ""))
    return "\n".join(lines).rstrip() + "\n"


def render_html(packet: Mapping[str, Any]) -> str:
    """Render a self-contained, print-friendly HTML packet with source links."""
    title = escape(str(packet.get("title", "Patient Visit Summary")))
    date_range = " – ".join(value for value in (packet.get("start_date"), packet.get("end_date")) if value)
    range_html = f"<p class=\"range\">Date range: {escape(date_range)}</p>" if date_range else ""
    sections_html: list[str] = []
    for section in packet.get("sections", []):
        items = []
        for fact in section.get("facts", []):
            citation = fact["citation"]
            href = escape(str(citation["href"]), quote=True)
            items.append(
                f'<li><strong>{escape(str(fact["kind"]))}:</strong> {escape(str(fact["text"]))} '
                f'<a href="{href}">{escape(str(citation["source"]))} · '
                f'{escape(str(citation["date"]))}</a></li>'
            )
        user_notes = str(section.get("user_notes", "")).strip()
        if user_notes:
            items.append(f'<li class="user-note"><strong>Your note (user-entered):</strong><br>{escape(user_notes).replace(chr(10), "<br>")}</li>')
        if not items:
            items.append('<li class="empty">No entries selected.</li>')
        sections_html.append(f'<section><h2>{escape(str(section["title"]))}</h2><ul>{"".join(items)}</ul></section>')

    source_html = []
    for source in packet.get("sources", []):
        source_html.append(
            f'<article id="source-{escape(str(source["anchor_id"]), quote=True)}">'
            f'<h3>{escape(str(source["source"]))} · {escape(str(source["date"]))}</h3>'
            f'<blockquote>{escape(str(source["quote"]))}</blockquote></article>'
        )
    if not source_html:
        source_html.append("<p>No sourced facts were selected.</p>")

    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{title}</title><style>'
        'body{font:16px/1.5 system-ui,sans-serif;color:#17212b;max-width:850px;margin:2rem auto;padding:0 1rem}'
        'h1{font-size:2rem}h2{border-bottom:1px solid #ccd5dc;padding-bottom:.35rem;margin-top:2rem}'
        'li{margin:.65rem 0}.user-note{background:#f3f6f8;padding:.7rem;list-style:none}'
        '.empty{color:#697780}a{color:#145a80}blockquote{margin:.5rem 0;padding-left:1rem;border-left:3px solid #bac8d1}'
        '@media print{body{margin:0;max-width:none}.print-control{display:none}a{color:inherit;text-decoration:none}section,article{break-inside:avoid}}'
        '</style></head><body><button class="print-control" onclick="window.print()">Print / Save as PDF</button>'
        f'<h1>{title}</h1>{range_html}'
        '<p>For discussion with the care team. Sourced facts and your notes are labeled separately.</p>'
        f'{"".join(sections_html)}<section><h2>Source excerpts</h2>{"".join(source_html)}</section>'
        '</body></html>'
    )
