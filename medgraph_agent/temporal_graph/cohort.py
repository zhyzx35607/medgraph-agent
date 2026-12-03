"""Bounded, provenance-preserving temporal cohort queries over a TemporalGraph.

Clinical events use the date at ``Assertion.valid_time.start``. A lookback of
``N`` days includes both endpoints: ``[as_of - N days, as_of]``. Patient chart
coverage is declared in ``Entity.attributes['evidence_coverage']`` as a list of
half-open ISO-date intervals (``{"start": "...", "end": "..."}``); all
dates through ``as_of`` must be covered before absence can establish a negative.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

from medgraph_agent.temporal_graph.core import Assertion, TemporalGraph, parse_date, parse_instant

CriterionKind = Literal["diagnosis", "medication", "procedure"]
CriterionPolarity = Literal["present", "absent"]
TemporalOperator = Literal["before", "after", "within_days"]
CriterionState = Literal["satisfied", "unmet", "unknown"]
PatientStatus = Literal["matched", "negative", "insufficient"]

_DEFAULT_PREDICATES: dict[str, str] = {
    "diagnosis": "has_diagnosis",
    "medication": "takes_medication",
    "procedure": "had_procedure",
}
_MAX_LOOKBACK_DAYS = 36_500
_MAX_DEPTH = 16
_MAX_FACTS = 100_000


def _nonempty(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _strict_int(value: Any, name: str, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer")
    if value < minimum or (maximum is not None and value > maximum):
        bound = f"between {minimum} and {maximum}" if maximum is not None else f"at least {minimum}"
        raise ValueError(f"{name} must be {bound}")
    return value


def _mapping(value: Any, name: str, allowed: set[str], required: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{name} must be an object")
    keys = set(value)
    unexpected = sorted(keys - allowed)
    missing = sorted(required - keys)
    if unexpected:
        raise ValueError(f"{name} contains unknown field(s): {', '.join(unexpected)}")
    if missing:
        raise ValueError(f"{name} is missing required field(s): {', '.join(missing)}")
    return value


@dataclass(frozen=True, slots=True)
class ClinicalCriterion:
    """One exact-code clinical event criterion.

    ``code`` matches a relation's object entity ID, string value, or ``code``/
    ``id`` field in a mapping value. The default predicate depends on ``kind``.
    """

    criterion_id: str
    kind: CriterionKind
    code: str
    predicate: str | None = None
    polarity: CriterionPolarity = "present"
    within_days: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "criterion_id", _nonempty(self.criterion_id, "criterion_id"))
        if self.kind not in _DEFAULT_PREDICATES:
            raise ValueError("kind must be 'diagnosis', 'medication', or 'procedure'")
        object.__setattr__(self, "code", _nonempty(self.code, "code"))
        object.__setattr__(self, "predicate", _nonempty(
            self.predicate if self.predicate is not None else _DEFAULT_PREDICATES[self.kind], "predicate"
        ))
        if self.polarity not in {"present", "absent"}:
            raise ValueError("polarity must be 'present' or 'absent'")
        if self.within_days is not None:
            _strict_int(self.within_days, "within_days", 0, _MAX_LOOKBACK_DAYS)

    @classmethod
    def from_dict(cls, value: Any) -> ClinicalCriterion:
        fields = {"criterion_id", "kind", "code", "predicate", "polarity", "within_days"}
        data = _mapping(value, "criterion", fields, {"criterion_id", "kind", "code"})
        return cls(**data)


@dataclass(frozen=True, slots=True)
class TemporalRelationship:
    """An ordered or bounded-day relationship between two clinical criteria.

    ``within_days`` means the first event is on/before the second and the
    inclusive day difference is within ``min_days`` and ``max_days``.
    ``before`` and ``after`` are strict ordering comparisons.
    """

    relationship_id: str
    first_criterion_id: str
    operator: TemporalOperator
    second_criterion_id: str
    min_days: int = 0
    max_days: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "relationship_id", _nonempty(self.relationship_id, "relationship_id"))
        object.__setattr__(self, "first_criterion_id", _nonempty(
            self.first_criterion_id, "first_criterion_id"
        ))
        object.__setattr__(self, "second_criterion_id", _nonempty(
            self.second_criterion_id, "second_criterion_id"
        ))
        if self.first_criterion_id == self.second_criterion_id:
            raise ValueError("a temporal relationship must reference two different criteria")
        if self.operator not in {"before", "after", "within_days"}:
            raise ValueError("operator must be 'before', 'after', or 'within_days'")
        _strict_int(self.min_days, "min_days", 0, _MAX_LOOKBACK_DAYS)
        if self.max_days is not None:
            _strict_int(self.max_days, "max_days", 0, _MAX_LOOKBACK_DAYS)
            if self.max_days < self.min_days:
                raise ValueError("max_days must be greater than or equal to min_days")
        if self.operator != "within_days" and (self.min_days != 0 or self.max_days is not None):
            raise ValueError("min_days and max_days apply only to within_days relationships")
        if self.operator == "within_days" and self.max_days is None:
            raise ValueError("within_days relationships require max_days")

    @classmethod
    def from_dict(cls, value: Any) -> TemporalRelationship:
        fields = {
            "relationship_id", "first_criterion_id", "operator", "second_criterion_id",
            "min_days", "max_days",
        }
        data = _mapping(value, "temporal relationship", fields,
                        {"relationship_id", "first_criterion_id", "operator", "second_criterion_id"})
        return cls(**data)


@dataclass(frozen=True, slots=True)
class CohortQuery:
    """Validated query definition with reproducible valid-time and known-time bounds."""

    as_of: date | str
    known_at: datetime | str
    lookback_days: int
    criteria: tuple[ClinicalCriterion, ...] | list[ClinicalCriterion]
    temporal_relationships: tuple[TemporalRelationship, ...] | list[TemporalRelationship] = ()
    max_depth: int = 2
    max_facts: int = 1_000

    def __post_init__(self) -> None:
        object.__setattr__(self, "as_of", parse_date(self.as_of))
        object.__setattr__(self, "known_at", parse_instant(self.known_at))
        if self.as_of == date.max:
            raise ValueError("as_of must be earlier than 9999-12-31")
        _strict_int(self.lookback_days, "lookback_days", 0, _MAX_LOOKBACK_DAYS)
        _strict_int(self.max_depth, "max_depth", 0, _MAX_DEPTH)
        _strict_int(self.max_facts, "max_facts", 1, _MAX_FACTS)
        criteria = tuple(self.criteria)
        relationships = tuple(self.temporal_relationships)
        if not criteria:
            raise ValueError("criteria must contain at least one clinical criterion")
        if any(not isinstance(item, ClinicalCriterion) for item in criteria):
            raise TypeError("criteria must contain ClinicalCriterion objects")
        if any(not isinstance(item, TemporalRelationship) for item in relationships):
            raise TypeError("temporal_relationships must contain TemporalRelationship objects")
        criterion_ids = [item.criterion_id for item in criteria]
        if len(criterion_ids) != len(set(criterion_ids)):
            raise ValueError("criterion_id values must be unique")
        relationship_ids = [item.relationship_id for item in relationships]
        if len(relationship_ids) != len(set(relationship_ids)):
            raise ValueError("relationship_id values must be unique")
        if set(criterion_ids) & set(relationship_ids):
            raise ValueError("criterion_id and relationship_id values must not overlap")
        known_ids = set(criterion_ids)
        criterion_by_id = {item.criterion_id: item for item in criteria}
        for relationship in relationships:
            if relationship.first_criterion_id not in known_ids:
                raise ValueError(f"unknown criterion {relationship.first_criterion_id!r} in temporal relationship")
            if relationship.second_criterion_id not in known_ids:
                raise ValueError(f"unknown criterion {relationship.second_criterion_id!r} in temporal relationship")
            if (criterion_by_id[relationship.first_criterion_id].polarity != "present"
                    or criterion_by_id[relationship.second_criterion_id].polarity != "present"):
                raise ValueError("temporal relationships can reference only present-polarity criteria")
        object.__setattr__(self, "criteria", criteria)
        object.__setattr__(self, "temporal_relationships", relationships)

    @property
    def window_start(self) -> date:
        return self.as_of - timedelta(days=self.lookback_days)

    @classmethod
    def from_dict(cls, value: Any) -> CohortQuery:
        fields = {
            "as_of", "known_at", "lookback_days", "criteria", "temporal_relationships",
            "max_depth", "max_facts",
        }
        data = _mapping(value, "cohort query", fields, {"as_of", "known_at", "lookback_days", "criteria"})
        if not isinstance(data["criteria"], list):
            raise TypeError("criteria must be an array")
        relationships = data.get("temporal_relationships", [])
        if not isinstance(relationships, list):
            raise TypeError("temporal_relationships must be an array")
        normalized = dict(data)
        normalized["criteria"] = [ClinicalCriterion.from_dict(item) for item in data["criteria"]]
        normalized["temporal_relationships"] = [
            TemporalRelationship.from_dict(item) for item in relationships
        ]
        return cls(**normalized)


@dataclass(frozen=True, slots=True)
class _Evidence:
    assertion_id: str
    event_time: date
    source_id: str
    source_type: str
    recorded_at: datetime
    path_assertion_ids: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "assertion_id": self.assertion_id,
            "event_time": self.event_time.isoformat(),
            "source_id": self.source_id,
            "source_type": self.source_type,
            "recorded_at": self.recorded_at.isoformat(),
            "path_assertion_ids": list(self.path_assertion_ids),
        }


@dataclass(frozen=True, slots=True)
class PatientCohortResult:
    patient_id: str
    status: PatientStatus
    evidence_completeness: Literal["complete", "incomplete"]
    facts_examined: int
    traversal_truncated: bool
    criteria: tuple[dict[str, Any], ...]
    temporal_relationships: tuple[dict[str, Any], ...]
    unmet_criteria: tuple[str, ...]
    unresolved_criteria: tuple[str, ...]
    unmet_temporal_relationships: tuple[str, ...]
    unresolved_temporal_relationships: tuple[str, ...]
    explanation: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "patient_id": self.patient_id,
            "status": self.status,
            "evidence_completeness": self.evidence_completeness,
            "traversal": {
                "facts_examined": self.facts_examined,
                "truncated": self.traversal_truncated,
            },
            "criteria": list(self.criteria),
            "temporal_relationships": list(self.temporal_relationships),
            "unmet_criteria": list(self.unmet_criteria),
            "unresolved_criteria": list(self.unresolved_criteria),
            "unmet_temporal_relationships": list(self.unmet_temporal_relationships),
            "unresolved_temporal_relationships": list(self.unresolved_temporal_relationships),
            "explanation": self.explanation,
        }


@dataclass(frozen=True, slots=True)
class CohortResult:
    as_of: date
    known_at: datetime
    lookback_days: int
    window_start: date
    patients: tuple[PatientCohortResult, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of.isoformat(),
            "known_at": self.known_at.isoformat(),
            "lookback_days": self.lookback_days,
            "window": {"start_inclusive": self.window_start.isoformat(),
                       "end_inclusive": self.as_of.isoformat()},
            "patients": [patient.as_dict() for patient in self.patients],
        }


def _coverage_is_complete(patient: Any, window_start: date, as_of: date) -> bool:
    """Return true only when declared half-open chart coverage has no date gaps."""
    attributes = getattr(patient, "attributes", None)
    entries = attributes.get("evidence_coverage") if isinstance(attributes, dict) else None
    if not isinstance(entries, list) or not entries:
        return False
    intervals: list[tuple[date, date]] = []
    try:
        for entry in entries:
            item = _mapping(entry, "evidence_coverage interval", {"start", "end"}, {"start", "end"})
            start = parse_date(item["start"])
            end = parse_date(item["end"])
            if end <= start:
                return False
            intervals.append((start, end))
    except (TypeError, ValueError):
        return False

    # Coverage is half-open, while the query's event dates include as_of.
    required_end = as_of + timedelta(days=1)
    cursor = window_start
    for start, end in sorted(intervals):
        if end <= cursor:
            continue
        if start > cursor:
            return False
        cursor = max(cursor, end)
        if cursor >= required_end:
            return True
    return False


def _known_active_assertions(graph: TemporalGraph, known_at: datetime) -> tuple[Assertion, ...]:
    """Apply append-only transaction closures at the query's known-time point."""
    closed_at: dict[str, datetime] = {}
    for action, assertion_id, instant in graph.history():
        if action in {"correct", "retract"}:
            closed_at[assertion_id] = instant
    active = []
    for assertion in graph.assertions:
        start = assertion.transaction_time.start
        close = closed_at.get(assertion.assertion_id)
        if start <= known_at and (close is None or known_at < close):
            active.append(assertion)
    return tuple(active)


def _criterion_code_matches(assertion: Assertion, criterion: ClinicalCriterion) -> bool:
    relation = assertion.relation
    if relation.predicate != criterion.predicate:
        return False
    candidates: list[Any] = [relation.object_id]
    value = relation.value
    candidates.append(value)
    if isinstance(value, dict):
        candidates.extend((value.get("code"), value.get("id")))
    return criterion.code in candidates


def _find_pair(left: list[_Evidence], right: list[_Evidence], relation: TemporalRelationship
               ) -> tuple[_Evidence, _Evidence] | None:
    """Find one deterministic proof pair in O(n log n), rather than a Cartesian scan."""
    from bisect import bisect_left, bisect_right

    left_sorted = sorted(left, key=lambda item: (item.event_time, item.assertion_id))
    right_sorted = sorted(right, key=lambda item: (item.event_time, item.assertion_id))
    right_dates = [item.event_time for item in right_sorted]
    for first in left_sorted:
        if relation.operator == "before":
            position = bisect_right(right_dates, first.event_time)
            if position < len(right_sorted):
                return first, right_sorted[position]
        elif relation.operator == "after":
            position = bisect_left(right_dates, first.event_time) - 1
            if position >= 0:
                return first, right_sorted[position]
        else:
            low = first.event_time + timedelta(days=relation.min_days)
            high = first.event_time + timedelta(days=relation.max_days or 0)
            position = bisect_left(right_dates, low)
            if position < len(right_sorted) and right_dates[position] <= high:
                return first, right_sorted[position]
    return None


def _relationship_output(relation: TemporalRelationship, state: CriterionState,
                         pair: tuple[_Evidence, _Evidence] | None) -> dict[str, Any]:
    proof = []
    if pair is not None:
        proof.append({
            "first_assertion_id": pair[0].assertion_id,
            "first_event_time": pair[0].event_time.isoformat(),
            "second_assertion_id": pair[1].assertion_id,
            "second_event_time": pair[1].event_time.isoformat(),
        })
    return {
        "relationship_id": relation.relationship_id,
        "first_criterion_id": relation.first_criterion_id,
        "operator": relation.operator,
        "second_criterion_id": relation.second_criterion_id,
        "min_days": relation.min_days if relation.operator == "within_days" else None,
        "max_days": relation.max_days,
        "state": state,
        "evidence": proof,
    }


def execute_cohort_query(graph: TemporalGraph, query: CohortQuery,
                         patient_ids: list[str] | tuple[str, ...] | None = None) -> CohortResult:
    """Evaluate a validated query for graph patients and retain proof provenance.

    ``max_depth`` counts object-relation hops from a patient to the subject of a
    candidate clinical fact; direct patient facts therefore work at depth zero.
    ``max_facts`` caps the number of outgoing assertions examined per patient.
    """
    if not isinstance(graph, TemporalGraph):
        raise TypeError("graph must be a TemporalGraph")
    if not isinstance(query, CohortQuery):
        raise TypeError("query must be a CohortQuery")
    if patient_ids is None:
        selected_ids = sorted(entity.entity_id for entity in graph.entities
                              if entity.entity_type == "patient")
    else:
        if not isinstance(patient_ids, (list, tuple)):
            raise TypeError("patient_ids must be a list or tuple of patient identifiers")
        selected_ids = [_nonempty(patient_id, "patient_id") for patient_id in patient_ids]
        if len(selected_ids) != len(set(selected_ids)):
            raise ValueError("patient_ids must be unique")
        for patient_id in selected_ids:
            entity = next((item for item in graph.entities if item.entity_id == patient_id), None)
            if entity is None or entity.entity_type != "patient":
                raise ValueError(f"unknown patient entity {patient_id!r}")
        selected_ids.sort()

    known_at = query.known_at
    as_of = query.as_of
    window_start = query.window_start
    active = _known_active_assertions(graph, known_at)
    adjacency: dict[str, list[Assertion]] = defaultdict(list)
    for assertion in active:
        valid_start = assertion.valid_time.start
        valid_end = assertion.valid_time.end
        if not isinstance(valid_start, date) or isinstance(valid_start, datetime) or valid_start > as_of:
            continue
        # Links can begin before lookback and expire during it. Keep any fact
        # whose valid interval overlaps the query window available for traversal;
        # event criteria themselves are still bounded by their start date below.
        if valid_end is None or valid_end > window_start:
            adjacency[assertion.relation.subject_id].append(assertion)
    for facts in adjacency.values():
        facts.sort(key=lambda item: (item.valid_time.start, item.assertion_id))

    patient_results: list[PatientCohortResult] = []
    for patient_id in selected_ids:
        patient_entity = next(entity for entity in graph.entities if entity.entity_id == patient_id)
        coverage_complete = _coverage_is_complete(patient_entity, window_start, as_of)
        evidence_by_criterion: dict[str, list[_Evidence]] = {item.criterion_id: [] for item in query.criteria}
        visited_depth = {patient_id: 0}
        queue: deque[tuple[str, tuple[str, ...]]] = deque([(patient_id, ())])
        facts_examined = 0
        truncated = False

        while queue:
            node_id, path_ids = queue.popleft()
            depth = visited_depth[node_id]
            outgoing = adjacency.get(node_id, [])
            if facts_examined >= query.max_facts and outgoing:
                truncated = True
                break
            for assertion in outgoing:
                if facts_examined >= query.max_facts:
                    truncated = True
                    break
                facts_examined += 1
                event_time = assertion.valid_time.start
                if window_start <= event_time <= as_of:
                    for criterion in query.criteria:
                        if (_criterion_code_matches(assertion, criterion)
                                and (criterion.within_days is None
                                     or event_time >= as_of - timedelta(days=criterion.within_days))):
                            evidence_by_criterion[criterion.criterion_id].append(_Evidence(
                                assertion_id=assertion.assertion_id,
                                event_time=event_time,
                                source_id=assertion.provenance.source_id,
                                source_type=assertion.provenance.source_type,
                                recorded_at=assertion.provenance.recorded_at,
                                path_assertion_ids=path_ids + (assertion.assertion_id,),
                            ))
                if assertion.relation.object_id is not None:
                    target = assertion.relation.object_id
                    if depth < query.max_depth:
                        next_depth = depth + 1
                        if target not in visited_depth or next_depth < visited_depth[target]:
                            visited_depth[target] = next_depth
                            queue.append((target, path_ids + (assertion.assertion_id,)))
                    elif adjacency.get(target):
                        # A non-empty clipped frontier could contain a qualifying fact.
                        truncated = True
            if truncated:
                break

        complete = coverage_complete and not truncated
        states: dict[str, CriterionState] = {}
        criterion_outputs: list[dict[str, Any]] = []
        for criterion in query.criteria:
            evidence = sorted(evidence_by_criterion[criterion.criterion_id],
                              key=lambda item: (item.event_time, item.assertion_id))
            has_evidence = bool(evidence)
            if criterion.polarity == "present":
                state: CriterionState = "satisfied" if has_evidence else ("unmet" if complete else "unknown")
            else:
                state = "unmet" if has_evidence else ("satisfied" if complete else "unknown")
            states[criterion.criterion_id] = state
            criterion_outputs.append({
                "criterion_id": criterion.criterion_id,
                "kind": criterion.kind,
                "code": criterion.code,
                "predicate": criterion.predicate,
                "polarity": criterion.polarity,
                "within_days": criterion.within_days,
                "state": state,
                "evidence": [item.as_dict() for item in evidence],
            })

        relationship_outputs: list[dict[str, Any]] = []
        for relationship in query.temporal_relationships:
            left = evidence_by_criterion[relationship.first_criterion_id]
            right = evidence_by_criterion[relationship.second_criterion_id]
            pair = _find_pair(left, right, relationship)
            if pair is not None:
                state = "satisfied"
            elif left and right and complete:
                state = "unmet"
            else:
                state = "unknown"
            states[relationship.relationship_id] = state
            relationship_outputs.append(_relationship_output(relationship, state, pair))

        unmet_criteria = tuple(item.criterion_id for item in query.criteria
                               if states[item.criterion_id] == "unmet")
        unresolved_criteria = tuple(item.criterion_id for item in query.criteria
                                    if states[item.criterion_id] == "unknown")
        unmet_relationships = tuple(item.relationship_id for item in query.temporal_relationships
                                    if states[item.relationship_id] == "unmet")
        unresolved_relationships = tuple(item.relationship_id for item in query.temporal_relationships
                                         if states[item.relationship_id] == "unknown")
        if unmet_criteria or unmet_relationships:
            status: PatientStatus = "negative"
            explanation = "Available evidence contradicts at least one cohort criterion or temporal relationship."
        elif unresolved_criteria or unresolved_relationships:
            status = "insufficient"
            explanation = "Available evidence cannot establish or rule out all cohort criteria."
        else:
            status = "matched"
            explanation = "All cohort criteria and temporal relationships have supporting evidence."
        patient_results.append(PatientCohortResult(
            patient_id=patient_id,
            status=status,
            evidence_completeness="complete" if complete else "incomplete",
            facts_examined=facts_examined,
            traversal_truncated=truncated,
            criteria=tuple(criterion_outputs),
            temporal_relationships=tuple(relationship_outputs),
            unmet_criteria=unmet_criteria,
            unresolved_criteria=unresolved_criteria,
            unmet_temporal_relationships=unmet_relationships,
            unresolved_temporal_relationships=unresolved_relationships,
            explanation=explanation,
        ))

    return CohortResult(
        as_of=as_of,
        known_at=known_at,
        lookback_days=query.lookback_days,
        window_start=window_start,
        patients=tuple(patient_results),
    )


# Compatibility types preserve the original API exposed by the graph package.
# New query code should use CohortQuery and ClinicalCriterion.
@dataclass(frozen=True, slots=True)
class Criterion:
    kind: CriterionKind
    code: str
    within_days: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in _DEFAULT_PREDICATES:
            raise ValueError("kind must be diagnosis, medication, or procedure")
        object.__setattr__(self, "code", _nonempty(self.code, "code"))
        if self.within_days is not None:
            _strict_int(self.within_days, "within_days", 0, _MAX_LOOKBACK_DAYS)


@dataclass(frozen=True, slots=True)
class LegacyTemporalRelationship:
    first: int
    second: int
    relationship: TemporalOperator
    days: int | None = None

    def __post_init__(self) -> None:
        _strict_int(self.first, "first", 0)
        _strict_int(self.second, "second", 0)
        if self.first == self.second:
            raise ValueError("relationship indices must be distinct")
        if self.relationship not in {"before", "after", "within_days"}:
            raise ValueError("relationship must be before, after, or within_days")
        if self.relationship == "within_days":
            if self.days is None:
                raise ValueError("within_days relationship requires days")
            _strict_int(self.days, "days", 0, _MAX_LOOKBACK_DAYS)
        elif self.days is not None:
            raise ValueError("days is only valid for within_days relationships")


@dataclass(frozen=True, slots=True)
class CohortCriteria:
    criteria: tuple[Criterion, ...]
    lookback_days: int
    relationships: tuple[LegacyTemporalRelationship, ...] = ()
    max_patients: int = 10_000
    max_facts_per_patient: int = 1_000

    def __post_init__(self) -> None:
        criteria = tuple(self.criteria)
        relationships = tuple(self.relationships)
        if not criteria or any(not isinstance(item, Criterion) for item in criteria):
            raise ValueError("at least one Criterion is required")
        _strict_int(self.lookback_days, "lookback_days", 0, _MAX_LOOKBACK_DAYS)
        _strict_int(self.max_patients, "max_patients", 1, 100_000)
        _strict_int(self.max_facts_per_patient, "max_facts_per_patient", 1, _MAX_FACTS)
        if any(not isinstance(item, LegacyTemporalRelationship) for item in relationships):
            raise TypeError("relationships must contain LegacyTemporalRelationship objects")
        for relationship in relationships:
            if relationship.first >= len(criteria) or relationship.second >= len(criteria):
                raise ValueError("relationship index is outside criteria")
        object.__setattr__(self, "criteria", criteria)
        object.__setattr__(self, "relationships", relationships)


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


def parse_cohort_criteria(payload: Any) -> CohortCriteria:
    """Parse the original strict criterion payload used by the REST endpoint."""
    fields = {"criteria", "lookback_days", "relationships", "max_patients", "max_facts_per_patient"}
    data = _mapping(payload, "cohort criteria", fields, {"criteria", "lookback_days"})
    if not isinstance(data["criteria"], list):
        raise TypeError("criteria must be a list")
    criteria = []
    for item in data["criteria"]:
        row = _mapping(item, "criterion", {"kind", "code", "within_days"}, {"kind", "code"})
        criteria.append(Criterion(**row))
    raw_relationships = data.get("relationships", [])
    if not isinstance(raw_relationships, list):
        raise TypeError("relationships must be a list")
    relationships = []
    for item in raw_relationships:
        row = _mapping(item, "temporal relationship", {"first", "second", "relationship", "days"},
                       {"first", "second", "relationship"})
        relationships.append(LegacyTemporalRelationship(**row))
    return CohortCriteria(
        tuple(criteria), data["lookback_days"], tuple(relationships),
        data.get("max_patients", 10_000), data.get("max_facts_per_patient", 1_000),
    )


def evaluate_cohort(graph: TemporalGraph, criteria: CohortCriteria, as_of: str | date,
                    known_at: str | datetime, complete_through: str | date | None = None
                    ) -> list[PatientMatch]:
    """Evaluate the legacy REST query shape using the current bounded engine."""
    if not isinstance(criteria, CohortCriteria):
        raise TypeError("criteria must be CohortCriteria")
    if sum(entity.entity_type == "patient" for entity in graph.entities) > criteria.max_patients:
        raise ValueError("patient traversal exceeds max_patients")
    end = parse_date(as_of)
    claimed_complete = complete_through is not None and parse_date(complete_through) >= end
    query_criteria = tuple(
        ClinicalCriterion(str(index), item.kind, item.code,
                          predicate=item.kind, within_days=item.within_days)
        for index, item in enumerate(criteria.criteria)
    )
    query_relationships = []
    for index, item in enumerate(criteria.relationships):
        maximum = item.days if item.relationship == "within_days" else None
        query_relationships.append(TemporalRelationship(
            f"legacy-{index}", str(item.first), item.relationship, str(item.second),
            max_days=maximum,
        ))
    query = CohortQuery(
        end, known_at, criteria.lookback_days, query_criteria, tuple(query_relationships),
        max_depth=0, max_facts=criteria.max_facts_per_patient,
    )
    results = execute_cohort_query(graph, query)
    output = []
    for result in results.patients:
        complete = result.evidence_completeness == "complete" or (claimed_complete and not result.traversal_truncated)
        unmet = {int(identifier) for identifier in result.unmet_criteria}
        unresolved = {int(identifier) for identifier in result.unresolved_criteria}
        for index, relationship in enumerate(criteria.relationships):
            relationship_row = result.temporal_relationships[index]
            if relationship_row["state"] == "unmet" or (complete and relationship_row["state"] == "unknown"):
                unmet.add(relationship.second)
        if complete:
            unmet.update(unresolved)
            unresolved.clear()
        evidence = []
        seen_ids = set()
        for index, item in enumerate(criteria.criteria):
            row = result.criteria[index]
            for fact in row["evidence"]:
                if fact["assertion_id"] in seen_ids:
                    continue
                seen_ids.add(fact["assertion_id"])
                evidence.append(FactEvidence(
                    fact["assertion_id"], item.kind, item.code, fact["event_time"],
                    fact["source_id"], fact["source_type"],
                ))
        evidence.sort(key=lambda item: (item.event_date, item.assertion_id))
        if result.traversal_truncated:
            status: Literal["matched", "unmatched", "indeterminate"] = "indeterminate"
            reason = "fact traversal limit exceeded"
            evidence = []
        elif unmet:
            status = "unmatched"
            reason = "one or more criteria or temporal relationships were not satisfied"
        elif unresolved:
            status = "indeterminate"
            reason = "source coverage is incomplete"
        else:
            status = "matched"
            reason = None
        output.append(PatientMatch(
            result.patient_id, status, complete, tuple(evidence), tuple(sorted(unmet)), reason,
        ))
    return output


__all__ = [
    "ClinicalCriterion",
    "CohortCriteria",
    "CohortQuery",
    "CohortResult",
    "Criterion",
    "FactEvidence",
    "LegacyTemporalRelationship",
    "PatientCohortResult",
    "PatientMatch",
    "TemporalRelationship",
    "evaluate_cohort",
    "execute_cohort_query",
    "parse_cohort_criteria",
]
