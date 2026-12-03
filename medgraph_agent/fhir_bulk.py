"""Bounded, provenance-preserving ingestion for a documented FHIR NDJSON subset."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from collections.abc import Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from medgraph_agent.schemas import PatientProfile
from medgraph_agent.temporal_graph.core import Entity, parse_date, parse_instant

FHIRResourceType = Literal["Patient", "Encounter", "Condition", "Observation"]
_SUPPORTED_TYPES = frozenset({"Patient", "Encounter", "Condition", "Observation"})
_FHIR_ID = re.compile(r"^[A-Za-z0-9.-]{1,64}$")
_CHUNK_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class FHIRIngestionLimits:
    """Hard bounds for one NDJSON input, with record size excluding its newline."""

    max_records: int = 10_000
    max_bytes: int = 64 * 1024 * 1024
    max_record_bytes: int = 1 * 1024 * 1024

    def __post_init__(self) -> None:
        values = (self.max_records, self.max_bytes, self.max_record_bytes)
        if any(isinstance(value, bool) or not isinstance(value, int) or value < 1 for value in values):
            raise ValueError("ingestion limits must be positive integers")


class FHIRModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _require_instant(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must include a timezone offset")
    return value.astimezone(timezone.utc)


class FHIRResourceSource(FHIRModel):
    resource_type: FHIRResourceType
    resource_id: str = Field(min_length=1)
    version_id: str | None = None
    last_updated: datetime | None = None

    @field_validator("last_updated")
    @classmethod
    def validate_last_updated(cls, value: datetime | None) -> datetime | None:
        return _require_instant(value)

    @property
    def key(self) -> str:
        return f"{self.resource_type}/{self.resource_id}"


class FHIRFieldProvenance(FHIRModel):
    source_resource: str
    source_path: str
    source_timestamp: datetime | None = None

    @field_validator("source_timestamp")
    @classmethod
    def validate_source_timestamp(cls, value: datetime | None) -> datetime | None:
        return _require_instant(value)


class FHIRCoding(FHIRModel):
    system: str | None = None
    code: str | None = None
    display: str | None = None


class FHIRCodeableConcept(FHIRModel):
    text: str | None = None
    coding: tuple[FHIRCoding, ...] = ()


class FHIRReference(FHIRModel):
    reference: str | None = None
    display: str | None = None


class FHIRPeriod(FHIRModel):
    start: str | None = None
    end: str | None = None


class FHIRQuantity(FHIRModel):
    value: float | None = None
    unit: str | None = None
    system: str | None = None
    code: str | None = None


class FHIRIdentifier(FHIRModel):
    system: str | None = None
    value: str | None = None


class FHIRPatientFields(FHIRModel):
    profile: PatientProfile | None = None
    gender: Literal["male", "female", "other", "unknown"] | None = None
    birth_date: date | None = None
    names: tuple[str, ...] = ()
    identifiers: tuple[FHIRIdentifier, ...] = ()
    deceased: bool | None = None
    deceased_at: datetime | date | None = None


class FHIREncounterFields(FHIRModel):
    status: str | None = None
    class_code: FHIRCoding | None = None
    types: tuple[FHIRCodeableConcept, ...] = ()
    subject: FHIRReference | None = None
    period: FHIRPeriod | None = None
    reason_codes: tuple[FHIRCodeableConcept, ...] = ()


class FHIRConditionFields(FHIRModel):
    clinical_status: FHIRCodeableConcept | None = None
    verification_status: FHIRCodeableConcept | None = None
    category: tuple[FHIRCodeableConcept, ...] = ()
    code: FHIRCodeableConcept | None = None
    subject: FHIRReference | None = None
    encounter: FHIRReference | None = None
    onset: str | None = None
    recorded_date: str | None = None
    body_sites: tuple[FHIRCodeableConcept, ...] = ()


class FHIRObservationFields(FHIRModel):
    status: str | None = None
    category: tuple[FHIRCodeableConcept, ...] = ()
    code: FHIRCodeableConcept | None = None
    subject: FHIRReference | None = None
    encounter: FHIRReference | None = None
    effective: str | FHIRPeriod | None = None
    issued: datetime | None = None
    value_quantity: FHIRQuantity | None = None
    value_codeable_concept: FHIRCodeableConcept | None = None
    value_string: str | None = None
    value_boolean: bool | None = None
    value_integer: int | None = None
    interpretation: tuple[FHIRCodeableConcept, ...] = ()

    @field_validator("issued")
    @classmethod
    def validate_issued(cls, value: datetime | None) -> datetime | None:
        return _require_instant(value)


class FHIRNormalizedBase(FHIRModel):
    source: FHIRResourceSource
    field_provenance: dict[str, FHIRFieldProvenance] = Field(default_factory=dict)

    @property
    def key(self) -> str:
        return self.source.key

    @property
    def content_fingerprint(self) -> str:
        fields = _normalized_fields(self)
        canonical = json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def to_entity(self) -> Entity:
        resource_type = self.source.resource_type
        fields = _normalized_fields(self)
        attributes: dict[str, Any] = {
            "source": self.source.model_dump(mode="json"),
            "fields": fields,
            "field_provenance": {
                key: value.model_dump(mode="json")
                for key, value in sorted(self.field_provenance.items())
            },
        }
        if isinstance(self, FHIRPatient) and self.fields.profile is not None:
            attributes["domain_projection"] = {
                "patient_profile": self.fields.profile.model_dump(mode="json", exclude_none=True)
            }
        return Entity(
            entity_id=f"fhir:{self.key}",
            entity_type=f"fhir_{resource_type.casefold()}",
            attributes=attributes,
        )


class FHIRPatient(FHIRNormalizedBase):
    source: FHIRResourceSource
    fields: FHIRPatientFields


class FHIREncounter(FHIRNormalizedBase):
    source: FHIRResourceSource
    fields: FHIREncounterFields


class FHIRCondition(FHIRNormalizedBase):
    source: FHIRResourceSource
    fields: FHIRConditionFields


class FHIRObservation(FHIRNormalizedBase):
    source: FHIRResourceSource
    fields: FHIRObservationFields


FHIRNormalizedResource: TypeAlias = FHIRPatient | FHIREncounter | FHIRCondition | FHIRObservation


class FHIRDiagnostic(FHIRModel):
    code: str
    severity: Literal["warning", "error"] = "error"
    record_index: int | None = None
    line_number: int | None = None
    message: str


class FHIRConflictVersion(FHIRModel):
    version_id: str | None = None
    last_updated: datetime | None = None
    content_fingerprint: str


class FHIRResourceConflict(FHIRModel):
    resource_key: str
    resource_type: FHIRResourceType
    resource_id: str
    versions: tuple[FHIRConflictVersion, ...]
    differing_fields: tuple[str, ...]
    winner_version_id: str | None = None
    winner_last_updated: datetime | None = None
    conflict_id: str


@dataclass(frozen=True, slots=True)
class FHIRIngestionResult:
    resources: Mapping[str, FHIRNormalizedResource]
    diagnostics: tuple[FHIRDiagnostic, ...]
    conflicts: tuple[FHIRResourceConflict, ...]
    records_read: int
    bytes_read: int
    inserted: int
    updated: int
    unchanged: int

    @property
    def entities(self) -> tuple[Entity, ...]:
        return tuple(self.resources[key].to_entity() for key in sorted(self.resources))

    @property
    def rejected_records(self) -> int:
        return sum(
            1 for diagnostic in self.diagnostics
            if diagnostic.severity == "error" and diagnostic.record_index is not None
        )

    def summary(self) -> dict[str, Any]:
        counts = {resource_type: 0 for resource_type in sorted(_SUPPORTED_TYPES)}
        for resource in self.resources.values():
            counts[resource.source.resource_type] += 1
        return {
            "schema_version": 1,
            "records_read": self.records_read,
            "bytes_read": self.bytes_read,
            "resource_counts": counts,
            "entity_count": len(self.resources),
            "inserted": self.inserted,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "accepted_records": self.inserted + self.updated + self.unchanged,
            "rejected_records": self.rejected_records,
            "conflict_count": len(self.conflicts),
            "conflicts": [item.model_dump(mode="json") for item in self.conflicts],
            "diagnostics": [item.model_dump(mode="json") for item in self.diagnostics],
        }


@dataclass(slots=True)
class _Counters:
    records_read: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    diagnostics: list[FHIRDiagnostic] = field(default_factory=list)
    versions: dict[str, dict[str, FHIRNormalizedResource]] = field(default_factory=dict)


class _InvalidFHIRRecord(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _invalid(code: str, message: str) -> _InvalidFHIRRecord:
    return _InvalidFHIRRecord(code, message)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON object contains a duplicate key")
        result[key] = value
    return result


def _reject_nonfinite(value: str) -> None:
    raise ValueError(f"invalid JSON number {value}")


@contextmanager
def _open_source(path: str | os.PathLike[str]):
    with Path(path).open("rb") as stream:
        yield stream


@contextmanager
def lock_resource_store(path: str | os.PathLike[str]):
    """Serialize CLI read-modify-write cycles for one normalized resource store."""
    lock_path = Path(path).with_name(f".{Path(path).name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(descriptor, "r+b") as lock_file:
        if os.name == "nt":
            import msvcrt

            lock_file.seek(0, os.SEEK_END)
            if lock_file.tell() == 0:
                lock_file.write(b"\0")
                lock_file.flush()
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise _invalid("invalid_field", f"{path} must be an object")
    return value


def _sequence(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise _invalid("invalid_field", f"{path} must be an array")
    return value


def _string(value: Any, path: str, *, optional: bool = True) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _invalid("invalid_field", f"{path} must be a non-empty string")
    return value


def _get_string(obj: Mapping[str, Any], key: str, path: str) -> str | None:
    if key not in obj:
        return None
    return _string(obj[key], f"{path}/{key}")


def _parse_date(value: Any, path: str) -> date | None:
    text = _string(value, path)
    if text is None:
        return None
    try:
        return parse_date(text)
    except (TypeError, ValueError) as exc:
        raise _invalid("invalid_field", f"{path} must be an ISO calendar date") from exc


def _parse_datetime(value: Any, path: str, *, date_allowed: bool = False) -> datetime | str | None:
    text = _string(value, path)
    if text is None:
        return None
    if date_allowed:
        try:
            return parse_date(text).isoformat()
        except ValueError:
            pass
    try:
        return parse_instant(text)
    except ValueError as exc:
        if date_allowed:
            raise _invalid("invalid_field", f"{path} must be an ISO date or timezone-qualified instant") from exc
        raise _invalid("invalid_field", f"{path} must be a timezone-qualified ISO instant") from exc


def _source(raw: Mapping[str, Any], resource_type: str) -> FHIRResourceSource:
    resource_id = raw.get("id")
    if not isinstance(resource_id, str):
        raise _invalid("invalid_resource_id", "/id must be a string")
    if not _FHIR_ID.fullmatch(resource_id):
        raise _invalid("invalid_resource_id", "/id must match the FHIR id format")
    meta_value = raw.get("meta", {})
    meta = _mapping(meta_value, "/meta")
    version_id = _get_string(meta, "versionId", "/meta")
    if version_id is not None and not _FHIR_ID.fullmatch(version_id):
        raise _invalid("invalid_version_id", "/meta/versionId must match the FHIR id format")
    last_updated = _parse_datetime(meta.get("lastUpdated"), "/meta/lastUpdated")
    return FHIRResourceSource(
        resource_type=resource_type,  # type: ignore[arg-type]
        resource_id=resource_id,
        version_id=version_id,
        last_updated=last_updated if isinstance(last_updated, datetime) else None,
    )


def _provenance(
    source: FHIRResourceSource, paths: Mapping[str, str]
) -> dict[str, FHIRFieldProvenance]:
    return {
        name: FHIRFieldProvenance(
            source_resource=source.key,
            source_path=path,
            source_timestamp=source.last_updated,
        )
        for name, path in sorted(paths.items())
    }


def _codeable(value: Any, path: str) -> FHIRCodeableConcept:
    obj = _mapping(value, path)
    text = _get_string(obj, "text", path)
    codings: list[FHIRCoding] = []
    if "coding" in obj:
        for index, raw_coding in enumerate(_sequence(obj["coding"], f"{path}/coding")):
            coding_path = f"{path}/coding/{index}"
            coding = _mapping(raw_coding, coding_path)
            codings.append(FHIRCoding(
                system=_get_string(coding, "system", coding_path),
                code=_get_string(coding, "code", coding_path),
                display=_get_string(coding, "display", coding_path),
            ))
    if text is None and not codings:
        raise _invalid("invalid_field", f"{path} must contain text or coding")
    return FHIRCodeableConcept(text=text, coding=tuple(codings))


def _codeable_list(obj: Mapping[str, Any], key: str, path: str) -> tuple[FHIRCodeableConcept, ...] | None:
    if key not in obj:
        return None
    return tuple(
        _codeable(item, f"{path}/{key}/{index}")
        for index, item in enumerate(_sequence(obj[key], f"{path}/{key}"))
    )


def _reference(obj: Mapping[str, Any], key: str, path: str) -> FHIRReference | None:
    if key not in obj:
        return None
    ref_path = f"{path}/{key}"
    value = _mapping(obj[key], ref_path)
    reference = _get_string(value, "reference", ref_path)
    display = _get_string(value, "display", ref_path)
    if reference is None and display is None:
        raise _invalid("invalid_field", f"{ref_path} must contain reference or display")
    return FHIRReference(reference=reference, display=display)


def _period(value: Any, path: str) -> FHIRPeriod:
    obj = _mapping(value, path)
    start = _parse_datetime(obj.get("start"), f"{path}/start", date_allowed=True)
    end = _parse_datetime(obj.get("end"), f"{path}/end", date_allowed=True)
    start_text = start.isoformat() if isinstance(start, (datetime, date)) else start
    end_text = end.isoformat() if isinstance(end, (datetime, date)) else end
    return FHIRPeriod(start=start_text, end=end_text)


def _patient(raw: Mapping[str, Any], source: FHIRResourceSource) -> FHIRPatient:
    fields: dict[str, Any] = {}
    paths: dict[str, str] = {}
    gender = _get_string(raw, "gender", "")
    if gender is not None:
        if gender not in {"male", "female", "other", "unknown"}:
            raise _invalid("invalid_field", "/gender must be a FHIR administrative gender")
        fields["gender"] = gender
        fields["profile"] = PatientProfile(sex=gender if gender in {"male", "female"} else "unknown")
        paths["gender"] = "/gender"

    birth_date = _parse_date(raw.get("birthDate"), "/birthDate")
    if birth_date is not None:
        fields["birth_date"] = birth_date
        paths["birth_date"] = "/birthDate"
    if "name" in raw:
        names: list[str] = []
        for index, item in enumerate(_sequence(raw["name"], "/name")):
            name_path = f"/name/{index}"
            name = _mapping(item, name_path)
            text = _get_string(name, "text", name_path)
            if text is None:
                parts: list[str] = []
                family = _get_string(name, "family", name_path)
                if family:
                    parts.append(family)
                if "given" in name:
                    parts.extend(
                        _string(part, f"{name_path}/given/{given_index}", optional=False) or ""
                        for given_index, part in enumerate(_sequence(name["given"], f"{name_path}/given"))
                    )
                text = " ".join(parts) or None
            if text:
                names.append(text)
        if names:
            fields["names"] = tuple(names)
            paths["names"] = "/name"
    if "identifier" in raw:
        identifiers: list[FHIRIdentifier] = []
        for index, item in enumerate(_sequence(raw["identifier"], "/identifier")):
            identifier_path = f"/identifier/{index}"
            identifier = _mapping(item, identifier_path)
            system = _get_string(identifier, "system", identifier_path)
            value = _get_string(identifier, "value", identifier_path)
            if system is None and value is None:
                raise _invalid("invalid_field", f"{identifier_path} must contain system or value")
            identifiers.append(FHIRIdentifier(system=system, value=value))
        if identifiers:
            fields["identifiers"] = tuple(identifiers)
            paths["identifiers"] = "/identifier"
    if "deceasedBoolean" in raw:
        deceased = raw["deceasedBoolean"]
        if not isinstance(deceased, bool):
            raise _invalid("invalid_field", "/deceasedBoolean must be boolean")
        fields["deceased"] = deceased
        paths["deceased"] = "/deceasedBoolean"
    if "deceasedDateTime" in raw:
        if "deceasedBoolean" in raw:
            raise _invalid("invalid_field", "deceasedBoolean and deceasedDateTime are mutually exclusive")
        deceased_at = _parse_datetime(raw["deceasedDateTime"], "/deceasedDateTime", date_allowed=True)
        if isinstance(deceased_at, str):
            fields["deceased_at"] = parse_date(deceased_at)
        elif isinstance(deceased_at, datetime):
            fields["deceased_at"] = deceased_at
        else:
            raise _invalid("invalid_field", "/deceasedDateTime must be an ISO date or instant")
        paths["deceased_at"] = "/deceasedDateTime"
    return FHIRPatient(source=source, fields=FHIRPatientFields(**fields), field_provenance=_provenance(source, paths))


def _encounter(raw: Mapping[str, Any], source: FHIRResourceSource) -> FHIREncounter:
    fields: dict[str, Any] = {}
    paths: dict[str, str] = {}
    status = _get_string(raw, "status", "")
    if status is not None:
        fields["status"] = status
        paths["status"] = "/status"
    if "class" in raw:
        raw_class = _mapping(raw["class"], "/class")
        fields["class_code"] = FHIRCoding(
            system=_get_string(raw_class, "system", "/class"),
            code=_get_string(raw_class, "code", "/class"),
            display=_get_string(raw_class, "display", "/class"),
        )
        paths["class_code"] = "/class"
    types = _codeable_list(raw, "type", "")
    if types:
        fields["types"] = types
        paths["types"] = "/type"
    subject = _reference(raw, "subject", "")
    if subject is not None:
        fields["subject"] = subject
        paths["subject"] = "/subject"
    if "period" in raw:
        fields["period"] = _period(raw["period"], "/period")
        paths["period"] = "/period"
    reason_codes = _codeable_list(raw, "reasonCode", "")
    if reason_codes:
        fields["reason_codes"] = reason_codes
        paths["reason_codes"] = "/reasonCode"
    return FHIREncounter(
        source=source, fields=FHIREncounterFields(**fields), field_provenance=_provenance(source, paths)
    )


def _condition(raw: Mapping[str, Any], source: FHIRResourceSource) -> FHIRCondition:
    fields: dict[str, Any] = {}
    paths: dict[str, str] = {}
    for key, field_name in (("clinicalStatus", "clinical_status"), ("verificationStatus", "verification_status"), ("code", "code")):
        if key in raw:
            fields[field_name] = _codeable(raw[key], f"/{key}")
            paths[field_name] = f"/{key}"
    for key, field_name in (("category", "category"), ("bodySite", "body_sites")):
        values = _codeable_list(raw, key, "")
        if values:
            fields[field_name] = values
            paths[field_name] = f"/{key}"
    for key, field_name in (("subject", "subject"), ("encounter", "encounter")):
        reference = _reference(raw, key, "")
        if reference is not None:
            fields[field_name] = reference
            paths[field_name] = f"/{key}"
    for key, field_name in (("onsetDateTime", "onset"), ("recordedDate", "recorded_date")):
        if key in raw:
            value = _parse_datetime(raw[key], f"/{key}", date_allowed=True)
            fields[field_name] = value.isoformat() if isinstance(value, (date, datetime)) else value
            paths[field_name] = f"/{key}"
    return FHIRCondition(source=source, fields=FHIRConditionFields(**fields), field_provenance=_provenance(source, paths))


def _quantity(value: Any, path: str) -> FHIRQuantity:
    obj = _mapping(value, path)
    number = obj.get("value")
    if number is not None and (
        isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number)
    ):
        raise _invalid("invalid_field", f"{path}/value must be numeric")
    return FHIRQuantity(
        value=float(number) if number is not None else None,
        unit=_get_string(obj, "unit", path),
        system=_get_string(obj, "system", path),
        code=_get_string(obj, "code", path),
    )


def _observation(raw: Mapping[str, Any], source: FHIRResourceSource) -> FHIRObservation:
    fields: dict[str, Any] = {}
    paths: dict[str, str] = {}
    status = _get_string(raw, "status", "")
    if status is not None:
        fields["status"] = status
        paths["status"] = "/status"
    for key in ("category",):
        values = _codeable_list(raw, key, "")
        if values:
            fields[key] = values
            paths[key] = f"/{key}"
    if "code" in raw:
        fields["code"] = _codeable(raw["code"], "/code")
        paths["code"] = "/code"
    for key in ("subject", "encounter"):
        reference = _reference(raw, key, "")
        if reference is not None:
            fields[key] = reference
            paths[key] = f"/{key}"
    if "effectiveDateTime" in raw:
        effective = _parse_datetime(raw["effectiveDateTime"], "/effectiveDateTime", date_allowed=True)
        fields["effective"] = effective.isoformat() if isinstance(effective, (date, datetime)) else effective
        paths["effective"] = "/effectiveDateTime"
    if "effectivePeriod" in raw:
        if "effectiveDateTime" in raw:
            raise _invalid("invalid_field", "effectiveDateTime and effectivePeriod are mutually exclusive")
        fields["effective"] = _period(raw["effectivePeriod"], "/effectivePeriod")
        paths["effective"] = "/effectivePeriod"
    if "issued" in raw:
        issued = _parse_datetime(raw["issued"], "/issued")
        fields["issued"] = issued
        paths["issued"] = "/issued"

    value_keys = (
        ("valueQuantity", "value_quantity"),
        ("valueCodeableConcept", "value_codeable_concept"),
        ("valueString", "value_string"),
        ("valueBoolean", "value_boolean"),
        ("valueInteger", "value_integer"),
    )
    present_values = [(key, field_name) for key, field_name in value_keys if key in raw]
    if len(present_values) > 1:
        raise _invalid("invalid_field", "Observation may contain only one supported value[x] field")
    for key, field_name in present_values:
        value = raw[key]
        if key == "valueQuantity":
            fields[field_name] = _quantity(value, f"/{key}")
        elif key == "valueCodeableConcept":
            fields[field_name] = _codeable(value, f"/{key}")
        elif key == "valueString":
            fields[field_name] = _string(value, f"/{key}", optional=False)
        elif key == "valueBoolean":
            if not isinstance(value, bool):
                raise _invalid("invalid_field", "/valueBoolean must be boolean")
            fields[field_name] = value
        else:
            if isinstance(value, bool) or not isinstance(value, int):
                raise _invalid("invalid_field", "/valueInteger must be an integer")
            fields[field_name] = value
        paths[field_name] = f"/{key}"
    interpretation = _codeable_list(raw, "interpretation", "")
    if interpretation:
        fields["interpretation"] = interpretation
        paths["interpretation"] = "/interpretation"
    return FHIRObservation(
        source=source, fields=FHIRObservationFields(**fields), field_provenance=_provenance(source, paths)
    )


def _normalize(raw: Any) -> FHIRNormalizedResource:
    if not isinstance(raw, Mapping):
        raise _invalid("invalid_record", "NDJSON record must be a JSON object")
    resource_type = raw.get("resourceType")
    if not isinstance(resource_type, str) or not resource_type:
        raise _invalid("missing_resource_type", "resourceType must be a non-empty string")
    if resource_type not in _SUPPORTED_TYPES:
        raise _invalid("unsupported_resource_type", "resourceType is outside the supported subset")
    source = _source(raw, resource_type)
    if resource_type == "Patient":
        return _patient(raw, source)
    if resource_type == "Encounter":
        return _encounter(raw, source)
    if resource_type == "Condition":
        return _condition(raw, source)
    return _observation(raw, source)


def _normalized_fields(resource: FHIRNormalizedResource) -> dict[str, Any]:
    fields = resource.fields.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    if isinstance(resource, FHIRPatient):
        fields.pop("profile", None)
    return fields


def _precedence(resource: FHIRNormalizedResource) -> tuple[str, str, str]:
    last_updated = resource.source.last_updated
    timestamp = last_updated.isoformat() if last_updated is not None else ""
    return timestamp, resource.source.version_id or "", resource.content_fingerprint


def _conflict(
    resource_key: str,
    variants: Mapping[str, FHIRNormalizedResource],
    winner: FHIRNormalizedResource,
) -> FHIRResourceConflict:
    versions = sorted(
        variants.values(),
        key=lambda item: (
            item.source.version_id or "",
            item.source.last_updated.isoformat() if item.source.last_updated else "",
            item.content_fingerprint,
        ),
    )
    field_maps = [_normalized_fields(item) for item in versions]
    field_names = set().union(*(fields.keys() for fields in field_maps))
    field_values: dict[str, set[str]] = {name: set() for name in field_names}
    for fields in field_maps:
        for name in field_names:
            value = fields.get(name, "<missing>")
            field_values[name].add(
                json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
    differing = tuple(sorted(name for name, values in field_values.items() if len(values) > 1))
    fingerprints = sorted(variants)
    digest_input = "\x1f".join((resource_key, *fingerprints)).encode()
    conflict_id = hashlib.sha256(digest_input).hexdigest()[:20]
    return FHIRResourceConflict(
        resource_key=resource_key,
        resource_type=winner.source.resource_type,
        resource_id=winner.source.resource_id,
        versions=tuple(
            FHIRConflictVersion(
                version_id=item.source.version_id,
                last_updated=item.source.last_updated,
                content_fingerprint=item.content_fingerprint,
            )
            for item in versions
        ),
        differing_fields=differing,
        winner_version_id=winner.source.version_id,
        winner_last_updated=winner.source.last_updated,
        conflict_id=conflict_id,
    )


def _remember_version(
    versions: dict[str, FHIRNormalizedResource], candidate: FHIRNormalizedResource
) -> None:
    fingerprint = candidate.content_fingerprint
    existing = versions.get(fingerprint)
    if existing is None or _precedence(candidate) > _precedence(existing):
        versions[fingerprint] = candidate


def _process_record(
    raw_line: bytes,
    line_number: int,
    counters: _Counters,
    resources: dict[str, FHIRNormalizedResource],
) -> None:
    if not raw_line.strip():
        return
    record_index = counters.records_read
    counters.records_read += 1
    try:
        text = raw_line.decode("utf-8")
    except UnicodeDecodeError:
        counters.diagnostics.append(FHIRDiagnostic(
            code="invalid_encoding", record_index=record_index, line_number=line_number,
            message="Record is not valid UTF-8",
        ))
        return
    try:
        raw = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_nonfinite)
    except (json.JSONDecodeError, RecursionError, ValueError):
        counters.diagnostics.append(FHIRDiagnostic(
            code="malformed_json", record_index=record_index, line_number=line_number,
            message="Record is not valid JSON",
        ))
        return
    try:
        candidate = _normalize(raw)
    except _InvalidFHIRRecord as exc:
        counters.diagnostics.append(FHIRDiagnostic(
            code=exc.code, record_index=record_index, line_number=line_number, message=str(exc),
        ))
        return
    except ValidationError:
        counters.diagnostics.append(FHIRDiagnostic(
            code="invalid_field", record_index=record_index, line_number=line_number,
            message="Record fields do not match the supported FHIR subset",
        ))
        return
    key = candidate.key
    previous = resources.get(key)
    variants = counters.versions.setdefault(key, {})
    if previous is not None:
        _remember_version(variants, previous)
    _remember_version(variants, candidate)
    if previous is None:
        resources[key] = candidate
        counters.inserted += 1
        return
    winner = candidate if _precedence(candidate) > _precedence(previous) else previous
    if winner is not previous:
        resources[key] = winner
        counters.updated += 1
    else:
        counters.unchanged += 1


def ingest_ndjson(
    source: str | os.PathLike[str] | BinaryIO,
    *,
    limits: FHIRIngestionLimits | None = None,
    existing_resources: Mapping[str, FHIRNormalizedResource] | None = None,
) -> FHIRIngestionResult:
    """Stream NDJSON resources, normalize supported types, and upsert by resource type and ID."""
    bounds = limits or FHIRIngestionLimits()
    resources: dict[str, FHIRNormalizedResource] = {}
    for key, resource in (existing_resources or {}).items():
        if not isinstance(resource, FHIRNormalizedBase) or key != resource.key:
            raise ValueError("existing FHIR resource store has an invalid resource key")
        resources[key] = resource
    counters = _Counters()
    owns_source = isinstance(source, (str, os.PathLike))
    stack = ExitStack()
    try:
        stream = stack.enter_context(_open_source(source)) if owns_source else source
        buffer = bytearray()
        record_too_large = False
        record_nonblank = False
        line_number = 1
        bytes_read = 0
        byte_limit_hit = False
        stop_for_record_limit = False
        while True:
            allowance = bounds.max_bytes - bytes_read
            read_size = min(_CHUNK_BYTES, allowance + 1)
            chunk = stream.read(read_size)  # type: ignore[union-attr]
            if not chunk:
                break
            if isinstance(chunk, str):
                chunk = chunk.encode("utf-8")
            overflow = len(chunk) > allowance
            if overflow:
                chunk = chunk[:allowance]
            bytes_read += len(chunk)
            start = 0
            while start < len(chunk):
                newline = chunk.find(b"\n", start)
                complete = newline >= 0
                end = newline if complete else len(chunk)
                part = chunk[start:end]
                if part.strip():
                    record_nonblank = True
                if not record_too_large:
                    content_length = len(buffer) + len(part)
                    if content_length > bounds.max_record_bytes + 1:
                        record_too_large = True
                        buffer.clear()
                    else:
                        buffer.extend(part)
                if complete:
                    raw_line = bytes(buffer).removesuffix(b"\r")
                    if not record_too_large and len(raw_line) > bounds.max_record_bytes:
                        record_too_large = True
                    if record_too_large:
                        if record_nonblank:
                            if counters.records_read >= bounds.max_records:
                                counters.diagnostics.append(FHIRDiagnostic(
                                    code="record_limit", line_number=line_number,
                                    message="Input exceeds configured record limit",
                                ))
                                stop_for_record_limit = True
                                break
                            record_index = counters.records_read
                            counters.records_read += 1
                            counters.diagnostics.append(FHIRDiagnostic(
                                code="record_too_large", record_index=record_index, line_number=line_number,
                                message="Record exceeds configured byte limit",
                            ))
                    else:
                        if raw_line.strip() and counters.records_read >= bounds.max_records:
                            counters.diagnostics.append(FHIRDiagnostic(
                                code="record_limit", line_number=line_number,
                                message="Input exceeds configured record limit",
                            ))
                            stop_for_record_limit = True
                            break
                        _process_record(raw_line, line_number, counters, resources)
                    line_number += 1
                    buffer.clear()
                    record_too_large = False
                    record_nonblank = False
                start = end + 1 if complete else len(chunk)
            if stop_for_record_limit:
                break
            if overflow:
                byte_limit_hit = True
                break
            if bytes_read == bounds.max_bytes:
                extra = stream.read(1)  # type: ignore[union-attr]
                if extra:
                    byte_limit_hit = True
                break
        if not stop_for_record_limit and buffer and not byte_limit_hit:
            raw_line = bytes(buffer).removesuffix(b"\r")
            if not record_too_large and len(raw_line) > bounds.max_record_bytes:
                record_too_large = True
            if record_too_large:
                if record_nonblank:
                    if counters.records_read >= bounds.max_records:
                        counters.diagnostics.append(FHIRDiagnostic(
                            code="record_limit", line_number=line_number,
                            message="Input exceeds configured record limit",
                        ))
                    else:
                        record_index = counters.records_read
                        counters.records_read += 1
                        counters.diagnostics.append(FHIRDiagnostic(
                            code="record_too_large", record_index=record_index, line_number=line_number,
                            message="Record exceeds configured byte limit",
                        ))
            elif raw_line.strip() and counters.records_read >= bounds.max_records:
                counters.diagnostics.append(FHIRDiagnostic(
                    code="record_limit", line_number=line_number,
                    message="Input exceeds configured record limit",
                ))
            else:
                _process_record(raw_line, line_number, counters, resources)
        if byte_limit_hit:
            counters.diagnostics.append(FHIRDiagnostic(
                code="byte_limit", line_number=line_number,
                message="Input exceeds configured byte limit",
            ))
        conflicts = tuple(
            _conflict(key, versions, resources[key])
            for key, versions in sorted(counters.versions.items())
            if len(versions) > 1
        )
        return FHIRIngestionResult(
            resources=dict(sorted(resources.items())),
            diagnostics=tuple(counters.diagnostics),
            conflicts=conflicts,
            records_read=counters.records_read,
            bytes_read=bytes_read,
            inserted=counters.inserted,
            updated=counters.updated,
            unchanged=counters.unchanged,
        )
    except OSError as exc:
        raise ValueError(f"cannot read FHIR NDJSON input: {exc}") from exc
    finally:
        stack.close()


def load_resource_store(path: str | os.PathLike[str]) -> dict[str, FHIRNormalizedResource]:
    """Load a JSON resource store previously written by :func:`save_resource_store`."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read FHIR resource store: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError("FHIR resource store is not valid JSON") from exc
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        raise ValueError("unsupported FHIR resource store format")
    raw_resources = document.get("resources")
    if not isinstance(raw_resources, list):
        raise TypeError("FHIR resource store resources must be an array")
    resources: dict[str, FHIRNormalizedResource] = {}
    models: dict[str, type[FHIRNormalizedResource]] = {
        "Patient": FHIRPatient,
        "Encounter": FHIREncounter,
        "Condition": FHIRCondition,
        "Observation": FHIRObservation,
    }
    for raw in raw_resources:
        if not isinstance(raw, dict) or not isinstance(raw.get("source"), dict):
            raise TypeError("FHIR resource store contains a malformed resource")
        resource_type = raw["source"].get("resource_type")
        model = models.get(resource_type)
        if model is None:
            raise ValueError("FHIR resource store contains an unsupported resource type")
        try:
            resource = model.model_validate(raw)
        except ValidationError as exc:
            raise ValueError("FHIR resource store contains an invalid resource") from exc
        if resource.key in resources:
            raise ValueError(f"FHIR resource store contains duplicate key {resource.key}")
        resources[resource.key] = resource
    return dict(sorted(resources.items()))


def save_resource_store(path: str | os.PathLike[str], resources: Mapping[str, FHIRNormalizedResource]) -> None:
    """Atomically persist normalized resources as deterministic JSON."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": 1,
        "resources": [resources[key].model_dump(mode="json") for key in sorted(resources)],
    }
    rendered = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=destination.parent,
            prefix=f".{destination.name}.", suffix=".tmp", delete=False,
        ) as temporary:
            temporary_path = temporary.name
            temporary.write(rendered)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, destination)
    finally:
        if temporary_path is not None and os.path.exists(temporary_path):
            os.unlink(temporary_path)
