"""Bounded FHIR bulk NDJSON ingestion for a documented R4 resource subset.

Supported fields are Patient (gender, birthDate, active), Encounter (status,
class, subject, period), Condition (clinicalStatus, code, subject, onset/recordedDate),
and Observation (status, code, subject, effective[x], value[x]). Other FHIR fields
are ignored. Each normalized field carries a JSON-pointer provenance location.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO


@dataclass(frozen=True)
class IngestionLimits:
    max_records: int = 100_000
    max_record_bytes: int = 1_000_000
    max_total_bytes: int = 100_000_000

    def __post_init__(self) -> None:
        if min(self.max_records, self.max_record_bytes, self.max_total_bytes) <= 0:
            raise ValueError("ingestion limits must be positive")


@dataclass(frozen=True)
class FieldProvenance:
    field: str
    json_pointer: str


@dataclass(frozen=True)
class ClinicalResource:
    resource_type: str
    resource_id: str
    last_updated: str | None
    fields: dict[str, Any]
    provenance: tuple[FieldProvenance, ...]
    content_hash: str


@dataclass(frozen=True)
class Rejection:
    record_index: int
    code: str
    message: str


@dataclass
class IngestionReport:
    resources: dict[tuple[str, str], ClinicalResource] = field(default_factory=dict)
    rejected: list[Rejection] = field(default_factory=list)
    conflicts: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    records_seen: int = 0

    def summary(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for kind, _ in self.resources:
            counts[kind] = counts.get(kind, 0) + 1
        conflicts = [
            {"resource_type": kind, "resource_id": resource_id,
             "content_hashes": sorted(hashes)}
            for (kind, resource_id), hashes in sorted(self.conflicts.items())
        ]
        resources = [
            {"resource_type": item.resource_type, "resource_id": item.resource_id,
             "last_updated": item.last_updated, "fields": item.fields,
             "provenance": [entry.__dict__ for entry in item.provenance],
             "content_hash": item.content_hash}
            for _, item in sorted(self.resources.items())
        ]
        return {
            "records_seen": self.records_seen,
            "entity_count": len(self.resources),
            "counts_by_resource_type": dict(sorted(counts.items())),
            "resources": resources,
            "rejected_count": len(self.rejected),
            "rejected": [item.__dict__ for item in self.rejected],
            "conflict_count": len(conflicts),
            "conflicts": conflicts,
        }


_SUPPORTED = {"Patient", "Encounter", "Condition", "Observation"}


def _coding(concept: Any) -> dict[str, Any] | None:
    if not isinstance(concept, Mapping):
        return None
    codings = concept.get("coding")
    if isinstance(codings, list):
        for coding in codings:
            if isinstance(coding, Mapping) and ("code" in coding or "display" in coding):
                return {key: coding[key] for key in ("system", "code", "display") if key in coding}
    if isinstance(concept.get("text"), str):
        return {"text": concept["text"]}
    return None


def _normalize(record: Mapping[str, Any]) -> ClinicalResource:
    kind, resource_id = record.get("resourceType"), record.get("id")
    if kind not in _SUPPORTED:
        raise ValueError("unsupported_resource_type")
    if not isinstance(resource_id, str) or not resource_id.strip():
        raise ValueError("missing_resource_id")
    fields: dict[str, Any] = {}
    provenance: list[FieldProvenance] = []

    def add(name: str, pointer: str, value: Any) -> None:
        if value is not None:
            fields[name] = value
            provenance.append(FieldProvenance(name, pointer))

    meta = record.get("meta")
    last_updated = meta.get("lastUpdated") if isinstance(meta, Mapping) else None
    if last_updated is not None:
        if not isinstance(last_updated, str):
            raise ValueError("invalid_last_updated")
        try:
            parsed = datetime.fromisoformat(last_updated.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError
            last_updated = parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        except ValueError as exc:
            raise ValueError("invalid_last_updated") from exc
        provenance.append(FieldProvenance("last_updated", "/meta/lastUpdated"))

    if kind == "Patient":
        for key in ("gender", "birthDate", "active"):
            add(key, f"/{key}", record.get(key))
    elif kind == "Encounter":
        for key in ("status", "class"):
            add(key, f"/{key}", record.get(key))
        subject = record.get("subject")
        if isinstance(subject, Mapping):
            add("subject", "/subject/reference", subject.get("reference"))
        period = record.get("period")
        if isinstance(period, Mapping):
            for key in ("start", "end"):
                add(f"period_{key}", f"/period/{key}", period.get(key))
    elif kind == "Condition":
        add("clinical_status", "/clinicalStatus", _coding(record.get("clinicalStatus")))
        add("code", "/code", _coding(record.get("code")))
        subject = record.get("subject")
        if isinstance(subject, Mapping):
            add("subject", "/subject/reference", subject.get("reference"))
        add("onset", "/onsetDateTime", record.get("onsetDateTime"))
        add("recorded_date", "/recordedDate", record.get("recordedDate"))
    else:
        add("status", "/status", record.get("status"))
        add("code", "/code", _coding(record.get("code")))
        subject = record.get("subject")
        if isinstance(subject, Mapping):
            add("subject", "/subject/reference", subject.get("reference"))
        for source, target in (("effectiveDateTime", "effective"), ("effectiveInstant", "effective"),
                               ("effectivePeriod", "effective"), ("valueQuantity", "value"),
                               ("valueCodeableConcept", "value"), ("valueString", "value"),
                               ("valueBoolean", "value"), ("valueInteger", "value")):
            if source in record:
                add(target, f"/{source}", record[source])
                break
    normalized = {"resource_type": kind, "resource_id": resource_id,
                  "last_updated": last_updated, "fields": fields}
    digest = hashlib.sha256(json.dumps(normalized, ensure_ascii=False, sort_keys=True,
                                       separators=(",", ":")).encode()).hexdigest()
    return ClinicalResource(kind, resource_id, last_updated, fields, tuple(provenance), digest)


def ingest_ndjson(stream: BinaryIO, limits: IngestionLimits | None = None) -> IngestionReport:
    """Read binary NDJSON incrementally, enforcing aggregate, record, and count limits."""
    bounds = limits or IngestionLimits()
    report = IngestionReport()
    total_bytes = 0
    for index, raw_line in enumerate(stream, start=1):
        if index > bounds.max_records:
            report.rejected.append(Rejection(bounds.max_records + 1, "record_limit", "Input exceeds configured record limit"))
            break
        total_bytes += len(raw_line)
        report.records_seen += 1
        if total_bytes > bounds.max_total_bytes:
            report.rejected.append(Rejection(index, "total_byte_limit", "Input exceeds configured byte limit"))
            break
        line = raw_line.rstrip(b"\r\n")
        if not line.strip():
            continue
        if len(line) > bounds.max_record_bytes:
            report.rejected.append(Rejection(index, "record_too_large", "Record exceeds configured byte limit"))
            continue
        try:
            decoded = json.loads(line)
            if not isinstance(decoded, Mapping):
                report.rejected.append(Rejection(index, "record_not_object", "Record must be a JSON object"))
                continue
            resource = _normalize(decoded)
        except (json.JSONDecodeError, UnicodeDecodeError):
            report.rejected.append(Rejection(index, "malformed_json", "Record is not valid UTF-8 JSON"))
            continue
        except (TypeError, ValueError) as exc:
            code = "record_not_object" if isinstance(exc, TypeError) else str(exc)
            report.rejected.append(Rejection(index, code, code.replace("_", " ")))
            continue
        key = (resource.resource_type, resource.resource_id)
        previous = report.resources.get(key)
        if previous is None:
            report.resources[key] = resource
        elif previous.content_hash != resource.content_hash:
            report.conflicts.setdefault(key, {previous.content_hash}).add(resource.content_hash)
            if resource.content_hash < previous.content_hash:
                report.resources[key] = resource
    return report


def ingest_file(path: str | Path, limits: IngestionLimits | None = None) -> IngestionReport:
    with Path(path).open("rb") as source:
        return ingest_ndjson(source, limits)


