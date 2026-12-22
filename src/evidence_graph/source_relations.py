"""Find relationships attributable to one explicitly resolved evidence source.

Exact source IDs take priority over exact links and normalized titles. A title
fragment is used only when no exact match exists. Multiple source records,
including different versions of one ID, require explicit selection rather than
merging their relationships or choosing a version automatically.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Literal

from evidence_graph.ingest import normalize_label
from evidence_graph.models import USAGE_NOTICE, Entity, EvidenceGraph, EvidenceSource, StrictModel
from evidence_graph.relationships import (
    RelationshipEdge,
    _append_comparison_claim,
    _markdown_code,
    _markdown_locator,
    _resolve_edge,
)

SourceRelationStatus = Literal["ok", "no_match", "ambiguous", "no_relationships"]


class SourceRelationResult(StrictModel):
    """Source selection and its attributable relationships.

    Candidates are full source records, identified by both ID and version. Retry
    with a candidate's ID and ``source_version`` to select it explicitly. ``edges``
    contains only provenance resolved to the selected source; ``unresolved_edges``
    preserves relevant unresolved citations without attributing them to a source
    version. ``nodes`` covers entities referenced by either edge collection.
    """

    schema_version: Literal["1"] = "1"
    disclaimer: str = USAGE_NOTICE
    source_query: str
    source_version: str | None = None
    status: SourceRelationStatus
    candidates: tuple[EvidenceSource, ...] = ()
    selected_source: EvidenceSource | None = None
    sources: tuple[EvidenceSource, ...] = ()
    nodes: tuple[Entity, ...] = ()
    edges: tuple[RelationshipEdge, ...] = ()
    unresolved_edges: tuple[RelationshipEdge, ...] = ()
    message: str = ""

    def stable_json(self) -> str:
        """Return a deterministic, human-readable JSON representation."""

        return self.model_dump_json(indent=2)


def _source_key(source: EvidenceSource) -> tuple[str, str, str, tuple[tuple[str, str], ...]]:
    return source.id, source.version, source.locator, tuple(sorted(source.metadata.items()))


def _match_sources(graph: EvidenceGraph, query: str) -> tuple[EvidenceSource, ...]:
    text = query.strip()
    if not text:
        return ()

    sources = tuple(sorted(graph.sources, key=_source_key))
    exact_ids = tuple(source for source in sources if source.id == text)
    if exact_ids:
        return exact_ids

    normalized_query = normalize_label(text)
    exact_matches: list[EvidenceSource] = []
    partial_titles: list[EvidenceSource] = []
    for source in sources:
        references = (source.locator, *(source.metadata.get(key, "") for key in ("url", "link", "source_url", "source")))
        title = normalize_label(source.metadata.get("title", ""))
        if any(reference.strip() == text for reference in references) or title == normalized_query:
            exact_matches.append(source)
        elif title and normalized_query in title:
            partial_titles.append(source)
    return tuple(exact_matches or partial_titles)


def _source_edges(
    graph: EvidenceGraph,
    source_id: str,
    source_version: str | None,
    *,
    selected: bool,
) -> tuple[tuple[RelationshipEdge, ...], tuple[RelationshipEdge, ...]]:
    sources_by_key = {(source.id, source.version): source for source in graph.sources}
    sources_by_id: dict[str, list[EvidenceSource]] = defaultdict(list)
    for source in graph.sources:
        sources_by_id[source.id].append(source)

    edges: list[RelationshipEdge] = []
    unresolved_edges: list[RelationshipEdge] = []
    for claim in sorted(graph.claims, key=lambda item: item.id):
        edge = _resolve_edge(claim, sources_by_key, sources_by_id)
        attributed = tuple(
            reference
            for reference in edge.provenance
            if selected
            and reference.resolution == "resolved"
            and (reference.source_id, reference.source_version) == (source_id, source_version)
        )
        unresolved = tuple(
            reference
            for reference in edge.provenance
            if reference.resolution != "resolved"
            and reference.source_id == source_id
            and (source_version is None or reference.source_version in (None, source_version))
        )
        if attributed:
            edges.append(edge.model_copy(update={"provenance": attributed}))
        if unresolved:
            unresolved_edges.append(edge.model_copy(update={"provenance": unresolved}))
    return tuple(edges), tuple(unresolved_edges)


def _edge_nodes(graph: EvidenceGraph, edges: tuple[RelationshipEdge, ...]) -> tuple[Entity, ...]:
    entity_ids = {entity_id for edge in edges for entity_id in (edge.subject_id, edge.object_id)}
    return tuple(sorted((entity for entity in graph.entities if entity.id in entity_ids), key=lambda item: item.id))


def _evidence_message(edges: tuple[RelationshipEdge, ...]) -> str:
    references = tuple(reference for edge in edges for reference in edge.provenance)
    empty_text = sum(not reference.text for reference in references)
    empty_locator = sum(not reference.locator for reference in references)
    messages: list[str] = []
    if empty_text:
        messages.append(f"{empty_text} 条出处未收录原文片段，不补造原文。")
    if empty_locator:
        messages.append(f"{empty_locator} 条出处未收录定位。")
    return "".join(messages)


def find_source_relations(
    graph: EvidenceGraph,
    source_query: str,
    *,
    source_version: str | None = None,
) -> SourceRelationResult:
    """Find claims cited to one uniquely matched source ID and version.

    Matching uses exact, case-sensitive IDs, then exact locator/reference strings
    or normalized exact titles, then normalized title fragments. URL paths are
    not case-folded. ``source_version`` filters the matches without ever selecting
    the newest version implicitly. All citations resolve against the full graph,
    so an unversioned citation to a multi-version source remains unresolved even
    after the caller selects one version. Other sources' citations are excluded.
    """

    query = source_query if isinstance(source_query, str) else ""
    version = source_version if isinstance(source_version, str) else None
    candidates = _match_sources(graph, query)
    if source_version is not None:
        candidates = tuple(source for source in candidates if source.version == version)

    if len(candidates) > 1:
        return SourceRelationResult(
            disclaimer=graph.disclaimer,
            source_query=query,
            source_version=version,
            status="ambiguous",
            candidates=candidates,
            message="匹配来源不唯一，仅列出候选；请使用来源 ID 和版本明确选择，不合并候选来源的关系。",
        )

    if not candidates:
        _, unresolved = _source_edges(graph, query.strip(), version, selected=False)
        message = "未找到匹配来源记录。"
        if unresolved:
            message += "存在引用该标识的关系，但无法匹配来源记录，已单列为未归属关系。"
        return SourceRelationResult(
            disclaimer=graph.disclaimer,
            source_query=query,
            source_version=version,
            status="no_match",
            nodes=_edge_nodes(graph, unresolved),
            unresolved_edges=unresolved,
            message=message + _evidence_message(unresolved),
        )

    source = candidates[0]
    edges, unresolved = _source_edges(graph, source.id, source.version, selected=True)
    message = "已找到该来源的关系。" if edges else "已找到来源，但没有可确定归属于该版本的关系。"
    if unresolved:
        message += "另有引用该标识但来源或版本无法确定的关系，已单列且不归属于所选版本。"
    return SourceRelationResult(
        disclaimer=graph.disclaimer,
        source_query=query,
        source_version=version,
        status="ok" if edges else "no_relationships",
        candidates=candidates,
        selected_source=source,
        sources=(source,),
        nodes=_edge_nodes(graph, (*edges, *unresolved)),
        edges=edges,
        unresolved_edges=unresolved,
        message=message + _evidence_message((*edges, *unresolved)),
    )


def _append_source_markdown(lines: list[str], source: EvidenceSource) -> None:
    lines.extend((
        f"- 来源：{_markdown_code(source.id)} @ {_markdown_code(source.version)}",
        f"  - 标题：{_markdown_code(source.metadata['title']) if source.metadata.get('title') else '未收录'}",
        f"  - 定位：{_markdown_locator(source.locator)}",
    ))
    for key, value in sorted(source.metadata.items()):
        lines.append(f"  - {_markdown_code(key)}：{_markdown_code(value)}")


def render_source_relations_markdown(result: SourceRelationResult) -> str:
    """Render candidates, attributed claims, and unresolved evidence separately."""

    status = {
        "ok": "已找到来源关系",
        "no_match": "未找到匹配来源记录",
        "ambiguous": "匹配来源不唯一",
        "no_relationships": "没有可归属的关系",
    }[result.status]
    lines = [
        "# 来源关系检索",
        "",
        f"> {result.disclaimer} 本报告仅整理当前数据集已记录内容，不自动联网补充；不代表已核验原始出版物。",
        "",
        f"- 来源查询：{_markdown_code(result.source_query)}",
        f"- 状态：{status} ({result.status})",
        f"- 说明：{result.message or status}",
    ]
    if result.source_version is not None:
        lines.append(f"- 请求版本：{_markdown_code(result.source_version)}")

    if result.selected_source is not None:
        lines.extend(("", "## 已选来源", ""))
        _append_source_markdown(lines, result.selected_source)
    elif result.candidates:
        lines.extend(("", "## 候选来源", ""))
        for source in result.candidates:
            _append_source_markdown(lines, source)
        lines.extend(("", "请使用候选来源的 ID 重新查询；同一 ID 有多个版本时，必须同时明确选择版本。"))

    lines.extend(("", "## 已归属关系", ""))
    entity_by_id = {entity.id: entity for entity in result.nodes}
    if not result.edges:
        lines.append("没有可确定归属于所选来源的关系；不推断或补造关系。")
    for edge in result.edges:
        lines.extend((f"### 关系 {_markdown_code(edge.id)}", ""))
        _append_comparison_claim(lines, edge, entity_by_id)
        lines.append("")

    if result.unresolved_edges:
        lines.extend(("", "## 未归属关系", "", "以下出处无法确定来源记录或版本，不计入所选来源的已归属关系。", ""))
        for edge in result.unresolved_edges:
            lines.extend((f"### 关系 {_markdown_code(edge.id)}", ""))
            _append_comparison_claim(lines, edge, entity_by_id)
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_source_relations_json(result: SourceRelationResult) -> str:
    """Render the structured source relationship result with its status."""

    return result.stable_json()


__all__ = [
    "SourceRelationResult",
    "SourceRelationStatus",
    "find_source_relations",
    "render_source_relations_json",
    "render_source_relations_markdown",
]
