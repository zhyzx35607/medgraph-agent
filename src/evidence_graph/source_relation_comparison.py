"""Compare a concept's directly related claims across two evidence sources."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal

from evidence_graph.ingest import normalize_label
from evidence_graph.models import USAGE_NOTICE, Entity, EvidenceGraph, EvidenceSource, StrictModel
from evidence_graph.relationships import (
    RelationshipEdge,
    _append_comparison_claim,
    _markdown_code,
)
from evidence_graph.source_relations import SourceRelationResult, find_source_relations

SourceRelationComparisonStatus = Literal[
    "ok",
    "no_match_concept",
    "ambiguous_source",
    "no_match_source",
    "same_source",
    "no_relationships",
]


class SourceRelationGroup(StrictModel):
    """Claims sharing one directed subject-predicate-object triple."""

    subject_id: str
    predicate: str
    object_id: str
    first_edges: tuple[RelationshipEdge, ...] = ()
    second_edges: tuple[RelationshipEdge, ...] = ()


class SourceRelationComparison(StrictModel):
    """Direct relationship comparison while retaining both source resolutions."""

    schema_version: Literal["1"] = "1"
    disclaimer: str = USAGE_NOTICE
    concept_query: str
    matched_entity_ids: tuple[str, ...] = ()
    first_source_result: SourceRelationResult
    second_source_result: SourceRelationResult
    status: SourceRelationComparisonStatus
    shared: tuple[SourceRelationGroup, ...] = ()
    first_only: tuple[SourceRelationGroup, ...] = ()
    second_only: tuple[SourceRelationGroup, ...] = ()
    nodes: tuple[Entity, ...] = ()
    message: str = ""

    def stable_json(self) -> str:
        """Return a deterministic, human-readable JSON representation."""

        return self.model_dump_json(indent=2)


def _match_concept_entities(graph: EvidenceGraph, query: str) -> tuple[str, ...]:
    text = query.strip()
    by_id = tuple(sorted(entity.id for entity in graph.entities if entity.id == text))
    if by_id:
        return by_id

    normalized = normalize_label(text)
    if not normalized:
        return ()
    exact = {
        entity.id
        for entity in graph.entities
        if normalized
        in {
            normalize_label(entity.label),
            normalize_label(entity.normalized_label),
            *(normalize_label(alias) for alias in entity.aliases),
        }
    }
    return tuple(sorted(exact))


def _concept_edges(edges: tuple[RelationshipEdge, ...], entity_ids: set[str]) -> tuple[RelationshipEdge, ...]:
    return tuple(
        edge
        for edge in edges
        if edge.subject_id in entity_ids or edge.object_id in entity_ids
    )


def _edge_groups(edges: tuple[RelationshipEdge, ...]) -> dict[tuple[str, str, str], tuple[RelationshipEdge, ...]]:
    groups: dict[tuple[str, str, str], list[RelationshipEdge]] = defaultdict(list)
    for edge in edges:
        groups[(edge.subject_id, edge.predicate, edge.object_id)].append(edge)
    return {
        key: tuple(sorted(group, key=lambda edge: edge.id))
        for key, group in groups.items()
    }


def _group_sort_key(group: SourceRelationGroup) -> tuple[str, str, str]:
    return group.subject_id, group.predicate, group.object_id


def _source_label(source: EvidenceSource | None, query: str) -> str:
    if source is None:
        return query
    return f"{source.id} @ {source.version}"


def compare_source_relations(
    graph: EvidenceGraph,
    concept_query: str,
    first_source_query: str,
    second_source_query: str,
    first_source_version: str | None = None,
    second_source_version: str | None = None,
) -> SourceRelationComparison:
    """Compare the direct claims around one exact-matched concept in two sources.

    Entity IDs take priority, followed by normalized exact labels and aliases.
    Each source uses :func:`find_source_relations`, preserving its explicit
    no-match and ambiguity behavior and never selecting a version implicitly.
    Claims are grouped by directed triples while every individual edge and its
    polarity, confidence, and provenance remain available in the group.
    """

    query = concept_query if isinstance(concept_query, str) else ""
    first_result = find_source_relations(
        graph,
        first_source_query,
        source_version=first_source_version,
    )
    second_result = find_source_relations(
        graph,
        second_source_query,
        source_version=second_source_version,
    )
    matched_entity_ids = _match_concept_entities(graph, query)

    status: SourceRelationComparisonStatus
    message: str
    source_results = (first_result, second_result)
    if any(result.status == "ambiguous" for result in source_results):
        status = "ambiguous_source"
        message = "至少一个来源查询匹配多个来源或版本；请按候选 ID 和版本重新选择。"
    elif any(result.status == "no_match" for result in source_results):
        status = "no_match_source"
        message = "至少一个来源查询未匹配来源记录；请核对来源 ID、标题或版本。"
    elif (
        first_result.selected_source is not None
        and second_result.selected_source is not None
        and (first_result.selected_source.id, first_result.selected_source.version)
        == (second_result.selected_source.id, second_result.selected_source.version)
    ):
        status = "same_source"
        message = "两侧解析到同一来源版本；无法形成两个不同来源的对照。"
    elif not matched_entity_ids:
        status = "no_match_concept"
        message = "未找到精确匹配的概念 ID、标签或别名；未使用部分匹配。"
    else:
        status = "ok"
        message = "仅比较两侧来源中可明确归属的该概念直接关系。"

    first_groups: dict[tuple[str, str, str], tuple[RelationshipEdge, ...]] = {}
    second_groups: dict[tuple[str, str, str], tuple[RelationshipEdge, ...]] = {}
    if status == "ok":
        concept_ids = set(matched_entity_ids)
        first_edges = _concept_edges(first_result.edges, concept_ids)
        second_edges = _concept_edges(second_result.edges, concept_ids)
        first_groups = _edge_groups(first_edges)
        second_groups = _edge_groups(second_edges)
        if not first_groups and not second_groups:
            status = "no_relationships"
            message = "两侧来源均没有可明确归属且直接关联该概念的已记录关系。"
        elif first_groups or second_groups:
            message += "空分组只表示当前图谱中没有相应记录，不代表关系不存在或被来源否定。"

    shared_keys = first_groups.keys() & second_groups.keys()
    first_only_keys = first_groups.keys() - second_groups.keys()
    second_only_keys = second_groups.keys() - first_groups.keys()

    def build_group(key: tuple[str, str, str]) -> SourceRelationGroup:
        return SourceRelationGroup(
            subject_id=key[0],
            predicate=key[1],
            object_id=key[2],
            first_edges=first_groups.get(key, ()),
            second_edges=second_groups.get(key, ()),
        )

    groups = tuple(
        build_group(key)
        for key in sorted(shared_keys)
    ), tuple(
        build_group(key)
        for key in sorted(first_only_keys)
    ), tuple(
        build_group(key)
        for key in sorted(second_only_keys)
    )
    related_entity_ids = set(matched_entity_ids)
    for group_set in groups:
        for group in group_set:
            related_entity_ids.update((group.subject_id, group.object_id))
    nodes = tuple(
        sorted((entity for entity in graph.entities if entity.id in related_entity_ids), key=lambda item: item.id)
    )

    return SourceRelationComparison(
        disclaimer=graph.disclaimer,
        concept_query=query,
        matched_entity_ids=matched_entity_ids,
        first_source_result=first_result,
        second_source_result=second_result,
        status=status,
        shared=groups[0],
        first_only=groups[1],
        second_only=groups[2],
        nodes=nodes,
        message=message,
    )


def render_source_relation_comparison_markdown(result: SourceRelationComparison) -> str:
    """Render grouped triples and all source-specific claim evidence."""

    status_labels = {
        "ok": "已完成对照",
        "no_match_concept": "未找到匹配概念",
        "ambiguous_source": "来源匹配不唯一",
        "no_match_source": "未匹配来源",
        "same_source": "两侧为同一来源版本",
        "no_relationships": "没有可对照的直接关系",
    }
    lines = [
        "# 概念来源关系对照",
        "",
        (
            f"> {result.disclaimer} 本报告只整理当前图谱中可明确归属的记录；"
            "某关系未记录不代表关系不存在，也不代表来源否定该关系。"
        ),
        "",
        f"- 概念查询：{_markdown_code(result.concept_query)}",
        f"- 匹配概念 ID：{', '.join(_markdown_code(item) for item in result.matched_entity_ids) or '无'}",
        f"- 状态：{status_labels[result.status]} ({result.status})",
        f"- 说明：{result.message or status_labels[result.status]}",
        f"- 第一来源：{_markdown_code(_source_label(result.first_source_result.selected_source, result.first_source_result.source_query))} ({result.first_source_result.status})",
        f"- 第二来源：{_markdown_code(_source_label(result.second_source_result.selected_source, result.second_source_result.source_query))} ({result.second_source_result.status})",
    ]
    for heading, source_result in (
        ("第一来源候选", result.first_source_result),
        ("第二来源候选", result.second_source_result),
    ):
        if source_result.candidates and source_result.selected_source is None:
            lines.extend(("", f"## {heading}"))
            for source in source_result.candidates:
                title = source.metadata.get("title", "")
                lines.append(
                    f"- {_markdown_code(source.id)} @ {_markdown_code(source.version)}"
                    f"；标题：{_markdown_code(title) if title else '未收录'}"
                )

    entity_by_id = {entity.id: entity for entity in result.nodes}
    sections = (
        ("两侧均有记录的关系三元组", result.shared),
        ("仅第一来源有记录的关系三元组", result.first_only),
        ("仅第二来源有记录的关系三元组", result.second_only),
    )
    source_labels = (
        _source_label(result.first_source_result.selected_source, result.first_source_result.source_query),
        _source_label(result.second_source_result.selected_source, result.second_source_result.source_query),
    )
    for title, groups in sections:
        lines.extend(("", f"## {title}", ""))
        if not groups:
            lines.append("无对应记录；这不是关于关系真伪或否定的结论。")
            continue
        for group in sorted(groups, key=_group_sort_key):
            subject = entity_by_id.get(group.subject_id)
            obj = entity_by_id.get(group.object_id)
            subject_label = subject.label if subject else group.subject_id
            object_label = obj.label if obj else group.object_id
            lines.extend((
                (
                    f"### {_markdown_code(subject_label)} ({_markdown_code(group.subject_id)}) → "
                    f"{_markdown_code(group.predicate)} → {_markdown_code(object_label)} ({_markdown_code(group.object_id)})"
                ),
                "",
            ))
            for side_label, source_label, edges in (
                ("第一来源", source_labels[0], group.first_edges),
                ("第二来源", source_labels[1], group.second_edges),
            ):
                if not edges:
                    continue
                lines.extend((f"**{side_label}：{_markdown_code(source_label)}**", ""))
                for edge in edges:
                    lines.extend((f"- 关系记录：{_markdown_code(edge.id)}", ""))
                    _append_comparison_claim(lines, edge, entity_by_id)
                    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_source_relation_comparison_json(result: SourceRelationComparison) -> str:
    """Render the structured comparison as stable JSON."""

    return result.stable_json()


__all__ = [
    "SourceRelationComparison",
    "SourceRelationComparisonStatus",
    "SourceRelationGroup",
    "compare_source_relations",
    "render_source_relation_comparison_json",
    "render_source_relation_comparison_markdown",
]
