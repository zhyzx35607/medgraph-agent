"""Tests for directed, provenance-bearing concept paths."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from evidence_graph.concept_paths import find_concept_paths, render_concept_path_markdown
from evidence_graph.ingest import ingest_records
from evidence_graph.models import Claim, Entity, EvidenceGraph, ProvenanceSpan

REPOSITORY = Path(__file__).resolve().parents[1]


def _record(
    source_id: str,
    subject: str,
    predicate: str,
    obj: str,
    *,
    subject_identity: str | None = None,
    object_identity: str | None = None,
    quote: str | None = None,
):
    text = quote or f"{subject} {predicate} {obj}."
    return {
        "source_id": source_id,
        "source_version": "v1",
        "locator": f"https://example.test/{source_id}",
        "metadata": {"title": f"Source {source_id}"},
        "text": text,
        "start": 0,
        "end": len(text),
        "subject": subject,
        "subject_identity": subject_identity,
        "predicate": predicate,
        "object": obj,
        "object_identity": object_identity,
        "polarity": "supports",
        "confidence": 0.8,
    }


@pytest.fixture
def chain_graph():
    return ingest_records(
        [
            _record("source-a", "origin", "leads to", "middle"),
            _record("source-b", "middle", "leads to", "destination"),
            _record("source-c", "separate", "leads to", "elsewhere"),
        ]
    )


def test_find_concept_paths_follows_claim_direction_and_bounded_hops(chain_graph):
    result = find_concept_paths(chain_graph, "origin", "destination", max_hops=2)

    assert result.status == "ok"
    assert result.source_ids is None
    assert result.start_query == "origin"
    assert result.end_query == "destination"
    assert result.max_hops == 2
    assert len(result.paths) == 1
    path = result.paths[0]
    assert path.hops == 2
    assert [node.label for node in path.nodes] == ["origin", "middle", "destination"]
    assert [(edge.subject_id, edge.object_id) for edge in path.edges] == [
        (path.nodes[0].id, path.nodes[1].id),
        (path.nodes[1].id, path.nodes[2].id),
    ]

    reverse = find_concept_paths(chain_graph, "destination", "origin", max_hops=2)
    assert reverse.status == "no_path"
    assert reverse.paths == ()

    too_shallow = find_concept_paths(chain_graph, "origin", "destination", max_hops=1)
    assert too_shallow.status == "no_path"
    assert too_shallow.paths == ()


def test_find_concept_paths_returns_direct_path_instead_of_longer_detour():
    graph = ingest_records(
        [
            _record("direct", "origin", "leads to", "destination"),
            _record("detour-a", "origin", "leads to", "middle"),
            _record("detour-b", "middle", "leads to", "destination"),
        ]
    )

    result = find_concept_paths(graph, "origin", "destination", max_hops=3)

    assert result.status == "ok"
    assert len(result.paths) == 1
    assert result.paths[0].hops == 1
    assert result.paths[0].edges[0].provenance[0].source_id == "direct"


def test_find_concept_paths_returns_all_tied_shortest_routes():
    graph = ingest_records(
        [
            _record("left-a", "origin", "leads to", "left"),
            _record("left-b", "left", "leads to", "destination"),
            _record("right-a", "origin", "leads to", "right"),
            _record("right-b", "right", "leads to", "destination"),
            _record("long-a", "origin", "leads to", "detour"),
            _record("long-b", "detour", "leads to", "detour-middle"),
            _record("long-c", "detour-middle", "leads to", "destination"),
        ]
    )

    result = find_concept_paths(graph, "origin", "destination", max_hops=4)

    assert result.status == "ok"
    assert len(result.paths) == 2
    assert {path.hops for path in result.paths} == {2}
    assert {
        tuple(node.label for node in path.nodes)
        for path in result.paths
    } == {
        ("origin", "left", "destination"),
        ("origin", "right", "destination"),
    }


def test_find_concept_paths_handles_cycles_and_keeps_parallel_claim_paths():
    graph = ingest_records(
        [
            _record("parallel-a", "origin", "activates", "middle"),
            _record("parallel-b", "origin", "influences", "middle"),
            _record("forward", "middle", "leads to", "destination"),
            _record("cycle-a", "middle", "returns to", "origin"),
            _record("cycle-b", "destination", "returns to", "middle"),
        ]
    )

    result = find_concept_paths(graph, "origin", "destination", max_hops=4)

    assert result.status == "ok"
    assert len(result.paths) == 2
    assert all(path.hops == 2 for path in result.paths)
    assert all(
        [node.label for node in path.nodes] == ["origin", "middle", "destination"]
        for path in result.paths
    )
    assert len({path.edges[0].id for path in result.paths}) == 2


def test_find_concept_paths_unions_source_ids_and_limits_each_edge_provenance():
    graph = ingest_records(
        [
            _record("source-a", "origin", "leads to", "middle"),
            _record("source-c", "origin", "leads to", "middle"),
            _record("source-b", "middle", "leads to", "destination"),
            _record("source-c", "middle", "leads to", "destination"),
        ]
    )

    result = find_concept_paths(
        graph,
        "origin",
        "destination",
        max_hops=2,
        source_ids=["source-b", "source-a", "source-a"],
    )

    assert result.status == "ok"
    assert result.source_ids == ("source-a", "source-b")
    assert len(result.paths) == 1
    path = result.paths[0]
    assert [
        tuple(reference.source_id for reference in edge.provenance)
        for edge in path.edges
    ] == [("source-a",), ("source-b",)]
    markdown = render_concept_path_markdown(result)
    assert "来源范围：`source-a`, `source-b`" in markdown
    assert "source-c" not in markdown


def test_find_concept_paths_reports_no_path_inside_selected_source_scope(chain_graph):
    result = find_concept_paths(
        chain_graph,
        "origin",
        "destination",
        max_hops=2,
        source_ids=["source-a"],
    )

    assert result.status == "no_path"
    assert result.paths == ()
    assert result.source_ids == ("source-a",)
    assert "所选来源范围" in result.message
    assert "source-a" in render_concept_path_markdown(result)


def test_find_concept_paths_unknown_source_never_falls_back_to_full_graph(chain_graph):
    result = find_concept_paths(
        chain_graph,
        "origin",
        "destination",
        max_hops=2,
        source_ids=["not-in-graph"],
    )

    assert result.status == "unknown_source"
    assert result.paths == ()
    assert result.source_ids == ("not-in-graph",)
    assert result.unknown_source_ids == ("not-in-graph",)
    assert "未找到指定来源 ID" in result.message
    assert "未执行全库查询" in result.message


@pytest.mark.parametrize("max_hops", [-1, 0, True, 1.5])
def test_find_concept_paths_rejects_invalid_hop_limit(chain_graph, max_hops):
    result = find_concept_paths(chain_graph, "origin", "destination", max_hops=max_hops)

    assert result.status == "invalid_hops"
    assert result.paths == ()


def test_find_concept_paths_returns_zero_hops_for_the_same_entity(chain_graph):
    result = find_concept_paths(chain_graph, " ORIGIN ", "origin", max_hops=1)

    assert result.status == "ok"
    assert len(result.paths) == 1
    path = result.paths[0]
    assert path.hops == 0
    assert [node.label for node in path.nodes] == ["origin"]
    assert path.edges == ()


def test_duplicate_labels_require_explicit_candidate_selection():
    graph = ingest_records(
        [
            _record(
                "dup-a",
                "same label",
                "leads to",
                "target",
                subject_identity="concept:first",
            ),
            _record(
                "dup-b",
                "same label",
                "leads to",
                "target",
                subject_identity="concept:second",
            ),
        ]
    )

    result = find_concept_paths(graph, "same label", "target", max_hops=1)

    assert result.status == "ambiguous"
    assert len(result.start_candidates) == 2
    assert len(result.end_candidates) == 1
    assert result.candidate_ids == tuple(sorted((*result.start_candidates, *result.end_candidates)))
    assert result.paths == ()
    assert "候选" in result.message or "不唯一" in result.message
    markdown = render_concept_path_markdown(result)
    assert all(candidate_id in markdown for candidate_id in result.start_candidates)

    for candidate_id in result.start_candidates:
        selected = find_concept_paths(graph, candidate_id, "target", max_hops=1)
        assert selected.status == "ok"
        assert [path.nodes[0].id for path in selected.paths] == [candidate_id]


@pytest.mark.parametrize(("start_query", "start_match_count"), [("origin", 1), ("unknown", 0)])
def test_duplicate_end_label_is_ambiguous(start_query, start_match_count):
    graph = ingest_records(
        [
            _record(
                "dup-end-a",
                "origin",
                "leads to",
                "same target",
                object_identity="concept:first-target",
            ),
            _record(
                "dup-end-b",
                "origin",
                "leads to",
                "same target",
                object_identity="concept:second-target",
            ),
        ]
    )

    result = find_concept_paths(graph, start_query, "same target", max_hops=1)

    assert result.status == "ambiguous"
    assert len(result.start_candidates) == start_match_count
    assert len(result.end_candidates) == 2
    assert result.candidate_ids == tuple(sorted((*result.start_candidates, *result.end_candidates)))
    assert result.paths == ()
    assert all(candidate_id in result.message for candidate_id in result.end_candidates)


def test_missing_source_is_retained_and_marked_in_markdown():
    start = Entity(id="start", kind="concept", label="start", normalized_label="start")
    end = Entity(id="end", kind="concept", label="end", normalized_label="end")
    claim = Claim(
        id="claim-missing-source",
        subject_id="start",
        predicate="leads to",
        object_id="end",
        polarity="supports",
        confidence=0.5,
        provenance=(
            ProvenanceSpan(source_id="not-registered", source_version="v9", start=0, end=4, text="cite"),
        ),
    )
    graph = EvidenceGraph(entities=(start, end), claims=(claim,))

    result = find_concept_paths(graph, "start", "end", max_hops=1)
    assert result.status == "ok"
    assert len(result.paths) == 1
    reference = result.paths[0].edges[0].provenance[0]
    assert reference.source_id == "not-registered"
    assert reference.resolution == "missing"
    markdown = render_concept_path_markdown(result)
    assert "not-registered" in markdown
    assert "cite" in markdown
    assert "(missing)" in markdown

    scoped = find_concept_paths(graph, "start", "end", max_hops=1, source_ids=["not-registered"])
    assert scoped.status == "ok"
    assert scoped.paths[0].edges[0].provenance[0].source_id == "not-registered"
    assert scoped.paths[0].edges[0].provenance[0].resolution == "missing"


def test_unreachable_queries_report_no_path(chain_graph):
    result = find_concept_paths(chain_graph, "origin", "separate", max_hops=3)

    assert result.status == "no_path"
    assert result.paths == ()
    assert result.start_candidates
    assert result.end_candidates


def _run_cli(*arguments, input_text=""):
    environment = os.environ.copy()
    import_paths = [str(REPOSITORY / "src"), str(REPOSITORY)]
    if environment.get("PYTHONPATH"):
        import_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(import_paths)
    return subprocess.run(
        [sys.executable, "-m", "medgraph_agent.cli", *map(str, arguments)],
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=REPOSITORY,
        env=environment,
        timeout=30,
        check=False,
    )


def test_medgraph_concept_path_cli_emits_markdown(tmp_path):
    records = [
        _record("source-a", "origin", "leads to", "middle"),
        _record("source-b", "middle", "leads to", "destination"),
    ]
    input_path = tmp_path / "chain.jsonl"
    input_path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    output_path = tmp_path / "path.md"

    completed = _run_cli(
        "concept-path",
        "origin",
        "destination",
        "--input",
        input_path,
        "--max-hops",
        "2",
        "--format",
        "markdown",
        "--output",
        output_path,
    )

    assert completed.returncode == 0, completed.stderr
    markdown = output_path.read_text(encoding="utf-8")
    assert "（2 跳）" in markdown
    for record in records:
        assert f"`{record['source_id']}` @ `v1`" in markdown
        assert record["locator"] in markdown
        assert record["text"] in markdown
        assert f"[0, {record['end']})" in markdown


def test_medgraph_concept_path_cli_emits_terminal_provenance(tmp_path):
    records = [
        _record("source-a", "origin", "leads to", "middle"),
        _record("source-b", "middle", "leads to", "destination"),
    ]
    input_path = tmp_path / "chain.jsonl"
    input_path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    graph = ingest_records(records)
    path = find_concept_paths(graph, "origin", "destination", max_hops=2).paths[0]

    completed = _run_cli(
        "concept-path",
        "origin",
        "destination",
        "--input",
        input_path,
        "--max-hops",
        "2",
        "--format",
        "terminal",
    )

    assert completed.returncode == 0, completed.stderr
    terminal = completed.stdout
    assert "各跳可引用不同来源" in terminal
    assert "整条路径不是单一来源结论" in terminal
    for edge, record in zip(path.edges, records):
        assert f"Claim ID：{edge.id}" in terminal
        assert "极性：supports" in terminal
        assert "置信度：0.8" in terminal
        assert f"来源 ID：{record['source_id']}" in terminal
        assert "来源解析：已匹配来源" in terminal
        assert f"来源版本：{record['source_version']}" in terminal
        assert record["locator"] in terminal
        assert f"字符范围：[0, {record['end']})" in terminal
        assert record["text"] in terminal


@pytest.mark.parametrize("max_hops", ["0", "-1", "1.5"])
def test_medgraph_concept_path_cli_rejects_invalid_hop_limit(max_hops):
    completed = _run_cli("concept-path", "origin", "destination", "--max-hops", max_hops)

    assert completed.returncode == 2
    assert "--max-hops" in completed.stderr
