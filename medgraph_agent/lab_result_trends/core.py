"""Map laboratory rows for a patient trend view and its source-preserving export."""

from __future__ import annotations

import csv
import io
import json
from datetime import date
from pathlib import Path
from typing import Any

from medgraph_agent.lab_trends.core import load_results

SAMPLE_PATH = Path(__file__).resolve().parent / "fixtures" / "fictitious-patient.json"
EXPORT_HEADERS = (
    "采样日期",
    "检验指标",
    "检验结果",
    "单位",
    "检验机构",
    "参考范围",
    "来源报告",
    "来源记录",
)


def _number_label(value: float | None) -> str:
    return "—" if value is None else f"{value:g}"


def _reference_label(raw: dict[str, Any], value: float | None, unit: str) -> str:
    if raw.get("reference_text"):
        return str(raw["reference_text"])
    low = raw.get("reference_low", raw.get("ref_low"))
    high = raw.get("reference_high", raw.get("ref_high"))
    reference_range = raw.get("reference_range")
    if isinstance(reference_range, dict):
        low = reference_range.get("low", low)
        high = reference_range.get("high", high)
    if low in (None, "") and high in (None, "") and reference_range:
        return str(reference_range)
    if low in (None, "") or high in (None, ""):
        return "—"
    return f"{_number_label(float(low))}–{_number_label(float(high))}{f' {unit}' if unit else ''}"


def load_sample_dataset(path: str | Path = SAMPLE_PATH) -> dict[str, Any]:
    """Load the fictional patient and validate every result using the shared lab mapper."""
    input_path = Path(path)
    dataset = json.loads(input_path.read_text(encoding="utf-8"))
    patient = dataset.get("patient")
    reports = dataset.get("reports")
    if not isinstance(patient, dict) or not patient.get("patient_id") or not patient.get("name"):
        raise ValueError(f"{input_path}: patient must include patient_id and name")
    if not isinstance(reports, list) or not isinstance(dataset.get("results"), list):
        raise TypeError(f"{input_path}: reports and results must be arrays")

    reports_by_id = {str(report["report_id"]): report for report in reports}
    parsed = load_results(input_path)
    records = []
    for result in parsed:
        raw = result.raw
        report_id = str(raw.get("report_id", ""))
        report = reports_by_id.get(report_id)
        if report is None or result.source_row not in report.get("source_rows", []):
            raise ValueError(f"{input_path}:{result.source_row}: source report mapping is missing")
        qualitative_value = str(raw.get("qualitative_value") or "").strip()
        raw_value = raw.get("value")
        result_text = qualitative_value or (
            str(raw_value).strip()
            if result.value is not None and isinstance(raw_value, str)
            else _number_label(result.value)
        )
        records.append(
            {
                "date": result.date,
                "analyte": result.analyte,
                "value": result.value,
                "qualitative_value": qualitative_value,
                "result_text": result_text,
                "result_kind": "numeric" if result.value is not None else (
                    "qualitative" if qualitative_value else "missing"
                ),
                "unit": result.unit,
                "institution": str(
                    raw.get("institution")
                    or raw.get("organization")
                    or raw.get("institution_name")
                    or raw.get("机构")
                    or raw.get("医疗机构")
                    or raw.get("医院")
                    or ""
                ),
                "reference_low": result.reference_low,
                "reference_high": result.reference_high,
                "reference_text": raw.get("reference_text", ""),
                "reference_display": _reference_label(raw, result.value, result.unit),
                "status": result.status,
                "report_id": report_id,
                "report_title": str(report.get("title", result.source)),
                "source_row": result.source_row,
                "source_quote": str(raw.get("source_quote", "")),
            }
        )
    records.sort(key=lambda record: (record["date"], record["source_row"]))
    return {"patient": patient, "reports": reports, "records": records}


def select_results(
    records: list[dict[str, Any]],
    *,
    analyte: str = "",
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict[str, Any]]:
    """Filter only by the explicitly selected analyte and inclusive sample dates."""
    start = date.fromisoformat(start_date) if start_date else None
    end = date.fromisoformat(end_date) if end_date else None
    if start and end and start > end:
        raise ValueError("start_date must not be after end_date")
    return [
        record
        for record in records
        if (not analyte or record["analyte"] == analyte)
        and (not start or date.fromisoformat(record["date"]) >= start)
        and (not end or date.fromisoformat(record["date"]) <= end)
    ]


def export_csv(records: list[dict[str, Any]]) -> str:
    """Export the visible records with Simplified Chinese column names."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(EXPORT_HEADERS)
    for record in records:
        writer.writerow(
            (
                record["date"],
                record["analyte"],
                "" if record["result_kind"] == "missing" else record["result_text"],
                record["unit"],
                record.get("institution", ""),
                "" if record["reference_display"] == "—" else record["reference_display"],
                record["report_title"],
                record["source_row"],
            )
        )
    return output.getvalue()
