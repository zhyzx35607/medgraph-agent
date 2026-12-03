"""Behavioral coverage for bounded temporal cohort evaluation."""

import json

import pytest
from fastapi.testclient import TestClient

from medgraph_agent.temporal_graph import (
    Assertion,
    CohortCriteria,
    Criterion,
    Entity,
    Interval,
    Provenance,
    Relation,
    TemporalGraph,
    TemporalRelationship,
    evaluate_cohort,
    parse_cohort_criteria,
)
from medgraph_agent.web.app import app


def _assert(graph, patient, assertion_id, kind, code, day):
    if code not in {entity.entity_id for entity in graph.entities}:
        graph.add_entity(Entity(code, kind))
    graph.assert_fact(Assertion(
        assertion_id, Relation(assertion_id, patient, kind, code), Interval(day),
        Interval("2025-01-01T00:00:00Z", None, "instant"),
        Provenance("source-clinic", "ehr", "2025-01-01T00:00:00Z"),
    ))


def test_temporal_cohort_status_order_lookback_and_provenance():
    graph = TemporalGraph()
    for patient in ("p1", "p2", "p3"):
        graph.add_entity(Entity(patient, "patient"))
    _assert(graph, "p1", "dx", "diagnosis", "D1", "2025-01-01")
    _assert(graph, "p1", "rx", "medication", "M1", "2025-01-10")
    _assert(graph, "p1", "old", "procedure", "P1", "2024-12-30")
    _assert(graph, "p2", "rx2", "medication", "M1", "2025-01-10")
    _assert(graph, "p3", "dx3", "diagnosis", "D1", "2025-01-09")
    _assert(graph, "p3", "dx3late", "diagnosis", "D1", "2025-01-10")
    _assert(graph, "p3", "rx3", "medication", "M1", "2025-01-10")
    _assert(graph, "p3", "rx3late", "medication", "M1", "2025-01-11")
    criteria = CohortCriteria(
        (Criterion("diagnosis", "D1"), Criterion("medication", "M1")), 10,
        (TemporalRelationship(0, 1, "before"),),
    )
    result = evaluate_cohort(graph, criteria, "2025-01-10", "2025-01-11T00:00:00Z",
                             complete_through="2025-01-10")
    by_id = {item.patient_id: item for item in result}
    assert by_id["p1"].status == "matched"
    assert {item.assertion_id for item in by_id["p1"].evidence} == {"dx", "rx"}
    assert by_id["p1"].evidence[0].source_id == "source-clinic"
    assert by_id["p2"].status == "unmatched"
    assert by_id["p3"].status == "matched"  # later event pairs satisfy strict ordering
    incomplete = evaluate_cohort(graph, criteria, "2025-01-10", "2025-01-11T00:00:00Z")
    assert {item.status for item in incomplete} == {"matched", "indeterminate"}
    boundary = CohortCriteria((Criterion("procedure", "P1"),), 10)
    assert evaluate_cohort(graph, boundary, "2025-01-10", "2025-01-11T00:00:00Z",
                           complete_through="2025-01-10")[0].status == "unmatched"


def test_cohort_traversal_bound_and_strict_payload_validation():
    graph = TemporalGraph()
    graph.add_entity(Entity("p", "patient"))
    _assert(graph, "p", "a", "diagnosis", "D", "2025-01-01")
    criteria = CohortCriteria((Criterion("diagnosis", "D"),), 30, max_facts_per_patient=1)
    # A second matching graph fact exceeds the per-patient traversal cap.
    _assert(graph, "p", "b", "diagnosis", "D", "2025-01-02")
    result = evaluate_cohort(graph, criteria, "2025-01-03", "2025-01-04T00:00:00Z",
                             complete_through="2025-01-03")[0]
    assert result.status == "indeterminate" and "limit" in result.reason
    with pytest.raises(ValueError):
        parse_cohort_criteria({"lookback_days": 2, "criteria": [{"kind": "diagnosis", "code": "D",
                                                                  "unexpected": True}]})


def test_existing_cohort_api_still_returns_provenance():
    records = [
        {"version": 1, "type": "entity", "id": "p", "entity_type": "patient"},
        {"version": 1, "type": "entity", "id": "D1", "entity_type": "diagnosis"},
        {"version": 1, "type": "assertion", "id": "dx", "relation": {
            "id": "r-dx", "subject": "p", "predicate": "diagnosis", "object": "D1"},
         "valid_time": {"start": "2025-01-05", "end": None},
         "transaction_time": {"start": "2025-01-06T00:00:00Z", "end": None},
         "provenance": {"source_id": "clinic", "source_type": "ehr",
                        "recorded_at": "2025-01-06T00:00:00Z"}},
    ]
    response = TestClient(app).post("/api/cohort/query", json={
        "graph_jsonl": "\n".join(json.dumps(record) for record in records),
        "as_of": "2025-01-10",
        "known_at": "2025-01-07T00:00:00Z",
        "complete_through": "2025-01-10",
        "criteria": {"lookback_days": 10, "criteria": [{"kind": "diagnosis", "code": "D1"}]},
    })
    assert response.status_code == 200
    patient = response.json()["patients"][0]
    assert patient["status"] == "matched"
    assert patient["evidence"][0]["assertion_id"] == "dx"
    assert patient["evidence"][0]["source_id"] == "clinic"
