"""Literal search over recorded provenance text, without document retrieval."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal

from pydantic import Field

from evidence_graph.models import (
    USAGE_NOTICE,
    Claim,
    Diagnostic,
    Entity,
    EvidenceGraph,
    EvidenceSource,
    StrictModel,
)
from evidence_graph.relationships import (
    RelationshipProvenance,
    _markdown_code,
    _markdown_fence,
    _markdown_locator,
    _resolve_edge,
)


class TextSearchMatch(StrictModel):
    """Half-open source positions and exact offsets within the recorded text.

    Source positions are unavailable when a recorded span's range disagrees
    with its text length. The text offsets remain exact in that case.
    """

    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, gt=0)
    text_start: int = Field(ge=0)
    text_end: int = Field(gt=0)
    context_start: int | None = Field(default=None, ge=0)
    context_end: int | None = Field(default=None, gt=0)
    context: str


class TextSearchHit(RelationshipProvenance):
    position_consistent: bool
    matches: tuple[TextSearchMatch, ...] = Field(min_length=1)
    claims: tuple[Claim, ...] = Field(min_length=1)


class TextSearchResult(StrictModel):
    schema_version: Literal["1"] = "1"
    disclaimer: str = USAGE_NOTICE
    query: str
    context_chars: int = Field(ge=0)
    status: Literal["ok", "no_match"] = "ok"
    source_count: int = Field(ge=0)
    claim_count: int = Field(ge=0)
    evidence_count: int = Field(ge=0)
    searchable_evidence_count: int = Field(ge=0)
    missing_text_evidence_count: int = Field(ge=0)
    sources_without_text_count: int = Field(ge=0)
    unresolved_text_evidence_count: int = Field(ge=0)
    hits: tuple[TextSearchHit, ...] = ()
    entities: tuple[Entity, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()

    def stable_json(self) -> str:
        return self.model_dump_json(indent=2)


def search_evidence_text(
    graph: EvidenceGraph, query: str, context_chars: int = 40
) -> TextSearchResult:
    """Find every literal occurrence in unique nonblank ``provenance.text`` spans.

    Evidence is grouped by its resolved source ID, version, range and exact
    text. Unresolved source versions remain separate from explicit versions.
    Every associated claim retains its original direction and provenance.
    Entity labels, source metadata and locators never supply searchable text.
    Context is limited to the recorded span; missing surrounding text is not
    reconstructed. Source offsets use the span's original start position.
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("检索关键词不能为空")
    if isinstance(context_chars, bool) or not isinstance(context_chars, int) or context_chars < 0:
        raise ValueError("原文上下文字符数必须为非负整数")

    sources_by_key = {(source.id, source.version): source for source in graph.sources}
    sources_by_id: dict[str, list[EvidenceSource]] = defaultdict(list)
    for source in sources_by_key.values():
        sources_by_id[source.id].append(source)
    references: dict[tuple[str, str | None, int, int, str], RelationshipProvenance] = {}
    grouped_claims: dict[tuple[str, str | None, int, int, str], dict[str, Claim]] = defaultdict(dict)
    sources_with_text: set[tuple[str, str]] = set()
    for claim in sorted(graph.claims, key=lambda item: item.id):
        edge = _resolve_edge(claim, sources_by_key, sources_by_id)
        for span, reference in zip(claim.provenance, edge.provenance):
            key = (reference.source_id, reference.source_version, span.start, span.end, span.text)
            references.setdefault(key, reference)
            grouped_claims[key][claim.id] = claim
            if span.text.strip() and reference.resolution == "resolved":
                sources_with_text.add((reference.source_id, reference.source_version))

    hits: list[TextSearchHit] = []
    searchable_count = 0
    unresolved_count = 0
    matched_entity_ids: set[str] = set()
    for key in sorted(references, key=lambda item: (item[0], item[1] or "", *item[2:])):
        reference = references[key]
        if not reference.text.strip():
            continue
        searchable_count += 1
        unresolved_count += reference.resolution != "resolved"
        position_consistent = reference.end - reference.start == len(reference.text)
        matches: list[TextSearchMatch] = []
        text_start = reference.text.find(query)
        while text_start >= 0:
            text_end = text_start + len(query)
            context_start = max(0, text_start - context_chars)
            context_end = min(len(reference.text), text_end + context_chars)
            matches.append(TextSearchMatch(
                start=reference.start + text_start if position_consistent else None,
                end=reference.start + text_end if position_consistent else None,
                text_start=text_start,
                text_end=text_end,
                context_start=reference.start + context_start if position_consistent else None,
                context_end=reference.start + context_end if position_consistent else None,
                context=reference.text[context_start:context_end],
            ))
            text_start = reference.text.find(query, text_start + 1)
        if not matches:
            continue
        claims = tuple(grouped_claims[key].values())
        for claim in claims:
            matched_entity_ids.update((claim.subject_id, claim.object_id))
        hits.append(TextSearchHit(
            **reference.model_dump(),
            position_consistent=position_consistent,
            matches=tuple(matches),
            claims=claims,
        ))

    return TextSearchResult(
        query=query,
        context_chars=context_chars,
        status="ok" if hits else "no_match",
        source_count=len(sources_by_key),
        claim_count=len(graph.claims),
        evidence_count=len(references),
        searchable_evidence_count=searchable_count,
        missing_text_evidence_count=len(references) - searchable_count,
        sources_without_text_count=len(sources_by_key.keys() - sources_with_text),
        unresolved_text_evidence_count=unresolved_count,
        hits=tuple(hits),
        entities=tuple(
            entity for entity in sorted(graph.entities, key=lambda item: item.id)
            if entity.id in matched_entity_ids
        ),
        diagnostics=graph.diagnostics,
    )


def render_text_search_markdown(result: TextSearchResult) -> str:
    """Render matched quotes, positions, existing source fields and all claims."""
    entity_by_id = {entity.id: entity for entity in result.entities}
    lines = [
        "# 证据原文检索",
        "",
        f"> {result.disclaimer} 本报告仅整理当前数据集已记录内容，不自动联网补充。",
        "",
        f"- 关键词：{_markdown_code(result.query)}",
        f"- 状态：{'已找到原文命中' if result.hits else '零命中，未找到匹配原文'}",
        (
            f"- 检索范围：当前图谱 {result.source_count} 个来源版本、{result.claim_count} 条关系中，"
            f"{result.evidence_count} 个去重证据片段的 {result.searchable_evidence_count} 个非空原文片段。"
        ),
        "- 匹配方式：仅对已收录的 provenance.text 做逐字子串匹配；不检索实体名称、元数据或定位链接。",
        (
            f"- 原文缺失情况：{result.missing_text_evidence_count} 个证据片段原文未收录或为空白；"
            f"{result.sources_without_text_count} 个来源版本没有可明确关联的非空原文片段。"
        ),
        f"- 来源未确定：{result.unresolved_text_evidence_count} 个非空原文片段缺少来源记录或存在版本歧义。",
        "- 位置约定：字符位置为从 0 开始、左闭右开的 [start, end)；仅显示已收录片段内的上下文。",
        f"- 命中：{len(result.hits)} 个去重证据片段，共 {sum(len(hit.matches) for hit in result.hits)} 处。",
        "",
    ]
    if not result.hits:
        lines.extend((
            "当前已收录原文范围内没有该关键词；这不表示完整来源或外部文献中不存在相关内容。",
            "原文未收录的来源不参与匹配，不从名称、元数据、定位链接或关联实体补造命中。",
        ))
    for index, hit in enumerate(result.hits, start=1):
        version = hit.source_version or "版本未确定"
        resolution = {
            "resolved": "已匹配来源",
            "missing": "未匹配到来源记录",
            "ambiguous": "同一来源标识对应多个版本，无法确定",
        }[hit.resolution]
        lines.extend((
            f"## 证据 {index}",
            "",
            f"- 来源：{_markdown_code(hit.source_id)} @ {_markdown_code(version)}",
            f"- 来源状态：{resolution}",
            f"- 定位：{_markdown_locator(hit.locator)}",
            f"- 已收录原文范围：[{hit.start}, {hit.end})",
        ))
        if not hit.position_consistent:
            lines.append("- 位置警告：原文长度与记录范围不一致；仅报告片段内准确偏移，不推算来源命中位置。")
        for name, value in sorted(hit.metadata.items()):
            if name != "text":
                lines.append(f"- 已有来源信息 {_markdown_code(name)}：{_markdown_code(value)}")
        for match_index, match in enumerate(hit.matches, start=1):
            lines.extend(("", f"### 命中 {match_index}", ""))
            if match.start is not None:
                lines.append(f"- 命中字符位置：[{match.start}, {match.end})")
                lines.append(f"- 上下文字符范围：[{match.context_start}, {match.context_end})")
            lines.append(f"- 片段内命中偏移：[{match.text_start}, {match.text_end})")
            fence = _markdown_fence(match.context)
            lines.extend(("", "命中附近原文：", "", f"{fence}text", match.context, fence))
        lines.extend(("", "### 关联关系", ""))
        for claim in hit.claims:
            subject = entity_by_id.get(claim.subject_id)
            obj = entity_by_id.get(claim.object_id)
            subject_label = subject.label if subject else claim.subject_id
            object_label = obj.label if obj else claim.object_id
            lines.extend((
                (
                    f"- {_markdown_code(subject_label)} ({_markdown_code(claim.subject_id)}) "
                    f"→ {_markdown_code(claim.predicate)} → "
                    f"{_markdown_code(object_label)} ({_markdown_code(claim.object_id)})"
                ),
                (
                    f"  - 关系 ID：{_markdown_code(claim.id)}；"
                    f"极性：{claim.polarity}；置信度：{claim.confidence:g}"
                ),
            ))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
