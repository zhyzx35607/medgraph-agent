"""SQLite-backed home blood-pressure readings entered by the patient."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, time
from pathlib import Path
from typing import Any
from uuid import uuid4

_ENTRY_FIELDS = {"recorded_at", "systolic", "diastolic", "pulse", "notes"}
_FIELD_LIMITS = {"patient_id": 120, "notes": 2_000}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _patient_id(value: Any) -> str:
    patient = str(value or "").strip()
    if not patient:
        raise ValueError("请先选择患者")
    if len(patient) > _FIELD_LIMITS["patient_id"]:
        raise ValueError("患者标识过长")
    return patient


def _notes(value: Any) -> str:
    result = str(value or "").strip()
    if len(result) > _FIELD_LIMITS["notes"]:
        raise ValueError("备注最多填写 2000 个字符")
    return result


def _integer(value: Any, label: str, maximum: int) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{label}须为 1 至 {maximum} 之间的整数")  # noqa: TRY004
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"{label}须为 1 至 {maximum} 之间的整数") from error
    matches_integer = (
        value.strip() == str(number)
        if isinstance(value, str)
        else value == number
    )
    if not matches_integer or not 1 <= number <= maximum:
        raise ValueError(f"{label}须为 1 至 {maximum} 之间的整数")
    return number


def _measurement_time(value: str | date | datetime | None) -> str:
    if value is None:
        parsed = datetime.now().astimezone()
    elif isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, time.min)
    else:
        text = str(value).strip()
        if not text:
            raise ValueError("请填写实际测量日期和时间")
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as error:
            raise ValueError("测量时间须为有效的日期和时间") from error
    return parsed.isoformat(timespec="seconds")


def _date_range(
    start_date: str | date | None, end_date: str | date | None
) -> tuple[str | None, str | None]:
    def parse(value: str | date | None, label: str) -> str | None:
        if value is None:
            return None
        try:
            if isinstance(value, datetime):
                return value.date().isoformat()
            return value.isoformat() if isinstance(value, date) else date.fromisoformat(str(value)).isoformat()
        except ValueError as error:
            raise ValueError(f"{label}须为有效日期，格式为 YYYY-MM-DD") from error

    start, end = parse(start_date, "开始日期"), parse(end_date, "结束日期")
    if start and end and start > end:
        raise ValueError("开始日期不能晚于结束日期")
    return start, end


def default_store_path() -> Path:
    configured = os.environ.get("MEDGRAPH_BLOOD_PRESSURE_DB")
    if configured:
        return Path(configured).expanduser()
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return data_home / "medgraph-agent" / "blood-pressure.sqlite3"


class BloodPressureStore:
    """Small per-user SQLite store with every operation scoped to a patient."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS blood_pressure_entries (
                    id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    systolic INTEGER NOT NULL CHECK (systolic BETWEEN 1 AND 500),
                    diastolic INTEGER NOT NULL CHECK (diastolic BETWEEN 1 AND 500),
                    pulse INTEGER NOT NULL CHECK (pulse BETWEEN 1 AND 500),
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS blood_pressure_patient_time "
                "ON blood_pressure_entries(patient_id, recorded_at, id)"
            )
        self.db_path.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def create_entry(
        self,
        patient_id: str,
        systolic: int,
        diastolic: int,
        pulse: int,
        recorded_at: str | date | datetime | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        timestamp = _now()
        entry = {
            "id": uuid4().hex,
            "patient_id": _patient_id(patient_id),
            "recorded_at": _measurement_time(recorded_at),
            "systolic": _integer(systolic, "收缩压", 500),
            "diastolic": _integer(diastolic, "舒张压", 500),
            "pulse": _integer(pulse, "脉搏", 500),
            "notes": _notes(notes),
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO blood_pressure_entries
                   (id, patient_id, recorded_at, systolic, diastolic, pulse, notes, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                tuple(entry[field] for field in (
                    "id", "patient_id", "recorded_at", "systolic", "diastolic", "pulse", "notes",
                    "created_at", "updated_at",
                )),
            )
        return entry

    def get_entry(self, entry_id: str, patient_id: str) -> dict[str, Any] | None:
        patient = _patient_id(patient_id)
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM blood_pressure_entries WHERE id = ? AND patient_id = ?",
                (entry_id, patient),
            ).fetchone()
        return dict(row) if row else None

    def update_entry(self, entry_id: str, patient_id: str, **changes: Any) -> dict[str, Any] | None:
        unknown = changes.keys() - _ENTRY_FIELDS
        if unknown:
            raise ValueError(f"包含无法修改的字段（{'、'.join(sorted(unknown))}）")
        patient = _patient_id(patient_id)
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM blood_pressure_entries WHERE id = ? AND patient_id = ?",
                (entry_id, patient),
            ).fetchone()
            if row is None:
                return None
            current = dict(row)
            if not changes:
                return current
            updated = {field: current[field] for field in _ENTRY_FIELDS}
            updated.update(changes)
            updated["recorded_at"] = _measurement_time(updated["recorded_at"])
            updated["systolic"] = _integer(updated["systolic"], "收缩压", 500)
            updated["diastolic"] = _integer(updated["diastolic"], "舒张压", 500)
            updated["pulse"] = _integer(updated["pulse"], "脉搏", 500)
            updated["notes"] = _notes(updated["notes"])
            timestamp = _now()
            connection.execute(
                """UPDATE blood_pressure_entries
                   SET recorded_at = ?, systolic = ?, diastolic = ?, pulse = ?, notes = ?, updated_at = ?
                   WHERE id = ? AND patient_id = ?""",
                (updated["recorded_at"], updated["systolic"], updated["diastolic"], updated["pulse"],
                 updated["notes"], timestamp, entry_id, patient),
            )
        return {**current, **updated, "updated_at": timestamp}

    def delete_entry(self, entry_id: str, patient_id: str) -> bool:
        patient = _patient_id(patient_id)
        with closing(self._connect()) as connection, connection:
            result = connection.execute(
                "DELETE FROM blood_pressure_entries WHERE id = ? AND patient_id = ?",
                (entry_id, patient),
            )
        return bool(result.rowcount)

    def list_entries(
        self,
        patient_id: str,
        start_date: str | date | None = None,
        end_date: str | date | None = None,
    ) -> list[dict[str, Any]]:
        patient = _patient_id(patient_id)
        start, end = _date_range(start_date, end_date)
        query = "SELECT * FROM blood_pressure_entries WHERE patient_id = ?"
        parameters: list[Any] = [patient]
        if start is not None:
            query += " AND substr(recorded_at, 1, 10) >= ?"
            parameters.append(start)
        if end is not None:
            query += " AND substr(recorded_at, 1, 10) <= ?"
            parameters.append(end)
        query += " ORDER BY recorded_at, id"
        with closing(self._connect()) as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [dict(row) for row in rows]

