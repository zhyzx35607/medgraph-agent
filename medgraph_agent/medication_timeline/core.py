"""整理病历中已经记录的用药信息。

这个模块只复制病历里明确出现的内容。日期、剂量或频次缺失时使用
``未记录``，不会根据后续记录猜测停药日期，也不会给出调药建议。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

UNKNOWN = "未记录"


@dataclass(frozen=True)
class MedicationRecord:
    """一条带有原文出处的用药记录。

    ``stop_date`` 只有在原文明确记录停止日期时才会有值。备注不放在此
    对象中，由 :class:`MedicationNotesStore` 单独保存。
    """

    id: str
    patient_id: str
    medication_name: str
    dose: str = UNKNOWN
    frequency: str = UNKNOWN
    recorded_date: str = UNKNOWN
    start_date: str = UNKNOWN
    stop_date: str = UNKNOWN
    source_quote: str = ""
    source_reference: str = ""
    source_url: str = ""

    @property
    def date(self) -> str:
        """用于时间线排序和日期筛选的日期，保留未记录状态。"""

        if self.recorded_date != UNKNOWN:
            return self.recorded_date
        return self.start_date if self.start_date != UNKNOWN else self.stop_date

    @property
    def event_date(self) -> str:
        return self.date


@dataclass(frozen=True)
class MedicationNote:
    """与原始记录分开的人工核对备注。"""

    record_id: str
    text: str
    updated_at: str


_DATE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"(?:19|20)\d{2}(?:[-/.]\d{1,2}(?:[-/.]\d{1,2})?)?"
    r"|\d{1,2}[-/.]\d{1,2}[-/.](?:19|20)\d{2}"
    r"|(?:19|20)\d{2}年\d{1,2}月(?:\d{1,2}日)?"
    r"|(?:19|20)\d{2}年"
    r")(?![A-Za-z0-9])"
)
_UNKNOWN_RE = re.compile(
    r"(?:未记录|未注明|未提供|不详|不明|未知|unknown|unclear|unspecified|"
    r"not\s+(?:recorded|documented|provided|known)|n/?a)",
    re.IGNORECASE,
)
_DOSE_RE = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>mg|毫克|mcg|μg|ug|微克|g|克|kg|千克|"
    r"ml|mL|毫升|片|粒|滴|袋|单位|units?|iu)(?![A-Za-z])",
    re.IGNORECASE,
)
_FREQUENCY_RE = re.compile(
    r"(?P<value>(?:每日|每天|一日|早晚各|睡前|晨起|晚间|隔日|每\s*\d+\s*小时|"
    r"每\s*(?:早|晚|日|周)|once\s+(?:daily|a day)|twice\s+daily|"
    r"three\s+times\s+daily|every\s+\d+\s*(?:hours?|h)|"
    r"(?:q\.?d\.?|b\.?i\.?d\.?|t\.?i\.?d\.?|q\.?i\.?d\.?|qhs))"
    r"(?:\s*[一两三四五六七八九十\d]+\s*(?:次|遍|片|粒|滴))?)",
    re.IGNORECASE,
)
_LABELED_NAME_RE = re.compile(
    r"(?:药名|药物|用药|medication|medicine|drug)\s*[:：]\s*"
    r"(?P<name>[^,，;；|\n]+)",
    re.IGNORECASE,
)
_START_WORD_RE = re.compile(
    r"(?:开始(?:服用|用药|使用)?|启用|起始|首剂|started?|began|begin(?:ning)?|"
    r"start\s*date|from)\s*[:：]?",
    re.IGNORECASE,
)
_STOP_WORD_RE = re.compile(
    r"(?:停止(?:服用|用药|使用)?|停用|结束|终止|stopped?|discontinued?|"
    r"stop\s*date|until)\s*[:：]?",
    re.IGNORECASE,
)
_MED_WORD_RE = re.compile(
    r"(?:停止(?:服用|用药|使用)?|停用|结束(?:服用|用药)?|服用|使用|口服|吸入|外用|涂抹|继续|给予|予以|开具|处方|"
    r"taking|take|continued|prescribed|administered|started|began|"
    r"started\s+on|discontinued|stopped)\s*"
    r"(?P<name>[\u3400-\u9fff][\u3400-\u9fffA-Za-z0-9·()（）+\-/]{1,40}|"
    r"[A-Za-z][A-Za-z0-9+./-]*(?:\s+[A-Za-z][A-Za-z0-9+./-]*)?)",
    re.IGNORECASE,
)
_DATE_CONTEXT_RE = re.compile(r"^\s*(?:日期|date)?\s*[:：]?\s*" + _DATE_RE.pattern + r"\s*$", re.IGNORECASE)
_SOURCE_URL_RE = re.compile(r"^https?://", re.IGNORECASE)


def normalize_date(value: Any) -> str:
    """规范化日期但保留原文精度，无法确认时返回 ``未记录``。"""

    if value is None:
        return UNKNOWN
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text or _UNKNOWN_RE.fullmatch(text):
        return UNKNOWN
    match = _DATE_RE.search(text)
    if not match:
        return UNKNOWN
    token = match.group(0)
    try:
        if "年" in token:
            numbers = [int(item) for item in re.findall(r"\d+", token)]
            year, month, *rest = numbers
            if not rest:
                return f"{year:04d}-{month:02d}" if month else f"{year:04d}"
            return date(year, month, rest[0]).isoformat()
        numbers = [int(item) for item in re.findall(r"\d+", token)]
        if len(numbers) == 1:
            return f"{numbers[0]:04d}"
        if re.match(r"\d{1,2}[-/.]", token):
            month, day, year = numbers
            return date(year, month, day).isoformat()
        year, month, *rest = numbers
        if not rest:
            return f"{year:04d}-{month:02d}"
        return date(year, month, rest[0]).isoformat()
    except (ValueError, IndexError):
        return UNKNOWN


def _date_tokens(text: str) -> list[tuple[int, int, str]]:
    return [
        (match.start(), match.end(), normalize_date(match.group(0))) for match in _DATE_RE.finditer(text)
    ]


def _clean_fragment(value: str) -> str:
    value = re.sub(r"[\s\u3000]+", " ", value).strip(" \t,，;；:：。.!！?？()（）[]【】")
    value = re.sub(
        r"^(?:药名|药物|用药|medication|medicine|drug)\s*[:：]?\s*", "", value, flags=re.IGNORECASE
    )
    value = re.sub(
        r"^(?:开始(?:服用|用药|使用)?|启用|起始|首剂|started?|began|begin(?:ning)?|"
        r"服用|使用|口服|吸入|外用|继续|给予|予以|taking|take|continued|prescribed)\s*",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(r"(?:剂量|dose)\s*[:：]?\s*$", "", value, flags=re.IGNORECASE)
    return value.strip()


def _extract_name(
    line: str, dose_match: re.Match[str] | None, frequency_match: re.Match[str] | None
) -> str:
    labeled = _LABELED_NAME_RE.search(line)
    if labeled:
        name = labeled.group("name")
        name = re.split(
            r"(?:剂量|dose|频次|用法|frequency|sig)\s*[:：]", name, maxsplit=1, flags=re.IGNORECASE
        )[0]
        name = re.split(r"[,，;；|]", name, maxsplit=1)[0]
        name = re.sub(
            r"\s+\d+(?:\.\d+)?\s*(?:mg|毫克|mcg|μg|ug|微克|g|克|ml|mL|毫升|片|粒|滴|袋|单位|units?|iu).*$",
            "",
            name,
            flags=re.IGNORECASE,
        )
        name = _clean_fragment(name)
        if name:
            return name

    matched = _MED_WORD_RE.search(line)
    if matched:
        return _clean_fragment(matched.group("name"))

    boundary = (
        dose_match.start() if dose_match else (frequency_match.start() if frequency_match else len(line))
    )
    prefix = line[:boundary]
    # 删去日期和事件动作，保留剂量/频次之前最近的一段药名。
    prefix = _DATE_RE.sub(" ", prefix)
    prefix = _START_WORD_RE.sub(" ", prefix)
    prefix = _STOP_WORD_RE.sub(" ", prefix)
    prefix = re.sub(
        r"(?:停止|停用|结束|终止|开始|启用|起始|首剂|服用|使用|口服|吸入|外用|涂抹|继续|给予|予以|开具|处方|"
        r"taking|take|continued|prescribed|administered|started|began)\s*",
        " ",
        prefix,
        flags=re.IGNORECASE,
    )
    pieces = [piece for piece in re.split(r"[,，;；|：:]", prefix) if piece.strip()]
    candidate = pieces[-1] if pieces else prefix
    candidate = _clean_fragment(candidate)
    # “病人……二甲双胍”这类句子取最后一个短语，避免把叙述整句作为药名。
    candidate = (
        re.sub(r"^.*?\s+", "", candidate)
        if re.search(r"\s", candidate) and not re.search(r"[\u3400-\u9fff]", candidate)
        else candidate
    )
    return candidate or UNKNOWN


def _extract_frequency(line: str) -> str:
    labeled = re.search(r"(?:频次|用法|frequency|sig)\s*[:：]\s*([^,，;；|。]+)", line, re.IGNORECASE)
    if labeled:
        value = _clean_fragment(labeled.group(1))
        if value:
            return value
    match = _FREQUENCY_RE.search(line)
    return _clean_fragment(match.group("value")) if match else UNKNOWN


def _extract_dose(line: str) -> str:
    labeled = re.search(r"(?:剂量|dose)\s*[:：]\s*([^,，;；|。]+)", line, re.IGNORECASE)
    if labeled:
        value = _clean_fragment(labeled.group(1))
        # 标签后的内容可能紧跟频次，截断到第一个频次词。
        frequency = _FREQUENCY_RE.search(value)
        if frequency:
            value = value[: frequency.start()].strip(" ,，;；")
        if value:
            return value
    match = _DOSE_RE.search(line)
    return _clean_fragment(match.group(0)) if match else UNKNOWN


def _extract_start_stop(line: str, context_date: str = UNKNOWN) -> tuple[str, str]:
    dates = _date_tokens(line)
    start = UNKNOWN
    stop = UNKNOWN
    start_match = _START_WORD_RE.search(line)
    stop_match = _STOP_WORD_RE.search(line)
    if start_match:
        if dates:
            start = next((value for s, _e, value in dates if s >= start_match.end()), dates[0][2])
        elif context_date != UNKNOWN:
            start = context_date
    if stop_match:
        if _UNKNOWN_RE.search(line[stop_match.end() :]):
            stop = UNKNOWN
        elif dates:
            stop = next((value for s, _e, value in dates if s >= stop_match.end()), dates[0][2])
        elif context_date != UNKNOWN:
            stop = context_date
        # 明确写“停用日期未记录”仍保持未记录，不使用其他日期。
    if (
        len(dates) > 1
        and start_match
        and re.search(r"(?:至|到|—|–|through|until)", line[dates[0][1] : dates[1][0]], re.IGNORECASE)
    ):
        start = dates[0][2]
        stop = dates[1][2]
    return start, stop


def _looks_like_medication(line: str) -> bool:
    return bool(
        _LABELED_NAME_RE.search(line)
        or _MED_WORD_RE.search(line)
        or _DOSE_RE.search(line)
        or _FREQUENCY_RE.search(line)
        or re.search(r"(?:药物|用药|medication|medicine|drug)\s*[:：]", line, re.IGNORECASE)
    )


def _record_id(patient_id: str, line_number: int, name: str, quote: str, ordinal: int = 0) -> str:
    seed = f"{patient_id}|{line_number}|{name}|{quote}|{ordinal}".encode()
    return "med-" + hashlib.sha1(seed).hexdigest()[:14]


def _source_fields(source: str) -> tuple[str, str]:
    source = str(source or "").strip()
    return (source if _SOURCE_URL_RE.match(source) else "", source)


def _record_from_mapping(
    item: Mapping[str, Any], *, patient_id: str = "", source: str = "", ordinal: int = 0
) -> MedicationRecord:
    def pick(*keys: str, default: Any = None) -> Any:
        for key in keys:
            if key in item and item[key] not in (None, ""):
                return item[key]
        return default

    patient = str(pick("patient_id", "patient", "患者", default=patient_id) or "")
    name = str(
        pick("medication_name", "medication", "drug", "name", "药名", "药物", default=UNKNOWN) or UNKNOWN
    ).strip()
    dose = str(pick("dose", "dosage", "剂量", default=UNKNOWN) or UNKNOWN).strip() or UNKNOWN
    frequency = (
        str(pick("frequency", "freq", "sig", "用法", "频次", default=UNKNOWN) or UNKNOWN).strip() or UNKNOWN
    )
    recorded = normalize_date(
        pick("recorded_date", "event_date", "record_date", "recorded_at", "date", "日期")
    )
    start = normalize_date(pick("start_date", "started_at", "started", "start", "开始日期", "开始"))
    stop = normalize_date(
        pick("stop_date", "stopped_at", "stopped", "stop", "end_date", "结束日期", "停止日期", "停止")
    )
    quote = str(pick("source_quote", "quote", "source_text", "原文", "text", default="") or "").strip()
    reference = str(
        pick("source_reference", "source", "reference", "来源", default=source) or source
    ).strip()
    url = str(pick("source_url", "url", "来源链接", default="") or "").strip()
    if not url and _SOURCE_URL_RE.match(reference):
        url = reference
    identifier = str(pick("id", "record_id", default="") or "").strip()
    if not identifier:
        identifier = _record_id(patient, ordinal, name, quote or reference, ordinal)
    return MedicationRecord(
        identifier, patient, name or UNKNOWN, dose, frequency, recorded, start, stop, quote, reference, url
    )


def parse_medication_records(
    source_text: str | Iterable[Mapping[str, Any]],
    source: str = "病历原文",
    patient_id: str = "",
) -> list[MedicationRecord]:
    """从病历文本或结构化记录中提取带出处的用药记录。

    文本按行保留原文引用。结构化输入支持常见中英文键名，便于直接读取
    FHIR/导入后的字典。函数只提取明确记录的日期和停药信息。
    """

    if isinstance(source_text, Mapping):
        source_text = [source_text]
    if not isinstance(source_text, str):
        records = [
            _record_from_mapping(item, patient_id=patient_id, source=source, ordinal=index)
            for index, item in enumerate(source_text)
            if isinstance(item, Mapping)
        ]
        return sort_records([item for item in records if item.medication_name != UNKNOWN])

    text = source_text.strip()
    # 允许 API 直接传入 JSON 数组，但普通病历原文仍按文本解析。
    if text.startswith("["):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, list) and all(isinstance(item, Mapping) for item in payload):
            return parse_medication_records(payload, source=source, patient_id=patient_id)

    source_url, source_reference = _source_fields(source)
    records: list[MedicationRecord] = []
    context_date = UNKNOWN
    for line_number, raw_line in enumerate(source_text.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        if _DATE_CONTEXT_RE.fullmatch(line):
            context_date = normalize_date(line)
            continue
        if not _looks_like_medication(line):
            continue
        dose_match = _DOSE_RE.search(line)
        frequency_match = _FREQUENCY_RE.search(line)
        name = _extract_name(line, dose_match, frequency_match)
        if name == UNKNOWN:
            continue
        dose = _extract_dose(line)
        frequency = _extract_frequency(line)
        start, stop = _extract_start_stop(line, context_date)
        line_dates = _date_tokens(line)
        recorded_date = line_dates[0][2] if line_dates else context_date
        identifier = _record_id(patient_id, line_number, name, line, len(records))
        records.append(
            MedicationRecord(
                identifier,
                patient_id,
                name,
                dose,
                frequency,
                recorded_date,
                start,
                stop,
                line,
                f"{source_reference} · 第{line_number}行" if source_reference else f"第{line_number}行",
                source_url,
            )
        )
    return sort_records(records)


def _date_for_sort(value: str) -> tuple[int, str]:
    return (1, "") if value == UNKNOWN else (0, value)


def sort_records(records: Iterable[MedicationRecord]) -> list[MedicationRecord]:
    """按开始/事件日期排序，未记录日期排在最后并保持输入顺序。"""

    return sorted(records, key=lambda item: _date_for_sort(item.date))


def filter_records(
    records: Iterable[MedicationRecord],
    *,
    start_date: Any = None,
    end_date: Any = None,
    medication_name: str | None = None,
    patient_id: str | None = None,
) -> list[MedicationRecord]:
    """按日期、药名和患者筛选；日期范围只匹配记录中已有的日期。"""

    start = normalize_date(start_date) if start_date is not None else None
    end = normalize_date(end_date) if end_date is not None else None
    if start == UNKNOWN:
        start = None
    if end == UNKNOWN:
        end = None
    if start and end and start > end:
        raise ValueError("start_date 必须早于或等于 end_date")
    name_filter = medication_name.strip().casefold() if medication_name else None
    patient_filter = patient_id.strip() if patient_id else None
    selected: list[MedicationRecord] = []
    for record in records:
        if patient_filter and record.patient_id != patient_filter:
            continue
        if name_filter and name_filter not in record.medication_name.casefold():
            continue
        event_date = record.date
        if (start or end) and event_date == UNKNOWN:
            continue
        if start and event_date < start:
            continue
        if end and event_date > end:
            continue
        selected.append(record)
    return sort_records(selected)


def record_to_dict(record: MedicationRecord, note: str | None = None) -> dict[str, Any]:
    """将记录序列化为 API 使用的中文时间线字段。"""

    data = asdict(record)
    data["date"] = record.date
    if note is not None:
        data["note"] = note
    return data


class MedicationNotesStore:
    """将人工核对备注写入独立 JSON 文件。

    原始记录文件不会被此类修改，便于清楚区分病历事实和用户补充内容。
    """

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not self.path.exists():
            self._write({})
        else:
            os.chmod(self.path, 0o600)

    def _read(self) -> dict[str, dict[str, str]]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}
        if not isinstance(payload, dict):
            return {}
        return {
            str(key): {
                "text": str(value.get("text", "")),
                "updated_at": str(value.get("updated_at", "")),
            }
            for key, value in payload.items()
            if isinstance(value, Mapping)
        }

    def _write(self, payload: Mapping[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(temporary, self.path)
        os.chmod(self.path, 0o600)

    def save(self, record_id: str, text: str) -> MedicationNote:
        record_id = str(record_id).strip()
        if not record_id:
            raise ValueError("record_id 不能为空")
        text = str(text or "").strip()
        with self._lock:
            payload = self._read()
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            payload[record_id] = {"text": text, "updated_at": now}
            self._write(payload)
        return MedicationNote(record_id, text, now)

    def get(self, record_id: str) -> MedicationNote | None:
        value = self._read().get(str(record_id))
        if not value:
            return None
        return MedicationNote(str(record_id), value.get("text", ""), value.get("updated_at", ""))

    def get_text(self, record_id: str) -> str:
        value = self.get(record_id)
        return value.text if value else ""

    def list(self) -> list[MedicationNote]:
        return [
            MedicationNote(record_id, value.get("text", ""), value.get("updated_at", ""))
            for record_id, value in self._read().items()
        ]

    def delete(self, record_id: str) -> bool:
        with self._lock:
            payload = self._read()
            if str(record_id) not in payload:
                return False
            del payload[str(record_id)]
            self._write(payload)
        return True


# 便于调用方使用更短的名称。
MedicationNoteStore = MedicationNotesStore


class MedicationTimelineStore:
    """在内存中保存原始记录，并把核对备注写到独立文件。"""

    def __init__(self, records: Iterable[MedicationRecord] = (), notes_path: str | Path | None = None):
        self._records = sort_records(records)
        if notes_path is None:
            notes_path = Path.home() / ".medgraph" / "medication-timeline-notes.json"
        self.notes = MedicationNotesStore(notes_path)

    def set_records(self, records: Iterable[MedicationRecord]) -> list[MedicationRecord]:
        self._records = sort_records(records)
        return list(self._records)

    def records(
        self,
        *,
        start_date: Any = None,
        end_date: Any = None,
        medication_name: str | None = None,
        patient_id: str | None = None,
    ) -> list[MedicationRecord]:
        return filter_records(
            self._records,
            start_date=start_date,
            end_date=end_date,
            medication_name=medication_name,
            patient_id=patient_id,
        )

    def as_dicts(self, **filters: Any) -> list[dict[str, Any]]:
        return [record_to_dict(item, self.notes.get_text(item.id)) for item in self.records(**filters)]
