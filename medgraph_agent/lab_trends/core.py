"""Import dated lab results and calculate source-linked analyte trends."""

from __future__ import annotations

import csv
import json
import math
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class LabResult:
    """A single imported lab row, including its original values for inspection."""

    date: str
    analyte: str
    value: float | None
    unit: str
    reference_low: float | None
    reference_high: float | None
    source: str
    source_row: str
    row_number: int
    raw: dict[str, Any]
    qualitative_value: str = ""

    @property
    def status(self) -> str:
        if self.value is None or self.reference_low is None or self.reference_high is None:
            return "unknown"
        if self.value < self.reference_low:
            return "low"
        if self.value > self.reference_high:
            return "high"
        return "in_range"


@dataclass(frozen=True)
class TrendPoint:
    """A lab row with its change from the preceding non-missing result."""

    result: LabResult
    change: float | None
    percent_change: float | None

    @property
    def date(self) -> str:
        return self.result.date

    @property
    def analyte(self) -> str:
        return self.result.analyte

    @property
    def value(self) -> float | None:
        return self.result.value

    @property
    def unit(self) -> str:
        return self.result.unit

    @property
    def reference_low(self) -> float | None:
        return self.result.reference_low

    @property
    def reference_high(self) -> float | None:
        return self.result.reference_high

    @property
    def source(self) -> str:
        return self.result.source

    @property
    def source_row(self) -> str:
        return self.result.source_row

    @property
    def status(self) -> str:
        return self.result.status


_MISSING = {"", "na", "n/a", "null", "none", "--", "—", "."}
_RANGE = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(-?\d+(?:\.\d+)?)", re.IGNORECASE
)


def _number(value: Any, label: str, location: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, str) and value.strip().lower() in _MISSING:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{location}: {label} must be numeric or blank, got {value!r}") from error
    if not math.isfinite(number):
        raise ValueError(f"{location}: {label} must be finite, got {value!r}")
    return number


def _date(value: Any, location: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{location}: date is required")
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        for year_index, month_index, day_index in ((0, 1, 2), (2, 0, 1), (2, 1, 0)):
            components = text.split("/")
            if len(components) != 3:
                break
            try:
                return date(
                    int(components[year_index]),
                    int(components[month_index]),
                    int(components[day_index]),
                ).isoformat()
            except ValueError:
                continue
    raise ValueError(f"{location}: date must be a valid calendar date, got {text!r}")


def _reference_range(row: dict[str, Any], location: str) -> tuple[float | None, float | None]:
    low_value = row.get("reference_low", row.get("ref_low"))
    high_value = row.get("reference_high", row.get("ref_high"))
    reference_range = row.get("reference_range")
    if isinstance(reference_range, dict):
        low_value = reference_range.get("low", low_value)
        high_value = reference_range.get("high", high_value)
    elif reference_range not in (None, "") and low_value in (None, "") and high_value in (None, ""):
        match = _RANGE.match(str(reference_range))
        if not match:
            raise ValueError(f"{location}: reference_range must contain a low and high value")
        low_value, high_value = match.groups()
    low = _number(low_value, "reference_low", location)
    high = _number(high_value, "reference_high", location)
    if low is not None and high is not None and low > high:
        raise ValueError(f"{location}: reference_low must not exceed reference_high")
    return low, high


def _result(row: dict[str, Any], path: Path, row_number: int) -> LabResult:
    location = f"{path}:{row_number}"
    analyte = str(row.get("analyte", "")).strip()
    if not analyte:
        raise ValueError(f"{location}: analyte is required")
    source = str(row.get("source") or path.name).strip()
    source_row = str(row.get("source_row") or row.get("row_id") or f"{path.name}:row {row_number}").strip()
    low, high = _reference_range(row, location)
    raw_value = row.get("value")
    qualitative_value = str(row.get("qualitative_value") or "").strip()
    value = None
    if raw_value is not None and not (
        isinstance(raw_value, str) and raw_value.strip().lower() in _MISSING
    ):
        try:
            float(raw_value)
        except (TypeError, ValueError):
            if isinstance(raw_value, str):
                qualitative_value = qualitative_value or raw_value.strip()
            else:
                value = _number(raw_value, "value", location)
        else:
            value = _number(raw_value, "value", location)
            qualitative_value = ""
    raw = dict(row)
    raw["qualitative_value"] = qualitative_value
    return LabResult(
        date=_date(row.get("date"), location),
        analyte=analyte,
        value=value,
        unit=str(row.get("unit") or "").strip(),
        reference_low=low,
        reference_high=high,
        source=source,
        source_row=source_row,
        row_number=row_number,
        raw=raw,
        qualitative_value=qualitative_value,
    )


def load_results(path: str | Path) -> list[LabResult]:
    """Load CSV or JSON lab rows. JSON accepts an array or an object with ``results``."""
    input_path = Path(path)
    suffix = input_path.suffix.lower()
    if suffix == ".csv":
        with input_path.open(newline="", encoding="utf-8-sig") as stream:
            rows = list(csv.DictReader(stream))
        return [_result(row, input_path, number) for number, row in enumerate(rows, 2)]
    if suffix in {".json", ".jsonl"}:
        if suffix == ".jsonl":
            with input_path.open(encoding="utf-8") as stream:
                rows = [json.loads(line) for line in stream if line.strip()]
        else:
            with input_path.open(encoding="utf-8") as stream:
                data = json.load(stream)
            if isinstance(data, list):
                rows = data
            elif isinstance(data, dict):
                rows = data.get("results", [])
            else:
                raise ValueError(f"{input_path}: JSON must be an array of result objects or an object with a results array")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError(f"{input_path}: JSON must be an array of result objects or an object with a results array")
        return [_result(row, input_path, number) for number, row in enumerate(rows, 1)]
    raise ValueError(f"{input_path}: expected a .csv, .json, or .jsonl file")


def group_trends(results: list[LabResult]) -> dict[str, list[TrendPoint]]:
    """Group chronologically by analyte and unit, retaining missing-value gaps."""
    groups: dict[tuple[str, str], list[LabResult]] = {}
    units_by_analyte: dict[str, set[str]] = {}
    for result in results:
        group_key = (result.analyte, result.unit)
        groups.setdefault(group_key, []).append(result)
        units_by_analyte.setdefault(result.analyte, set()).add(result.unit)

    trends: dict[str, list[TrendPoint]] = {}
    for (analyte, unit), rows in groups.items():
        rows.sort(key=lambda result: (result.date, result.row_number))
        previous_value: float | None = None
        points = []
        for result in rows:
            change = None
            percent_change = None
            if result.value is not None:
                if previous_value is not None:
                    change = result.value - previous_value
                    if previous_value != 0:
                        percent_change = change / abs(previous_value) * 100
                previous_value = result.value
            points.append(TrendPoint(result, change, percent_change))
        if len(units_by_analyte[analyte]) > 1:
            unit_label = unit or "单位未注明"
            trend_name = f"{analyte}（{unit_label}）"
        else:
            trend_name = analyte
        trends[trend_name] = points
    return trends
