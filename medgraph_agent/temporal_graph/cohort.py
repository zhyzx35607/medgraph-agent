"""Bounded, provenance-preserving cohort queries over temporal graph assertions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from medgraph_agent.temporal_graph.core import Assertion, TemporalGraph, parse_date

FactKind = Literal["diagnosis", "medication", "procedure"]
Relationship = Literal["before", "after", "within_days"]


@dataclass(frozen=True, slots=True)
class Criterion:
    kind: FactKind
    code: str
    within_days: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in {"diagnosis", "medication", "procedure"}:
            raise ValueError("kind must be diagnosis, medication, or procedure")
        if not self.code or self.code.strip() != self.code:
            raise ValueError("code must be a non-empty trimmed string")
        if self.within_days is not None and (type(self.within_days) is not int or self.within_days < 0):
            raise ValueError("within_days must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class TemporalRelationship:
    first: int
    second: int
    relationship: Relationship
    days: int | None = None

    def __post_init__(self) -> None:
        if type(self.first) is not int or type(self.second) is not int or self.first == self.second:
            raise ValueError("relationship indices must be distinct integers")
        if self.relationship not in {"before", "after", "within_days"}:
            raise ValueError("relationship must be before, after, or within_days")
        if self.relationship == "within_days":
            if type(self.days) is not int or self.days < 0:
                raise ValueError("within_days relationship requires non-negative days")
        elif self.days is not None:
            raise ValueError("days is only valid for within_days relationship")


@dataclass(frozen=True, slots=True)
class CohortCriteria:
    criteria: tuple[Criterion, ...]
    lookback_days: int
    relationships: tuple[TemporalRelationship, ...] = ()
    max_patients: int = 10000
    max_facts_per_patient: int = 1000

    def __post_init__(self) -> None:
        if not self.criteria:
            raise ValueError("at least one criterion is required")
        if type(self.lookback_days) is not int or self.lookback_days < 0:
            raise ValueError("lookback_days must be a non-negative integer")
        if type(self.max_patients) is not int or not 1 <= self.max_patients <= 100000:
            raise ValueError("max_patients must be between 1 and 100000")
        if type(self.max_facts_per_patient) is not int or not 1 <= self.max_facts_per_patient <= 100000:
            raise ValueError("max_facts_per_patient must be between 1 and 100000")
        for link in self.relationships:
            if not (0 <= link.first < len(self.criteria) and 0 <= link.second < len(self.criteria)):
                raise ValueError("relationship index is outside criteria")


@dataclass(frozen=True, slots=True)
class FactEvidence:
    assertion_id: str
    kind: str
    code: str
    event_date: str
    source_id: str
    source_type: str


@dataclass(frozen=True, slots=True)
class PatientMatch:
    patient_id: str
    status: Literal["matched", "unmatched", "indeterminate"]
    evidence_complete: bool
    evidence: tuple[FactEvidence, ...]
    unmet_criteria: tuple[int, ...]
    reason: str | None = None


def _fact_kind(assertion: Assertion) -> str | None:
    predicate = assertion.relation.predicate.lower()
    return predicate if predicate in {"diagnosis", "medication", "procedure"} else None


def evaluate_cohort(graph: TemporalGraph, criteria: CohortCriteria, as_of: str | date,
                    known_at: str, complete_through: str | date | None = None) -> list[PatientMatch]:
    """Evaluate all patient entities with bounded fact examination and an inclusive lookback start."""
    end = parse_date(as_of)
    start = end - timedelta(days=criteria.lookback_days)
    complete = parse_date(complete_through) if complete_through is not None else None
    known = graph.snapshot(end, known_at)
    patients = sorted(entity.entity_id for entity in graph.entities if entity.entity_type == "patient")
    if len(patients) > criteria.max_patients:
        raise ValueError("patient traversal exceeds max_patients")

    # Transaction-time filtering is delegated to the graph snapshot. Event-time candidates
    # are then selected from the immutable assertion store and bounded per patient.
    snapshot_ids = {assertion.assertion_id for assertion in known.assertions}
    output: list[PatientMatch] = []
    for patient_id in patients:
        facts = [a for a in graph.assertions if a.assertion_id in snapshot_ids
                 and a.relation.subject_id == patient_id and _fact_kind(a) is not None
                 and a.valid_time.start <= end and (a.valid_time.end is None or a.valid_time.end > start)]
        facts.sort(key=lambda a: (a.valid_time.start, a.assertion_id))
        if len(facts) > criteria.max_facts_per_patient:
            output.append(PatientMatch(patient_id, "indeterminate", False, (),
                                       tuple(range(len(criteria.criteria))), "fact traversal limit exceeded"))
            continue
        indexed: list[list[Assertion]] = []
        evidence: dict[str, FactEvidence] = {}
        for criterion in criteria.criteria:
            found = [a for a in facts if _fact_kind(a) == criterion.kind
                     and a.relation.object_id == criterion.code
                     and start <= a.valid_time.start <= end
                     and (criterion.within_days is None
                          or a.valid_time.start >= end - timedelta(days=criterion.within_days))]
            indexed.append(found)
            for item in found:
                evidence[item.assertion_id] = FactEvidence(
                    item.assertion_id, criterion.kind, criterion.code,
                    item.valid_time.start.isoformat(), item.provenance.source_id, item.provenance.source_type)
        unmet = [i for i, matches in enumerate(indexed) if not matches]
        for link in criteria.relationships:
            first_matches, second_matches = indexed[link.first], indexed[link.second]
            if not first_matches or not second_matches:
                continue
            qualifying_pair = next((
                (first, second)
                for first in first_matches
                for second in second_matches
                if ((first.valid_time.start > second.valid_time.start
                     if link.relationship == "after" else
                     first.valid_time.start < second.valid_time.start
                     if link.relationship == "before" else
                     abs((second.valid_time.start - first.valid_time.start).days) <= link.days))
            ), None)
            if qualifying_pair is None:
                unmet.append(link.second)
            else:
                for item in qualifying_pair:
                    evidence[item.assertion_id] = FactEvidence(
                        item.assertion_id, _fact_kind(item) or "", item.relation.object_id or "",
                        item.valid_time.start.isoformat(), item.provenance.source_id, item.provenance.source_type)
        unmet_tuple = tuple(sorted(set(unmet)))
        incomplete = complete is None or complete < end
        status = "matched" if not unmet_tuple else "indeterminate" if incomplete else "unmatched"
        output.append(PatientMatch(patient_id, status, not incomplete, tuple(evidence.values()), unmet_tuple,
                                   "source coverage does not reach as_of" if incomplete else None))
    return output


def parse_cohort_criteria(payload: dict) -> CohortCriteria:
    """Strict JSON payload parser used by the API and CLI."""
    if not isinstance(payload, dict) or set(payload) - {
        "criteria", "lookback_days", "relationships", "max_patients", "max_facts_per_patient"
    }:
        raise ValueError("invalid cohort criteria fields")
    rows = payload.get("criteria")
    if not isinstance(rows, list):
        raise TypeError("criteria must be a list")
    criteria = []
    for row in rows:
        if not isinstance(row, dict) or set(row) - {"kind", "code", "within_days"}:
            raise ValueError("invalid criterion fields")
        criteria.append(Criterion(**row))
    relations = []
    for row in payload.get("relationships", []):
        if not isinstance(row, dict) or set(row) - {"first", "second", "relationship", "days"}:
            raise ValueError("invalid temporal relationship fields")
        relations.append(TemporalRelationship(**row))
    return CohortCriteria(tuple(criteria), payload.get("lookback_days"), tuple(relations),
                          payload.get("max_patients", 10000), payload.get("max_facts_per_patient", 1000))
