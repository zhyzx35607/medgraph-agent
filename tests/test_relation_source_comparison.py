"""Focused checks for exact relation-source comparison and Markdown output."""

from __future__ import annotations

from evidence_graph.models import Claim, Entity, EvidenceGraph, EvidenceSource, ProvenanceSpan
from evidence_graph.relationships import (
    compare_relation_sources,
    render_relation_source_comparison_markdown,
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
    *,
    polarity: str = "supports",
    confidence: float = 0.8,
) -> Claim:
    return Claim(
        id=claim_id,
        subject_id=subject_id,
        predicate=predicate,
        object_id=object_id,
        polarity=polarity,
        confidence=confidence,
        provenance=(ProvenanceSpan(
            source_id=source_id,
            source_version=source_version,
            start=0,
            end=max(len(text), 1),
            text=text,
        ),),
    )


def test_compare_relation_sources_matches_only_exact_directed_triple():
    graph = EvidenceGraph(
        entities=(
            _entity("subject", "药物甲"),
            _entity("object", "症状乙"),
            _entity("same-label-subject", "药物甲"),
            _entity("same-label-object", "症状乙"),
        ),
        claims=(
            _claim("exact", "subject", "关联", "object", "paper", "v1", "目标关系证据。"),
            _claim("reversed", "object", "关联", "subject", "paper", "v1", "反向关系证据。"),
            _claim("other-predicate", "subject", "导致", "object", "paper", "v1", "其他谓词证据。"),
            _claim("other-object", "subject", "关联", "different-object", "paper", "v1", "其他对象证据。"),
            _claim(
                "same-label-different-ids",
                "same-label-subject",
                "关联",
                "same-label-object",
                "paper",
                "v1",
                "同名实体证据。",
            ),
        ),
    )

    result = compare_relation_sources(graph, "subject", "关联", "object")

    assert result.status == "ok"
    assert result.subject_label == "药物甲"
    assert result.object_label == "症状乙"
    assert [edge.id for edge in result.edges] == ["exact"]


def test_relation_source_markdown_groups_sources_and_preserves_evidence_details():
    graph = EvidenceGraph(
        entities=(_entity("subject", "药物甲"), _entity("object", "症状乙")),
        sources=(
            EvidenceSource(
                id="source-z",
                version="v2",
                locator="papers/source-z.md#results",
                metadata={"title": "来源 Z"},
            ),
            EvidenceSource(
                id="source-a",
                version="v1",
                locator="papers/source-a.md#table-1",
                metadata={"title": "来源 A"},
            ),
        ),
        claims=(
            _claim(
                "claim-z",
                "subject",
                "关联",
                "object",
                "source-z",
                "v2",
                "药物甲与症状乙的关联得到支持。",
                confidence=0.9,
            ),
            _claim(
                "claim-a",
                "subject",
                "关联",
                "object",
                "source-a",
                "v1",
                "药物甲与症状乙存在相关性。",
                polarity="uncertain",
                confidence=0.55,
            ),
        ),
    )

    result = compare_relation_sources(graph, "subject", "关联", "object")
    markdown = render_relation_source_comparison_markdown(result)
    source_a_section = markdown.split("### 来源 `source-a` @ `v1`\n\n", 1)[1].split(
        "### 来源 `source-z` @ `v2`\n\n", 1
    )[0]
    source_z_section = markdown.split("### 来源 `source-z` @ `v2`\n\n", 1)[1]

    assert [edge.id for edge in result.edges] == ["claim-a", "claim-z"]
    assert markdown.count("### 来源 `source-a` @ `v1`") == 1
    assert markdown.count("### 来源 `source-z` @ `v2`") == 1
    assert markdown.index("### 来源 `source-a` @ `v1`") < markdown.index("### 来源 `source-z` @ `v2`")
    assert "- 目标关系：`药物甲` (`subject`) → `关联` → `症状乙` (`object`)" in markdown
    assert "papers/source-a.md#table-1" in source_a_section
    assert "papers/source-z.md#results" in source_z_section
    assert "  - `title`：`来源 A`" in source_a_section
    assert "  - `title`：`来源 Z`" in source_z_section
    assert "- 极性：uncertain；置信度：0.55" in markdown
    assert "- 极性：supports；置信度：0.9" in markdown
    assert "```text\n药物甲与症状乙存在相关性。\n```" in source_a_section
    assert "```text\n药物甲与症状乙的关联得到支持。\n```" in source_z_section


def test_relation_source_markdown_marks_missing_source_and_empty_original_text():
    graph = EvidenceGraph(
        sources=(EvidenceSource(id="known-paper", version="v1"),),
        claims=(
            _claim(
                "missing-source",
                "subject",
                "关联",
                "object",
                "unknown-paper",
                "v9",
                "无法归属的原文片段。",
            ),
            _claim("empty-text", "subject", "关联", "object", "known-paper", "v1", ""),
        ),
    )

    result = compare_relation_sources(graph, "subject", "关联", "object")
    references = {edge.id: edge.provenance[0] for edge in result.edges}
    markdown = render_relation_source_comparison_markdown(result)

    assert references["missing-source"].resolution == "missing"
    assert references["empty-text"].resolution == "resolved"
    assert "未匹配到来源记录" in markdown
    assert "原文片段（未归属到已匹配来源）：" in markdown
    assert "无法归属的原文片段。" in markdown
    assert "原文片段：未收录。" in markdown
    assert markdown.count("- 定位：未收录") == 2
