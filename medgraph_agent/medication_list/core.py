"""保存用户自行录入的个人用药信息。"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

_ENTRY_FIELDS = {"medication_name", "dose", "frequency", "notes"}
_FIELD_LIMITS = {
    "patient_id": 120,
    "medication_name": 240,
    "dose": 500,
    "frequency": 240,
    "notes": 2_000,
}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _text(value: Any, field: str, *, required: bool = True) -> str:
    result = str(value or "").strip()
    if required and not result:
        raise ValueError(f"{field} is required")
    if len(result) > _FIELD_LIMITS[field]:
        raise ValueError(f"{field} must be at most {_FIELD_LIMITS[field]} characters")
    return result


def default_store_path() -> Path:
    configured = os.environ.get("MEDGRAPH_MEDICATION_LIST_DB")
    if configured:
        return Path(configured).expanduser()
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return data_home / "medgraph-agent" / "medication-list.sqlite3"


class MedicationListStore:
    """小型 SQLite 用药清单存储，每次操作使用独立连接。"""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS medication_list_entries (
                    id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL,
                    medication_name TEXT NOT NULL,
                    dose TEXT NOT NULL,
                    frequency TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS medication_list_patient ON medication_list_entries(patient_id, active, medication_name)"
            )
        self.db_path.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _entry(row: sqlite3.Row) -> dict[str, Any]:
        entry = dict(row)
        entry["active"] = bool(entry["active"])
        return entry

    def create_entry(
        self,
        patient_id: str,
        medication_name: str,
        dose: str,
        frequency: str,
        notes: str = "",
    ) -> dict[str, Any]:
        entry = {
            "id": uuid4().hex,
            "patient_id": _text(patient_id, "patient_id"),
            "medication_name": _text(medication_name, "medication_name"),
            "dose": _text(dose, "dose"),
            "frequency": _text(frequency, "frequency"),
            "notes": _text(notes, "notes", required=False),
            "active": True,
            "created_at": _now(),
        }
        entry["updated_at"] = entry["created_at"]
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO medication_list_entries
                   (id, patient_id, medication_name, dose, frequency, notes, active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                (
                    entry["id"],
                    entry["patient_id"],
                    entry["medication_name"],
                    entry["dose"],
                    entry["frequency"],
                    entry["notes"],
                    entry["created_at"],
                    entry["updated_at"],
                ),
            )
        return entry

    def list_entries(self, patient_id: str, active_only: bool = False) -> list[dict[str, Any]]:
        patient = _text(patient_id, "patient_id")
        query = "SELECT * FROM medication_list_entries WHERE patient_id = ?"
        parameters: tuple[Any, ...] = (patient,)
        if active_only:
            query += " AND active = 1"
        query += " ORDER BY active DESC, medication_name COLLATE NOCASE, created_at, id"
        with closing(self._connect()) as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._entry(row) for row in rows]

    def get_entry(self, entry_id: str, patient_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM medication_list_entries WHERE id = ? AND patient_id = ?",
                (entry_id, _text(patient_id, "patient_id")),
            ).fetchone()
        return self._entry(row) if row else None

    def update_entry(self, entry_id: str, patient_id: str, **changes: Any) -> dict[str, Any] | None:
        unknown = changes.keys() - _ENTRY_FIELDS
        if unknown:
            raise ValueError(f"unsupported fields: {', '.join(sorted(unknown))}")
        patient = _text(patient_id, "patient_id")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM medication_list_entries WHERE id = ? AND patient_id = ?",
                (entry_id, patient),
            ).fetchone()
            if row is None:
                return None
            current = self._entry(row)
            if not changes:
                return current
            updated = {field: current[field] for field in _ENTRY_FIELDS}
            updated.update(changes)
            updated = {
                field: _text(value, field, required=field != "notes") for field, value in updated.items()
            }
            timestamp = _now()
            connection.execute(
                """UPDATE medication_list_entries
                   SET medication_name = ?, dose = ?, frequency = ?, notes = ?, updated_at = ?
                   WHERE id = ? AND patient_id = ?""",
                (
                    updated["medication_name"],
                    updated["dose"],
                    updated["frequency"],
                    updated["notes"],
                    timestamp,
                    entry_id,
                    patient,
                ),
            )
        return {**current, **updated, "updated_at": timestamp}

    def deactivate_entry(self, entry_id: str, patient_id: str) -> dict[str, Any] | None:
        patient = _text(patient_id, "patient_id")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM medication_list_entries WHERE id = ? AND patient_id = ?",
                (entry_id, patient),
            ).fetchone()
            if row is None:
                return None
            current = self._entry(row)
            if not current["active"]:
                return current
            timestamp = _now()
            connection.execute(
                """UPDATE medication_list_entries SET active = 0, updated_at = ?
                   WHERE id = ? AND patient_id = ?""",
                (timestamp, entry_id, patient),
            )
        return {**current, "active": False, "updated_at": timestamp}

    def delete_entry(self, entry_id: str, patient_id: str) -> dict[str, Any] | None:
        """Permanently remove one entry, scoped to its patient."""
        patient = _text(patient_id, "patient_id")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM medication_list_entries WHERE id = ? AND patient_id = ?",
                (entry_id, patient),
            ).fetchone()
            if row is None:
                return None
            entry = self._entry(row)
            connection.execute(
                "DELETE FROM medication_list_entries WHERE id = ? AND patient_id = ?",
                (entry_id, patient),
            )
        return entry

    def summary_updated_at(self, patient_id: str) -> str | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT MAX(updated_at) AS updated_at FROM medication_list_entries WHERE patient_id = ?",
                (_text(patient_id, "patient_id"),),
            ).fetchone()
        return row["updated_at"]
