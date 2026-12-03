"""Behavioral checks for provenance-bearing temporal cohort queries."""

import json

import pytest

from medgraph_agent.temporal_graph.cli import main as temporal_main
from medgraph_agent.temporal_graph.cohort import (
    ClinicalCriterion,
    CohortQuery,
    TemporalRelationship,
    execute_cohort_query,
)
from medgraph_agent.temporal_graph.core import (
    Assertion,
    Entity,
    Interval,
    Provenance,
    Relation,
    TemporalGraph,
)

AS_OF = "2025-02-10"
KNOWN_AT = "2025-02-11T00:00:00Z"
COVERAGE = [{"start": "2025-01-11", "end": "2025-02-11"}]


def _patient(graph, patient_id, coverage=COVERAGE):
    attributes = {} if coverage is None else {"evidence_coverage": coverage}
    graph.add_entity(Entity(patient_id, "patient", attributes))


def _fact(graph, assertion_id, patient_id, predicate, code, event_time, source="ehr"):
    graph.assert_fact(Assertion(
        assertion_id,
        Relation(f"rel:{assertion_id}", patient_id, predicate, value=code),
        Interval(event_time),
        Interval(KNOWN_AT, None, "instant"),
        Provenance(source, "clinical-record", KNOWN_AT),
    ))


def _query(criteria, relationships=(), **kwargs):
    return CohortQuery(
        as_of=AS_OF,
        known_at=KNOWN_AT,
        lookback_days=30,
        criteria=criteria,
        temporal_relationships=relationships,
        **kwargs,
    )


def _patient_results(graph, query):
    return {item["patient_id"]: item for item in execute_cohort_query(graph, query).as_dict()["patients"]}


def test_typed_query_rejects_unknown_fields_and_invalid_temporal_constraints():
    with pytest.raises(ValueError, match="unknown field"):
        CohortQuery.from_dict({
            "as_of": AS_OF,
            "known_at": KNOWN_AT,
            "lookback_days": 30,
            "criteria": [{"criterion_id": "dx", "kind": "diagnosis", "code": "D1", "extra": True}],
        })
    with pytest.raises(ValueError, match="kind"):
        ClinicalCriterion("x", "lab", "L1")
    with pytest.raises(ValueError, match="max_days"):
        TemporalRelationship("r", "dx", "within_days", "rx", min_days=4, max_days=3)
    with pytest.raises(ValueError, match="unknown criterion"):
        _query([ClinicalCriterion("dx", "diagnosis", "D1")], [
            TemporalRelationship("r", "dx", "before", "missing")
        ])
    with pytest.raises(ValueError, match="must not overlap"):
        _query([ClinicalCriterion("same", "diagnosis", "D1"),
                ClinicalCriterion("other", "diagnosis", "D2")], [
            TemporalRelationship("same", "same", "before", "other"),
        ])


def test_temporal_ordering_and_explanation_preserve_fact_provenance():
    graph = TemporalGraph()
    _patient(graph, "p-match")
    _patient(graph, "p-reversed")
    _fact(graph, "dx-match", "p-match", "has_diagnosis", "D1", "2025-01-20", "hospital-a")
    _fact(graph, "rx-match", "p-match", "takes_medication", "M1", "2025-02-01", "pharmacy-b")
    _fact(graph, "dx-reversed", "p-reversed", "has_diagnosis", "D1", "2025-02-01")
    _fact(graph, "rx-reversed", "p-reversed", "takes_medication", "M1", "2025-01-20")

    query = _query(
        [ClinicalCriterion("dx", "diagnosis", "D1"), ClinicalCriterion("rx", "medication", "M1")],
        [TemporalRelationship("diagnosis-before-treatment", "dx", "before", "rx")],
    )
    results = _patient_results(graph, query)

    assert results["p-match"]["status"] == "matched"
    assert results["p-match"]["temporal_relationships"][0]["state"] == "satisfied"
    assert results["p-match"]["temporal_relationships"][0]["evidence"] == [{
        "first_assertion_id": "dx-match",
        "first_event_time": "2025-01-20",
        "second_assertion_id": "rx-match",
        "second_event_time": "2025-02-01",
    }]
    dx_evidence = results["p-match"]["criteria"][0]["evidence"][0]
    assert {key: dx_evidence[key] for key in ("assertion_id", "event_time", "source_id")} == {
        "assertion_id": "dx-match", "event_time": "2025-01-20", "source_id": "hospital-a",
    }
    assert dx_evidence["recorded_at"] == "2025-02-11T00:00:00+00:00"
    assert dx_evidence["path_assertion_ids"] == ["dx-match"]
    assert results["p-reversed"]["status"] == "negative"
    assert results["p-reversed"]["unmet_temporal_relationships"] == ["diagnosis-before-treatment"]


def test_lookback_lower_boundary_is_inclusive_and_prior_day_is_excluded():
    graph = TemporalGraph()
    _patient(graph, "p-boundary")
    _patient(graph, "p-prior")
    _fact(graph, "on-boundary", "p-boundary", "has_diagnosis", "D1", "2025-01-11")
    _fact(graph, "before-boundary", "p-prior", "has_diagnosis", "D1", "2025-01-10")

    results = _patient_results(graph, _query([ClinicalCriterion("dx", "diagnosis", "D1")]))
    assert results["p-boundary"]["status"] == "matched"
    assert results["p-boundary"]["criteria"][0]["evidence"][0]["event_time"] == "2025-01-11"
    assert results["p-prior"]["status"] == "negative"
    assert results["p-prior"]["criteria"][0]["evidence"] == []


def test_incomplete_coverage_and_depth_cut_do_not_claim_negative():
    graph = TemporalGraph()
    _patient(graph, "p-gap", [{"start": "2025-01-12", "end": "2025-02-11"}])
    _patient(graph, "p-complete")
    _patient(graph, "p-depth")
    graph.add_entity(Entity("encounter:1", "encounter"))
    graph.assert_fact(Assertion(
        "visit-link", Relation("rel:visit-link", "p-depth", "has_encounter", object_id="encounter:1"),
        Interval("2024-12-01", "2025-01-20"), Interval(KNOWN_AT, None, "instant"),
        Provenance("ehr", "clinical-record", KNOWN_AT),
    ))
    _fact(graph, "dx-behind-link", "encounter:1", "has_diagnosis", "D1", "2025-01-16")

    criterion = ClinicalCriterion("dx", "diagnosis", "D1")
    broad = _patient_results(graph, _query([criterion], max_depth=1))
    shallow = _patient_results(graph, _query([criterion], max_depth=0))
    assert broad["p-depth"]["status"] == "matched"
    assert broad["p-depth"]["criteria"][0]["evidence"][0]["path_assertion_ids"] == [
        "visit-link", "dx-behind-link",
    ]
    assert broad["p-gap"]["status"] == "insufficient"
    assert broad["p-complete"]["status"] == "negative"
    assert shallow["p-depth"]["traversal"]["truncated"] is True
    assert shallow["p-depth"]["evidence_completeness"] == "incomplete"
    assert shallow["p-depth"]["status"] == "insufficient"

    _patient(graph, "p-known-absence", None)
    _fact(graph, "present-dx", "p-known-absence", "has_diagnosis", "D1", "2025-01-16")
    absent_query = _query([ClinicalCriterion("dx-absent", "diagnosis", "D1", polarity="absent")])
    absent_result = _patient_results(graph, absent_query)["p-known-absence"]
    assert absent_result["status"] == "negative"
    assert absent_result["evidence_completeness"] == "incomplete"
    assert "complete evidence" not in absent_result["explanation"]


def test_fact_cap_marks_unexplored_patient_facts_as_incomplete():
    graph = TemporalGraph()
    _patient(graph, "p-capped")
    _fact(graph, "unrelated-first", "p-capped", "has_diagnosis", "OTHER", "2025-01-15")
    _fact(graph, "target-second", "p-capped", "has_diagnosis", "D1", "2025-01-16")

    result = _patient_results(
        graph, _query([ClinicalCriterion("dx", "diagnosis", "D1")], max_facts=1)
    )["p-capped"]
    assert result["traversal"]["facts_examined"] == 1
    assert result["traversal"]["truncated"] is True
    assert result["status"] == "insufficient"
    assert result["evidence_completeness"] == "incomplete"


def test_cohort_cli_fixture_returns_machine_readable_provenance(tmp_path, capsys):
    graph_path = tmp_path / "graph.jsonl"
    records = [
        {"version": 1, "type": "entity", "id": "p1", "entity_type": "patient",
         "attributes": {"evidence_coverage": COVERAGE}},
        {"version": 1, "type": "assertion", "id": "a1",
         "relation": {"id": "r1", "subject": "p1", "predicate": "has_diagnosis", "value": "D1"},
         "valid_time": {"start": "2025-02-01", "end": None},
         "transaction_time": {"start": KNOWN_AT, "end": None},
         "provenance": {"source_id": "clinic-7", "source_type": "ehr", "recorded_at": KNOWN_AT}},
    ]
    graph_path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
    query_path = tmp_path / "criteria.json"
    query_path.write_text(json.dumps({
        "as_of": AS_OF,
        "known_at": KNOWN_AT,
        "lookback_days": 30,
        "criteria": [{"criterion_id": "dx", "kind": "diagnosis", "code": "D1"}],
    }), encoding="utf-8")

    assert temporal_main(["cohort", str(graph_path), str(query_path)]) == 0
    result = json.loads(capsys.readouterr().out)
    patient = result["patients"][0]
    assert patient["status"] == "matched"
    assert patient["criteria"][0]["evidence"][0]["assertion_id"] == "a1"
    assert patient["criteria"][0]["evidence"][0]["source_id"] == "clinic-7"
