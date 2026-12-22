"""Checks for direct-neighbor relation comparisons scoped to two sources."""

from __future__ import annotations

from evidence_graph.models import Claim, Entity, EvidenceGraph, EvidenceSource, ProvenanceSpan
from evidence_graph.source_relation_comparison import (
    compare_source_relations,
    render_source_relation_comparison_markdown,
)


def _entity(entity_id: str, label: str) -> Entity:
    return Entity(id=entity_id, kind="concept", label=label, normalized_label=label)


def _claim(
    claim_id: str,
    subject_id: str,
    predicate: str,
    object_id: str,
    source_id: str,
    source_version: str,
    text: str,
) -> Claim:
    return Claim(
        id=claim_id,
        subject_id=subject_id,
        predicate=predicate,
        object_id=object_id,
        polarity="supports",
        confidence=0.8,
        provenance=(
            ProvenanceSpan(
                source_id=source_id,
                source_version=source_version,
                start=0,
                end=len(text),
                text=text,
            ),
        ),
    )


def _triple_signatures(groups):
    return {
        (group.subject_id, group.predicate, group.object_id)
        for group in groups
    }


def test_compare_source_relations_groups_direct_edges_and_isolates_provenance():
    graph = EvidenceGraph(
        entities=(
            _entity("center", "概念甲"),
            _entity("common", "共同邻居"),
            _entity("first-out", "来源甲独有邻居"),
            _entity("first-in", "来源甲独有上游"),
            _entity("second", "来源乙独有邻居"),
            _entity("distant", "二跳实体"),
        ),
        sources=(
            EvidenceSource(id="source-a", version="v1", locator="a.md", metadata={"title": "来源甲"}),
            EvidenceSource(id="source-b", version="v1", locator="b.md", metadata={"title": "来源乙"}),
            EvidenceSource(id="source-other", version="v1", locator="other.md"),
        ),
        claims=(
            _claim("common-a", "center", "关联", "common", "source-a", "v1", "来源甲的共同关系。"),
            _claim("common-b", "center", "关联", "common", "source-b", "v1", "来源乙的共同关系。"),
            _claim("common-other", "center", "关联", "common", "source-other", "v1", "未选来源的关系。"),
            _claim("first-out", "center", "关联", "first-out", "source-a", "v1", "来源甲的出向关系。"),
            _claim("first-in", "first-in", "指向", "center", "source-a", "v1", "来源甲的入向关系。"),
            _claim("second-only", "center", "关联", "second", "source-b", "v1", "来源乙独有关系。"),
            _claim("second-hop", "first-out", "关联", "distant", "source-a", "v1", "二跳关系，不应纳入。"),
        ),
    )

    result = compare_source_relations(graph, "概念甲", "source-a", "source-b")

    assert result.status == "ok"
    assert result.matched_entity_ids == ("center",)
    assert _triple_signatures(result.first_only) == {
        ("center", "关联", "first-out"),
        ("first-in", "指向", "center"),
    }
    assert _triple_signatures(result.shared) == {("center", "关联", "common")}
    assert _triple_signatures(result.second_only) == {("center", "关联", "second")}

    shared = result.shared[0]
    assert {edge.id for edge in shared.first_edges} == {"common-a"}
    assert {edge.id for edge in shared.second_edges} == {"common-b"}
    assert {
        span.source_id
        for edge in (*shared.first_edges, *shared.second_edges)
        for span in edge.provenance
    } == {"source-a", "source-b"}
    assert {edge.id for group in result.first_only for edge in group.first_edges} == {"first-in", "first-out"}
    assert {edge.id for group in result.second_only for edge in group.second_edges} == {"second-only"}


def test_source_version_ambiguity_requires_explicit_selection():
    graph = EvidenceGraph(
        entities=(_entity("center", "概念甲"), _entity("target", "关系对象")),
        sources=(
            EvidenceSource(id="paper", version="v1"),
            EvidenceSource(id="paper", version="v2"),
            EvidenceSource(id="comparison", version="v1"),
        ),
        claims=(
            _claim("paper-v1", "center", "关联", "target", "paper", "v1", "版本一关系。"),
            _claim("paper-v2", "center", "关联", "target", "paper", "v2", "版本二关系。"),
            _claim("comparison-v1", "center", "关联", "target", "comparison", "v1", "比较来源关系。"),
        ),
    )

    ambiguous = compare_source_relations(graph, "center", "paper", "comparison")
    selected = compare_source_relations(
        graph,
        "center",
        "paper",
        "comparison",
        first_source_version="v1",
    )

    assert ambiguous.status == "ambiguous_source"
    assert "版本" in render_source_relation_comparison_markdown(ambiguous)
    assert selected.status == "ok"
    assert {
        span.source_version
        for group in selected.shared
        for edge in group.first_edges
        for span in edge.provenance
    } == {"v1"}


def test_no_matching_concept_reports_no_match_and_disclaimer():
    graph = EvidenceGraph(
        disclaimer="测试用途免责声明。",
        entities=(_entity("center", "概念甲"),),
        sources=(EvidenceSource(id="source-a", version="v1"), EvidenceSource(id="source-b", version="v1")),
    )

    result = compare_source_relations(graph, "不存在的概念", "source-a", "source-b")
    markdown = render_source_relation_comparison_markdown(result)

    assert result.status == "no_match_concept"
    assert not result.first_only
    assert not result.shared
    assert not result.second_only
    assert "测试用途免责声明。" in markdown
    assert "未找到匹配概念" in markdown


def test_no_direct_relationships_renders_empty_group_guidance():
    graph = EvidenceGraph(
        entities=(
            _entity("center", "概念甲"),
            _entity("other", "无关概念"),
        ),
        sources=(
            EvidenceSource(id="source-a", version="v1"),
            EvidenceSource(id="source-b", version="v1"),
        ),
        claims=(_claim("unrelated", "center", "关联", "other", "source-other", "v1", "未选来源的关系。"),),
    )

    result = compare_source_relations(graph, "center", "source-a", "source-b")
    markdown = render_source_relation_comparison_markdown(result)

    assert result.status == "no_relationships"
    assert not result.first_only
    assert not result.shared
    assert not result.second_only
    assert "关系" in markdown
    assert "没有" in markdown or "无" in markdown
