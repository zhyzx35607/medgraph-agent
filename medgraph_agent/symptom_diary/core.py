"""Persistent patient-entered symptom observations and visit summaries."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


@dataclass(frozen=True)
class SymptomObservation:
    id: str
    patient_id: str
    symptom: str
    occurred_at: str
    duration_minutes: int | None
    severity: int | None
    notes: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class SymptomVisitSection:
    symptom: str
    entry_count: int
    first: SymptomObservation
    latest: SymptomObservation
    selected_notes: tuple[SymptomObservation, ...]


@dataclass(frozen=True)
class SymptomVisitSummary:
    start_date: str
    end_date: str
    entry_count: int
    symptoms: tuple[SymptomVisitSection, ...]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _parse_occurrence(value: str | datetime | date | None) -> str:
    if value is None:
        return _now()
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, datetime.min.time())
    else:
        text = str(value).strip()
        if not text:
            raise ValueError("occurred_at must be an ISO date or timestamp")
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            try:
                parsed = datetime.combine(date.fromisoformat(text), datetime.min.time())
            except ValueError as exc:
                raise ValueError("occurred_at must be an ISO date or timestamp") from exc
    return parsed.isoformat()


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
        except ValueError as exc:
            raise ValueError(f"{label} must be an ISO date") from exc

    start = parse(start_date, "start_date")
    end = parse(end_date, "end_date")
    if start and end and start > end:
        raise ValueError("start_date must be on or before end_date")
    return start, end


def _validate_symptom(value: str) -> str:
    symptom = str(value).strip()
    if not symptom:
        raise ValueError("symptom is required")
    if len(symptom) > 120:
        raise ValueError("symptom must be at most 120 characters")
    return symptom


def _validate_severity(value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 10:
        raise ValueError("severity must be an integer from 0 to 10")
    return value


def _validate_duration(value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("duration_minutes must be a non-negative integer")
    return value


def _observation(row: sqlite3.Row) -> SymptomObservation:
    return SymptomObservation(
        id=row["id"],
        patient_id=row["patient_id"],
        symptom=row["symptom"],
        occurred_at=row["occurred_at"],
        duration_minutes=row["duration_minutes"],
        severity=row["severity"],
        notes=row["notes"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class SymptomDiary:
    """Small SQLite-backed store; each operation opens a fresh connection."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS symptom_observations (
                    id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL DEFAULT 'unassigned',
                    symptom TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    duration_minutes INTEGER,
                    severity INTEGER,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    CHECK (duration_minutes IS NULL OR duration_minutes >= 0),
                    CHECK (severity IS NULL OR severity BETWEEN 0 AND 10)
                )"""
            )
            columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(symptom_observations)")
            }
            if "patient_id" not in columns:
                connection.execute(
                    "ALTER TABLE symptom_observations "
                    "ADD COLUMN patient_id TEXT NOT NULL DEFAULT 'unassigned'"
                )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS symptom_observations_patient_date "
                "ON symptom_observations(patient_id, occurred_at, symptom)"
            )
        self.db_path.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def create(
        self,
        symptom: str,
        occurred_at: str | datetime | date | None = None,
        duration_minutes: int | None = None,
        severity: int | None = None,
        notes: str = "",
        patient_id: str = "unassigned",
    ) -> SymptomObservation:
        entry = SymptomObservation(
            id=str(uuid4()),
            patient_id=str(patient_id).strip() or "unassigned",
            symptom=_validate_symptom(symptom),
            occurred_at=_parse_occurrence(occurred_at),
            duration_minutes=_validate_duration(duration_minutes),
            severity=_validate_severity(severity),
            notes=str(notes or "").strip(),
            created_at=_now(),
            updated_at=_now(),
        )
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO symptom_observations
                   (id, patient_id, symptom, occurred_at, duration_minutes, severity, notes, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    entry.id, entry.patient_id, entry.symptom, entry.occurred_at, entry.duration_minutes,
                    entry.severity, entry.notes, entry.created_at, entry.updated_at,
                ),
            )
        return entry

    def get(self, entry_id: str, patient_id: str = "unassigned") -> SymptomObservation | None:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM symptom_observations WHERE id = ? AND patient_id = ?",
                (entry_id, patient_id),
            ).fetchone()
        return _observation(row) if row else None

    def update(
        self, entry_id: str, patient_id: str = "unassigned", **changes: Any
    ) -> SymptomObservation | None:
        allowed = {"symptom", "occurred_at", "duration_minutes", "severity", "notes"}
        unknown = changes.keys() - allowed
        if unknown:
            raise ValueError(f"unsupported fields: {', '.join(sorted(unknown))}")
        current = self.get(entry_id, patient_id)
        if current is None:
            return None
        values: dict[str, Any] = {
            "symptom": current.symptom,
            "occurred_at": current.occurred_at,
            "duration_minutes": current.duration_minutes,
            "severity": current.severity,
            "notes": current.notes,
        }
        values.update(changes)
        values["symptom"] = _validate_symptom(values["symptom"])
        values["occurred_at"] = _parse_occurrence(values["occurred_at"])
        values["duration_minutes"] = _validate_duration(values["duration_minutes"])
        values["severity"] = _validate_severity(values["severity"])
        values["notes"] = str(values["notes"] or "").strip()
        updated_at = _now()
        with closing(self._connect()) as connection, connection:
            result = connection.execute(
                """UPDATE symptom_observations
                   SET symptom = ?, occurred_at = ?, duration_minutes = ?, severity = ?, notes = ?, updated_at = ?
                   WHERE id = ? AND patient_id = ?""",
                (
                    values["symptom"], values["occurred_at"], values["duration_minutes"],
                    values["severity"], values["notes"], updated_at, entry_id, patient_id,
                ),
            )
            if not result.rowcount:
                return None
        return self.get(entry_id, patient_id)

    def delete(self, entry_id: str, patient_id: str = "unassigned") -> bool:
        with closing(self._connect()) as connection, connection:
            result = connection.execute(
                "DELETE FROM symptom_observations WHERE id = ? AND patient_id = ?",
                (entry_id, patient_id),
            )
        return bool(result.rowcount)

    def list_entries(
        self,
        start_date: str | date | None = None,
        end_date: str | date | None = None,
        symptom: str | None = None,
        patient_id: str = "unassigned",
    ) -> list[SymptomObservation]:
        start, end = _date_range(start_date, end_date)
        clauses: list[str] = ["patient_id = ?"]
        params: list[Any] = [patient_id]
        if start:
            clauses.append("substr(occurred_at, 1, 10) >= ?")
            params.append(start)
        if end:
            clauses.append("substr(occurred_at, 1, 10) <= ?")
            params.append(end)
        if symptom is not None:
            clauses.append("symptom = ?")
            params.append(_validate_symptom(symptom))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                f"SELECT * FROM symptom_observations {where} "
                "ORDER BY julianday(occurred_at), id",
                params,
            ).fetchall()
        return [_observation(row) for row in rows]

    def trend_points(
        self,
        symptom: str,
        start_date: str | date | None = None,
        end_date: str | date | None = None,
        patient_id: str = "unassigned",
    ) -> list[dict[str, str | int]]:
        """Return severity points carrying the source entry ID used by the diary list."""
        return [
            {"id": entry.id, "occurred_at": entry.occurred_at, "severity": entry.severity}
            for entry in self.list_entries(
                start_date, end_date, symptom, patient_id=patient_id
            )
            if entry.severity is not None
        ]


def _field(row: object, name: str, default: Any = None) -> Any:
    return row.get(name, default) if isinstance(row, Mapping) else getattr(row, name, default)


def _sort_time(entry: object) -> tuple[float, str]:
    raw = _parse_occurrence(_field(entry, "occurred_at"))
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp(), str(_field(entry, "id", ""))


def build_visit_summary(
    entries: Iterable[SymptomObservation | Mapping[str, Any]],
    start_date: str | date,
    end_date: str | date,
    selected_entry_ids: Iterable[str] | None = None,
) -> SymptomVisitSummary:
    """Summarize ranged observations; only selected IDs contribute note text."""
    start, end = _date_range(start_date, end_date)
    assert start is not None and end is not None
    selected = set(selected_entry_ids or ())
    ranged = []
    for entry in entries:
        occurred = _parse_occurrence(_field(entry, "occurred_at"))[:10]
        if start <= occurred <= end:
            ranged.append(entry)
    ranged.sort(key=_sort_time)
    grouped: dict[str, list[object]] = defaultdict(list)
    for entry in ranged:
        grouped[str(_field(entry, "symptom", ""))].append(entry)

    sections = []
    for symptom in sorted(grouped, key=str.casefold):
        rows = grouped[symptom]
        notes = tuple(
            _as_observation(entry)
            for entry in rows
            if str(_field(entry, "id", "")) in selected and str(_field(entry, "notes", "")).strip()
        )
        sections.append(SymptomVisitSection(
            symptom=symptom,
            entry_count=len(rows),
            first=_as_observation(rows[0]),
            latest=_as_observation(rows[-1]),
            selected_notes=notes,
        ))
    return SymptomVisitSummary(start, end, len(ranged), tuple(sections))


def _as_observation(row: object) -> SymptomObservation:
    if isinstance(row, SymptomObservation):
        return row
    return SymptomObservation(
        id=str(_field(row, "id", "")),
        patient_id=str(_field(row, "patient_id", "unassigned")),
        symptom=str(_field(row, "symptom", "")),
        occurred_at=_parse_occurrence(_field(row, "occurred_at")),
        duration_minutes=_field(row, "duration_minutes"),
        severity=_field(row, "severity"),
        notes=str(_field(row, "notes", "") or ""),
        created_at=str(_field(row, "created_at", "")),
        updated_at=str(_field(row, "updated_at", "")),
    )


def _describe(entry: SymptomObservation) -> str:
    values = [entry.occurred_at]
    values.append(
        f"用户自述程度 {entry.severity}/10" if entry.severity is not None else "用户自述程度未记录"
    )
    values.append(
        f"duration {entry.duration_minutes} minutes"
        if entry.duration_minutes is not None else "duration not recorded"
    )
    return "; ".join(values)


def render_visit_summary(summary: SymptomVisitSummary) -> str:
    """Render a deterministic plain-text export made only from recorded observations."""
    lines = [
        "症状日记（用户自述）",
        f"日期范围：{summary.start_date} 至 {summary.end_date}",
        f"记录总数：{summary.entry_count}",
    ]
    if not summary.symptoms:
        lines.extend(("", "此日期范围内没有记录。"))
    for section in summary.symptoms:
        lines.extend((
            "",
            f"{section.symptom}",
            f"记录次数：{section.entry_count}",
            f"首次记录：{_describe(section.first)}",
            f"最近记录：{_describe(section.latest)}",
        ))
        if section.selected_notes:
            lines.append("已选择的备注：")
            for entry in section.selected_notes:
                lines.append(f"- {entry.occurred_at}: {entry.notes}")
    return "\n".join(lines) + "\n"
