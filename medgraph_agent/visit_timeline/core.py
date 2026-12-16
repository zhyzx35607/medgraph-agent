"""按日期整理已选健康记录，并生成可打印的时间线页面。"""

from __future__ import annotations

import json
import os
import sqlite3
from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

_KIND_LABELS = {
    "visit": "就诊",
    "exam": "检查",
    "treatment": "治疗",
    "lab": "检验",
    "metric": "健康指标",
    "medication": "用药",
    "symptom": "症状",
}

_KIND_ORDER = {kind: index for index, kind in enumerate(_KIND_LABELS)}

TIMELINE_ENTRY_KINDS = ("visit", "exam", "treatment")


def default_store_path() -> Path:
    configured = os.environ.get("MEDGRAPH_VISIT_TIMELINE_DB")
    if configured:
        return Path(configured).expanduser()
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return data_home / "medgraph-agent" / "visit-timeline.sqlite3"


@dataclass(frozen=True)
class TimelineEntry:
    id: str
    patient_id: str
    date: str
    kind: str
    title: str
    institution: str
    summary: str
    notes: str
    created_at: str
    updated_at: str
    department: str = ""
    medication_entry_ids: list[str] = field(default_factory=list)
    visit_question_list_ids: list[str] = field(default_factory=list)


class PersonalTimelineStore:
    """持久化患者自己新增的就诊、检查和治疗记录。"""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS personal_visit_timeline (
                    id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL,
                    occurred_on TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK (kind IN ('visit', 'exam', 'treatment')),
                    title TEXT NOT NULL,
                    institution TEXT NOT NULL DEFAULT '',
                    department TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    medication_entry_ids TEXT NOT NULL DEFAULT '[]',
                    visit_question_list_ids TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(personal_visit_timeline)"
                ).fetchall()
            }
            for field_name, column_type in (
                ("department", "TEXT NOT NULL DEFAULT ''"),
                ("medication_entry_ids", "TEXT NOT NULL DEFAULT '[]'"),
                ("visit_question_list_ids", "TEXT NOT NULL DEFAULT '[]'"),
            ):
                if field_name not in columns:
                    connection.execute(
                        f"ALTER TABLE personal_visit_timeline ADD COLUMN {field_name} {column_type}"
                    )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS personal_visit_timeline_patient_date "
                "ON personal_visit_timeline(patient_id, occurred_on, id)"
            )
        self.db_path.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _date(value: str | date) -> str:
        if isinstance(value, datetime):
            return value.date().isoformat()
        try:
            return value.isoformat() if isinstance(value, date) else date.fromisoformat(str(value)).isoformat()
        except ValueError as error:
            raise ValueError("date must be an ISO date") from error

    @staticmethod
    def _text(value: str, field: str, maximum: int, *, required: bool = False) -> str:
        text = str(value or "").strip()
        if required and not text:
            raise ValueError(f"{field} is required")
        if len(text) > maximum:
            raise ValueError(f"{field} must be at most {maximum} characters")
        return text

    @classmethod
    def _relation_ids(cls, values: Sequence[str] | None, field: str) -> list[str]:
        if values is None:
            return []
        if isinstance(values, (str, bytes)):
            raise TypeError(f"{field} must be a list of IDs")
        result = []
        for value in values:
            relation_id = cls._text(value, field, 120, required=True)
            if relation_id not in result:
                result.append(relation_id)
        return result

    @staticmethod
    def _decode_relation_ids(value: str) -> list[str]:
        decoded = json.loads(value or "[]")
        return [item for item in decoded if isinstance(item, str)] if isinstance(decoded, list) else []

    @classmethod
    def _row(cls, row: sqlite3.Row) -> TimelineEntry:
        values = dict(row)
        values["date"] = values.pop("occurred_on")
        for field_name in ("medication_entry_ids", "visit_question_list_ids"):
            values[field_name] = cls._decode_relation_ids(values[field_name])
        return TimelineEntry(**values)

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def create(
        self,
        patient_id: str,
        occurred_on: str | date,
        kind: str,
        title: str,
        institution: str = "",
        summary: str = "",
        notes: str = "",
        department: str = "",
        medication_entry_ids: Sequence[str] | None = None,
        visit_question_list_ids: Sequence[str] | None = None,
    ) -> TimelineEntry:
        normalized_kind = str(kind).strip().casefold()
        if normalized_kind not in TIMELINE_ENTRY_KINDS:
            raise ValueError("kind must be visit, exam, or treatment")
        patient = self._text(patient_id, "patient_id", 120, required=True)
        entry = TimelineEntry(
            id=uuid4().hex,
            patient_id=patient,
            date=self._date(occurred_on),
            kind=normalized_kind,
            title=self._text(title, "title", 240, required=True),
            institution=self._text(institution, "institution", 240),
            summary=self._text(summary, "summary", 2000),
            notes=self._text(notes, "notes", 5000),
            created_at=self._now(),
            updated_at=self._now(),
            department=self._text(department, "department", 160),
            medication_entry_ids=self._relation_ids(medication_entry_ids, "medication_entry_ids"),
            visit_question_list_ids=self._relation_ids(visit_question_list_ids, "visit_question_list_ids"),
        )
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO personal_visit_timeline
                   (id, patient_id, occurred_on, kind, title, institution, department, summary, notes,
                    medication_entry_ids, visit_question_list_ids, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    entry.id,
                    entry.patient_id,
                    entry.date,
                    entry.kind,
                    entry.title,
                    entry.institution,
                    entry.department,
                    entry.summary,
                    entry.notes,
                    json.dumps(entry.medication_entry_ids, ensure_ascii=False),
                    json.dumps(entry.visit_question_list_ids, ensure_ascii=False),
                    entry.created_at,
                    entry.updated_at,
                ),
            )
        return entry

    def get(self, entry_id: str, patient_id: str) -> TimelineEntry | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM personal_visit_timeline WHERE id = ? AND patient_id = ?",
                (entry_id, patient_id),
            ).fetchone()
        return self._row(row) if row else None

    def list_for_patient(self, patient_id: str) -> list[TimelineEntry]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """SELECT * FROM personal_visit_timeline WHERE patient_id = ?
                   ORDER BY occurred_on, id""",
                (patient_id,),
            ).fetchall()
        return [self._row(row) for row in rows]

    def update(self, entry_id: str, patient_id: str, **changes: Any) -> TimelineEntry | None:
        allowed = {
            "date", "kind", "title", "institution", "department", "summary", "notes",
            "medication_entry_ids", "visit_question_list_ids",
        }
        unknown = changes.keys() - allowed
        if unknown:
            raise ValueError(f"unsupported fields: {', '.join(sorted(unknown))}")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM personal_visit_timeline WHERE id = ? AND patient_id = ?",
                (entry_id, patient_id),
            ).fetchone()
            if row is None:
                return None
            values = asdict(self._row(row))
            values.update(changes)
            values["date"] = self._date(values["date"])
            values["kind"] = str(values["kind"]).strip().casefold()
            if values["kind"] not in TIMELINE_ENTRY_KINDS:
                raise ValueError("kind must be visit, exam, or treatment")
            values["title"] = self._text(values["title"], "title", 240, required=True)
            values["institution"] = self._text(values["institution"], "institution", 240)
            values["department"] = self._text(values["department"], "department", 160)
            values["summary"] = self._text(values["summary"], "summary", 2000)
            values["notes"] = self._text(values["notes"], "notes", 5000)
            values["medication_entry_ids"] = self._relation_ids(
                values["medication_entry_ids"], "medication_entry_ids"
            )
            values["visit_question_list_ids"] = self._relation_ids(
                values["visit_question_list_ids"], "visit_question_list_ids"
            )
            values["updated_at"] = self._now()
            result = connection.execute(
                """UPDATE personal_visit_timeline SET occurred_on = ?, kind = ?, title = ?,
                   institution = ?, department = ?, summary = ?, notes = ?, medication_entry_ids = ?,
                   visit_question_list_ids = ?, updated_at = ?
                   WHERE id = ? AND patient_id = ?""",
                (
                    values["date"], values["kind"], values["title"], values["institution"],
                    values["department"], values["summary"], values["notes"],
                    json.dumps(values["medication_entry_ids"], ensure_ascii=False),
                    json.dumps(values["visit_question_list_ids"], ensure_ascii=False),
                    values["updated_at"], entry_id, patient_id,
                ),
            )
            if result.rowcount == 0:
                return None
        return TimelineEntry(**values)

    def delete(self, entry_id: str, patient_id: str) -> bool:
        with closing(self._connect()) as connection, connection:
            result = connection.execute(
                "DELETE FROM personal_visit_timeline WHERE id = ? AND patient_id = ?",
                (entry_id, patient_id),
            )
        return result.rowcount > 0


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


def _record_kind(record: Mapping[str, Any]) -> str:
    value = record.get("kind") or record.get("type") or "其他"
    return str(value).strip().casefold() or "其他"


def _record_source(record: Mapping[str, Any]) -> str:
    for field_name in ("source", "source_label", "institution", "source_reference"):
        value = str(record.get(field_name) or "").strip()
        if value:
            return value
    return "来源信息未提供"


def _record_time(value: Any, record_day: date | None) -> datetime | None:
    """读取日期中存在的时刻，日期-only 记录保留在当天最前。"""

    if record_day is None:
        return None
    if isinstance(value, datetime):
        result = value
    else:
        text = str(value or "").strip()
        try:
            result = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            result = datetime.combine(record_day, datetime.min.time(), tzinfo=timezone.utc)
    if result.tzinfo is not None:
        result = result.astimezone(timezone.utc)
    else:
        result = result.replace(tzinfo=timezone.utc)
    return result


def _record_sort_key(record: Mapping[str, Any]) -> tuple[Any, ...]:
    record_day = _date_value(record.get("date"), "record.date")
    kind = _record_kind(record)
    return (
        record_day is None,
        record_day or date.max,
        _record_time(record.get("date"), record_day) or datetime.max.replace(tzinfo=timezone.utc),
        _KIND_ORDER.get(kind, len(_KIND_ORDER)),
        str(record.get("title") or "").strip().casefold(),
        _record_source(record).casefold(),
        str(record.get("id") or ""),
    )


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
    kinds = {str(value).strip().casefold() for value in record_types} if record_types is not None else None
    result: list[dict[str, Any]] = []
    for record in records:
        record_id = str(record.get("id") or "")
        if selected is not None and record_id not in selected:
            continue
        kind = _record_kind(record)
        if kinds is not None and kind not in kinds:
            continue
        record_day = _date_value(record.get("date"), "record.date")
        if record_day is None and (start is not None or end is not None):
            continue
        if start is not None and record_day is not None and record_day < start:
            continue
        if end is not None and record_day is not None and record_day > end:
            continue
        normalized = dict(record)
        normalized["kind"] = kind
        normalized["source"] = _record_source(record)
        normalized["source_url"] = str(record.get("source_url") or record.get("href") or "")
        result.append(normalized)

    return sorted(result, key=_record_sort_key)


def group_records_by_date(records: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """按发生日期升序分组，未注明日期的记录排在末尾。"""

    grouped: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    sorted_records = sorted(
        (dict(record) for record in records),
        key=_record_sort_key,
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

