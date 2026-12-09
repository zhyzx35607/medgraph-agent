"""按日期整理已选健康记录，并生成可打印的时间线页面。"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from html import escape
from typing import Any
from urllib.parse import urlparse

_KIND_LABELS = {
    "visit": "就诊",
    "lab": "检验",
    "medication": "用药",
    "symptom": "症状",
}


def _date_value(value: Any, field: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text or text.casefold() in {"unknown", "undated", "none", "n/a", "未记录", "日期不详"}:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO date (YYYY-MM-DD)") from exc


def filter_records(
    records: Iterable[Mapping[str, Any]],
    *,
    selected_ids: Sequence[str] | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    record_types: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """筛选个人选定的记录，日期范围两端均包含。未注明日期的记录放在范围外。"""

    start = _date_value(start_date, "start_date")
    end = _date_value(end_date, "end_date")
    if start and end and start > end:
        raise ValueError("start_date must not be after end_date")

    selected = {str(value) for value in selected_ids} if selected_ids is not None else None
    kinds = {str(value).casefold() for value in record_types} if record_types is not None else None
    result: list[dict[str, Any]] = []
    for record in records:
        record_id = str(record.get("id") or "")
        if selected is not None and record_id not in selected:
            continue
        kind = str(record.get("kind") or record.get("type") or "其他").casefold()
        if kinds is not None and kind not in kinds:
            continue
        record_day = _date_value(record.get("date"), "record.date")
        if record_day is None and (start is not None or end is not None):
            continue
        if start is not None and record_day is not None and record_day < start:
            continue
        if end is not None and record_day is not None and record_day > end:
            continue
        result.append(dict(record))

    return sorted(
        result,
        key=lambda record: (
            _date_value(record.get("date"), "record.date") is None,
            _date_value(record.get("date"), "record.date") or date.max,
            str(record.get("id") or ""),
        ),
    )


def group_records_by_date(records: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """按发生日期升序分组，未注明日期的记录排在末尾。"""

    grouped: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    sorted_records = sorted(
        (dict(record) for record in records),
        key=lambda record: (
            _date_value(record.get("date"), "record.date") is None,
            _date_value(record.get("date"), "record.date") or date.max,
            str(record.get("id") or ""),
        ),
    )
    for record in sorted_records:
        record_day = _date_value(record.get("date"), "record.date")
        date_label = record_day.isoformat() if record_day else "日期未记录"
        grouped.setdefault(date_label, []).append(record)
    return [{"date": date_label, "records": items} for date_label, items in grouped.items()]


def _safe_source_url(value: Any) -> str:
    url = str(value or "").strip()
    parsed = urlparse(url)
    if (url.startswith("/") and not url.startswith("//")) or parsed.scheme in {"http", "https"}:
        return url
    return ""


def render_html(
    patient_name: str,
    records: Iterable[Mapping[str, Any]],
    *,
    selected_ids: Sequence[str] | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    record_types: Sequence[str] | None = None,
) -> str:
    """输出含日期、摘要和来源链接的打印页面。"""

    visible = filter_records(
        records,
        selected_ids=selected_ids,
        start_date=start_date,
        end_date=end_date,
        record_types=record_types,
    )
    groups = group_records_by_date(visible)
    range_text = "至".join(
        value.isoformat() if isinstance(value, date) else str(value)
        for value in (start_date, end_date)
        if value not in (None, "")
    ) or "全部日期"

    sections: list[str] = []
    for group in groups:
        cards: list[str] = []
        for record in group["records"]:
            kind_value = str(record.get("kind") or record.get("type") or "其他")
            kind = escape(_KIND_LABELS.get(kind_value.casefold(), kind_value))
            title = escape(str(record.get("title") or "记录"))
            summary = escape(str(record.get("summary") or record.get("text") or ""))
            source = escape(str(record.get("source") or record.get("source_label") or "来源记录"))
            source_url = _safe_source_url(record.get("source_url") or record.get("href"))
            source_display = (
                f'<a href="{escape(source_url, quote=True)}">{source}</a>'
                if source_url
                else source
            )
            cards.append(
                "<article class=\"record\">"
                f"<p class=\"record-heading\"><span>{kind}</span><strong>{title}</strong></p>"
                f"<p class=\"summary\">{summary}</p>"
                f"<p class=\"source\">来源：{source_display}</p>"
                "</article>"
            )
        sections.append(
            f"<section class=\"day\"><h2>{escape(group['date'])}</h2>{''.join(cards)}</section>"
        )

    empty_message = "<p>所选条件内没有记录。</p>" if not visible else ""
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{escape(patient_name)}就诊时间线</title><style>"
        "body{font-family:Arial,'Noto Sans CJK SC',sans-serif;color:#202a35;margin:2rem auto;max-width:900px;padding:0 1.25rem}"
        "button{font:inherit;padding:.5rem .85rem;margin:.5rem 0;border:1px solid #9aa7b8;border-radius:6px;background:#f4f7fa;color:#202a35;cursor:pointer}"
        "h1{font-size:1.65rem;margin-bottom:.3rem}.meta{color:#52606d;margin-top:0}"
        ".day{border-left:2px solid #c9d8e6;margin:1.5rem 0;padding-left:1rem;break-inside:avoid}"
        ".day h2{font-size:1.1rem;margin:0 0 .7rem}.record{border:1px solid #d8e0e8;border-radius:8px;padding:.65rem .8rem;margin:.6rem 0;break-inside:avoid}"
        ".record-heading{display:flex;gap:.65rem;align-items:baseline;margin:0}.record-heading span{font-size:.8rem;color:#425d76}.summary{white-space:pre-wrap;margin:.45rem 0}.source{font-size:.85rem;color:#52606d;margin:.4rem 0 0}"
        "a{color:#174e78}@media print{body{margin:0;max-width:none;padding:0}button{display:none}a{color:inherit;text-decoration:none}.record{border-color:#aab5c0}"
        ".day{border-left-color:#8995a1}}</style></head><body>"
        f"<h1>{escape(patient_name)}的就诊时间线</h1><button type=\"button\" onclick=\"window.print()\">打印</button>"
        f"<p class=\"meta\">日期范围：{escape(range_text)}　记录数：{len(visible)}</p>"
        f"{empty_message}{''.join(sections)}</body></html>"
    )

