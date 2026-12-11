"""Daily summaries, printable reports, and CSV export for home blood pressure."""

from __future__ import annotations

import csv
import html
import io
import math
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any

_MEASURES = (
    ("systolic", "收缩压", "mmHg"),
    ("diastolic", "舒张压", "mmHg"),
    ("pulse", "脉搏", "次/分"),
)
_MEASURE_LABELS = {field: label for field, label, _unit in _MEASURES}
_MAX_REPORT_DAYS = 3_660


def _parse_day(value: str | date | datetime, field: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field}须为有效日期，格式为 YYYY-MM-DD") from exc


def _record_day(entry: Mapping[str, Any]) -> date:
    recorded_at = entry.get("recorded_at")
    if recorded_at is None or str(recorded_at).strip() == "":
        raise ValueError("血压记录缺少测量时间")
    if isinstance(recorded_at, datetime):
        return recorded_at.date()
    return _parse_day(str(recorded_at)[:10], "测量时间")


def _number(entry: Mapping[str, Any], field: str) -> float:
    value = entry.get(field)
    if isinstance(value, bool):
        raise TypeError(f"血压记录的 {field} 必须为有限数字")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"血压记录的 {field} 必须为有限数字") from exc
    if not math.isfinite(number):
        raise ValueError(f"血压记录的 {field} 必须为有限数字")
    return number


def _prepare(
    entries: Sequence[Mapping[str, Any]],
    start_date: str | date | None,
    end_date: str | date | None,
) -> tuple[date | None, date | None, dict[date, list[Mapping[str, Any]]]]:
    grouped: dict[date, list[Mapping[str, Any]]] = {}
    for entry in entries:
        grouped.setdefault(_record_day(entry), []).append(entry)

    first_record = min(grouped) if grouped else None
    last_record = max(grouped) if grouped else None
    start = _parse_day(start_date, "开始日期") if start_date is not None else first_record
    end = _parse_day(end_date, "结束日期") if end_date is not None else last_record
    if start is not None and end is not None and start > end:
        raise ValueError("开始日期不能晚于结束日期")
    if start is not None and end is not None and (end - start).days + 1 > _MAX_REPORT_DAYS:
        raise ValueError(f"日期范围最多可选 {_MAX_REPORT_DAYS} 天")
    if start is None or end is None:
        return start, end, {}

    selected = {
        day: sorted(rows, key=lambda row: (str(row.get("recorded_at", "")), str(row.get("id", ""))))
        for day, rows in grouped.items()
        if start <= day <= end
    }
    return start, end, selected


def daily_summary(
    entries: Sequence[Mapping[str, Any]],
    start_date: str | date | None = None,
    end_date: str | date | None = None,
) -> list[dict[str, Any]]:
    """Return one row per selected date, leaving missing dates empty."""
    start, end, selected = _prepare(entries, start_date, end_date)
    if start is None or end is None:
        return []

    days = []
    for offset in range((end - start).days + 1):
        current = start + timedelta(days=offset)
        readings = selected.get(current, [])
        summary: dict[str, Any] = {
            "date": current.isoformat(),
            "count": len(readings),
            "readings": readings,
        }
        for field, _label, _unit in _MEASURES:
            values = [_number(reading, field) for reading in readings]
            summary[f"{field}_mean"] = sum(values) / len(values) if values else None
        days.append(summary)
    return days


def _format_number(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}"


def _chart(days: Sequence[Mapping[str, Any]], fields: Sequence[str], title: str, unit: str) -> str:
    width, height = 820, 300
    left, right, top, bottom = 64, 796, 32, 238
    values = [day[f"{field}_mean"] for field in fields for day in days if day[f"{field}_mean"] is not None]
    safe_title = html.escape(title)
    if not values:
        return f'<p class="empty-chart">所选日期范围内没有{safe_title}记录。</p>'

    low, high = min(values), max(values)
    padding = (high - low) * 0.12 or max(abs(high) * 0.08, 1.0)
    low -= padding
    high += padding

    def x_at(index: int) -> float:
        if len(days) < 2:
            return (left + right) / 2
        return left + (right - left) * index / (len(days) - 1)

    def y_at(value: float) -> float:
        return bottom - (value - low) * (bottom - top) / (high - low)

    fragments = [
        f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" aria-label="每日{safe_title}均值趋势图">',
        f'<text class="axis-title" x="12" y="18">{html.escape(unit)}</text>',
    ]
    for tick in range(5):
        value = high - (high - low) * tick / 4
        y = y_at(value)
        fragments.append(f'<line class="grid" x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" />')
        fragments.append(f'<text class="tick" x="{left - 9}" y="{y + 4:.1f}" text-anchor="end">{_format_number(value)}</text>')

    palette = ("#245c81", "#77548d", "#626e7b")
    for measure_index, field in enumerate(fields):
        points = [(index, day[f"{field}_mean"]) for index, day in enumerate(days)]
        path: list[str] = []
        previous = False
        for index, value in points:
            if value is None:
                previous = False
                continue
            command = "L" if previous else "M"
            path.append(f"{command} {x_at(index):.1f} {y_at(value):.1f}")
            previous = True
        color = palette[measure_index % len(palette)]
        if path:
            fragments.append(f'<path class="trend-line" stroke="{color}" d="{" ".join(path)}" />')
        for index, value in points:
            if value is None:
                continue
            day = days[index]
            date_text = str(day["date"])
            anchor = f"#readings-{date_text}"
            label = f"{date_text}，{_MEASURE_LABELS[field]}日均值 {_format_number(value)} {unit}，点击查看原始读数和备注"
            fragments.append(
                f'<a href="{anchor}" aria-label="{html.escape(label, quote=True)}">'
                f'<circle class="point" stroke="{color}" cx="{x_at(index):.1f}" cy="{y_at(value):.1f}" r="5" />'
                f'<title>{html.escape(label)}</title></a>'
            )

    label_step = max(1, math.ceil(len(days) / 8))
    for index, day in enumerate(days):
        if index % label_step == 0 or index == len(days) - 1:
            x = x_at(index)
            fragments.append(f'<text class="date-label" x="{x:.1f}" y="{bottom + 22}" text-anchor="middle">{html.escape(str(day["date"]))}</text>')
    fragments.append("</svg>")
    return "".join(fragments)


def render_print_html(
    entries: Sequence[Mapping[str, Any]],
    start_date: str | date | None = None,
    end_date: str | date | None = None,
    patient_name: str = "",
) -> str:
    """Render a self-contained trend and original-measurement print page."""
    days = daily_summary(entries, start_date, end_date)
    if days:
        selected_start, selected_end = days[0]["date"], days[-1]["date"]
    else:
        selected_start = selected_end = "所选范围内暂无记录"
    title = "家庭血压记录"
    patient = f'<p>姓名：{html.escape(patient_name)}</p>' if patient_name else ""

    daily_table_rows = []
    original_rows = []
    for day in days:
        day_text = html.escape(str(day["date"]))
        daily_table_rows.append(
            f'<tr><th scope="row"><a href="#readings-{day_text}">{day_text}</a></th>'
            f'<td>{day["count"]}</td>'
            f'<td>{_format_number(day["systolic_mean"])}</td>'
            f'<td>{_format_number(day["diastolic_mean"])}</td>'
            f'<td>{_format_number(day["pulse_mean"])}</td></tr>'
        )
        if not day["readings"]:
            original_rows.append(
                f'<tr id="readings-{day_text}"><th scope="row">{day_text}</th>'
                '<td colspan="5" class="missing">无测量记录</td></tr>'
            )
            continue
        for index, reading in enumerate(day["readings"]):
            row_id = f' id="readings-{day_text}"' if index == 0 else ""
            original_rows.append(
                f'<tr{row_id}><th scope="row">{day_text}</th>'
                f'<td>{html.escape(str(reading.get("recorded_at", "")))}</td>'
                f'<td>{_number(reading, "systolic"):g}</td>'
                f'<td>{_number(reading, "diastolic"):g}</td>'
                f'<td>{_number(reading, "pulse"):g}</td>'
                f'<td>{html.escape(str(reading.get("notes", "") or ""))}</td></tr>'
            )

    daily_chart = _chart(days, ("systolic", "diastolic"), "收缩压与舒张压", "mmHg")
    pulse_chart = _chart(days, ("pulse",), "脉搏", "次/分")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
body {{ color: #202a32; font: 16px/1.5 sans-serif; margin: 2rem auto; max-width: 980px; padding: 0 1rem; }}
h1, h2 {{ color: #183b53; }}
.scope {{ color: #53636e; }}
.chart {{ height: auto; max-width: 100%; }}
.grid {{ stroke: #d9e0e4; stroke-width: 1; }}
.axis-title, .tick, .date-label {{ fill: #52616b; font-size: 12px; }}
.trend-line {{ fill: none; stroke-width: 2.5; }}
.point {{ fill: white; stroke-width: 2.5; }}
.legend span {{ margin-right: 1.25rem; }}
.legend .systolic {{ color: #245c81; }}
.legend .diastolic {{ color: #77548d; }}
.missing {{ color: #68757d; }}
table {{ border-collapse: collapse; margin: .75rem 0 1.5rem; width: 100%; }}
th, td {{ border: 1px solid #cbd4d9; padding: .45rem .55rem; text-align: left; vertical-align: top; }}
thead {{ background: #edf2f4; }}
@media print {{ body {{ margin: 0; max-width: none; }} .print-controls {{ display: none; }} a {{ color: inherit; text-decoration: none; }} h2 {{ break-after: avoid; }} tr {{ break-inside: avoid; }} }}
</style>
</head>
<body>
<p class="print-controls"><button type="button" onclick="window.print()">打印或另存为 PDF</button></p>
<h1>{title}</h1>
{patient}
<p class="scope">记录日期：{html.escape(selected_start)} 至 {html.escape(selected_end)}。本页仅整理家庭测量记录，不提供诊断或用药建议。</p>
<h2>每日趋势</h2>
<p>折线显示有测量日期的日均值；缺测日期保留空档。选择图点可跳转查看当天原始读数和备注。</p>
<h3>收缩压与舒张压（mmHg）</h3>
<p class="legend"><span class="systolic">收缩压</span><span class="diastolic">舒张压</span></p>
{daily_chart}
<h3>脉搏（次/分）</h3>
{pulse_chart}
<h2>每日测量汇总</h2>
<table><thead><tr><th>日期</th><th>测量次数</th><th>收缩压均值（mmHg）</th><th>舒张压均值（mmHg）</th><th>脉搏均值（次/分）</th></tr></thead>
<tbody>{"".join(daily_table_rows)}</tbody></table>
<h2>原始测量记录</h2>
<table><thead><tr><th>日期</th><th>实际测量时间</th><th>收缩压（mmHg）</th><th>舒张压（mmHg）</th><th>脉搏（次/分）</th><th>备注</th></tr></thead>
<tbody>{"".join(original_rows)}</tbody></table>
</body>
</html>"""


def export_csv(
    entries: Sequence[Mapping[str, Any]],
    start_date: str | date | None = None,
    end_date: str | date | None = None,
) -> str:
    """Export original rows and daily summaries with explicit units."""
    days = daily_summary(entries, start_date, end_date)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow((
        "日期", "测量时间", "收缩压（mmHg）", "舒张压（mmHg）", "脉搏（次/分）", "备注",
        "当日测量次数", "当日平均收缩压（mmHg）", "当日平均舒张压（mmHg）", "当日平均脉搏（次/分）",
    ))

    def safe_text(value: Any) -> str:
        text = str(value or "")
        first_content = text.lstrip(" \t\r\n")
        if text.startswith(("\t", "\r", "\n")) or first_content.startswith(("=", "+", "-", "@")):
            return "'" + text
        return text

    for day in days:
        summary = (day["count"], *("" if day[f"{field}_mean"] is None else f"{day[f'{field}_mean']:.1f}" for field, _label, _unit in _MEASURES))
        if not day["readings"]:
            writer.writerow((day["date"], "", "", "", "", "", *summary))
            continue
        for reading in day["readings"]:
            writer.writerow((
                day["date"], reading.get("recorded_at", ""),
                f"{_number(reading, 'systolic'):g}",
                f"{_number(reading, 'diastolic'):g}",
                f"{_number(reading, 'pulse'):g}", safe_text(reading.get("notes", "")), *summary,
            ))
    return stream.getvalue()
