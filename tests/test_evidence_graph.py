"""Behavioral tests for deterministic provenance-preserving evidence ingestion."""

from evidence_graph.ingest import ingest_records, merge_graphs
from evidence_graph.models import ProvenanceSpan


def test_repeated_entities_conflicts_and_malformed_records_are_preserved_deterministically() -> None:
    records = [
        {"source_id": "paper-a", "source_version": "2", "text": "Drug A may reduce symptom B.",
         "subject": " Drug A ", "predicate": "associated_with", "object": "Symptom B",
         "polarity": "supports", "confidence": 0.7, "start": 0, "end": 28},
        {"source_id": "paper-b", "source_version": "1", "text": "Drug A does not reduce symptom B.",
         "subject": "drug a", "predicate": "associated_with", "object": "symptom b",
         "polarity": "refutes", "confidence": 0.8},
        {"source_id": "paper-c", "source_version": "1", "text": "bad", "subject": "X",
         "predicate": "p", "object": "Y", "polarity": "supports", "confidence": 1.4},
    ]
    first = ingest_records(records)
    second = ingest_records(records)
    assert first.stable_json() == second.stable_json()
    assert len(first.entities) == 2
    assert len(first.claims) == 2
    assert {claim.polarity for claim in first.claims} == {"supports", "refutes"}
    assert first.claims[0].interpretation == "extracted_association"
    assert any(diagnostic.code == "conflicting_claims" for diagnostic in first.diagnostics)
    assert any(diagnostic.code == "invalid_confidence" for diagnostic in first.diagnostics)
    assert all(span.source_id in {source.id for source in first.sources} for claim in first.claims for span in claim.provenance)


def test_merge_is_idempotent_and_retains_lineage() -> None:
    graph = ingest_records([{"source_id": "s", "source_version": "v1", "text": "A treats B",
                            "subject": "A", "predicate": "treats", "object": "B",
                            "polarity": "uncertain", "confidence": 0.4}])
    merged = merge_graphs(graph, graph)
    assert merged.stable_json() == graph.stable_json()
    assert len(merged.claims[0].provenance) == 1


def test_empty_text_uses_zero_length_provenance_sentinel() -> None:
    graph = ingest_records([{"source_id": "s", "source_version": "v1", "text": "",
                             "subject": "A", "predicate": "treats", "object": "B",
                             "polarity": "supports", "confidence": 0.8}])

    assert not graph.diagnostics
    assert len(graph.claims) == 1
    assert graph.claims[0].provenance == (
        ProvenanceSpan(source_id="s", source_version="v1", start=0, end=0, text=""),
    )


def test_nonempty_text_rejects_empty_and_out_of_bounds_spans() -> None:
    records = [
        {"source_id": "s", "source_version": "v1", "text": "abc", "start": 1, "end": 1,
         "subject": "A", "predicate": "treats", "object": "B", "polarity": "supports", "confidence": 0.8},
        {"source_id": "s", "source_version": "v1", "text": "abc", "start": 0, "end": 4,
         "subject": "A", "predicate": "treats", "object": "B", "polarity": "supports", "confidence": 0.8},
    ]

    graph = ingest_records(records)

    assert not graph.claims
    assert [diagnostic.code for diagnostic in graph.diagnostics] == ["invalid_span", "invalid_span"]
