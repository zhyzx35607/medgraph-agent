"""Directed, bounded concept-path queries with claim provenance.

Entity lookup accepts an exact ID first and then normalized exact labels and
aliases. Ambiguous endpoint matches return candidate IDs for explicit selection.
"""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Literal

from pydantic import Field

from evidence_graph.ingest import normalize_label
from evidence_graph.models import USAGE_NOTICE, Claim, Entity, EvidenceGraph, EvidenceSource, StrictModel
from evidence_graph.relationships import (
    RelationshipEdge,
    _markdown_code,
    _markdown_fence,
    _markdown_locator,
    _resolve_edge,
)


class ConceptPath(StrictModel):
    """One simple directed path from a start entity to an end entity."""

    nodes: tuple[Entity, ...] = Field(min_length=1)
    edges: tuple[RelationshipEdge, ...] = ()
    hops: int = Field(ge=0)


ConceptPathStatus = Literal[
    "ok", "no_match", "ambiguous", "no_path", "unknown_source", "invalid_hops"
]


class ConceptPathResult(StrictModel):
    """Result of a bounded concept-path query and its optional source scope."""

    disclaimer: str = USAGE_NOTICE
    start_query: str
    end_query: str
    max_hops: int | None
    start_candidates: tuple[str, ...] = ()
    end_candidates: tuple[str, ...] = ()
    candidate_ids: tuple[str, ...] = ()
    source_ids: tuple[str, ...] | None = None
    unknown_source_ids: tuple[str, ...] = ()
    status: ConceptPathStatus
    paths: tuple[ConceptPath, ...] = ()
    message: str = ""

    def stable_json(self) -> str:
        """Return a deterministic, human-readable JSON representation."""

        return self.model_dump_json(indent=2)


def _query_text(value: object) -> str:
    """Convert a query to text without allowing malformed input to raise here."""

    return value if isinstance(value, str) else ""


def _match_entities(graph: EvidenceGraph, query: object) -> tuple[str, ...]:
    """Return all IDs matching an exact ID or normalized exact label/alias.

    IDs have priority over labels and aliases.  There is deliberately no
    substring fallback because a path query must not silently broaden a query.
    """

    text = _query_text(query)
    if not text.strip():
        return ()

    exact_ids = sorted({entity.id for entity in graph.entities if entity.id == text.strip()})
    if exact_ids:
        return tuple(exact_ids)

    normalized_query = normalize_label(text)
    if not normalized_query:
        return ()

    matches: set[str] = set()
    for entity in graph.entities:
        labels = (entity.label, entity.normalized_label, *entity.aliases)
        if any(normalize_label(label) == normalized_query for label in labels):
            matches.add(entity.id)
    return tuple(sorted(matches))


def _sources_for_resolution(
    graph: EvidenceGraph,
) -> tuple[dict[tuple[str, str], EvidenceSource], dict[str, list[EvidenceSource]]]:
    sources_by_key = {(source.id, source.version): source for source in graph.sources}
    sources_by_id: dict[str, list[EvidenceSource]] = defaultdict(list)
    for source in graph.sources:
        sources_by_id[source.id].append(source)
    return sources_by_key, sources_by_id


def _known_source_ids(graph: EvidenceGraph) -> set[str]:
    """Include registered source IDs and IDs retained by unresolved citations."""

    known_ids = {source.id for source in graph.sources}
    known_ids.update(span.source_id for claim in graph.claims for span in claim.provenance)
    return known_ids


def _claims_for_sources(
    graph: EvidenceGraph,
    source_ids: tuple[str, ...] | None,
) -> tuple[Claim, ...]:
    """Return claims restricted to citations in the requested source scope."""

    if source_ids is None:
        return graph.claims

    selected = set(source_ids)
    scoped_claims: list[Claim] = []
    for claim in graph.claims:
        provenance = tuple(span for span in claim.provenance if span.source_id in selected)
        if provenance:
            scoped_claims.append(claim.model_copy(update={"provenance": provenance}))
    return tuple(scoped_claims)


def _valid_adjacency(
    graph: EvidenceGraph,
    claims: tuple[Claim, ...] | None = None,
) -> tuple[dict[str, tuple[Claim, ...]], dict[str, Entity]]:
    """Build deterministic directed adjacency from claims between known entities."""

    entity_by_id = {entity.id: entity for entity in graph.entities}
    known_ids = set(entity_by_id)
    adjacency: dict[str, list[Claim]] = defaultdict(list)
    eligible_claims = graph.claims if claims is None else claims
    for claim in eligible_claims:
        if claim.subject_id in known_ids and claim.object_id in known_ids:
            adjacency[claim.subject_id].append(claim)
    return (
        {
            entity_id: tuple(
                sorted(claims, key=lambda item: (item.id, item.predicate, item.object_id, item.polarity))
            )
            for entity_id, claims in adjacency.items()
        },
        entity_by_id,
    )


def _paths_for_pair(
    start_id: str,
    end_id: str,
    max_hops: int,
    adjacency: dict[str, tuple[Claim, ...]],
    entity_by_id: dict[str, Entity],
    sources_by_key: dict[tuple[str, str], EvidenceSource],
    sources_by_id: dict[str, list[EvidenceSource]],
) -> tuple[ConceptPath, ...]:
    """Enumerate shortest simple directed paths for one endpoint pair."""

    if start_id == end_id:
        entity = entity_by_id[start_id]
        return (
            ConceptPath(
                nodes=(entity,),
                edges=(),
                hops=0,
            ),
        )

    queue: deque[tuple[str, tuple[str, ...], tuple[Claim, ...], frozenset[str]]] = deque(
        [(start_id, (start_id,), (), frozenset((start_id,)))]
    )
    paths: list[ConceptPath] = []
    signatures: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
    shortest_hops: int | None = None

    while queue:
        current_id, node_ids, claims, visited = queue.popleft()
        current_hops = len(claims)
        if current_hops >= max_hops or (
            shortest_hops is not None and current_hops >= shortest_hops
        ):
            continue
        for claim in adjacency.get(current_id, ()):
            next_id = claim.object_id
            if next_id in visited:
                continue
            next_hops = current_hops + 1
            if shortest_hops is not None and next_hops > shortest_hops:
                continue
            next_node_ids = (*node_ids, next_id)
            next_claims = (*claims, claim)
            if next_id == end_id:
                if shortest_hops is None:
                    shortest_hops = next_hops
                if next_hops != shortest_hops:
                    continue
                signature = (next_node_ids, tuple(item.id for item in next_claims))
                if signature in signatures:
                    continue
                signatures.add(signature)
                nodes = tuple(entity_by_id[entity_id] for entity_id in next_node_ids)
                edges = tuple(
                    _resolve_edge(item, sources_by_key, sources_by_id) for item in next_claims
                )
                paths.append(ConceptPath(nodes=nodes, edges=edges, hops=len(next_claims)))
                continue
            if shortest_hops is None or next_hops < shortest_hops:
                queue.append((next_id, next_node_ids, next_claims, visited | {next_id}))

    return tuple(
        sorted(
            paths,
            key=lambda path: (
                path.hops,
                tuple(node.id for node in path.nodes),
                tuple(edge.id for edge in path.edges),
            ),
        )
    )


def find_concept_paths(
    graph: EvidenceGraph,
    start_query: str,
    end_query: str,
    max_hops: int = 3,
    *,
    source_ids: tuple[str, ...] | list[str] | None = None,
) -> ConceptPathResult:
    """Find all shortest simple directed paths between matched endpoint entities.

    Matching checks an exact entity ID before normalized exact labels and aliases.
    Ambiguous queries return candidate IDs with no paths. ``source_ids`` scopes
    claims and their provenance by exact source ID; duplicate IDs are a union.
    Omitting the scope searches the full graph. Paths are shortest within the
    selected graph and ``max_hops`` bound.
    """

    start_text = _query_text(start_query)
    end_text = _query_text(end_query)
    requested_source_ids = (
        tuple(
            sorted(
                {
                    source_id.strip()
                    for source_id in source_ids
                    if isinstance(source_id, str) and source_id.strip()
                }
            )
        )
        if source_ids is not None
        else None
    )
    if not requested_source_ids:
        requested_source_ids = None
    result_hops: int | None = max_hops if isinstance(max_hops, int) and not isinstance(max_hops, bool) else None
    if isinstance(max_hops, bool) or not isinstance(max_hops, int) or max_hops < 1:
        return ConceptPathResult(
            disclaimer=graph.disclaimer,
            start_query=start_text,
            end_query=end_text,
            max_hops=result_hops,
            source_ids=requested_source_ids,
            status="invalid_hops",
            message="最大跳数无效，必须是正整数。",
        )

    unknown_source_ids = (
        tuple(sorted(set(requested_source_ids) - _known_source_ids(graph)))
        if requested_source_ids is not None
        else ()
    )
    if unknown_source_ids:
        unknown_text = "、".join(unknown_source_ids)
        return ConceptPathResult(
            disclaimer=graph.disclaimer,
            start_query=start_text,
            end_query=end_text,
            max_hops=max_hops,
            source_ids=requested_source_ids,
            unknown_source_ids=unknown_source_ids,
            status="unknown_source",
            message=(
                f"未找到指定来源 ID：{unknown_text}。未执行全库查询；"
                "请检查来源 ID 后重试。"
            ),
        )

    start_candidates = _match_entities(graph, start_text)
    end_candidates = _match_entities(graph, end_text)
    candidate_ids = tuple(sorted(set(start_candidates) | set(end_candidates)))
    if len(start_candidates) > 1 or len(end_candidates) > 1:
        candidates_text = "、".join(candidate_ids)
        return ConceptPathResult(
            disclaimer=graph.disclaimer,
            start_query=start_text,
            end_query=end_text,
            max_hops=max_hops,
            source_ids=requested_source_ids,
            start_candidates=start_candidates,
            end_candidates=end_candidates,
            candidate_ids=candidate_ids,
            status="ambiguous",
            message=f"匹配实体不唯一，无法确定单一路径。候选 ID：{candidates_text}。",
        )

    if not start_candidates or not end_candidates:
        missing = []
        if not start_candidates:
            missing.append("起点")
        if not end_candidates:
            missing.append("终点")
        return ConceptPathResult(
            disclaimer=graph.disclaimer,
            start_query=start_text,
            end_query=end_text,
            max_hops=max_hops,
            source_ids=requested_source_ids,
            start_candidates=start_candidates,
            end_candidates=end_candidates,
            candidate_ids=candidate_ids,
            status="no_match",
            message=f"未找到匹配实体：{'、'.join(missing)}。",
        )

    scoped_claims = _claims_for_sources(graph, requested_source_ids)
    adjacency, entity_by_id = _valid_adjacency(graph, scoped_claims)
    sources_by_key, sources_by_id = _sources_for_resolution(graph)
    paths = _paths_for_pair(
        start_candidates[0],
        end_candidates[0],
        max_hops,
        adjacency,
        entity_by_id,
        sources_by_key,
        sources_by_id,
    )
    if paths:
        return ConceptPathResult(
            disclaimer=graph.disclaimer,
            start_query=start_text,
            end_query=end_text,
            max_hops=max_hops,
            source_ids=requested_source_ids,
            start_candidates=start_candidates,
            end_candidates=end_candidates,
            candidate_ids=candidate_ids,
            status="ok",
            paths=paths,
            message=(
                "已找到路径。"
                if requested_source_ids is None
                else "已找到路径。路径仅使用所选来源范围内的关系及出处。"
            ),
        )

    return ConceptPathResult(
        disclaimer=graph.disclaimer,
        start_query=start_text,
        end_query=end_text,
        max_hops=max_hops,
        source_ids=requested_source_ids,
        start_candidates=start_candidates,
        end_candidates=end_candidates,
        candidate_ids=candidate_ids,
        status="no_path",
        message=(
            "无路径：在最大跳数范围内未找到有向路径。"
            if requested_source_ids is None
            else "无路径：在所选来源范围内、最大跳数范围内未找到有向路径。"
        ),
    )


def _status_text(status: ConceptPathStatus) -> str:
    return {
        "ok": "已找到路径",
        "no_match": "未找到匹配实体",
        "ambiguous": "匹配实体不唯一",
        "no_path": "无路径",
        "unknown_source": "未找到指定来源",
        "invalid_hops": "最大跳数无效",
    }[status]


def _append_edge_markdown(
    lines: list[str],
    edge: RelationshipEdge,
    entity_by_id: dict[str, Entity],
) -> None:
    subject = entity_by_id.get(edge.subject_id)
    obj = entity_by_id.get(edge.object_id)
    subject_label = subject.label if subject else edge.subject_id
    object_label = obj.label if obj else edge.object_id
    lines.append(
        f"- {_markdown_code(subject_label)} ({_markdown_code(edge.subject_id)}) "
        f"→ {_markdown_code(edge.predicate)} → "
        f"{_markdown_code(object_label)} ({_markdown_code(edge.object_id)})"
    )
    lines.append(f"  - 关系 ID：{_markdown_code(edge.id)}")
    lines.append(f"  - 极性：{edge.polarity}；置信度：{edge.confidence:g}")
    resolution_labels = {
        "resolved": "已匹配来源",
        "missing": "未匹配到来源记录",
        "ambiguous": "来源版本不唯一",
    }
    for index, reference in enumerate(edge.provenance, start=1):
        version = reference.source_version or "版本未确定"
        resolution = resolution_labels.get(reference.resolution, reference.resolution)
        lines.extend(
            (
                f"  - 证据 {index}：来源 {_markdown_code(reference.source_id)} @ {_markdown_code(version)}",
                f"    - 来源状态：{resolution} ({reference.resolution})",
                f"    - 定位：{_markdown_locator(reference.locator)}",
                f"    - 字符范围：[{reference.start}, {reference.end})",
            )
        )
        if reference.metadata:
            lines.append("    - 来源元数据：")
            for key, value in sorted(reference.metadata.items()):
                lines.append(f"      - {_markdown_code(key)}：{_markdown_code(value)}")
        if reference.text:
            fence = _markdown_fence(reference.text)
            lines.extend(("", "    原文片段：", "", f"    {fence}text"))
            lines.extend(f"    {line}" for line in reference.text.splitlines())
            lines.append(f"    {fence}")
        else:
            lines.append("    - 原文片段：未提供出处。")


def render_concept_path_markdown(result: ConceptPathResult) -> str:
    """Render a concept-path result as a cited Markdown report."""

    status = _status_text(result.status)
    lines = [
        "# 有向概念路径证据",
        "",
        f"> {result.disclaimer} 本报告仅整理当前数据集已记录内容，不自动联网补充。",
        "",
        f"- 起点查询：{_markdown_code(result.start_query)}",
        f"- 终点查询：{_markdown_code(result.end_query)}",
        f"- 最大跳数：{result.max_hops if result.max_hops is not None else '无效'}",
        (
            "- 来源范围：全部来源"
            if result.source_ids is None
            else f"- 来源范围：{', '.join(_markdown_code(item) for item in result.source_ids)}"
        ),
        f"- 状态：{status} ({result.status})",
        f"- 起点候选 ID：{', '.join(_markdown_code(item) for item in result.start_candidates) or '无'}",
        f"- 终点候选 ID：{', '.join(_markdown_code(item) for item in result.end_candidates) or '无'}",
        f"- 说明：{result.message or status}",
        "",
        "## 路径",
        "",
    ]
    if not result.paths:
        lines.append(result.message or status)
        return "\n".join(lines).rstrip() + "\n"

    for index, path in enumerate(result.paths, start=1):
        lines.extend((f"### 路径 {index}（{path.hops} 跳）", ""))
        lines.append("节点：")
        lines.append(
            " → ".join(f"{_markdown_code(node.label)} ({_markdown_code(node.id)})" for node in path.nodes)
        )
        lines.extend(("", "关系与出处：", ""))
        entity_by_id = {node.id: node for node in path.nodes}
        for edge in path.edges:
            _append_edge_markdown(lines, edge, entity_by_id)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_concept_path_json(result: ConceptPathResult) -> str:
    """Render a concept-path result using Pydantic's JSON encoder."""

    return result.model_dump_json(indent=2)


__all__ = [
    "ConceptPath",
    "ConceptPathResult",
    "ConceptPathStatus",
    "find_concept_paths",
    "render_concept_path_json",
    "render_concept_path_markdown",
]
