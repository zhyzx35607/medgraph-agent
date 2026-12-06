"""Self-contained HTML rendering for lab trend reports."""

from __future__ import annotations

import html
import json
import math
from collections.abc import Sequence
from datetime import date, datetime
from urllib.parse import urlparse

from .core import LabResult, group_trends


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def _number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _fmt(value: object) -> str:
    number = _number(value)
    if number is None:
        return "—"
    return f"{number:g}"


def _source_link(source: object, label: str | None = None) -> str:
    source_text = _text(source)
    escaped = html.escape(label if label is not None else source_text)
    parsed = urlparse(source_text)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        href = html.escape(source_text, quote=True)
        return f'<a href="{href}" rel="noopener noreferrer">{escaped}</a>'
    return escaped or "Unknown source"


def _raw_text(result: LabResult) -> str:
    raw = getattr(result, "raw", None)
    if raw is None:
        raw = {
            "date": _text(result.date),
            "analyte": _text(result.analyte),
            "value": result.value,
            "unit": _text(result.unit),
            "reference_low": result.reference_low,
            "reference_high": result.reference_high,
            "source": _text(result.source),
        }
    if isinstance(raw, str):
        return raw
    return json.dumps(raw, ensure_ascii=False, sort_keys=True, default=str)


def _row_id(result: LabResult, index_by_identity: dict[int, int]) -> str:
    return f"lab-row-{index_by_identity[id(result)]}"


def _chart(points: Sequence[object], index_by_identity: dict[int, int], chart_id: str) -> str:
    width, height = 820, 340
    left, right, top, bottom = 64, 790, 28, 278
    results = [point.result for point in points]
    values = [_number(result.value) for result in results]
    lows = [_number(result.reference_low) for result in results]
    highs = [_number(result.reference_high) for result in results]
    scale_values = [v for v in (*values, *lows, *highs) if v is not None]
    if scale_values:
        low = min(scale_values)
        high = max(scale_values)
    else:
        low, high = 0.0, 1.0
    padding = (high - low) * 0.12 or max(abs(high) * 0.08, 1.0)
    low -= padding
    high += padding

    def x_at(index: int) -> float:
        if len(points) < 2:
            return (left + right) / 2
        return left + (right - left) * index / (len(points) - 1)

    def y_at(value: float) -> float:
        return bottom - (value - low) * (bottom - top) / (high - low)

    fragments = [
        f'<svg class="chart" id="{html.escape(chart_id, quote=True)}" viewBox="0 0 {width} {height}" role="img" aria-label="Lab result trend chart">',
        f'<text class="axis-title" x="12" y="18">{html.escape(_text(results[0].unit) if results else "Value")}</text>',
    ]
    for tick in range(5):
        value = high - (high - low) * tick / 4
        y = y_at(value)
        fragments.append(f'<line class="grid" x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" />')
        fragments.append(f'<text class="tick" x="{left - 9}" y="{y + 4:.1f}" text-anchor="end">{_fmt(value)}</text>')

    # Draw a reference-band polygon for every adjacent pair. Each sample keeps
    # its own range, so changing laboratory ranges are visible over time.
    if len(points) == 1:
        band_indices = [(0, 0, left, right)]
    else:
        band_indices = [
            (index, index + 1, x_at(index), x_at(index + 1))
            for index in range(len(points) - 1)
        ]
    for first, second, x1, x2 in band_indices:
        lo1, hi1 = lows[first], highs[first]
        lo2, hi2 = lows[second], highs[second]
        if lo1 is None or hi1 is None or lo2 is None or hi2 is None:
            continue
        polygon = " ".join(
            f"{x:.1f},{y:.1f}"
            for x, y in (
                (x1, y_at(hi1)), (x2, y_at(hi2)),
                (x2, y_at(lo2)), (x1, y_at(lo1)),
            )
        )
        fragments.append(f'<polygon class="reference-band" points="{polygon}" />')

    path_parts: list[str] = []
    previous_value: float | None = None
    for index, value in enumerate(values):
        if value is None:
            previous_value = None
            continue
        command = "L" if previous_value is not None else "M"
        path_parts.append(f"{command} {x_at(index):.1f} {y_at(value):.1f}")
        previous_value = value
    if path_parts:
        fragments.append(f'<path class="trend-line" d="{" ".join(path_parts)}" />')

    count = len(points)
    label_step = max(1, math.ceil(count / 8))
    for index, point in enumerate(points):
        result = point.result
        x = x_at(index)
        date_label = _text(result.date)
        if values[index] is None:
            row_href = f"#{_row_id(result, index_by_identity)}"
            fragments.append(
                f'<a href="{row_href}" aria-label="Inspect missing source row for {html.escape(date_label, quote=True)}">'
                f'<line class="missing-mark" x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{bottom}" />'
                f'<text class="missing-label" x="{x:.1f}" y="{top + 13}" text-anchor="middle">Missing</text>'
                "</a>"
            )
        else:
            row_href = f"#{_row_id(result, index_by_identity)}"
            fragments.append(
                f'<a href="{row_href}" aria-label="Inspect source row for {html.escape(date_label, quote=True)}">'
                f'<circle class="point" cx="{x:.1f}" cy="{y_at(values[index]):.1f}" r="6" />'
                "</a>"
            )
            change = _number(getattr(point, "change", None))
            if change is not None:
                unit = _text(result.unit)
                change_label = f"{change:+g}" + (f" {unit}" if unit else "")
                fragments.append(f'<text class="change-marker" x="{x:.1f}" y="{y_at(values[index]) - 11:.1f}" text-anchor="middle">{html.escape(change_label)}</text>')
        if index % label_step == 0 or index == count - 1:
            fragments.append(f'<text class="date-label" x="{x:.1f}" y="{bottom + 22}" text-anchor="middle">{html.escape(date_label)}</text>')
    fragments.append('</svg>')
    return "".join(fragments)


def _trend_panel(
    analyte: str,
    points: Sequence[object],
    index_by_identity: dict[int, int],
    panel_index: int,
    included: bool,
) -> str:
    safe_analyte = html.escape(analyte)
    hidden_attribute = "" if included else " hidden"
    checked_attribute = " checked" if included else ""
    chart_id = f"trend-chart-{panel_index}"
    rows = []
    for point in points:
        result = point.result
        row_id = _row_id(result, index_by_identity)
        change = _number(getattr(point, "change", None))
        delta = "—" if change is None else f"{change:+g} {_text(result.unit)}".strip()
        rows.append(
            f'<tr id="{row_id}">'
            f'<td>{html.escape(_text(result.date))}</td>'
            f'<td>{html.escape(_fmt(result.value))}</td>'
            f'<td>{html.escape(_text(result.unit))}</td>'
            f'<td>{html.escape(_fmt(result.reference_low))}–{html.escape(_fmt(result.reference_high))}</td>'
            f'<td>{html.escape(result.status.replace("_", " "))}</td>'
            f'<td>{html.escape(delta)}</td>'
            f'<td>{_source_link(result.source)}</td>'
            f'<td>{html.escape(_text(result.source_row))}</td>'
            f'<td><details><summary>View row</summary><pre>{html.escape(_raw_text(result))}</pre></details></td>'
            '</tr>'
        )
    latest_date = max((_text(point.result.date) for point in points), default="")
    sources = ", ".join(dict.fromkeys(_text(point.result.source) for point in points if _text(point.result.source)))
    source_text = html.escape(sources or "No source recorded")
    sheet_rows = []
    for point in points:
        result = point.result
        change = _number(getattr(point, "change", None))
        delta = "—" if change is None else f"{change:+g} {_text(result.unit)}".strip()
        sheet_rows.append(
            f'<li>{html.escape(_text(result.date))} · {html.escape(_fmt(result.value))} '
            f'{html.escape(_text(result.unit))} · Reference '
            f'{html.escape(_fmt(result.reference_low))}–{html.escape(_fmt(result.reference_high))} · '
            f'{html.escape(result.status.replace("_", " "))} · Change {html.escape(delta)} · '
            f'{_source_link(result.source)} (row {html.escape(_text(result.source_row))})</li>'
        )
    return (
        f'<section class="trend-panel" data-analyte="{html.escape(analyte, quote=True)}"{hidden_attribute}>'
        f'<h2>{safe_analyte}</h2>'
        f'<p class="trend-meta">{len(points)} dated rows · Latest {html.escape(latest_date)} · Sources {source_text}</p>'
        f'{_chart(points, index_by_identity, chart_id)}'
        f'<label class="include-trend"><input type="checkbox" class="sheet-select" value="{html.escape(analyte, quote=True)}"{checked_attribute}> Include in discussion sheet</label>'
        '<h3>Source rows</h3>'
        '<div class="table-wrap"><table><thead><tr><th>Date</th><th>Value</th><th>Unit</th><th>Reference range</th><th>Range status</th><th>Change</th><th>Source</th><th>Source row</th><th>Original row</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
        f'<template class="sheet-summary" data-analyte="{html.escape(analyte, quote=True)}">'
        f'<h3>{safe_analyte}</h3><p>Supporting sources: {source_text}</p>'
        f'<ul>{"".join(sheet_rows)}</ul>'
        '</template></section>'
    )


def render_report(
    results: Sequence[LabResult],
    selected_analytes: Sequence[str] | None = None,
    questions: Sequence[str] = (),
) -> str:
    """Return a self-contained, interactive and printable trend report."""
    trends = group_trends(results)
    index_by_identity = {id(result): index for index, result in enumerate(results, start=1)}
    analytes = sorted(trends)
    if not analytes:
        return _empty_report()
    selected = set(selected_analytes or ())
    visible_analyte = next(iter(selected & set(analytes)), analytes[0])
    options = "".join(
        f'<option value="{html.escape(analyte, quote=True)}"{" selected" if analyte == visible_analyte else ""}>{html.escape(analyte)}</option>'
        for analyte in analytes
    )
    panels = "".join(
        _trend_panel(analyte, trends[analyte], index_by_identity, index, analyte in selected)
        for index, analyte in enumerate(analytes)
    )
    question_text = "\n".join(questions)
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lab trends discussion sheet</title>
<style>
:root {{ color-scheme: light; font-family: Inter, "Segoe UI", sans-serif; color: #17212b; background: #f5f7f8; }}
body {{ margin: 0 auto; max-width: 1100px; padding: 28px 20px 56px; }}
h1 {{ margin: 0 0 18px; font-size: 1.8rem; }}
h2 {{ margin: 18px 0 4px; }}
h3 {{ margin: 24px 0 10px; }}
.controls {{ display: flex; gap: 12px; align-items: center; flex-wrap: wrap; padding: 14px; background: white; border: 1px solid #d9e0e5; border-radius: 8px; }}
select, button, textarea {{ font: inherit; }}
select {{ min-width: 220px; padding: 8px; }}
button {{ padding: 8px 14px; cursor: pointer; }}
.trend-panel {{ margin-top: 18px; padding: 20px; background: white; border: 1px solid #d9e0e5; border-radius: 8px; }}
.trend-panel[hidden] {{ display: none; }}
.trend-meta {{ margin-top: 0; color: #52616c; }}
.chart {{ display: block; width: 100%; max-height: 390px; overflow: visible; }}
.grid {{ stroke: #e4e9ec; stroke-width: 1; }}
.tick, .date-label, .axis-title, .missing-label {{ fill: #586772; font-size: 12px; }}
.reference-band {{ fill: #ccebdc; opacity: .72; stroke: #7fb99c; stroke-width: 1; }}
.trend-line {{ fill: none; stroke: #246cbd; stroke-width: 3; stroke-linejoin: round; stroke-linecap: round; }}
.point {{ fill: #fff; stroke: #155a9f; stroke-width: 3; }}
.point:hover {{ r: 8; }}
.change-marker {{ fill: #724c00; font-size: 11px; font-weight: 600; }}
.missing-mark {{ stroke: #a74b3e; stroke-width: 1.5; stroke-dasharray: 5 5; opacity: .7; }}
.missing-label {{ fill: #a74b3e; }}
.include-trend {{ display: inline-flex; gap: 8px; align-items: center; margin: 12px 0; }}
.table-wrap {{ overflow-x: auto; }}
table {{ width: 100%; border-collapse: collapse; font-size: .9rem; }}
th, td {{ border-bottom: 1px solid #dfe5e8; text-align: left; vertical-align: top; padding: 8px; }}
th {{ background: #f3f6f7; white-space: nowrap; }}
pre {{ max-width: 360px; white-space: pre-wrap; overflow-wrap: anywhere; font-size: .8rem; }}
#discussion-sheet {{ margin-top: 28px; padding: 24px; background: white; border: 1px solid #d9e0e5; border-radius: 8px; }}
#sheet-content h3 {{ margin-top: 18px; }}
#questions {{ box-sizing: border-box; width: 100%; min-height: 110px; padding: 10px; }}
#print-questions {{ display: none; white-space: pre-wrap; }}
.empty {{ padding: 24px; background: white; border: 1px solid #d9e0e5; }}
@media print {{
  body {{ max-width: none; padding: 0; background: white; }}
  body.print-sheet > :not(#discussion-sheet) {{ display: none !important; }}
  body.print-sheet #discussion-sheet {{ margin: 0; border: 0; padding: 0; }}
  body.print-sheet #questions, body.print-sheet .sheet-controls {{ display: none; }}
  body.print-sheet #print-questions {{ display: block; border: 1px solid #77818a; min-height: 100px; padding: 10px; }}
  .trend-panel, #discussion-sheet {{ break-inside: avoid; }}
  a {{ color: #111; text-decoration: underline; }}
}}
</style>
</head>
<body>
<h1>Lab result trends</h1>
<div class="controls">
  <label for="analyte-select">Analyte</label><select id="analyte-select">{options}</select>
  <button type="button" id="print-button">Print discussion sheet</button>
</div>
{panels}
<section id="discussion-sheet">
  <h2>Discussion sheet</h2>
  <p>For discussion with a clinician. This sheet does not provide a diagnosis.</p>
  <div id="sheet-content"><p>Select one or more trends to include.</p></div>
  <label for="questions">Questions to discuss</label>
  <textarea id="questions" placeholder="Write questions for your clinician">{html.escape(question_text)}</textarea>
  <div id="print-questions"></div>
  <div class="sheet-controls"><button type="button" id="sheet-print-button">Print this sheet</button></div>
</section>
<script>
const panels = [...document.querySelectorAll('.trend-panel')];
const selector = document.getElementById('analyte-select');
function showSelected() {{
  for (const panel of panels) panel.hidden = panel.dataset.analyte !== selector.value;
}}
selector.addEventListener('change', showSelected);
showSelected();
function updateSheet() {{
  const selected = new Set([...document.querySelectorAll('.sheet-select:checked')].map((box) => box.value));
  const content = document.getElementById('sheet-content');
  const summaries = panels
    .filter((panel) => selected.has(panel.dataset.analyte))
    .map((panel) => panel.querySelector('.sheet-summary').innerHTML);
  content.innerHTML = summaries.length ? summaries.join('') : '<p>Select one or more trends to include.</p>';
}}
document.querySelectorAll('.sheet-select').forEach((box) => box.addEventListener('change', updateSheet));
const questions = document.getElementById('questions');
function syncQuestions() {{ document.getElementById('print-questions').textContent = questions.value || 'No questions added.'; }}
questions.addEventListener('input', syncQuestions);
syncQuestions();
updateSheet();
function printSheet() {{ updateSheet(); document.body.classList.add('print-sheet'); window.print(); }}
document.getElementById('print-button').addEventListener('click', printSheet);
document.getElementById('sheet-print-button').addEventListener('click', printSheet);
window.addEventListener('afterprint', () => document.body.classList.remove('print-sheet'));
</script>
</body>
</html>'''


def _empty_report() -> str:
    return '''<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Lab trends</title></head>
<body><h1>Lab result trends</h1><p class="empty">No dated lab results were found.</p></body></html>'''
