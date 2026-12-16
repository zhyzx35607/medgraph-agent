"""用户手动维护的服药清单和逐次执行记录。

本模块只保存用户按医嘱填写的计划与实际记录，不提供药物建议，也不计算剂量。
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

_STATUS = {"taken": "taken", "已服": "taken", "skipped": "skipped", "跳过": "skipped", "unrecorded": "unrecorded", "未记录": "unrecorded"}
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_PLAN_FIELDS = {"medication_name", "dose_text", "daily_times", "start_date", "end_date", "source_id", "source_label"}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_date(value: str | date | datetime, label: str) -> str:
    try:
        parsed = value.date() if isinstance(value, datetime) else value if isinstance(value, date) else date.fromisoformat(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be an ISO date") from exc
    return parsed.isoformat()


def _text(value: Any, label: str, *, required: bool, limit: int) -> str:
    result = str(value or "").strip()
    if required and not result:
        raise ValueError(f"{label} is required")
    if len(result) > limit:
        raise ValueError(f"{label} must be at most {limit} characters")
    return result


def _daily_times(value: Any) -> list[str]:
    if isinstance(value, str):
        values = [part.strip() for part in value.split(",") if part.strip()]
    else:
        try:
            values = [str(part).strip() for part in value]
        except TypeError as exc:
            raise ValueError("daily_times must be a list of HH:MM times") from exc
    if not values:
        raise ValueError("at least one daily time is required")
    if any(not _TIME_RE.fullmatch(part) for part in values):
        raise ValueError("daily_times must use 24-hour HH:MM format")
    if len(set(values)) != len(values):
        raise ValueError("daily_times cannot contain duplicates")
    return sorted(values)


def _actual_time(value: str | datetime | None, status: str) -> str | None:
    if status != "taken":
        return None
    if value is None or (isinstance(value, str) and not value.strip()):
        return _now()
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).isoformat(timespec="seconds")
    except ValueError as exc:
        raise ValueError("taken_at must be an ISO date-time") from exc


class MedicationChecklistStore:
    """Small SQLite-backed store; each operation opens a fresh connection."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS medication_checklist_plans (
                    id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL,
                    medication_name TEXT NOT NULL,
                    dose_text TEXT NOT NULL,
                    daily_times TEXT NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    source_id TEXT NOT NULL DEFAULT '',
                    source_label TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    CHECK (start_date <= end_date)
                )"""
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS medication_checklist_plans_patient ON medication_checklist_plans(patient_id, start_date, end_date)"
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS medication_checklist_entries (
                    plan_id TEXT NOT NULL,
                    patient_id TEXT NOT NULL,
                    scheduled_date TEXT NOT NULL,
                    scheduled_time TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('taken', 'skipped')),
                    taken_at TEXT,
                    notes TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (plan_id, scheduled_date, scheduled_time)
                )"""
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS medication_checklist_entries_patient_date ON medication_checklist_entries(patient_id, scheduled_date)"
            )
        self.db_path.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _plan(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["daily_times"] = json.loads(result["daily_times"])
        return result

    def _get_plan(self, plan_id: str, patient_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM medication_checklist_plans WHERE id = ? AND patient_id = ?",
                (plan_id, patient_id),
            ).fetchone()
        return self._plan(row) if row else None

    def create_plan(
        self,
        patient_id: str,
        medication_name: str,
        dose_text: str,
        daily_times: list[str] | str,
        start_date: str | date,
        end_date: str | date,
        source_id: str = "",
        source_label: str = "",
    ) -> dict[str, Any]:
        patient = _text(patient_id, "patient_id", required=True, limit=120)
        name = _text(medication_name, "medication_name", required=True, limit=240)
        dose = _text(dose_text, "dose_text", required=True, limit=500)
        times = _daily_times(daily_times)
        start = _parse_date(start_date, "start_date")
        end = _parse_date(end_date, "end_date")
        if start > end:
            raise ValueError("start_date must be on or before end_date")
        plan = {
            "id": str(uuid4()),
            "patient_id": patient,
            "medication_name": name,
            "dose_text": dose,
            "daily_times": times,
            "start_date": start,
            "end_date": end,
            "source_id": _text(source_id, "source_id", required=False, limit=240),
            "source_label": _text(source_label, "source_label", required=False, limit=500),
            "created_at": _now(),
            "updated_at": _now(),
        }
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO medication_checklist_plans
                   (id, patient_id, medication_name, dose_text, daily_times, start_date, end_date,
                    source_id, source_label, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    plan["id"], plan["patient_id"], plan["medication_name"], plan["dose_text"],
                    json.dumps(times, ensure_ascii=False), plan["start_date"], plan["end_date"],
                    plan["source_id"], plan["source_label"], plan["created_at"], plan["updated_at"],
                ),
            )
        return plan

    def list_plans(self, patient_id: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM medication_checklist_plans WHERE patient_id = ? ORDER BY start_date, medication_name, id",
                (patient_id,),
            ).fetchall()
        return [self._plan(row) for row in rows]

    def update_plan(self, plan_id: str, patient_id: str, **changes: Any) -> dict[str, Any] | None:
        unknown = changes.keys() - _PLAN_FIELDS
        if unknown:
            raise ValueError(f"unsupported fields: {', '.join(sorted(unknown))}")
        current = self._get_plan(plan_id, patient_id)
        if current is None:
            return None
        updated = {key: current[key] for key in _PLAN_FIELDS}
        updated.update(changes)
        updated["medication_name"] = _text(updated["medication_name"], "medication_name", required=True, limit=240)
        updated["dose_text"] = _text(updated["dose_text"], "dose_text", required=True, limit=500)
        updated["daily_times"] = _daily_times(updated["daily_times"])
        updated["start_date"] = _parse_date(updated["start_date"], "start_date")
        updated["end_date"] = _parse_date(updated["end_date"], "end_date")
        if updated["start_date"] > updated["end_date"]:
            raise ValueError("start_date must be on or before end_date")
        updated["source_id"] = _text(updated["source_id"], "source_id", required=False, limit=240)
        updated["source_label"] = _text(updated["source_label"], "source_label", required=False, limit=500)
        updated_at = _now()
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """UPDATE medication_checklist_plans SET medication_name = ?, dose_text = ?, daily_times = ?,
                   start_date = ?, end_date = ?, source_id = ?, source_label = ?, updated_at = ?
                   WHERE id = ? AND patient_id = ?""",
                (
                    updated["medication_name"], updated["dose_text"], json.dumps(updated["daily_times"], ensure_ascii=False),
                    updated["start_date"], updated["end_date"], updated["source_id"], updated["source_label"],
                    updated_at, plan_id, patient_id,
                ),
            )
        return {**current, **updated, "updated_at": updated_at}

    def _items_for_date(self, patient_id: str, day: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection:
            plans = connection.execute(
                """SELECT p.* FROM medication_checklist_plans p
                   WHERE p.patient_id = ? AND p.start_date <= ? AND p.end_date >= ?
                   ORDER BY p.medication_name, p.id""",
                (patient_id, day, day),
            ).fetchall()
            entries = connection.execute(
                """SELECT plan_id, scheduled_time, status, taken_at, notes
                   FROM medication_checklist_entries WHERE patient_id = ? AND scheduled_date = ?""",
                (patient_id, day),
            ).fetchall()
        entry_by_plan_and_time = {
            (entry["plan_id"], entry["scheduled_time"]): entry for entry in entries
        }
        items: list[dict[str, Any]] = []
        for row in plans:
            times = json.loads(row["daily_times"])
            for scheduled_time in times:
                entry = entry_by_plan_and_time.get((row["id"], scheduled_time))
                status = entry["status"] if entry else None
                items.append({
                    "plan_id": row["id"],
                    "medication_name": row["medication_name"],
                    "dose_text": row["dose_text"],
                    "scheduled_date": day,
                    "scheduled_time": scheduled_time,
                    "status": status or "unrecorded",
                    "taken_at": entry["taken_at"] if entry and status == "taken" else None,
                    "notes": entry["notes"] if entry else "",
                    "source_id": row["source_id"],
                    "source_label": row["source_label"],
                })
        return sorted(items, key=lambda item: (item["scheduled_time"], item["medication_name"], item["plan_id"]))

    def get_day(self, patient_id: str, on_date: str | date | datetime | None = None) -> dict[str, Any]:
        day = _parse_date(on_date or datetime.now().astimezone().date(), "on_date")
        return {"patient_id": patient_id, "date": day, "items": self._items_for_date(patient_id, day)}

    def record_status(
        self,
        patient_id: str,
        plan_id: str,
        scheduled_date: str | date,
        scheduled_time: str,
        status: str,
        taken_at: str | datetime | None = None,
        notes: str = "",
    ) -> dict[str, Any] | None:
        patient = _text(patient_id, "patient_id", required=True, limit=120)
        day = _parse_date(scheduled_date, "scheduled_date")
        if not _TIME_RE.fullmatch(str(scheduled_time)):
            raise ValueError("scheduled_time must use 24-hour HH:MM format")
        normalized_status = _STATUS.get(str(status).strip())
        if normalized_status is None:
            raise ValueError("status must be taken, skipped, or unrecorded")
        plan = self._get_plan(plan_id, patient)
        if plan is None:
            return None
        if day < plan["start_date"] or day > plan["end_date"] or scheduled_time not in plan["daily_times"]:
            raise ValueError("scheduled date and time must match the plan")
        note = _text(notes, "notes", required=False, limit=2_000)
        actual = _actual_time(taken_at, normalized_status)
        with closing(self._connect()) as connection, connection:
            if normalized_status == "unrecorded":
                connection.execute(
                    "DELETE FROM medication_checklist_entries WHERE plan_id = ? AND patient_id = ? AND scheduled_date = ? AND scheduled_time = ?",
                    (plan_id, patient, day, scheduled_time),
                )
            else:
                connection.execute(
                    """INSERT INTO medication_checklist_entries
                       (plan_id, patient_id, scheduled_date, scheduled_time, status, taken_at, notes, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(plan_id, scheduled_date, scheduled_time) DO UPDATE SET
                         status = excluded.status, taken_at = excluded.taken_at,
                         notes = excluded.notes, updated_at = excluded.updated_at""",
                    (plan_id, patient, day, scheduled_time, normalized_status, actual, note, _now()),
                )
        for item in self._items_for_date(patient, day):
            if item["plan_id"] == plan_id and item["scheduled_time"] == scheduled_time:
                return item
        return None

    def seven_day_report(self, patient_id: str, end_date: str | date | datetime | None = None) -> dict[str, Any]:
        end = date.fromisoformat(_parse_date(end_date or datetime.now().astimezone().date(), "end_date"))
        start = end - timedelta(days=6)
        days = [
            {"date": day.isoformat(), "items": self._items_for_date(patient_id, day.isoformat())}
            for offset in range(7)
            for day in [start + timedelta(days=offset)]
        ]
        return {"patient_id": patient_id, "start_date": start.isoformat(), "end_date": end.isoformat(), "days": days}


def render_seven_day_html(report: dict[str, Any]) -> str:
    """Render a print-ready seven-day record without interpreting adherence."""
    rows: list[str] = []
    for day in report["days"]:
        label = html.escape(day["date"])
        if not day["items"]:
            rows.append(f'<tr><th colspan="7">{label}</th></tr><tr><td colspan="7">当日无生效计划</td></tr>')
            continue
        rows.append(f'<tr><th colspan="7">{label}</th></tr>')
        for item in day["items"]:
            status = {"taken": "已服", "skipped": "跳过", "unrecorded": "未记录"}.get(item["status"], "未记录")
            actual = item["taken_at"] or "—"
            source = item["source_label"] or item["source_id"] or "未关联来源"
            cells = [
                item["scheduled_time"], item["medication_name"], item["dose_text"], status,
                actual, item["notes"] or "—", source,
            ]
            rows.append("<tr>" + "".join(f"<td>{html.escape(str(cell))}</td>" for cell in cells) + "</tr>")
    start, end = html.escape(report["start_date"]), html.escape(report["end_date"])
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>最近七天服药记录</title>
<style>body{{font-family:system-ui,sans-serif;color:#17212b;margin:24px}}h1{{font-size:22px}}p{{line-height:1.5}}table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{border:1px solid #9aa4ad;padding:7px;text-align:left;vertical-align:top}}th{{background:#eef2f5}}@media print{{body{{margin:12mm}}}}</style></head><body>
<h1>最近七天服药记录</h1><p>{start} 至 {end}</p>
<p>请以医嘱为准。本记录由用户填写，仅用于就诊沟通，不对治疗效果作判断。“未记录”表示没有填写该次状态，不代表未服药。</p>
<table><thead><tr><th>计划时间</th><th>药名</th><th>剂量（原文）</th><th>记录状态</th><th>实际服用时间</th><th>备注</th><th>关联医嘱来源</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<script>window.addEventListener('load', () => window.print());</script></body></html>"""

