"""Focused checks for directed relation-path traversal."""

from __future__ import annotations

import pytest

from evidence_graph.models import Claim, Entity, EvidenceGraph, EvidenceSource, ProvenanceSpan
from evidence_graph.relationships import find_relation_paths


def _entity(entity_id: str, label: str | None = None) -> Entity:
    entity_label = label or entity_id
    return Entity(id=entity_id, kind="concept", label=entity_label, normalized_label=entity_label.casefold())


def _claim(
    claim_id: str,
    subject_id: str,
    object_id: str,
    source_id: str = "source-a",
    *,
    text: str | None = None,
) -> Claim:
    evidence_text = text or f"{claim_id} evidence."
    return Claim(
        id=claim_id,
        subject_id=subject_id,
        predicate="connects",
        object_id=object_id,
        polarity="supports",
        confidence=0.8,
        provenance=(ProvenanceSpan(
            source_id=source_id,
            source_version="v1",
            start=0,
            end=len(evidence_text),
            text=evidence_text,
        ),),
    )


def test_find_relation_paths_preserves_direction_and_hop_limit():
    graph = EvidenceGraph(
        entities=(_entity("start"), _entity("middle"), _entity("end")),
        claims=(_claim("start-middle", "start", "middle"), _claim("middle-end", "middle", "end")),
    )

    one_hop = find_relation_paths(graph, "start", max_hops=1)
    assert one_hop.status == "ok"
    assert [(path.hops, tuple(node.id for node in path.nodes)) for path in one_hop.paths] == [
        (1, ("start", "middle")),
    ]

    two_hops = find_relation_paths(graph, "start", max_hops=2)
    assert [(path.hops, tuple(node.id for node in path.nodes)) for path in two_hops.paths] == [
        (1, ("start", "middle")),
        (2, ("start", "middle", "end")),
    ]
    assert find_relation_paths(graph, "end", max_hops=2).status == "no_relationships"


def test_find_relation_paths_returns_simple_prefixes_and_keeps_parallel_claims():
    graph = EvidenceGraph(
        entities=(_entity("a"), _entity("b"), _entity("c")),
        claims=(
            _claim("parallel-z", "a", "b"),
            _claim("parallel-a", "a", "b"),
            _claim("back-edge", "b", "a"),
            _claim("forward", "b", "c"),
        ),
    )

    result = find_relation_paths(graph, "a", max_hops=3)

    assert result.status == "ok"
    assert [(tuple(node.id for node in path.nodes), tuple(edge.id for edge in path.edges)) for path in result.paths] == [
        (("a", "b"), ("parallel-a",)),
        (("a", "b"), ("parallel-z",)),
        (("a", "b", "c"), ("parallel-a", "forward")),
        (("a", "b", "c"), ("parallel-z", "forward")),
    ]
    assert all("a" not in tuple(node.id for node in path.nodes)[1:] for path in result.paths)


def test_find_relation_paths_scopes_edges_and_provenance():
    first_claim = _claim("first", "start", "middle", "source-a")
    first_claim = first_claim.model_copy(update={
        "provenance": (
            *first_claim.provenance,
            ProvenanceSpan(
                source_id="source-b",
                source_version="v1",
                start=0,
                end=len("first evidence."),
                text="first evidence.",
            ),
        ),
    })
    graph = EvidenceGraph(
        sources=(
            EvidenceSource(id="source-a", version="v1", locator="a.md"),
            EvidenceSource(id="source-b", version="v1", locator="b.md"),
        ),
        entities=(_entity("start"), _entity("middle"), _entity("end")),
        claims=(
            first_claim,
            _claim("second", "middle", "end", "source-b"),
        ),
    )

    selected = find_relation_paths(graph, "start", max_hops=2, source_ids=["source-b", "source-a", "source-a"])
    assert selected.source_ids == ("source-a", "source-b")
    assert [tuple(node.id for node in path.nodes) for path in selected.paths] == [
        ("start", "middle"),
        ("start", "middle", "end"),
    ]
    assert tuple(span.source_id for span in selected.paths[0].edges[0].provenance) == ("source-a", "source-b")

    isolated = find_relation_paths(graph, "start", max_hops=2, source_ids=["source-a"])
    assert isolated.status == "ok"
    assert [tuple(node.id for node in path.nodes) for path in isolated.paths] == [("start", "middle")]
    assert tuple(span.source_id for span in isolated.paths[0].edges[0].provenance) == ("source-a",)


def test_find_relation_paths_unknown_source_does_not_fall_back():
    graph = EvidenceGraph(
        entities=(_entity("start"), _entity("end")),
        claims=(_claim("edge", "start", "end"),),
    )

    result = find_relation_paths(graph, "start", source_ids=["missing"])

    assert result.status == "unknown_source"
    assert result.paths == ()
    assert result.unknown_source_ids == ("missing",)


@pytest.mark.parametrize("max_hops", [-1, 0, True, 1.5])
def test_find_relation_paths_reports_invalid_hop_limits(max_hops):
    result = find_relation_paths(EvidenceGraph(entities=(_entity("start"),)), "start", max_hops=max_hops)

    assert result.status == "invalid_hops"
    assert result.paths == ()


def test_find_relation_paths_distinguishes_missing_and_isolated_starts():
    graph = EvidenceGraph(entities=(_entity("isolated"),))

    assert find_relation_paths(graph, "missing").status == "no_match"
    isolated = find_relation_paths(graph, "isolated")
    assert isolated.status == "no_relationships"
    assert isolated.matched_entity_ids == ("isolated",)
    assert isolated.paths == ()


def test_find_relation_paths_starts_from_all_matching_entities_in_stable_order():
    graph = EvidenceGraph(
        entities=(_entity("start-b", "Second start"), _entity("start-a", "First start"), _entity("end")),
        claims=(_claim("edge-b", "start-b", "end"), _claim("edge-a", "start-a", "end")),
    )

    result = find_relation_paths(graph, "start")

    assert result.matched_entity_ids == ("start-a", "start-b")
    assert [tuple(node.id for node in path.nodes) for path in result.paths] == [
        ("start-a", "end"),
        ("start-b", "end"),
    ]
