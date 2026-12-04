"""Print-friendly family history handouts."""

from __future__ import annotations

import html
from urllib.parse import quote, urlsplit

from medgraph_agent.family_history.core import Condition, FamilyHistoryStore, Relative


def render_markdown(history: FamilyHistoryStore, side: str | None = None) -> str:
    lines = [
        "# Family Health History",
        "",
        "Patient-reported information for discussion with the care team.",
        "",
    ]
    for relationship, relatives in history.grouped(side).items():
        lines.extend((f"## {_markdown(relationship)}", ""))
        for relative, conditions in relatives:
            lines.append(
                f"- **Relative:** {_markdown(relative.relationship)} "
                f"(**Family side:** {_markdown(relative.side)})"
            )
            if not conditions:
                lines.append("  - No conditions recorded")
            for condition in conditions:
                lines.append(f"  - **Condition:** {_markdown(condition.condition)}")
                lines.append(f"    **Approximate age at diagnosis:** {_age_label(condition)}")
                if condition.source_note:
                    lines.append(f"    **Source note:** {_markdown_source(condition.source_note)}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_html(history: FamilyHistoryStore, side: str | None = None) -> str:
    groups = []
    for relationship, relatives in history.grouped(side).items():
        relatives_html = "".join(_relative_html(relative, conditions) for relative, conditions in relatives)
        groups.append(f"<section><h2>{html.escape(relationship)}</h2>{relatives_html}</section>")
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Family Health History</title>
  <style>
    body { color: #20252b; font: 16px/1.5 Arial, sans-serif; margin: 2rem auto; max-width: 46rem; padding: 0 1rem; }
    h1 { font-size: 1.65rem; margin-bottom: .25rem; }
    h2 { border-bottom: 1px solid #aeb7c1; font-size: 1.2rem; margin: 1.5rem 0 .5rem; padding-bottom: .25rem; }
    .notice { color: #394b5d; }
    .relative { break-inside: avoid; margin: .75rem 0 1rem; }
    .side { color: #526273; font-size: .92rem; }
    ul { margin: .35rem 0; padding-left: 1.4rem; }
    @media print { body { margin: 0; max-width: none; padding: 0; } a { color: inherit; text-decoration: none; } }
  </style>
</head>
<body>
  <h1>Family Health History</h1>
  <p class="notice">Patient-reported information for discussion with the care team.</p>
  {groups}
</body>
</html>
""".replace("{groups}", "\n  ".join(groups))


def _relative_html(relative: Relative, conditions: list[Condition]) -> str:
    rows = "".join(_condition_html(condition) for condition in conditions)
    if not rows:
        rows = "<li>No conditions recorded</li>"
    return (
        f'<div class="relative"><p><strong>Relative:</strong> {html.escape(relative.relationship)} '
        f'<span class="side">(Family side: {html.escape(relative.side)})</span></p>'
        f"<ul>{rows}</ul></div>"
    )


def _condition_html(condition: Condition) -> str:
    age = html.escape(_age_label(condition))
    source = ""
    if condition.source_note:
        note = html.escape(condition.source_note)
        href = _safe_href(condition.source_note)
        reference = (
            f'Source note: <a href="{html.escape(href, quote=True)}">{note}</a>'
            if href
            else f"Source note: {note}"
        )
        source = f" <span>({reference})</span>"
    return (
        f"<li><strong>Condition:</strong> {html.escape(condition.condition)}. "
        f"<strong>Approximate age at diagnosis:</strong> {age}.{source}</li>"
    )


def _age_label(condition: Condition) -> str:
    return "Unknown" if condition.age_at_diagnosis is None else str(condition.age_at_diagnosis)


def _markdown(value: str) -> str:
    text = " ".join(value.splitlines())
    return "`" + text.replace("`", "\\`") + "`"


def _markdown_source(value: str) -> str:
    href = _safe_href(value)
    if href:
        return f"[Source note]({quote(href, safe='/:#?=&%')}) — {_markdown(value)}"
    return _markdown(value)


def _safe_href(value: str) -> str | None:
    parsed = urlsplit(value)
    if parsed.scheme in ("http", "https") or (not parsed.scheme and not parsed.netloc):
        return value
    return None
