"""Immutable assertions and bitemporal snapshot queries."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any


def parse_instant(value: str | datetime) -> datetime:
    """Parse an ISO-8601 instant, requiring an explicit timezone."""
    if isinstance(value, datetime):
        parsed = value
    else:
        text = value.strip()
        if not text:
            raise ValueError("instant must not be empty")
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"invalid ISO-8601 instant: {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("instant must include a timezone offset")
    return parsed.astimezone(timezone.utc)


def parse_date(value: str | date) -> date:
    """Parse a strict ISO calendar date without accepting datetime strings."""
    if isinstance(value, datetime):
        raise TypeError("date must use YYYY-MM-DD format")
    if isinstance(value, date):
        return value
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid ISO date: {value!r}") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"date must use YYYY-MM-DD format: {value!r}")
    return parsed


@dataclass(frozen=True, slots=True)
class Interval:
    """Half-open interval [start, end), with a missing end meaning unbounded."""

    start: date | datetime
    end: date | datetime | None = None
    temporal_kind: str = field(default="date", compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.temporal_kind not in {"date", "instant"}:
            raise ValueError("temporal_kind must be 'date' or 'instant'")
        parser = parse_instant if self.temporal_kind == "instant" else parse_date
        object.__setattr__(self, "start", parser(self.start))
        if self.end is not None:
            object.__setattr__(self, "end", parser(self.end))
            if self.end <= self.start:
                raise ValueError("interval end must be after start")

    def contains(self, point: date) -> bool:
        if self.temporal_kind != "date":
            raise ValueError("contains() accepts only date intervals")
        return self.start <= point and (self.end is None or point < self.end)

    def as_dict(self) -> dict[str, str | None]:
        return {"start": self.start.isoformat(), "end": self.end.isoformat() if self.end else None}


@dataclass(frozen=True, slots=True)
class Entity:
    entity_id: str
    entity_type: str
    attributes: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.entity_id.strip() or not self.entity_type.strip():
            raise ValueError("entity_id and entity_type must be non-empty")


@dataclass(frozen=True, slots=True)
class Relation:
    relation_id: str
    subject_id: str
    predicate: str
    object_id: str | None = None
    value: Any = None

    def __post_init__(self) -> None:
        if not self.relation_id.strip() or not self.subject_id.strip() or not self.predicate.strip():
            raise ValueError("relation_id, subject_id, and predicate must be non-empty")
        if self.object_id is None and self.value is None:
            raise ValueError("relation requires object_id or value")

    @property
    def key(self) -> tuple[str, str, str]:
        return self.subject_id, self.predicate, self.object_id or "@value"


@dataclass(frozen=True, slots=True)
class Provenance:
    source_id: str
    source_type: str
    recorded_at: datetime
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.source_id.strip() or not self.source_type.strip():
            raise ValueError("source_id and source_type must be non-empty")
        object.__setattr__(self, "recorded_at", parse_instant(self.recorded_at))


@dataclass(frozen=True, slots=True)
class Assertion:
    assertion_id: str
    relation: Relation
    valid_time: Interval
    transaction_time: Interval
    provenance: Provenance
    retracted: bool = False

    def __post_init__(self) -> None:
        if not self.assertion_id.strip():
            raise ValueError("assertion_id must be non-empty")


@dataclass(frozen=True, slots=True)
class Conflict:
    relation_key: tuple[str, str, str]
    assertions: tuple[Assertion, ...]


@dataclass(frozen=True, slots=True)
class Snapshot:
    valid_at: date
    known_at: datetime
    assertions: tuple[Assertion, ...]
    conflicts: tuple[Conflict, ...]


class TemporalGraph:
    """Append-only evidence store. Closure events never mutate old assertions."""

    def __init__(self) -> None:
        self._entities: dict[str, Entity] = {}
        self._assertions: list[Assertion] = []
        self._closed_at: dict[str, datetime] = {}
        self._by_id: dict[str, Assertion] = {}
        self._events: list[tuple[str, str, datetime]] = []
        self._correction_replacements: dict[str, str] = {}

    @property
    def entities(self) -> tuple[Entity, ...]:
        return tuple(sorted(self._entities.values(), key=lambda item: item.entity_id))

    @property
    def assertions(self) -> tuple[Assertion, ...]:
        return tuple(self._assertions)

    def add_entity(self, entity: Entity) -> None:
        existing = self._entities.get(entity.entity_id)
        if existing is not None and existing != entity:
            raise ValueError(f"entity {entity.entity_id!r} already exists with different content")
        self._entities[entity.entity_id] = entity

    def assert_fact(self, assertion: Assertion) -> None:
        if assertion.assertion_id in self._by_id:
            raise ValueError(f"duplicate assertion_id {assertion.assertion_id!r}")
        if assertion.transaction_time.temporal_kind != "instant":
            raise ValueError("transaction_time must use instant intervals")
        if assertion.transaction_time.end is not None:
            raise ValueError("new assertions must have an open transaction-time interval")
        self._check_references(assertion)
        self._by_id[assertion.assertion_id] = assertion
        self._assertions.append(assertion)
        self._events.append(("assert", assertion.assertion_id, assertion.transaction_time.start))

    def correct(self, assertion_id: str, replacement: Assertion, recorded_at: str | datetime) -> None:
        instant = parse_instant(recorded_at)
        self._close(assertion_id, instant, "correct")
        if replacement.assertion_id in self._by_id:
            raise ValueError(f"duplicate assertion_id {replacement.assertion_id!r}")
        if replacement.transaction_time.start != instant:
            raise ValueError("replacement transaction start must equal recorded_at")
        self._check_references(replacement)
        self._by_id[replacement.assertion_id] = replacement
        self._assertions.append(replacement)
        self._events.append(("assert", replacement.assertion_id, instant))
        self._correction_replacements[assertion_id] = replacement.assertion_id

    def retract(self, assertion_id: str, recorded_at: str | datetime) -> None:
        self._close(assertion_id, parse_instant(recorded_at), "retract")

    def _close(self, assertion_id: str, instant: datetime, action: str) -> None:
        if assertion_id not in self._by_id:
            raise ValueError(f"unknown assertion_id {assertion_id!r}")
        assertion = self._by_id[assertion_id]
        if assertion_id in self._closed_at:
            raise ValueError(f"assertion {assertion_id!r} is already closed")
        if instant <= assertion.transaction_time.start:
            raise ValueError("closure must occur after assertion transaction start")
        self._closed_at[assertion_id] = instant
        self._events.append((action, assertion_id, instant))

    def _check_references(self, assertion: Assertion) -> None:
        relation = assertion.relation
        if relation.subject_id not in self._entities:
            raise ValueError(f"unknown subject entity {relation.subject_id!r}")
        if relation.object_id is not None and relation.object_id not in self._entities:
            raise ValueError(f"unknown object entity {relation.object_id!r}")

    def snapshot(self, valid_at: str | date, known_at: str | datetime) -> Snapshot:
        valid_point = parse_date(valid_at)
        known_point = parse_instant(known_at)
        active = []
        for assertion in self._assertions:
            close = self._closed_at.get(assertion.assertion_id)
            if (assertion.transaction_time.start <= known_point
                    and (close is None or known_point < close)
                    and assertion.valid_time.contains(valid_point)):
                active.append(assertion)
        active.sort(key=lambda item: item.assertion_id)
        grouped: dict[tuple[str, str, str], list[Assertion]] = {}
        for assertion in active:
            grouped.setdefault(assertion.relation.key, []).append(assertion)
        conflicts = tuple(
            Conflict(key, tuple(sorted(items, key=lambda item: item.assertion_id)))
            for key, items in sorted(grouped.items())
            if len({self._value(item) for item in items}) > 1
        )
        return Snapshot(valid_point, known_point, tuple(active), conflicts)

    @staticmethod
    def _value(assertion: Assertion) -> str:
        return repr(assertion.relation.value if assertion.relation.value is not None else assertion.relation.object_id)

    def history(self) -> tuple[tuple[str, str, datetime], ...]:
        return tuple(self._events)

    def export_records(self) -> Iterable[dict[str, Any]]:
        for entity in sorted(self._entities.values(), key=lambda item: item.entity_id):
            yield {"version": 1, "type": "entity", "id": entity.entity_id, "entity_type": entity.entity_type,
                   "attributes": entity.attributes}
        correction_ids = set(self._correction_replacements.values())
        for assertion in self._assertions:
            if assertion.assertion_id in correction_ids:
                continue
            yield {
                "version": 1, "type": "assertion", "id": assertion.assertion_id,
                "relation": {"id": assertion.relation.relation_id, "subject": assertion.relation.subject_id,
                             "predicate": assertion.relation.predicate, "object": assertion.relation.object_id,
                             "value": assertion.relation.value},
                "valid_time": assertion.valid_time.as_dict(),
                "transaction_time": {"start": assertion.transaction_time.start.isoformat(), "end": None},
                "provenance": {"source_id": assertion.provenance.source_id,
                               "source_type": assertion.provenance.source_type,
                               "recorded_at": assertion.provenance.recorded_at.isoformat(),
                               "details": assertion.provenance.details},
            }
        event_by_id: dict[tuple[str, str], datetime] = {}
        for action, assertion_id, instant in self._events:
            if action != "assert":
                event_by_id[(action, assertion_id)] = instant
        for (action, assertion_id), instant in sorted(event_by_id.items(), key=lambda item: item[1]):
            record: dict[str, Any] = {"version": 1, "type": action, "assertion_id": assertion_id,
                                      "recorded_at": instant.isoformat()}
            if action == "correct":
                replacement_id = self._correction_replacements[assertion_id]
                record["replacement"] = self._assertion_record(self._by_id[replacement_id])
                record["replacement"]["_deferred"] = True
            yield record
    @staticmethod
    def _assertion_record(assertion: Assertion) -> dict[str, Any]:
        return {
            "id": assertion.assertion_id,
            "relation": {"id": assertion.relation.relation_id, "subject": assertion.relation.subject_id,
                         "predicate": assertion.relation.predicate, "object": assertion.relation.object_id,
                         "value": assertion.relation.value},
            "valid_time": assertion.valid_time.as_dict(),
            "transaction_time": {"start": assertion.transaction_time.start.isoformat(), "end": None},
            "provenance": {"source_id": assertion.provenance.source_id,
                           "source_type": assertion.provenance.source_type,
                           "recorded_at": assertion.provenance.recorded_at.isoformat(),
                           "details": assertion.provenance.details},
        }
