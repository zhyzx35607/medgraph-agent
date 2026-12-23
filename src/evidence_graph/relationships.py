"""Entity-centred relationship expansion and self-contained graph exports."""

from __future__ import annotations

import html
import json
import math
import re
from collections import defaultdict, deque
from typing import Literal
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree as ET

from pydantic import Field

from evidence_graph.ingest import normalize_label
from evidence_graph.models import (
    USAGE_NOTICE,
    Claim,
    Diagnostic,
    Entity,
    EvidenceGraph,
    EvidenceSource,
    ProvenanceSpan,
    StrictModel,
)


class RelationshipNode(Entity):
    depth: int = Field(ge=0)
    is_center: bool = False


class RelationshipProvenance(ProvenanceSpan):
    locator: str = ""
    metadata: dict[str, str] = Field(default_factory=dict)
    resolution: Literal["resolved", "missing", "ambiguous"] = "resolved"


class RelationshipEdge(Claim):
    provenance: tuple[RelationshipProvenance, ...] = Field(min_length=1)


class RelationshipGraph(StrictModel):
    schema_version: Literal["1"] = "1"
    disclaimer: str = USAGE_NOTICE
    query: str | None = None
    depth: Literal[1, 2] | None = None
    matched_entity_ids: tuple[str, ...] = ()
    status: Literal["ok", "no_match", "no_relationships"] = "ok"
    nodes: tuple[RelationshipNode, ...] = ()
    edges: tuple[RelationshipEdge, ...] = ()
    sources: tuple[EvidenceSource, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()

    def stable_json(self) -> str:
        return self.model_dump_json(indent=2)


class SharedNeighborEvidence(StrictModel):
    entity: Entity
    left_claims: tuple[RelationshipEdge, ...] = ()
    right_claims: tuple[RelationshipEdge, ...] = ()


class EntityComparison(StrictModel):
    disclaimer: str = USAGE_NOTICE
    left_query: str
    right_query: str
    left_matched_entity_ids: tuple[str, ...] = ()
    right_matched_entity_ids: tuple[str, ...] = ()
    matched_entities: tuple[Entity, ...] = ()
    status: Literal["ok", "no_match", "no_relationships"] = "ok"
    shared_neighbors: tuple[SharedNeighborEvidence, ...] = ()


class RelationSourceComparison(StrictModel):
    disclaimer: str = USAGE_NOTICE
    subject_id: str = Field(min_length=1)
    predicate: str = Field(min_length=1)
    object_id: str = Field(min_length=1)
    subject_label: str | None = None
    object_label: str | None = None
    status: Literal["ok", "no_relationships"] = "ok"
    edges: tuple[RelationshipEdge, ...] = ()


class RelationPath(StrictModel):
    nodes: tuple[Entity, ...] = Field(min_length=2)
    edges: tuple[RelationshipEdge, ...] = Field(min_length=1)
    hops: int = Field(ge=1)


RelationPathStatus = Literal["ok", "no_match", "no_relationships", "unknown_source", "invalid_hops"]


class RelationPathResult(StrictModel):
    disclaimer: str = USAGE_NOTICE
    start_query: str
    max_hops: int | None
    matched_entity_ids: tuple[str, ...] = ()
    source_ids: tuple[str, ...] | None = None
    unknown_source_ids: tuple[str, ...] = ()
    status: RelationPathStatus
    paths: tuple[RelationPath, ...] = ()
    message: str = ""

    def stable_json(self) -> str:
        return self.model_dump_json(indent=2)


def _match_entities(graph: EvidenceGraph, query: str) -> tuple[str, ...]:
    by_id = tuple(sorted(entity.id for entity in graph.entities if entity.id == query.strip()))
    if by_id:
        return by_id
    normalized = normalize_label(query)
    if not normalized:
        return ()
    exact: list[str] = []
    partial: list[str] = []
    for entity in graph.entities:
        labels = {normalize_label(label) for label in (entity.label, *entity.aliases)}
        labels.add(entity.normalized_label)
        if normalized in labels:
            exact.append(entity.id)
        elif any(normalized in label for label in labels):
            partial.append(entity.id)
    return tuple(sorted(exact or partial))


def _resolve_edge(
    claim: Claim,
    sources_by_key: dict[tuple[str, str], EvidenceSource],
    sources_by_id: dict[str, list[EvidenceSource]],
) -> RelationshipEdge:
    references: list[RelationshipProvenance] = []
    for span in claim.provenance:
        candidates = sources_by_id.get(span.source_id, [])
        source = sources_by_key.get((span.source_id, span.source_version))
        if span.source_version is None and len(candidates) == 1:
            source = candidates[0]
        resolution = "resolved" if source else "missing"
        if source is None and span.source_version is None and len(candidates) > 1:
            resolution = "ambiguous"
        references.append(
            RelationshipProvenance(
                **span.model_dump(exclude={"source_version"}),
                source_version=source.version if source else span.source_version,
                locator=source.locator if source else "",
                metadata=source.metadata if source else {},
                resolution=resolution,
            )
        )
    return RelationshipEdge(**claim.model_dump(exclude={"provenance"}), provenance=tuple(references))


def _build_relationship_graph(
    graph: EvidenceGraph,
    distances: dict[str, int],
    claims: tuple[Claim, ...],
    *,
    query: str | None,
    depth: Literal[1, 2] | None,
    matched_entity_ids: tuple[str, ...],
) -> RelationshipGraph:
    sources_by_key = {(source.id, source.version): source for source in graph.sources}
    sources_by_id: dict[str, list[EvidenceSource]] = defaultdict(list)
    for source in graph.sources:
        sources_by_id[source.id].append(source)
    edges = tuple(
        _resolve_edge(claim, sources_by_key, sources_by_id) for claim in sorted(claims, key=lambda item: item.id)
    )
    referenced_keys: set[tuple[str, str]] = set()
    for edge in edges:
        for reference in edge.provenance:
            if reference.source_version is not None:
                referenced_keys.add((reference.source_id, reference.source_version))
            else:
                referenced_keys.update((source.id, source.version) for source in sources_by_id[reference.source_id])
    sources = tuple(
        source
        for source in sorted(graph.sources, key=lambda item: (item.id, item.version))
        if query is None or (source.id, source.version) in referenced_keys
    )
    nodes = tuple(
        RelationshipNode(
            **entity.model_dump(), depth=distances[entity.id], is_center=entity.id in matched_entity_ids
        )
        for entity in sorted(graph.entities, key=lambda item: item.id)
        if entity.id in distances
    )
    status = "ok"
    if not nodes:
        status = "no_match"
    elif query is not None and not edges:
        status = "no_relationships"
    return RelationshipGraph(
        query=query,
        depth=depth,
        matched_entity_ids=matched_entity_ids,
        status=status,
        nodes=nodes,
        edges=edges,
        sources=sources,
        diagnostics=graph.diagnostics,
    )


def expand_relationships(graph: EvidenceGraph, entity: str, depth: int = 1) -> RelationshipGraph:
    """Expand one or two undirected hops while retaining each claim's original direction.

    Entity IDs take priority, followed by normalized exact labels/aliases and then
    substring labels/aliases. Every exact or substring match becomes a centre.
    A layer contains all incident claims of the preceding layer. Parallel claims,
    contradictory polarities, and distinct source versions remain separate edges.
    """
    if isinstance(depth, bool) or depth not in (1, 2):
        raise ValueError("depth must be 1 or 2")
    centres = _match_entities(graph, entity)
    entity_ids = {node.id for node in graph.entities}
    incident: dict[str, list[Claim]] = defaultdict(list)
    for claim in graph.claims:
        if claim.subject_id in entity_ids and claim.object_id in entity_ids:
            incident[claim.subject_id].append(claim)
            if claim.subject_id != claim.object_id:
                incident[claim.object_id].append(claim)
    distances = dict.fromkeys(centres, 0)
    selected: dict[str, Claim] = {}
    frontier = set(centres)
    for distance in range(1, depth + 1):
        next_frontier: set[str] = set()
        for entity_id in sorted(frontier):
            for claim in incident[entity_id]:
                selected[claim.id] = claim
                for neighbour in (claim.subject_id, claim.object_id):
                    if neighbour not in distances:
                        distances[neighbour] = distance
                        next_frontier.add(neighbour)
        frontier = next_frontier
    return _build_relationship_graph(
        graph,
        distances,
        tuple(selected.values()),
        query=entity,
        depth=depth,
        matched_entity_ids=centres,
    )


def find_relation_paths(
    graph: EvidenceGraph,
    start_query: str,
    max_hops: int = 3,
    *,
    source_ids: tuple[str, ...] | list[str] | None = None,
) -> RelationPathResult:
    """Find every simple directed path of up to ``max_hops`` from query matches.

    Matching follows :func:`expand_relationships`: exact IDs take priority,
    then normalized exact labels/aliases, then substring labels/aliases. All
    matches are starts. Paths include each reachable prefix, retain each claim's
    original direction and provenance, and are ordered by hops, node IDs, and
    edge IDs. An optional source scope filters provenance before traversal.
    """
    query = start_query if isinstance(start_query, str) else ""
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
    result_hops = max_hops if isinstance(max_hops, int) and not isinstance(max_hops, bool) else None
    if isinstance(max_hops, bool) or not isinstance(max_hops, int) or max_hops < 1:
        return RelationPathResult(
            disclaimer=graph.disclaimer,
            start_query=query,
            max_hops=result_hops,
            source_ids=requested_source_ids,
            status="invalid_hops",
            message="最大跳数无效，必须是正整数。",
        )

    known_source_ids = {source.id for source in graph.sources}
    known_source_ids.update(span.source_id for claim in graph.claims for span in claim.provenance)
    unknown_source_ids = (
        tuple(sorted(set(requested_source_ids) - known_source_ids))
        if requested_source_ids is not None
        else ()
    )
    if unknown_source_ids:
        unknown_text = "、".join(unknown_source_ids)
        return RelationPathResult(
            disclaimer=graph.disclaimer,
            start_query=query,
            max_hops=max_hops,
            source_ids=requested_source_ids,
            unknown_source_ids=unknown_source_ids,
            status="unknown_source",
            message=(
                f"未找到指定来源 ID：{unknown_text}。未执行全库查询；"
                "请检查来源 ID 后重试。"
            ),
        )

    matched_entity_ids = _match_entities(graph, query)
    base_result = {
        "disclaimer": graph.disclaimer,
        "start_query": query,
        "max_hops": max_hops,
        "matched_entity_ids": matched_entity_ids,
        "source_ids": requested_source_ids,
    }
    if not matched_entity_ids:
        return RelationPathResult(
            **base_result,
            status="no_match",
            message="未找到匹配的起点实体。",
        )

    selected_source_ids = set(requested_source_ids or ())
    eligible_claims: list[Claim] = []
    for claim in graph.claims:
        if requested_source_ids is None:
            eligible_claims.append(claim)
            continue
        provenance = tuple(span for span in claim.provenance if span.source_id in selected_source_ids)
        if provenance:
            eligible_claims.append(claim.model_copy(update={"provenance": provenance}))

    entity_by_id = {entity.id: entity for entity in graph.entities}
    valid_entity_ids = set(entity_by_id)
    adjacency: dict[str, list[Claim]] = defaultdict(list)
    for claim in eligible_claims:
        if claim.subject_id in valid_entity_ids and claim.object_id in valid_entity_ids:
            adjacency[claim.subject_id].append(claim)
    for claims in adjacency.values():
        claims.sort(key=lambda item: (item.id, item.predicate, item.object_id, item.polarity))

    sources_by_key = {(source.id, source.version): source for source in graph.sources}
    sources_by_id: dict[str, list[EvidenceSource]] = defaultdict(list)
    for source in graph.sources:
        sources_by_id[source.id].append(source)

    paths: list[RelationPath] = []
    signatures: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
    queue: deque[tuple[str, tuple[str, ...], tuple[Claim, ...], frozenset[str]]] = deque(
        (entity_id, (entity_id,), (), frozenset((entity_id,)))
        for entity_id in matched_entity_ids
    )
    while queue:
        current_id, node_ids, claims, visited = queue.popleft()
        if len(claims) >= max_hops:
            continue
        for claim in adjacency.get(current_id, ()):
            next_id = claim.object_id
            if next_id in visited:
                continue
            next_node_ids = (*node_ids, next_id)
            next_claims = (*claims, claim)
            signature = (next_node_ids, tuple(item.id for item in next_claims))
            if signature in signatures:
                continue
            signatures.add(signature)
            paths.append(
                RelationPath(
                    nodes=tuple(entity_by_id[node_id] for node_id in next_node_ids),
                    edges=tuple(_resolve_edge(item, sources_by_key, sources_by_id) for item in next_claims),
                    hops=len(next_claims),
                )
            )
            queue.append((next_id, next_node_ids, next_claims, visited | {next_id}))

    ordered_paths = tuple(
        sorted(
            paths,
            key=lambda path: (
                path.hops,
                tuple(node.id for node in path.nodes),
                tuple(edge.id for edge in path.edges),
            ),
        )
    )
    if not ordered_paths:
        return RelationPathResult(
            **base_result,
            status="no_relationships",
            message="未找到最大跳数范围内的有向关系路径。",
        )
    return RelationPathResult(
        **base_result,
        status="ok",
        paths=ordered_paths,
        message=(
            "已找到有向关系路径。"
            if requested_source_ids is None
            else "已找到有向关系路径；路径仅使用所选来源范围内的关系及出处。"
        ),
    )


def compare_entities(graph: EvidenceGraph, left_query: str, right_query: str) -> EntityComparison:
    """Compare one-hop neighborhoods and retain evidence for shared neighbors."""
    left_centres = _match_entities(graph, left_query)
    right_centres = _match_entities(graph, right_query)
    left_center_ids = set(left_centres)
    right_center_ids = set(right_centres)
    entity_by_id = {entity.id: entity for entity in graph.entities}
    valid_entity_ids = set(entity_by_id)
    valid_claims = tuple(
        claim
        for claim in graph.claims
        if claim.subject_id in valid_entity_ids and claim.object_id in valid_entity_ids
    )

    def neighbors(centres: set[str]) -> set[str]:
        return {
            neighbor_id
            for claim in valid_claims
            for center_id, neighbor_id in (
                (claim.subject_id, claim.object_id),
                (claim.object_id, claim.subject_id),
            )
            if center_id in centres
        }

    shared_ids = neighbors(left_center_ids) & neighbors(right_center_ids)
    shared_ids.difference_update(left_center_ids | right_center_ids)

    sources_by_key = {(source.id, source.version): source for source in graph.sources}
    sources_by_id: dict[str, list[EvidenceSource]] = defaultdict(list)
    for source in graph.sources:
        sources_by_id[source.id].append(source)

    shared_neighbors = []
    for neighbor_id in sorted(shared_ids):
        left_claims = tuple(
            _resolve_edge(claim, sources_by_key, sources_by_id)
            for claim in sorted(valid_claims, key=lambda item: item.id)
            if (claim.subject_id in left_center_ids and claim.object_id == neighbor_id)
            or (claim.object_id in left_center_ids and claim.subject_id == neighbor_id)
        )
        right_claims = tuple(
            _resolve_edge(claim, sources_by_key, sources_by_id)
            for claim in sorted(valid_claims, key=lambda item: item.id)
            if (claim.subject_id in right_center_ids and claim.object_id == neighbor_id)
            or (claim.object_id in right_center_ids and claim.subject_id == neighbor_id)
        )
        shared_neighbors.append(
            SharedNeighborEvidence(
                entity=entity_by_id[neighbor_id],
                left_claims=left_claims,
                right_claims=right_claims,
            )
        )

    status: Literal["ok", "no_match", "no_relationships"]
    if not left_centres or not right_centres:
        status = "no_match"
    elif not shared_neighbors:
        status = "no_relationships"
    else:
        status = "ok"
    return EntityComparison(
        disclaimer=graph.disclaimer,
        left_query=left_query,
        right_query=right_query,
        left_matched_entity_ids=left_centres,
        right_matched_entity_ids=right_centres,
        matched_entities=tuple(entity_by_id[entity_id] for entity_id in sorted(left_center_ids | right_center_ids)),
        status=status,
        shared_neighbors=tuple(shared_neighbors),
    )


def compare_relation_sources(
    graph: EvidenceGraph,
    subject_id: str,
    predicate: str,
    object_id: str,
) -> RelationSourceComparison:
    """Return evidence for claims matching the exact directed relation triple."""
    claims = tuple(
        sorted(
            (
                claim
                for claim in graph.claims
                if claim.subject_id == subject_id
                and claim.predicate == predicate
                and claim.object_id == object_id
            ),
            key=lambda claim: claim.id,
        )
    )
    sources_by_key = {(source.id, source.version): source for source in graph.sources}
    sources_by_id: dict[str, list[EvidenceSource]] = defaultdict(list)
    for source in graph.sources:
        sources_by_id[source.id].append(source)
    edges = tuple(_resolve_edge(claim, sources_by_key, sources_by_id) for claim in claims)
    entity_by_id = {entity.id: entity for entity in graph.entities}
    return RelationSourceComparison(
        disclaimer=graph.disclaimer,
        subject_id=subject_id,
        predicate=predicate,
        object_id=object_id,
        subject_label=entity_by_id[subject_id].label if subject_id in entity_by_id else None,
        object_label=entity_by_id[object_id].label if object_id in entity_by_id else None,
        status="ok" if edges else "no_relationships",
        edges=edges,
    )


def _as_relationship_graph(graph: EvidenceGraph | RelationshipGraph) -> RelationshipGraph:
    if isinstance(graph, RelationshipGraph):
        return graph
    return _build_relationship_graph(
        graph,
        {entity.id: 0 for entity in graph.entities},
        graph.claims,
        query=None,
        depth=None,
        matched_entity_ids=(),
    )


def render_json(graph: EvidenceGraph | RelationshipGraph) -> str:
    """Keep the ingestion JSON format for an unqueried EvidenceGraph."""
    return graph.stable_json()


_GRAPHML_NAMESPACE = "http://graphml.graphdrawing.org/xmlns"
_GRAPHML_XSI_NAMESPACE = "http://www.w3.org/2001/XMLSchema-instance"
_GRAPHML_SCHEMA_LOCATION = (
    f"{_GRAPHML_NAMESPACE} http://graphml.graphdrawing.org/xmlns/1.0/graphml.xsd"
)


def _graphml_tag(name: str) -> str:
    return f"{{{_GRAPHML_NAMESPACE}}}{name}"


def _graphml_json(value: object) -> str:
    """Encode JSON as deterministic ASCII text safe for XML 1.0."""
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _graphml_data(parent: ET.Element, key: str, value: object) -> None:
    element = ET.SubElement(parent, _graphml_tag("data"), {"key": key})
    if value is not None:
        text = str(value)
        if re.search(r"[\x00-\x08\x0B\x0C\x0E-\x1F\uD800-\uDFFF\uFFFE\uFFFF]", text):
            raise ValueError("GraphML 数据包含 XML 1.0 不支持的字符")
        element.text = text


def _graphml_key(root: ET.Element, key: str, target: str, name: str, value_type: str) -> None:
    ET.SubElement(
        root,
        _graphml_tag("key"),
        {
            "id": key,
            "for": target,
            "attr.name": name,
            "attr.type": value_type,
        },
    )


def _is_graphml_nmtoken(value: str) -> bool:
    """Return whether ``value`` uses only XML 1.0 NameChar characters."""
    if not value:
        return False

    def is_name_start(character: str) -> bool:
        codepoint = ord(character)
        return (
            character in ":_"
            or "A" <= character <= "Z"
            or "a" <= character <= "z"
            or 0xC0 <= codepoint <= 0xD6
            or 0xD8 <= codepoint <= 0xF6
            or 0xF8 <= codepoint <= 0x2FF
            or 0x370 <= codepoint <= 0x37D
            or 0x37F <= codepoint <= 0x1FFF
            or 0x200C <= codepoint <= 0x200D
            or 0x2070 <= codepoint <= 0x218F
            or 0x2C00 <= codepoint <= 0x2FEF
            or 0x3001 <= codepoint <= 0xD7FF
            or 0xF900 <= codepoint <= 0xFDCF
            or 0xFDF0 <= codepoint <= 0xFFFD
            or 0x10000 <= codepoint <= 0xEFFFF
        )

    return all(
        is_name_start(character)
        or character in "-."
        or "0" <= character <= "9"
        or ord(character) == 0xB7
        or 0x0300 <= ord(character) <= 0x036F
        or 0x203F <= ord(character) <= 0x2040
        for character in value
    )


def _graphml_identifier_maps(
    entity_ids: tuple[str, ...], claim_ids: tuple[str, ...], reserved_ids: tuple[str, ...]
) -> tuple[dict[str, str], dict[str, str]]:
    """Keep legal IDs intact and encode IDs that GraphML cannot represent."""
    safe_ids = {
        identifier
        for identifier in (*entity_ids, *claim_ids)
        if _is_graphml_nmtoken(identifier)
    }
    reserved = set(reserved_ids)
    used = safe_ids | reserved
    entity_map: dict[str, str] = {}
    for identifier in sorted(set(entity_ids)):
        if _is_graphml_nmtoken(identifier) and identifier not in reserved:
            entity_map[identifier] = identifier
            continue
        candidate = "id-" + identifier.encode("utf-8").hex()
        suffix = 1
        while candidate in used:
            suffix += 1
            candidate = f"id-{identifier.encode('utf-8').hex()}-{suffix}"
        entity_map[identifier] = candidate
        used.add(candidate)

    mapped_entity_ids = set(entity_map.values())
    claim_map: dict[str, str] = {}
    for identifier in sorted(set(claim_ids)):
        if (
            _is_graphml_nmtoken(identifier)
            and identifier not in reserved
            and identifier not in mapped_entity_ids
        ):
            claim_map[identifier] = identifier
            used.add(identifier)
            continue
        candidate = "id-" + identifier.encode("utf-8").hex()
        suffix = 1
        while candidate in used:
            suffix += 1
            candidate = f"id-{identifier.encode('utf-8').hex()}-{suffix}"
        claim_map[identifier] = candidate
        used.add(candidate)
    return entity_map, claim_map


def render_graphml(graph: EvidenceGraph | RelationshipGraph) -> str:
    """Render an evidence graph as standards-based GraphML.

    Legal entity and claim IDs become GraphML node and edge IDs. Other IDs are
    encoded deterministically, with original IDs retained in data fields.
    Claim direction is retained by using each claim's ``subject_id`` as
    ``source`` and ``object_id`` as ``target``. Every resolved provenance span
    is encoded as JSON in the edge's ``provenance`` data field, with source IDs
    and versions also available as JSON arrays for GraphML clients that do not
    inspect nested provenance fields.
    """
    view = _as_relationship_graph(graph)
    node_ids = tuple(node.id for node in view.nodes)
    if len(node_ids) != len(set(node_ids)):
        raise ValueError("GraphML 节点 ID 必须唯一")
    edge_ids = tuple(edge.id for edge in view.edges)
    if len(edge_ids) != len(set(edge_ids)):
        raise ValueError("GraphML 关系 ID 必须唯一")
    known_node_ids = set(node_ids)
    if any(
        edge.subject_id not in known_node_ids or edge.object_id not in known_node_ids
        for edge in view.edges
    ):
        raise ValueError("GraphML 关系端点必须引用已定义节点")

    root = ET.Element(
        _graphml_tag("graphml"),
        {
            f"{{{_GRAPHML_XSI_NAMESPACE}}}schemaLocation": _GRAPHML_SCHEMA_LOCATION,
        },
    )

    keys = (
        ("graph_schema_version", "graph", "schema_version", "string"),
        ("disclaimer", "graph", "disclaimer", "string"),
        ("query", "graph", "query", "string"),
        ("graph_depth", "graph", "depth", "int"),
        ("status", "graph", "status", "string"),
        ("matched_entity_ids", "graph", "matched_entity_ids", "string"),
        ("sources", "graph", "sources", "string"),
        ("diagnostics", "graph", "diagnostics", "string"),
        ("label", "node", "label", "string"),
        ("kind", "node", "kind", "string"),
        ("normalized_label", "node", "normalized_label", "string"),
        ("aliases", "node", "aliases", "string"),
        ("entity_id", "node", "entity_id", "string"),
        ("depth", "node", "depth", "int"),
        ("is_center", "node", "is_center", "boolean"),
        ("predicate", "edge", "predicate", "string"),
        ("polarity", "edge", "polarity", "string"),
        ("confidence", "edge", "confidence", "double"),
        ("interpretation", "edge", "interpretation", "string"),
        ("provenance", "edge", "provenance", "string"),
        ("claim_id", "edge", "claim_id", "string"),
        ("source_ids", "edge", "source_ids", "string"),
        ("source_versions", "edge", "source_versions", "string"),
        ("source_id", "edge", "source_id", "string"),
        ("source_version", "edge", "source_version", "string"),
    )
    endpoint_ids = tuple(
        endpoint_id
        for edge in view.edges
        for endpoint_id in (edge.subject_id, edge.object_id)
    )
    entity_ids = tuple(node.id for node in view.nodes) + endpoint_ids
    entity_id_map, claim_id_map = _graphml_identifier_maps(
        entity_ids,
        tuple(edge.id for edge in view.edges),
        ("G", *(key for key, _, _, _ in keys)),
    )
    for key, target, name, value_type in keys:
        _graphml_key(root, key, target, name, value_type)

    graph_element = ET.SubElement(
        root,
        _graphml_tag("graph"),
        {"id": "G", "edgedefault": "directed"},
    )
    _graphml_data(graph_element, "graph_schema_version", view.schema_version)
    _graphml_data(graph_element, "disclaimer", view.disclaimer)
    if view.query is not None:
        _graphml_data(graph_element, "query", view.query)
    if view.depth is not None:
        _graphml_data(graph_element, "graph_depth", view.depth)
    _graphml_data(graph_element, "status", view.status)
    _graphml_data(graph_element, "matched_entity_ids", _graphml_json(list(view.matched_entity_ids)))
    _graphml_data(
        graph_element,
        "sources",
        _graphml_json([source.model_dump(mode="json") for source in view.sources]),
    )
    _graphml_data(
        graph_element,
        "diagnostics",
        _graphml_json([diagnostic.model_dump(mode="json") for diagnostic in view.diagnostics]),
    )

    for node in sorted(view.nodes, key=lambda item: item.id):
        node_element = ET.SubElement(
            graph_element,
            _graphml_tag("node"),
            {"id": entity_id_map[node.id]},
        )
        _graphml_data(node_element, "label", node.label)
        _graphml_data(node_element, "kind", node.kind)
        _graphml_data(node_element, "normalized_label", node.normalized_label)
        _graphml_data(node_element, "aliases", _graphml_json(list(node.aliases)))
        _graphml_data(node_element, "entity_id", node.id)
        _graphml_data(node_element, "depth", node.depth)
        _graphml_data(node_element, "is_center", "true" if node.is_center else "false")

    for edge in sorted(
        view.edges,
        key=lambda item: (item.id, item.subject_id, item.object_id, item.predicate),
    ):
        edge_element = ET.SubElement(
            graph_element,
            _graphml_tag("edge"),
            {
                "id": claim_id_map[edge.id],
                "source": entity_id_map[edge.subject_id],
                "target": entity_id_map[edge.object_id],
            },
        )
        _graphml_data(edge_element, "claim_id", edge.id)
        _graphml_data(edge_element, "predicate", edge.predicate)
        _graphml_data(edge_element, "polarity", edge.polarity)
        _graphml_data(edge_element, "confidence", repr(edge.confidence))
        _graphml_data(edge_element, "interpretation", edge.interpretation)
        provenance = [reference.model_dump(mode="json") for reference in edge.provenance]
        _graphml_data(edge_element, "provenance", _graphml_json(provenance))
        _graphml_data(
            edge_element,
            "source_ids",
            _graphml_json([reference.source_id for reference in edge.provenance]),
        )
        _graphml_data(
            edge_element,
            "source_versions",
            _graphml_json([reference.source_version for reference in edge.provenance]),
        )
        if edge.provenance:
            _graphml_data(edge_element, "source_id", edge.provenance[0].source_id)
            _graphml_data(edge_element, "source_version", edge.provenance[0].source_version)

    return ET.tostring(root, encoding="utf-8", xml_declaration=True).decode("utf-8").replace(
        "\r", "&#13;"
    )


def _markdown_code(value: str) -> str:
    value = value.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    longest_run = max((len(match.group()) for match in re.finditer(r"`+", value)), default=0)
    fence = "`" * max(1, longest_run + 1)
    padding = " " if value.startswith(("`", " ")) or value.endswith(("`", " ")) else ""
    return f"{fence}{padding}{value}{padding}{fence}"


def _markdown_fence(value: str) -> str:
    longest_run = max((len(match.group()) for match in re.finditer(r"`+", value)), default=0)
    return "`" * max(3, longest_run + 1)


def _markdown_cell(value: str) -> str:
    value = " ".join(value.split())
    escaped: list[str] = []
    markdown_characters = "\\`*_{}[]()#+-.!|"
    html_entities = {"&": "&amp;", "<": "&lt;", ">": "&gt;"}
    for character in value:
        if character in markdown_characters:
            escaped.append("\\" + character)
        else:
            escaped.append(html_entities.get(character, character))
    return "".join(escaped)


def _markdown_locator(locator: str) -> str:
    try:
        parsed = urlsplit(locator)
    except ValueError:
        parsed = None
    if parsed is not None and parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        url = quote(locator, safe=":/?#[]@!$&'*+,;=%-._~")
        return f"[HTTP(S) 来源](<{url}>)"
    return _markdown_code(locator) if locator else "未收录"


def _append_comparison_claim(
    lines: list[str],
    edge: RelationshipEdge,
    entity_by_id: dict[str, Entity],
) -> None:
    subject = entity_by_id.get(edge.subject_id)
    obj = entity_by_id.get(edge.object_id)
    subject_label = subject.label if subject else edge.subject_id
    object_label = obj.label if obj else edge.object_id
    lines.extend((
        (
            f"- {_markdown_code(subject_label)} ({_markdown_code(edge.subject_id)}) "
            f"→ {_markdown_code(edge.predicate)} → "
            f"{_markdown_code(object_label)} ({_markdown_code(edge.object_id)})"
        ),
        f"  - 极性：{edge.polarity}；置信度：{edge.confidence:g}",
    ))
    for index, reference in enumerate(edge.provenance, start=1):
        version = reference.source_version or "版本未确定"
        resolution = {
            "resolved": "已匹配来源",
            "missing": "未匹配到来源记录",
            "ambiguous": "同一来源标识对应多个版本，无法确定",
        }[reference.resolution]
        lines.extend((
            f"  - 证据 {index}：来源 {_markdown_code(reference.source_id)} @ {_markdown_code(version)}",
            f"    - 来源状态：{resolution}",
            f"    - 定位：{_markdown_locator(reference.locator)}",
            f"    - 字符范围：[{reference.start}, {reference.end})",
        ))
        if reference.metadata:
            lines.append("    - 来源元数据：")
            for key, value in sorted(reference.metadata.items()):
                lines.append(f"      - {_markdown_code(key)}：{_markdown_code(value)}")
        if reference.text:
            quote_fence = _markdown_fence(reference.text)
            lines.extend((
                "",
                "    原文片段：",
                "",
                f"    {quote_fence}text",
                *(f"    {line}" for line in reference.text.splitlines()),
                f"    {quote_fence}",
            ))
        else:
            lines.append("    - 原文片段：未收录。")


def _comparison_relationships(
    claims: tuple[RelationshipEdge, ...],
    center_ids: tuple[str, ...],
    neighbor_id: str,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    center_set = set(center_ids)
    predicates: set[str] = set()
    directions: set[str] = set()
    for edge in claims:
        predicates.add(edge.predicate)
        if edge.subject_id in center_set and edge.object_id == neighbor_id:
            directions.add("中心 → 共同关联")
        elif edge.object_id in center_set and edge.subject_id == neighbor_id:
            directions.add("共同关联 → 中心")
    return tuple(sorted(predicates)), tuple(sorted(directions))


def _direction_comparison(left: tuple[str, ...], right: tuple[str, ...]) -> str:
    if left == right:
        return "同向"
    left_outgoing = "中心 → 共同关联" in left
    left_incoming = "共同关联 → 中心" in left
    right_outgoing = "中心 → 共同关联" in right
    right_incoming = "共同关联 → 中心" in right
    if left_outgoing and not left_incoming and right_incoming and not right_outgoing:
        return "反向"
    if left_incoming and not left_outgoing and right_outgoing and not right_incoming:
        return "反向"
    if set(left) & set(right):
        return "部分相同"
    return "不同"


def render_comparison_markdown(result: EntityComparison) -> str:
    """Render stable shared-neighbor comparison table and evidence details."""
    entity_by_id = {entity.id: entity for entity in result.matched_entities}
    entity_by_id.update({group.entity.id: group.entity for group in result.shared_neighbors})
    statuses = {
        "ok": "已找到共享邻居",
        "no_match": "至少一侧未找到匹配实体",
        "no_relationships": "已找到实体但没有共享邻居",
    }
    lines = [
        "# 共享邻居证据对照",
        "",
        f"> {result.disclaimer} 本报告仅整理当前数据集已记录内容，不自动联网补充。",
        "",
        f"- 左侧查询：{_markdown_code(result.left_query)}",
        f"- 右侧查询：{_markdown_code(result.right_query)}",
        f"- 状态：{statuses[result.status]}",
        "",
        "## 共享邻居",
        "",
    ]
    if not result.shared_neighbors:
        empty_message = (
            "至少一侧未找到匹配实体，无法比较共享邻居。"
            if result.status == "no_match"
            else "当前范围内没有共享邻居。"
        )
        lines.append(empty_message)
    else:
        lines.extend((
            "下表中的“共同关联”表示两侧都存在一跳关系连接，不表示两侧关系谓词或方向相同。",
            "",
            "| 共同关联对象 | 左侧关系类型 | 左侧方向 | 右侧关系类型 | 右侧方向 | 谓词对照 | 方向对照 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ))
        for group in result.shared_neighbors:
            left_predicates, left_directions = _comparison_relationships(
                group.left_claims, result.left_matched_entity_ids, group.entity.id
            )
            right_predicates, right_directions = _comparison_relationships(
                group.right_claims, result.right_matched_entity_ids, group.entity.id
            )
            predicate_comparison = "相同" if left_predicates == right_predicates else "不同"
            direction_comparison = _direction_comparison(left_directions, right_directions)
            values = (
                f"{group.entity.label} ({group.entity.id})",
                "、".join(left_predicates) or "未收录",
                "、".join(left_directions) or "未收录",
                "、".join(right_predicates) or "未收录",
                "、".join(right_directions) or "未收录",
                predicate_comparison,
                direction_comparison,
            )
            lines.append("| " + " | ".join(_markdown_cell(value) for value in values) + " |")
        lines.extend(("", "## 逐项来源与原文依据", ""))
    for group in result.shared_neighbors:
        entity = group.entity
        lines.extend((
            f"### {_markdown_code(entity.label)} ({_markdown_code(entity.id)})",
            "",
            "#### 左侧证据",
            "",
        ))
        if group.left_claims:
            for edge in group.left_claims:
                _append_comparison_claim(lines, edge, entity_by_id)
        else:
            lines.append("无关系记录。")
        lines.extend(("", "#### 右侧证据", ""))
        if group.right_claims:
            for edge in group.right_claims:
                _append_comparison_claim(lines, edge, entity_by_id)
        else:
            lines.append("无关系记录。")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_relation_source_comparison_markdown(result: RelationSourceComparison) -> str:
    """Render exact-triple evidence grouped by source ID and version."""
    subject_label = result.subject_label or result.subject_id
    object_label = result.object_label or result.object_id
    statuses = {
        "ok": "已找到关系证据",
        "no_relationships": "没有找到匹配的关系记录",
    }
    lines = [
        "# 关系来源对照",
        "",
        f"> {result.disclaimer} 本报告仅整理当前数据集已记录内容，不自动联网补充。",
        "",
        (
            f"- 目标关系：{_markdown_code(subject_label)} ({_markdown_code(result.subject_id)}) "
            f"→ {_markdown_code(result.predicate)} → "
            f"{_markdown_code(object_label)} ({_markdown_code(result.object_id)})"
        ),
        f"- 状态：{statuses[result.status]}",
        "",
        "## 按来源分组",
        "",
    ]
    if not result.edges:
        lines.append("当前数据集中没有完全匹配该方向关系的记录。")
        return "\n".join(lines).rstrip() + "\n"

    grouped: dict[
        tuple[str, str | None],
        list[tuple[RelationshipEdge, int, RelationshipProvenance]],
    ] = defaultdict(list)
    for edge in result.edges:
        for evidence_index, reference in enumerate(edge.provenance, start=1):
            grouped[(reference.source_id, reference.source_version)].append((edge, evidence_index, reference))

    resolution_labels = {
        "resolved": "已匹配来源",
        "missing": "未匹配到来源记录",
        "ambiguous": "同一来源标识对应多个版本，无法确定",
    }
    for (source_id, source_version), evidence_items in sorted(
        grouped.items(), key=lambda item: (item[0][0], item[0][1] or "")
    ):
        version_label = source_version or "版本未确定"
        lines.extend((
            f"### 来源 {_markdown_code(source_id)} @ {_markdown_code(version_label)}",
            "",
        ))
        for edge, evidence_index, reference in sorted(evidence_items, key=lambda item: (item[0].id, item[1])):
            lines.extend((
                (
                    f"#### 关系 {_markdown_code(edge.id)}："
                    f"{_markdown_code(subject_label)} ({_markdown_code(edge.subject_id)}) "
                    f"→ {_markdown_code(edge.predicate)} → "
                    f"{_markdown_code(object_label)} ({_markdown_code(edge.object_id)})"
                ),
                f"- 极性：{edge.polarity}；置信度：{edge.confidence:g}",
                f"- 证据 {evidence_index}：来源状态：{resolution_labels[reference.resolution]}",
                f"- 字符范围：[{reference.start}, {reference.end})",
                f"- 定位：{_markdown_locator(reference.locator)}",
            ))
            if reference.metadata:
                lines.append("- 来源元数据：")
                for key, value in sorted(reference.metadata.items()):
                    lines.append(f"  - {_markdown_code(key)}：{_markdown_code(value)}")
            if reference.text:
                quote_fence = _markdown_fence(reference.text)
                quote_label = (
                    "原文片段："
                    if reference.resolution == "resolved"
                    else "原文片段（未归属到已匹配来源）："
                )
                lines.extend((
                    "",
                    quote_label,
                    "",
                    f"{quote_fence}text",
                    *reference.text.splitlines(),
                    quote_fence,
                ))
            else:
                lines.append("原文片段：未收录。")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_markdown(graph: EvidenceGraph | RelationshipGraph) -> str:
    """Render a portable Markdown report with each claim's resolved evidence."""
    view = _as_relationship_graph(graph)
    nodes = {node.id: node for node in view.nodes}
    status = {
        "ok": "已找到关系" if view.edges else "已找到实体但没有关系",
        "no_match": "未找到匹配实体",
        "no_relationships": "已找到实体但没有关系",
    }[view.status]
    lines = [
        "# 实体证据报告",
        "",
        f"> {view.disclaimer} 本报告仅整理当前数据集已记录内容，不自动联网补充。",
        "",
        f"- 查询：{_markdown_code(view.query) if view.query is not None else '完整图谱'}",
        f"- 状态：{status}",
    ]
    if view.depth is not None:
        lines.append(f"- 展开层数：{view.depth}")

    lines.extend(("", "## 匹配实体", ""))
    if view.matched_entity_ids:
        for entity_id in view.matched_entity_ids:
            node = nodes.get(entity_id)
            label = node.label if node else entity_id
            lines.append(f"- {_markdown_code(entity_id)} — {_markdown_code(label)}")
    else:
        lines.append("- 无")

    lines.extend(("", "## 实体", "", "| ID | 名称 | 类型 | 层数 | 匹配中心 |", "| --- | --- | --- | ---: | :---: |"))
    if view.nodes:
        for node in view.nodes:
            lines.append(
                f"| {_markdown_cell(node.id)} | {_markdown_cell(node.label)} | {_markdown_cell(node.kind)} "
                f"| {node.depth} | {'是' if node.is_center else '否'} |"
            )
    else:
        lines.append("| — | 无实体 | — | — | — |")

    lines.extend(("", "## 关系与证据", ""))
    if not view.edges:
        lines.append("当前范围内没有关系。")
    for edge in view.edges:
        subject = nodes.get(edge.subject_id)
        obj = nodes.get(edge.object_id)
        subject_label = subject.label if subject else edge.subject_id
        object_label = obj.label if obj else edge.object_id
        lines.extend((
            (
                f"### {_markdown_code(edge.id)}：{_markdown_code(subject_label)} "
                f"({_markdown_code(edge.subject_id)}) → {_markdown_code(edge.predicate)} → "
                f"{_markdown_code(object_label)} ({_markdown_code(edge.object_id)})"
            ),
            "",
            f"- 极性：{edge.polarity}",
            f"- 置信度：{edge.confidence:g}",
            "",
        ))
        for index, reference in enumerate(edge.provenance, start=1):
            version = reference.source_version or "版本未确定"
            resolution = {
                "resolved": "已匹配来源",
                "missing": "未匹配到来源记录",
                "ambiguous": "同一来源标识对应多个版本，无法确定",
            }[reference.resolution]
            lines.extend((
                f"#### 证据 {index}",
                "",
                f"- 来源：{_markdown_code(reference.source_id)} @ {_markdown_code(version)}",
                f"- 来源状态：{resolution}",
                f"- 定位：{_markdown_locator(reference.locator)}",
                f"- 字符范围：[{reference.start}, {reference.end})",
            ))
            if reference.metadata:
                lines.append("- 来源元数据：")
                for key, value in sorted(reference.metadata.items()):
                    lines.append(f"  - {_markdown_code(key)}：{_markdown_code(value)}")
            if reference.text:
                quote_fence = _markdown_fence(reference.text)
                lines.extend(("", "原文片段：", "", quote_fence + "text", reference.text, quote_fence, ""))
            else:
                lines.extend(("", "原文片段：未收录。", ""))

    if view.diagnostics:
        lines.extend(("", "## 导入诊断", ""))
        for diagnostic in view.diagnostics:
            record = f"，记录 {diagnostic.record_index}" if diagnostic.record_index is not None else ""
            lines.append(
                f"- {diagnostic.severity} · {_markdown_code(diagnostic.code)}{record}："
                f"{_markdown_code(diagnostic.message)}"
            )
    return "\n".join(lines).rstrip() + "\n"


def render_citation_list_markdown(graph: EvidenceGraph | RelationshipGraph) -> str:
    """Render every provenance occurrence in the selected relationship view."""
    view = _as_relationship_graph(graph)
    nodes = {node.id: node for node in view.nodes}
    resolution_labels = {
        "resolved": "已匹配来源",
        "missing": "未匹配到来源记录",
        "ambiguous": "同一来源标识对应多个版本，无法确定",
    }
    status_labels = {
        "ok": "已找到关系",
        "no_match": "未找到匹配实体",
        "no_relationships": "已找到实体但没有关系",
    }
    query = _markdown_code(view.query) if view.query is not None else "完整图谱"
    lines = [
        f"# 引文列表：{query}",
        "",
        f"> {view.disclaimer} 以下仅列出当前输入关系记录所附的出处与原文，不自动联网或补充来源。",
        "",
        f"- 状态：{status_labels[view.status]}",
    ]
    if view.depth is not None:
        lines.append(f"- 关系展开层数：{view.depth}")
    lines.extend(("", "## 关系引文", ""))
    if not view.edges:
        lines.append("当前范围内没有可列出的关系引文。")
        return "\n".join(lines).rstrip() + "\n"

    occurrence = 0
    for edge in view.edges:
        subject = nodes.get(edge.subject_id)
        obj = nodes.get(edge.object_id)
        subject_label = subject.label if subject else edge.subject_id
        object_label = obj.label if obj else edge.object_id
        lines.extend((
            (
                f"### {_markdown_code(subject_label)} ({_markdown_code(edge.subject_id)}) "
                f"→ {_markdown_code(edge.predicate)} → "
                f"{_markdown_code(object_label)} ({_markdown_code(edge.object_id)})"
            ),
            "",
            f"- 极性：{edge.polarity}",
            f"- 置信度：{edge.confidence:g}",
            "",
        ))
        for evidence_index, reference in enumerate(edge.provenance, start=1):
            occurrence += 1
            version = reference.source_version or "版本未确定"
            lines.extend((
                f"#### 引文 {occurrence}",
                "",
                f"- 来源 ID：{_markdown_code(reference.source_id)}",
                f"- 来源版本：{_markdown_code(version)}",
                f"- 来源状态：{resolution_labels[reference.resolution]}",
                f"- 定位：{_markdown_locator(reference.locator)}",
                f"- 字符范围：[{reference.start}, {reference.end})",
                f"- 关系内证据序号：{evidence_index}",
            ))
            if reference.metadata:
                lines.append("- 来源元数据：")
                for key, value in sorted(reference.metadata.items()):
                    lines.append(f"  - {_markdown_code(key)}：{_markdown_code(value)}")
            else:
                lines.append("- 来源元数据：未收录。")
            if reference.text:
                quote_fence = _markdown_fence(reference.text)
                quote_label = "原文片段：" if reference.resolution == "resolved" else "原文片段（未归属到已匹配来源）："
                lines.extend((
                    "",
                    quote_label,
                    "",
                    f"{quote_fence}text",
                    reference.text,
                    quote_fence,
                ))
            else:
                lines.append("- 原文片段：未收录。")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_citation_list_terminal(graph: EvidenceGraph | RelationshipGraph) -> str:
    """Render every provenance occurrence as plain terminal text."""
    view = _as_relationship_graph(graph)
    nodes = {node.id: node for node in view.nodes}
    resolution_labels = {
        "resolved": "已匹配来源",
        "missing": "未匹配到来源记录",
        "ambiguous": "同一来源标识对应多个版本，无法确定",
    }
    status_labels = {
        "ok": "已找到关系",
        "no_match": "未找到匹配实体",
        "no_relationships": "已找到实体但没有关系",
    }
    query = view.query if view.query is not None else "完整图谱"
    lines = [
        f"引文列表：{query}",
        f"状态：{status_labels[view.status]}",
        "仅列出当前输入关系记录所附的出处与原文；不自动联网或补充来源。",
    ]
    if view.depth is not None:
        lines.append(f"关系展开层数：{view.depth}")
    if not view.edges:
        lines.append("当前范围内没有可列出的关系引文。")
        return "\n".join(lines) + "\n"

    occurrence = 0
    for edge in view.edges:
        subject = nodes.get(edge.subject_id)
        obj = nodes.get(edge.object_id)
        subject_label = subject.label if subject else edge.subject_id
        object_label = obj.label if obj else edge.object_id
        lines.extend((
            "",
            f"关系：{subject_label} ({edge.subject_id}) → {edge.predicate} → {object_label} ({edge.object_id})",
            f"极性：{edge.polarity}；置信度：{edge.confidence:g}",
        ))
        for reference in edge.provenance:
            occurrence += 1
            version = reference.source_version or "版本未确定"
            lines.extend((
                "",
                f"引文 {occurrence}",
                f"来源 ID：{reference.source_id}",
                f"来源版本：{version}",
                f"来源状态：{resolution_labels[reference.resolution]}",
                f"定位：{reference.locator or '未收录'}",
                f"字符范围：[{reference.start}, {reference.end})",
            ))
            if reference.metadata:
                lines.append("来源元数据：")
                lines.extend(f"  {key}: {value}" for key, value in sorted(reference.metadata.items()))
            else:
                lines.append("来源元数据：未收录。")
            if reference.text:
                quote_label = "原文片段：" if reference.resolution == "resolved" else "原文片段（未归属到已匹配来源）："
                lines.extend((quote_label, *(f"  {line}" for line in reference.text.split("\n"))))
            else:
                lines.append("原文片段：未收录。")
    return "\n".join(lines) + "\n"


def _mermaid_text(value: str) -> str:
    return (
        value.replace("&", "#amp;")
        .replace('"', "#quot;")
        .replace("<", "#lt;")
        .replace(">", "#gt;")
        .replace("`", "#96;")
        .replace("\\", "#92;")
        .replace("\r\n", "<br/>")
        .replace("\n", "<br/>")
        .replace("\r", "<br/>")
    )


def _source_label(reference: RelationshipProvenance) -> str:
    version = reference.source_version if reference.source_version is not None else "版本未确定"
    locator = reference.locator or "定位未提供"
    return (
        f"{reference.source_id} @{version} · {locator} · [{reference.start}, {reference.end})"
        f"\n{reference.text}"
    )


def render_mermaid(graph: EvidenceGraph | RelationshipGraph) -> str:
    view = _as_relationship_graph(graph)
    lines = ["flowchart LR", f"    %% {USAGE_NOTICE}"]
    identifiers = {node.id: f"entity_{index}" for index, node in enumerate(view.nodes, start=1)}
    for node in view.nodes:
        label = _mermaid_text(f"{node.label}\n{node.id}")
        lines.append(f'    {identifiers[node.id]}["{label}"]')
    for index, edge in enumerate(view.edges, start=1):
        claim_id = f"claim_{index}"
        label = f"{edge.predicate} · {edge.polarity} · {edge.confidence:g}"
        label += "\n" + "\n".join(_source_label(reference) for reference in edge.provenance)
        lines.append(f'    {claim_id}{{"{_mermaid_text(label)}"}}')
        subject = identifiers.get(edge.subject_id)
        obj = identifiers.get(edge.object_id)
        if subject and obj:
            lines.extend((f"    {subject} --> {claim_id}", f"    {claim_id} --> {obj}"))
    if view.matched_entity_ids:
        lines.append("    classDef center fill:#e1f1ee,stroke:#12695c,stroke-width:3px")
        centres = ",".join(identifiers[entity_id] for entity_id in view.matched_entity_ids)
        lines.append(f"    class {centres} center")
    if view.status == "no_match":
        lines.append('    empty["未找到匹配的实体。"]')
    elif view.status == "no_relationships":
        lines.append('    empty["已找到实体，当前范围内没有关系。"]')
    return "\n".join(lines) + "\n"


def _layout_nodes(view: RelationshipGraph) -> tuple[dict[str, tuple[float, float]], int, int]:
    groups: dict[int, list[RelationshipNode]] = defaultdict(list)
    for node in view.nodes:
        groups[node.depth].append(node)
    positions: dict[str, tuple[float, float]] = {}
    column_offset = 0
    max_rows = max((min(len(group), 16) for group in groups.values()), default=1)
    height = max(420, max_rows * 100 + 100)
    for distance in sorted(groups):
        group = sorted(groups[distance], key=lambda node: (node.label, node.id))
        columns = math.ceil(len(group) / 16)
        for index, node in enumerate(group):
            column, row = divmod(index, 16)
            rows = min(16, len(group) - column * 16)
            x = 130 + (column_offset + column) * 285
            y = (height - rows * 100) / 2 + row * 100 + 50
            positions[node.id] = (x, y)
        column_offset += columns
    return positions, max(800, column_offset * 285), height


def _graph_markup(view: RelationshipGraph) -> str:
    positions, width, height = _layout_nodes(view)
    pairs: dict[tuple[str, str], list[RelationshipEdge]] = defaultdict(list)
    for edge in view.edges:
        pairs[tuple(sorted((edge.subject_id, edge.object_id)))].append(edge)
    paths: list[str] = []
    buttons: list[str] = []
    for pair in sorted(pairs):
        for index, edge in enumerate(pairs[pair]):
            if edge.subject_id not in positions or edge.object_id not in positions:
                continue
            start_x, start_y = positions[edge.subject_id]
            end_x, end_y = positions[edge.object_id]
            offset = (index - (len(pairs[pair]) - 1) / 2) * 30
            if edge.subject_id == edge.object_id:
                path = (
                    f"M {start_x - 45:g} {start_y - 37:g} "
                    f"C {start_x - 100:g} {start_y - 110:g}, "
                    f"{start_x + 100:g} {start_y - 110:g}, {start_x + 45:g} {start_y - 37:g}"
                )
                label_x, label_y = start_x, start_y - 92
            else:
                dx, dy = end_x - start_x, end_y - start_y
                length = math.hypot(dx, dy)
                ux, uy = dx / length, dy / length
                start_scale = min(99 / abs(ux) if ux else math.inf, 39 / abs(uy) if uy else math.inf)
                end_scale = min(101 / abs(ux) if ux else math.inf, 41 / abs(uy) if uy else math.inf)
                label_x = (start_x + end_x) / 2 - uy * offset
                label_y = (start_y + end_y) / 2 + ux * offset
                path = (
                    f"M {start_x + ux * start_scale:g} {start_y + uy * start_scale:g} "
                    f"Q {label_x:g} {label_y:g}, "
                    f"{end_x - ux * end_scale:g} {end_y - uy * end_scale:g}"
                )
            edge_id = html.escape(edge.id, quote=True)
            paths.append(
                f'<path d="{path}" class="graph-edge {edge.polarity}" '
                f'data-edge-path="{edge_id}" marker-end="url(#arrow-{edge.polarity})"/>'
            )
            buttons.append(
                f'<button type="button" class="edge-label {edge.polarity}" data-edge-id="{edge_id}" '
                f'style="left:{label_x:g}px;top:{label_y:g}px" '
                f'title="{html.escape(edge.predicate + " · " + edge.polarity, quote=True)}">'
                f"{html.escape(edge.predicate)} · {edge.polarity}</button>"
            )
    node_buttons: list[str] = []
    for node in view.nodes:
        x, y = positions[node.id]
        center_class = " center" if node.is_center else ""
        node_buttons.append(
            f'<button type="button" class="graph-node{center_class}" '
            f'data-node-id="{html.escape(node.id, quote=True)}" '
            f'style="left:{x:g}px;top:{y:g}px">'
            f'<strong>{html.escape(node.label)}</strong>'
            f'<span>{html.escape(node.kind)} · 第 {node.depth} 层</span></button>'
        )
    markers = "".join(
        f'<marker id="arrow-{polarity}" viewBox="0 0 10 10" refX="9" refY="5" '
        f'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        f'<path d="M 0 0 L 10 5 L 0 10 z" fill="{color}"/></marker>'
        for polarity, color in (("supports", "#167665"), ("refutes", "#b34a49"), ("uncertain", "#8a6a20"))
    )
    return (
        f'<div class="graph-stage" style="width:{width}px;height:{height}px">'
        f'<svg class="graph-lines" width="{width}" height="{height}" aria-hidden="true">'
        f'<defs>{markers}</defs>{"".join(paths)}</svg>'
        f'{"".join(buttons)}{"".join(node_buttons)}</div>'
    )


def _claim_rows(view: RelationshipGraph) -> str:
    labels = {node.id: node.label for node in view.nodes}
    source_anchors = {
        (source.id, source.version): f"source_{index}" for index, source in enumerate(view.sources, start=1)
    }
    rows: list[str] = []
    for edge in view.edges:
        references: list[str] = []
        for reference in edge.provenance:
            source_label = (
                f"{html.escape(reference.source_id)} "
                f'@{html.escape(reference.source_version or "版本未确定")}'
            )
            anchor = source_anchors.get((reference.source_id, reference.source_version))
            source_link = f'<a href="#{anchor}">{source_label}</a>' if anchor else source_label
            references.append(
                f"<li>{source_link}<br>"
                f'<code>{html.escape(reference.locator or "定位未提供")}</code><br>'
                f'字符 [{reference.start}, {reference.end}) · {html.escape(reference.resolution)}'
                f'<blockquote>{html.escape(reference.text or "原文未收录")}</blockquote></li>'
            )
        rows.append(
            "<tr>"
            f'<td>{html.escape(labels.get(edge.subject_id, edge.subject_id))} → '
            f'{html.escape(labels.get(edge.object_id, edge.object_id))}</td>'
            f'<td><button type="button" class="text-button" '
            f'data-edge-id="{html.escape(edge.id, quote=True)}">{html.escape(edge.predicate)}</button>'
            f'<br>{html.escape(edge.polarity)} · {edge.confidence:g}</td>'
            f'<td><ul>{"".join(references)}</ul></td></tr>'
        )
    return "".join(rows) or '<tr><td colspan="3">当前范围内没有关系。</td></tr>'


def render_html(graph: EvidenceGraph | RelationshipGraph) -> str:
    """Render an offline interactive relationship graph with escaped embedded data."""
    view = _as_relationship_graph(graph)
    data = json.dumps(view.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))
    for character, escaped in (("&", "\\u0026"), ("<", "\\u003c"), (">", "\\u003e"),
                               ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        data = data.replace(character, escaped)
    status = "点击实体或关系，查看方向和证据来源。"
    if view.status == "no_match":
        status = "未找到匹配的实体。"
    elif view.status == "no_relationships":
        status = "已找到实体，当前范围内没有关系。"
    query_description = "完整导入图谱"
    if view.query is not None:
        query_description = f"检索 {view.query} · 展开 {view.depth} 层"
    source_rows = "".join(
        f'<tr id="source_{index}"><td>{html.escape(source.id)}</td><td>{html.escape(source.version)}</td>'
        f'<td><code>{html.escape(source.locator or "定位未提供")}</code></td>'
        f"<td>{html.escape(json.dumps(source.metadata, ensure_ascii=False, sort_keys=True))}</td></tr>"
        for index, source in enumerate(view.sources, start=1)
    ) or '<tr><td colspan="4">当前范围内没有来源。</td></tr>'
    diagnostics = "".join(
        f'<li>{html.escape(item.severity)} · {html.escape(item.code)} · {html.escape(item.message)}</li>'
        for item in view.diagnostics
    )
    diagnostic_section = f'<section><h2>导入诊断</h2><ul>{diagnostics}</ul></section>' if diagnostics else ""
    replacements = {
        "__GRAPH_DATA__": data,
        "__QUERY_DESCRIPTION__": html.escape(query_description),
        "__SUMMARY__": f"{len(view.nodes)} 个实体 · {len(view.edges)} 条关系 · {len(view.sources)} 个来源版本",
        "__STATUS__": status,
        "__GRAPH_MARKUP__": _graph_markup(view),
        "__CLAIM_ROWS__": _claim_rows(view),
        "__SOURCE_ROWS__": source_rows,
        "__DIAGNOSTICS__": diagnostic_section,
    }
    return re.sub(r"__[A-Z_]+__", lambda match: replacements[match.group()], _HTML_TEMPLATE)


_HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>实体关系证据图</title>
<style>
:root { color-scheme: light; font-family: "Atkinson Hyperlegible Next", system-ui, sans-serif; color: #203b46; background: #f4f7f6; }
* { box-sizing: border-box; }
body { margin: 0; padding: 32px; }
header, main { max-width: 1600px; margin: auto; }
h1 { font-size: 1.8rem; margin: 0 0 10px; }
h2 { font-size: 1.1rem; margin: 0 0 14px; }
h3 { font-size: 1rem; overflow-wrap: anywhere; }
p { line-height: 1.6; }
.summary, .muted { color: #587078; }
.workspace { display: grid; grid-template-columns: minmax(0, 1fr) 340px; gap: 18px; align-items: start; }
section, aside { background: #fff; border: 1px solid #d5e1dc; border-radius: 12px; padding: 20px; margin: 18px 0; }
.graph-section { min-width: 0; padding: 0; overflow: hidden; }
.graph-section > p { margin: 0; padding: 16px 20px; border-bottom: 1px solid #d5e1dc; }
.graph-scroll { overflow: auto; max-height: 72vh; background-image: radial-gradient(#dbe5e1 .7px, transparent .7px); background-size: 18px 18px; }
.graph-stage { position: relative; }
.graph-lines { position: absolute; inset: 0; pointer-events: none; }
.graph-edge { fill: none; stroke-width: 2; opacity: .7; }
.graph-edge.supports { stroke: #167665; }
.graph-edge.refutes { stroke: #b34a49; stroke-dasharray: 7 4; }
.graph-edge.uncertain { stroke: #8a6a20; stroke-dasharray: 2 4; }
.graph-edge.selected { stroke-width: 4; opacity: 1; }
button { font: inherit; cursor: pointer; }
button:focus-visible { outline: 3px solid #256da7; outline-offset: 3px; }
.graph-node { position: absolute; z-index: 2; transform: translate(-50%, -50%); width: 196px; height: 76px; padding: 10px 12px; background: #fff; border: 1px solid #8ba9a0; border-radius: 10px; color: #203b46; box-shadow: 0 3px 8px #173d2910; }
.graph-node strong { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; line-height: 1.25; font-size: .88rem; }
.graph-node span { display: block; color: #587078; font-size: .72rem; margin-top: 5px; }
.graph-node.center { background: #e1f1ee; border: 2px solid #12695c; }
.graph-node[aria-pressed="true"] { box-shadow: 0 0 0 3px #2d76ac55; }
.edge-label { position: absolute; z-index: 3; transform: translate(-50%, -50%); max-width: 205px; padding: 3px 7px; border: 1px solid #d5e1dc; border-radius: 6px; background: #fffef9; color: #3e5f56; font-size: .65rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.edge-label.refutes { color: #a13c3c; }
.edge-label.uncertain { color: #8a6a20; }
.edge-label[aria-pressed="true"] { outline: 2px solid #256da7; }
aside { position: sticky; top: 18px; max-height: 80vh; overflow: auto; }
#detail-panel { overflow-wrap: anywhere; }
dl { margin: 10px 0; }
dt { font-size: .78rem; color: #587078; margin-top: 10px; }
dd { margin: 3px 0 0; line-height: 1.5; white-space: pre-wrap; }
.text-button { color: #12695c; background: transparent; border: 0; padding: 3px 0; text-align: left; text-decoration: underline; }
.detail-relation { display: block; width: 100%; margin: 7px 0; line-height: 1.5; }
.table-scroll { overflow: auto; }
table { width: 100%; border-collapse: collapse; font-size: .86rem; }
th, td { border-bottom: 1px solid #e5ebe8; padding: 12px 10px; text-align: left; vertical-align: top; overflow-wrap: anywhere; }
th { color: #587078; }
td ul { margin: 0; padding-left: 18px; }
blockquote { margin: 8px 0 12px; border-left: 3px solid #d5e1dc; padding-left: 10px; white-space: pre-wrap; }
code { font-size: .82rem; overflow-wrap: anywhere; }
@media (max-width: 950px) { body { padding: 16px; } .workspace { grid-template-columns: 1fr; gap: 0; } aside { position: static; max-height: none; margin-top: 0; } }
</style>
</head>
<body>
<header>
<h1>实体关系证据图</h1>
<p>__QUERY_DESCRIPTION__</p>
<p class="summary">__SUMMARY__</p>
<p class="muted">仅显示已导入资料中的关系；图中关系不代表医学结论已获验证；不构成诊断或治疗建议；不会自动上传资料。</p>
</header>
<main>
<div class="workspace">
<section class="graph-section" aria-label="关系图">
<p role="status">__STATUS__</p>
<div class="graph-scroll">__GRAPH_MARKUP__</div>
</section>
<aside><h2>实体与关系详情</h2><div id="detail-panel" aria-live="polite"><p>__STATUS__</p></div></aside>
</div>
<section><h2>关系与证据</h2><div class="table-scroll"><table>
<thead><tr><th>关系方向</th><th>关系、立场与置信度</th><th>来源版本与原文</th></tr></thead>
<tbody>__CLAIM_ROWS__</tbody></table></div></section>
<section><h2>来源</h2><div class="table-scroll"><table>
<thead><tr><th>来源 ID</th><th>版本</th><th>定位</th><th>元数据</th></tr></thead>
<tbody>__SOURCE_ROWS__</tbody></table></div></section>
__DIAGNOSTICS__
</main>
<footer><p class="muted">仅用于知识整理，不构成诊断或治疗建议。</p></footer>
<script id="graph-data" type="application/json">__GRAPH_DATA__</script>
<script>
"use strict";
const graph = JSON.parse(document.getElementById("graph-data").textContent);
const nodes = new Map(graph.nodes.map(node => [node.id, node]));
const edges = new Map(graph.edges.map(edge => [edge.id, edge]));
const sourceAnchors = new Map(graph.sources.map((source, index) => [
  JSON.stringify([source.id, source.version]), `source_${index + 1}`
]));
const panel = document.getElementById("detail-panel");
function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}
function field(list, label, value) {
  list.append(element("dt", label), element("dd", String(value)));
}
function select(kind, id) {
  document.querySelectorAll("[data-node-id]").forEach(button => {
    button.setAttribute("aria-pressed", String(kind === "node" && button.dataset.nodeId === id));
  });
  document.querySelectorAll("[data-edge-id]").forEach(button => {
    button.setAttribute("aria-pressed", String(kind === "edge" && button.dataset.edgeId === id));
  });
  document.querySelectorAll("[data-edge-path]").forEach(path => {
    path.classList.toggle("selected", kind === "edge" && path.dataset.edgePath === id);
  });
  panel.replaceChildren();
}
function showEdge(id) {
  const edge = edges.get(id);
  if (!edge) return;
  select("edge", id);
  const subject = nodes.get(edge.subject_id);
  const object = nodes.get(edge.object_id);
  panel.append(element("h3", `${subject ? subject.label : edge.subject_id} → ${object ? object.label : edge.object_id}`));
  const details = element("dl");
  field(details, "方向", `${edge.subject_id} → ${edge.object_id}`);
  field(details, "关系", edge.predicate);
  panel.append(details);
  const relatedClaims = graph.edges.filter(candidate =>
    candidate.subject_id === edge.subject_id && candidate.predicate === edge.predicate &&
    candidate.object_id === edge.object_id
  );
  panel.append(element("p", `同一关系在当前图中有 ${relatedClaims.length} 条已导入记录；以下逐条展示各记录的立场、置信度与已有出处。`));
  relatedClaims.forEach(claim => {
    panel.append(element("h3", "关系记录"));
    const claimDetails = element("dl");
    field(claimDetails, "关系 ID", claim.id);
    field(claimDetails, "立场", claim.polarity);
    field(claimDetails, "置信度", claim.confidence);
    panel.append(claimDetails);
    claim.provenance.forEach(reference => {
      panel.append(element("h3", "证据来源"));
      const sourceDetails = element("dl");
      field(sourceDetails, "来源 ID", reference.source_id);
      field(sourceDetails, "版本", reference.source_version === null ? "版本未确定" : reference.source_version);
      field(sourceDetails, "定位", reference.locator || "定位未提供");
      field(sourceDetails, "字符范围", `[${reference.start}, ${reference.end})`);
      field(sourceDetails, "来源解析", reference.resolution);
      Object.entries(reference.metadata).sort().forEach(([key, value]) => field(sourceDetails, key, value));
      panel.append(sourceDetails, element("blockquote", reference.text || "原文未收录"));
      const anchor = sourceAnchors.get(JSON.stringify([reference.source_id, reference.source_version]));
      if (anchor) {
        const link = element("a", "查看来源版本");
        link.href = `#${anchor}`;
        panel.append(link);
      }
    });
  });
}
function showNode(id) {
  const node = nodes.get(id);
  if (!node) return;
  select("node", id);
  panel.append(element("h3", node.label));
  const details = element("dl");
  field(details, "实体 ID", node.id);
  field(details, "类型", node.kind);
  field(details, "深度", node.depth);
  if (node.aliases.length) field(details, "别名", node.aliases.join("、"));
  panel.append(details);
  const related = graph.edges.filter(edge => edge.subject_id === id || edge.object_id === id);
  if (!related.length) panel.append(element("p", "当前范围内没有关系。"));
  related.forEach(edge => {
    const outgoing = edge.subject_id === id;
    const other = nodes.get(outgoing ? edge.object_id : edge.subject_id);
    const direction = outgoing ? "出向 →" : "入向 ←";
    const label = `${direction} ${edge.predicate} · ${other ? other.label : ""} · ${edge.polarity}`;
    const button = element("button", label, "text-button detail-relation");
    button.type = "button";
    button.addEventListener("click", () => showEdge(edge.id));
    panel.append(button);
  });
}
document.querySelectorAll("[data-node-id]").forEach(button => {
  button.addEventListener("click", () => showNode(button.dataset.nodeId));
});
document.querySelectorAll("[data-edge-id]").forEach(button => {
  button.addEventListener("click", () => showEdge(button.dataset.edgeId));
});
if (graph.matched_entity_ids.length) showNode(graph.matched_entity_ids[0]);
else if (graph.nodes.length) showNode(graph.nodes[0].id);
</script>
</body>
</html>
"""
