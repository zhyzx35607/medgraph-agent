"""Persistent medication lists entered by patients or their carers."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


@dataclass(frozen=True)
class MedicationListRecord:
    id: str
    patient_id: str
    medication_name: str
    single_dose: str
    frequency: str
    start_date: str
    notes: str
    discontinued_at: str
    created_at: str
    updated_at: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _required_text(value: str, label: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{label} cannot be empty")
    return text


def _optional_text(value: str | None) -> str:
    return str(value or "").strip()


def _record(row: sqlite3.Row) -> MedicationListRecord:
    return MedicationListRecord(**dict(row))


class MedicationListStore:
    """SQLite-backed user records partitioned by patient ID."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS medication_list_records (
                    id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL,
                    medication_name TEXT NOT NULL,
                    single_dose TEXT NOT NULL,
                    frequency TEXT NOT NULL,
                    start_date TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    discontinued_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS medication_list_patient "
                "ON medication_list_records(patient_id, discontinued_at, created_at)"
            )
        self.db_path.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def create(
        self,
        patient_id: str,
        medication_name: str,
        single_dose: str,
        frequency: str,
        start_date: str = "",
        notes: str = "",
    ) -> MedicationListRecord:
        record = MedicationListRecord(
            id=uuid4().hex,
            patient_id=_required_text(patient_id, "patient_id"),
            medication_name=_required_text(medication_name, "medication_name"),
            single_dose=_required_text(single_dose, "single_dose"),
            frequency=_required_text(frequency, "frequency"),
            start_date=_optional_text(start_date),
            notes=_optional_text(notes),
            discontinued_at="",
            created_at=_now(),
            updated_at=_now(),
        )
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO medication_list_records
                   (id, patient_id, medication_name, single_dose, frequency, start_date, notes,
                    discontinued_at, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                tuple(record.__dict__.values()),
            )
        return record

    def list_for_patient(self, patient_id: str) -> list[MedicationListRecord]:
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                """SELECT * FROM medication_list_records WHERE patient_id = ?
                   ORDER BY CASE WHEN discontinued_at = '' THEN 0 ELSE 1 END,
                            created_at, id""",
                (patient_id,),
            ).fetchall()
        return [_record(row) for row in rows]

    def get_for_patient(self, patient_id: str, record_id: str) -> MedicationListRecord | None:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM medication_list_records WHERE patient_id = ? AND id = ?",
                (patient_id, record_id),
            ).fetchone()
        return _record(row) if row else None

    def update_for_patient(self, patient_id: str, record_id: str, **changes: str) -> MedicationListRecord | None:
        allowed = {"medication_name", "single_dose", "frequency", "start_date", "notes"}
        unknown = changes.keys() - allowed
        if unknown:
            raise ValueError(f"unsupported fields: {', '.join(sorted(unknown))}")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM medication_list_records WHERE patient_id = ? AND id = ?",
                (patient_id, record_id),
            ).fetchone()
            if row is None:
                return None
            current = _record(row)
            if not changes:
                return current
            values = {
                "medication_name": current.medication_name,
                "single_dose": current.single_dose,
                "frequency": current.frequency,
                "start_date": current.start_date,
                "notes": current.notes,
            }
            values.update(changes)
            values["medication_name"] = _required_text(values["medication_name"], "medication_name")
            values["single_dose"] = _required_text(values["single_dose"], "single_dose")
            values["frequency"] = _required_text(values["frequency"], "frequency")
            values["start_date"] = _optional_text(values["start_date"])
            values["notes"] = _optional_text(values["notes"])
            updated_at = _now()
            result = connection.execute(
                """UPDATE medication_list_records
                   SET medication_name = ?, single_dose = ?, frequency = ?, start_date = ?,
                       notes = ?, updated_at = ?
                   WHERE patient_id = ? AND id = ?""",
                (
                    values["medication_name"], values["single_dose"], values["frequency"],
                    values["start_date"], values["notes"], updated_at, patient_id, record_id,
                ),
            )
            if result.rowcount == 0:
                return None
            row = connection.execute(
                "SELECT * FROM medication_list_records WHERE patient_id = ? AND id = ?",
                (patient_id, record_id),
            ).fetchone()
        return _record(row) if row else None

    def discontinue_for_patient(self, patient_id: str, record_id: str) -> MedicationListRecord | None:
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM medication_list_records WHERE patient_id = ? AND id = ?",
                (patient_id, record_id),
            ).fetchone()
            if row is None:
                return None
            current = _record(row)
            if current.discontinued_at:
                return current
            discontinued_at = _now()
            result = connection.execute(
                """UPDATE medication_list_records
                   SET discontinued_at = ?, updated_at = ?
                   WHERE patient_id = ? AND id = ? AND discontinued_at = ''""",
                (discontinued_at, discontinued_at, patient_id, record_id),
            )
            if result.rowcount == 0:
                row = connection.execute(
                    "SELECT * FROM medication_list_records WHERE patient_id = ? AND id = ?",
                    (patient_id, record_id),
                ).fetchone()
                return _record(row) if row else None
            row = connection.execute(
                "SELECT * FROM medication_list_records WHERE patient_id = ? AND id = ?",
                (patient_id, record_id),
            ).fetchone()
        return _record(row) if row else None
