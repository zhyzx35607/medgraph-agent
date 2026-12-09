"""SQLite-backed records for patient-entered health measurements."""

from __future__ import annotations

import math
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

_ENTRY_FIELDS = {"metric_name", "value", "unit", "recorded_at", "notes"}
_FIELD_LIMITS = {"patient_id": 120, "metric_name": 120, "unit": 40, "notes": 2_000}
_FIELD_NAMES = {"patient_id": "患者", "metric_name": "指标名称", "unit": "单位", "notes": "备注"}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _text(value: Any, field: str, *, required: bool = True) -> str:
    result = str(value or "").strip()
    if required and not result:
        raise ValueError(f"请填写{_FIELD_NAMES[field]}")
    if len(result) > _FIELD_LIMITS[field]:
        raise ValueError(f"{_FIELD_NAMES[field]}最多填写 {_FIELD_LIMITS[field]} 个字符")
    return result


def _value(value: Any) -> float:
    if isinstance(value, bool):
        raise TypeError("指标数值必须为有限数字")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("指标数值必须为有限数字") from exc
    if not math.isfinite(number):
        raise ValueError("指标数值必须为有限数字")
    return number


def _recorded_date(value: str | date | datetime) -> str:
    if isinstance(value, datetime):
        parsed = value.date()
    elif isinstance(value, date):
        parsed = value
    else:
        try:
            parsed = date.fromisoformat(str(value).strip())
        except ValueError as exc:
            raise ValueError("记录日期须为有效的年月日，格式为 YYYY-MM-DD") from exc
    return parsed.isoformat()


def _date_range(
    start_date: str | date | None, end_date: str | date | None
) -> tuple[str | None, str | None]:
    start = _recorded_date(start_date) if start_date is not None else None
    end = _recorded_date(end_date) if end_date is not None else None
    if start and end and start > end:
        raise ValueError("开始日期不能晚于结束日期")
    return start, end


def default_store_path() -> Path:
    configured = os.environ.get("MEDGRAPH_HEALTH_METRIC_DB")
    if configured:
        return Path(configured).expanduser()
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return data_home / "medgraph-agent" / "health-metrics.sqlite3"


class HealthMetricStore:
    """Small SQLite store for dated, patient-entered numeric measurements."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS health_metric_entries (
                    id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL,
                    metric_name TEXT NOT NULL,
                    value REAL NOT NULL,
                    unit TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS health_metric_patient_date "
                "ON health_metric_entries(patient_id, metric_name, recorded_at, id)"
            )
        self.db_path.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def create_entry(
        self,
        patient_id: str,
        metric_name: str,
        value: float,
        unit: str,
        recorded_at: str | date | datetime,
        notes: str = "",
    ) -> dict[str, Any]:
        timestamp = _now()
        entry = {
            "id": uuid4().hex,
            "patient_id": _text(patient_id, "patient_id"),
            "metric_name": _text(metric_name, "metric_name"),
            "value": _value(value),
            "unit": _text(unit, "unit"),
            "recorded_at": _recorded_date(recorded_at),
            "notes": _text(notes, "notes", required=False),
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO health_metric_entries
                   (id, patient_id, metric_name, value, unit, recorded_at, notes, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                tuple(
                    entry[field]
                    for field in (
                        "id",
                        "patient_id",
                        "metric_name",
                        "value",
                        "unit",
                        "recorded_at",
                        "notes",
                        "created_at",
                        "updated_at",
                    )
                ),
            )
        return entry

    def update_entry(self, entry_id: str, patient_id: str, **changes: Any) -> dict[str, Any] | None:
        unknown = changes.keys() - _ENTRY_FIELDS
        if unknown:
            raise ValueError(f"包含无法修改的字段（{'、'.join(sorted(unknown))}）")
        patient = _text(patient_id, "patient_id")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM health_metric_entries WHERE id = ? AND patient_id = ?",
                (entry_id, patient),
            ).fetchone()
            if row is None:
                return None
            current = dict(row)
            if not changes:
                return current
            updated = {field: current[field] for field in _ENTRY_FIELDS}
            updated.update(changes)
            updated["metric_name"] = _text(updated["metric_name"], "metric_name")
            updated["value"] = _value(updated["value"])
            updated["unit"] = _text(updated["unit"], "unit")
            updated["recorded_at"] = _recorded_date(updated["recorded_at"])
            updated["notes"] = _text(updated["notes"], "notes", required=False)
            timestamp = _now()
            connection.execute(
                """UPDATE health_metric_entries
                   SET metric_name = ?, value = ?, unit = ?, recorded_at = ?, notes = ?, updated_at = ?
                   WHERE id = ? AND patient_id = ?""",
                (
                    updated["metric_name"],
                    updated["value"],
                    updated["unit"],
                    updated["recorded_at"],
                    updated["notes"],
                    timestamp,
                    entry_id,
                    patient,
                ),
            )
        return {**current, **updated, "updated_at": timestamp}

    def list_entries(
        self,
        patient_id: str,
        metric_name: str | None = None,
        start_date: str | date | None = None,
        end_date: str | date | None = None,
    ) -> list[dict[str, Any]]:
        patient = _text(patient_id, "patient_id")
        start, end = _date_range(start_date, end_date)
        query = "SELECT * FROM health_metric_entries WHERE patient_id = ?"
        parameters: list[Any] = [patient]
        if metric_name is not None:
            query += " AND metric_name = ?"
            parameters.append(_text(metric_name, "metric_name"))
        if start is not None:
            query += " AND recorded_at >= ?"
            parameters.append(start)
        if end is not None:
            query += " AND recorded_at <= ?"
            parameters.append(end)
        query += " ORDER BY recorded_at, created_at, id"
        with closing(self._connect()) as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [dict(row) for row in rows]

    def list_metrics(self, patient_id: str) -> list[str]:
        patient = _text(patient_id, "patient_id")
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """SELECT metric_name FROM health_metric_entries
                   WHERE patient_id = ? GROUP BY metric_name ORDER BY metric_name COLLATE NOCASE""",
                (patient,),
            ).fetchall()
        return [row["metric_name"] for row in rows]
