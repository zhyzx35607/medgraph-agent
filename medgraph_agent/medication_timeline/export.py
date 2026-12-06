"""将用药时间线导出为中文 CSV 或 Markdown 清单。"""

from __future__ import annotations

import csv
import html
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from io import StringIO

from .core import UNKNOWN, MedicationRecord


def _note_for(record: MedicationRecord, notes: Mapping[str, str] | None) -> str:
    if not notes:
        return ""
    value = notes.get(record.id, "")
    return str(value or "")


def _source_text(record: MedicationRecord) -> str:
    return record.source_reference or record.source_quote or UNKNOWN


def _source_markdown(record: MedicationRecord) -> str:
    label = record.source_reference or record.source_quote or UNKNOWN
    if record.source_url:
        escaped_label = label.replace("]", r"\]")
        escaped_url = record.source_url.replace(")", r"\)")
        return f"[{escaped_label}]({escaped_url})"
    return label


def render_csv(records: Iterable[MedicationRecord], notes: Mapping[str, str] | None = None) -> str:
    """生成中文表头的 CSV，来源链接单独保留为可追溯字段。"""

    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(
        (
            "记录ID",
            "患者",
            "记录日期",
            "药名",
            "剂量",
            "频次",
            "开始日期",
            "停止日期",
            "核对备注",
            "原文摘录",
            "来源",
            "来源链接",
        )
    )
    for record in records:
        writer.writerow(
            (
                record.id,
                record.patient_id or UNKNOWN,
                record.date,
                record.medication_name,
                record.dose,
                record.frequency,
                record.start_date,
                record.stop_date,
                _note_for(record, notes),
                record.source_quote or UNKNOWN,
                record.source_reference or UNKNOWN,
                record.source_url,
            )
        )
    return output.getvalue()


def render_markdown(records: Iterable[MedicationRecord], notes: Mapping[str, str] | None = None) -> str:
    """生成适合患者核对的中文清单，原始来源保持可点击。"""

    lines = [
        "| 记录日期 | 药名 | 剂量 | 频次 | 开始日期 | 停止日期 | 核对备注 | 原文摘录 | 来源 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for record in records:
        values = [
            record.date,
            record.medication_name,
            record.dose,
            record.frequency,
            record.start_date,
            record.stop_date,
            _note_for(record, notes) or UNKNOWN,
            record.source_quote or UNKNOWN,
            _source_markdown(record),
        ]
        cells = [
            html.escape(str(value), quote=False).replace("|", "\\|").replace("\n", " ") for value in values
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def records_with_notes(
    records: Iterable[MedicationRecord], notes: Mapping[str, str] | None = None
) -> list[dict[str, str]]:
    """返回导出前的扁平字典，适合 API JSON 响应。"""

    result: list[dict[str, str]] = []
    for record in records:
        value = {key: str(item) for key, item in asdict(record).items()}
        value["date"] = record.date
        value["note"] = _note_for(record, notes)
        result.append(value)
    return result
