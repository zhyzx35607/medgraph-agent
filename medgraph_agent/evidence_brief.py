"""Render Stage 4 guideline evidence as a source-checkable Markdown brief.

The pipeline's :class:`~medgraph_agent.schemas.EvidenceCard` intentionally keeps a
small, structured set of fields.  This module provides the presentation layer for
those cards without requiring callers to know whether they have a full
``ConsultationResponse``, a ``Stage4EvidenceResult``, or a JSON mapping.

Evidence is kept deliberately conservative here.  A URL is shown only when one
was supplied by the caller.  The bundled guideline catalogue has no URL field,
so the brief says how a reader can check that source manually instead of making
up a link.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from medgraph_agent.schemas import MEDICAL_DISCLAIMER

DEFAULT_TITLE = "循证证据摘要"
NO_RESULTS_NOTICE = "未检索到可核对的指南证据（Stage 4 返回 0 条证据卡）。"
SOURCE_MISSING_NOTICE = "⚠ 来源信息缺失，无法独立核对原始指南。"
URL_MISSING_NOTICE = "未提供 URL，需根据来源/标题/年份人工核对。"


@dataclass(frozen=True)
class EvidenceBriefItem:
    """One evidence card prepared for display and citation.

    The tuple fields make a built brief immutable while still accepting lists or
    other iterables when a caller constructs an item directly.  ``source_url``
    is optional because the current ``EvidenceCard`` schema does not include it,
    though mapping-based integrations may provide one.
    """

    citation_id: str
    evidence_id: str
    title: str
    source: str
    year: Any
    evidence_level: str
    grade: str
    key_points: str
    differential_pearls: str
    matched_diseases: tuple[str, ...] = ()
    matched_phenotypes: tuple[str, ...] = ()
    total_score: Any = None
    source_missing: bool = False
    source_url: str = ""
    study_type: str = "未提供"
    authors: tuple[str, ...] = ()
    journal: str = ""
    doi: str = ""


@dataclass(frozen=True)
class EvidenceBrief:
    """Structured evidence brief that can be rendered as Markdown."""

    title: str = DEFAULT_TITLE
    disclaimer: str = MEDICAL_DISCLAIMER
    items: tuple[EvidenceBriefItem, ...] = ()
    evidence_summary: dict[str, int] | None = None
    no_results: bool = False
    selection_warning: str = ""
    source_missing_count: int = 0
    query: str = ""
    year_from: int | None = None
    year_to: int | None = None
    study_types: tuple[str, ...] = ()

    def to_markdown(self) -> str:
        """Render this brief using the module's canonical Markdown format."""
        return _render_brief(self)


def _value(row: object, key: str, default: object = "") -> object:
    """Read a field from a mapping or an attribute-bearing model safely."""
    if isinstance(row, Mapping):
        return row.get(key, default)
    try:
        return getattr(row, key)
    except (AttributeError, TypeError):
        return default


def _text(value: object, default: str = "") -> str:
    """Convert a scalar to display text, treating null and blank as absent."""
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip() or default
    return str(value).strip() or default


def _display(value: object, *, missing: str = "未提供") -> str:
    """Return a human-readable placeholder for missing values."""
    text = _text(value)
    if not text or text.lower() in {"none", "null", "unknown", "n/a", "na"}:
        return missing
    return text


def _items(value: object) -> list[object]:
    """Normalize a possibly singular field to a list without splitting strings."""
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)):
        return [value]
    try:
        return list(value)  # type: ignore[arg-type]
    except TypeError:
        return [value]


def _string_values(value: object) -> tuple[str, ...]:
    """Normalize matched disease/phenotype values for bullet-list display."""
    values: list[str] = []
    for item in _items(value):
        if isinstance(item, Mapping):
            item = item.get("name", item.get("name_zh", item.get("id", "")))
        text = _text(item)
        if text and text not in values:
            values.append(text)
    return tuple(values)


def _source_parts(card: object) -> tuple[str, str]:
    """Extract source label and an explicitly supplied source URL.

    Integrations commonly use ``url``, ``source_url``, ``source_link``,
    ``reference_url``, ``href``, or ``link``.  Supporting these aliases keeps
    source links intact when evidence arrives from a JSON API, while an unknown
    field is ignored and never guessed.
    """
    raw_source = _value(card, "source", "")
    source_url = ""
    if isinstance(raw_source, Mapping):
        source = _text(
            raw_source.get("name", raw_source.get("label", raw_source.get("title", raw_source.get("text", ""))))
        )
        for key in ("url", "source_url", "source_link", "reference_url", "href", "link"):
            source_url = _text(raw_source.get(key, ""))
            if source_url:
                break
    else:
        source = _text(raw_source)

    for key in ("url", "source_url", "source_link", "reference_url", "href", "link"):
        candidate = _text(_value(card, key, ""))
        if candidate:
            source_url = candidate
            break

    # A URL may be the only source value.  Retain it as source text and as a
    # link so a source-only mapping remains fully checkable.
    if not source and source_url:
        source = source_url
    return source, source_url


def _extract_stage4(source: object) -> tuple[list[object], dict[str, object], bool]:
    """Extract evidence cards, summary, and whether a Stage 4 container exists."""
    if isinstance(source, EvidenceBrief):
        return list(source.items), dict(source.evidence_summary or {}), True

    # A response mapping may wrap Stage 4 under one of these conventional keys.
    if isinstance(source, Mapping):
        for key in ("stage4_evidence", "evidence_result", "evidence"):
            nested = source.get(key)
            if nested is not None:
                cards, summary, _ = _extract_stage4(nested)
                return cards, summary, True
        if "result" in source and source.get("result") is not None:
            cards, summary, present = _extract_stage4(source.get("result"))
            if present or cards:
                return cards, summary, True
        if "evidence_cards" in source:
            cards = _items(source.get("evidence_cards"))
            summary = source.get("evidence_summary", {})
            return cards, dict(summary) if isinstance(summary, Mapping) else {}, True
        # A mapping can itself be a single card.  This path is useful for a
        # caller passing one JSON card rather than a list.
        if any(key in source for key in ("guideline_id", "title", "key_points", "source")):
            return [source], {}, False
        return [], {}, False

    stage4 = _value(source, "stage4_evidence", None)
    if stage4 is not None and stage4 is not source:
        cards, summary, _ = _extract_stage4(stage4)
        return cards, summary, True

    cards_value = _value(source, "evidence_cards", None)
    if cards_value is not None:
        cards = _items(cards_value)
        summary_value = _value(source, "evidence_summary", {})
        return cards, dict(summary_value) if isinstance(summary_value, Mapping) else {}, True

    if isinstance(source, Sequence) and not isinstance(source, (str, bytes, bytearray)):
        return list(source), {}, False
    if isinstance(source, Iterable) and not isinstance(source, (str, bytes, bytearray, Mapping)):
        try:
            return list(source), {}, False
        except TypeError:
            pass
    if source is None:
        return [], {}, False
    return [source], {}, False


def _extract_query(source: object) -> str:
    """Read a caller-supplied retrieval query when one is available.

    Stage 4 cards do not carry the original clinical text.  Response mappings
    commonly keep it under ``query`` or ``clinical_text`` alongside the Stage 4
    result, while an application may pass it explicitly to the renderer.
    """
    if isinstance(source, EvidenceBrief):
        return _text(source.query)
    if isinstance(source, Mapping):
        for key in ("query", "clinical_text", "retrieval_query", "search_query", "question"):
            value = _text(source.get(key, ""))
            if value:
                return value
        for key in ("result", "response", "consultation", "data"):
            nested = source.get(key)
            if nested is not None:
                value = _extract_query(nested)
                if value:
                    return value
        return ""
    for key in ("query", "clinical_text", "retrieval_query", "search_query", "question"):
        value = _text(_value(source, key, ""))
        if value:
            return value
    return ""


def _normalise_summary(summary: Mapping[str, object], cards: Sequence[EvidenceBriefItem]) -> dict[str, int]:
    """Keep integer Stage 4 counts and fill missing levels from the cards."""
    result: dict[str, int] = {}
    for key, value in summary.items():
        try:
            result[str(key)] = int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
    if not result:
        for item in cards:
            level = item.evidence_level
            if level != "未提供":
                result[level] = result.get(level, 0) + 1
    return result


def _card_identifier(card: object, index: int) -> tuple[str, str]:
    """Return display identifier and a stable key used for de-duplication."""
    raw = _value(card, "guideline_id", _value(card, "evidence_id", ""))
    text = _text(raw)
    if text:
        return text, text
    # The display remains an honest "not supplied" placeholder.  The key uses
    # the card position so two distinct incomplete cards are not collapsed.
    return "未提供", f"__missing_{index}"


def _build_item(card: object, index: int) -> EvidenceBriefItem:
    if isinstance(card, EvidenceBriefItem):
        return replace(card, citation_id=f"E{index + 1}")
    evidence_id, _ = _card_identifier(card, index)
    source, source_url = _source_parts(card)
    year = _value(card, "year", "")
    authors: tuple[str, ...] = ()
    for key in ("authors", "author", "creators"):
        authors = _string_values(_value(card, key, ()))
        if authors:
            break
    journal = ""
    for key in ("journal", "journal_title", "publication", "container_title"):
        journal = _text(_value(card, key, ""))
        if journal:
            break
    doi = ""
    for key in ("doi", "DOI"):
        doi = _text(_value(card, key, ""))
        if doi:
            break
    return EvidenceBriefItem(
        citation_id=f"E{index + 1}",
        evidence_id=evidence_id,
        title=_display(_value(card, "title", "")),
        source=_display(source),
        year=_display(year),
        evidence_level=_display(_value(card, "evidence_level", "")),
        grade=_display(_value(card, "grade", "")),
        key_points=_display(_value(card, "key_points", "")),
        differential_pearls=_display(_value(card, "differential_pearls", "")),
        matched_diseases=_string_values(_value(card, "matched_diseases", ())),
        matched_phenotypes=_string_values(_value(card, "matched_phenotypes", ())),
        total_score=_value(card, "total_score", None),
        source_missing=not bool(source),
        source_url=source_url,
        study_type=_display(_value(card, "study_type", "")),
        authors=authors,
        journal=journal,
        doi=doi,
    )


def _selected_card_rows(cards: Sequence[object], selected_ids: Iterable[str] | None) -> tuple[list[object], str]:
    """Filter cards by guideline ID while preserving source order and uniqueness."""
    if selected_ids is None:
        requested: list[str] = []
    elif isinstance(selected_ids, str):
        requested = [selected_ids.strip()] if selected_ids.strip() else []
    else:
        requested = [_text(value) for value in selected_ids]
        requested = [value for value in requested if value]
    requested = list(dict.fromkeys(requested))
    if not requested:
        return list(cards), ""

    wanted = set(requested)
    selected: list[object] = []
    found: set[str] = set()
    seen_ids: set[str] = set()
    for index, card in enumerate(cards):
        evidence_id, key = _card_identifier(card, index)
        citation_id = f"E{index + 1}"
        if evidence_id not in wanted and citation_id not in wanted:
            continue
        if key in seen_ids:
            continue
        seen_ids.add(key)
        selected.append(card)
        found.add(evidence_id)
        found.add(citation_id)
    missing = [value for value in requested if value not in found]
    warning = f"未找到所选证据标识：{', '.join(missing)}。" if missing else ""
    return selected, warning


def build_evidence_brief(
    source: object,
    *,
    selected_ids: Iterable[str] | None = None,
    title: str = DEFAULT_TITLE,
    disclaimer: str | None = None,
    query: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    study_types: Iterable[str] | None = None,
) -> EvidenceBrief:
    """Build a structured evidence brief from common Stage 4 response shapes.

    ``source`` may be a ``ConsultationResponse``, ``Stage4EvidenceResult``, a
    response/result mapping, an iterable of cards, or an existing
    :class:`EvidenceBrief`.
    """
    if isinstance(source, EvidenceBrief):
        if (
            selected_ids is None
            and title == DEFAULT_TITLE
            and disclaimer is None
            and query is None
            and year_from is None
            and year_to is None
            and study_types is None
        ):
            return source
        rows: list[object] = list(source.items)
        summary = dict(source.evidence_summary or {})
        warning = source.selection_warning
        if selected_ids is not None:
            rows, warning = _selected_card_rows(rows, selected_ids)
        items = tuple(_build_item(card, index) for index, card in enumerate(rows))
        return EvidenceBrief(
            title=source.title if title == DEFAULT_TITLE else _text(title, DEFAULT_TITLE),
            disclaimer=disclaimer if disclaimer is not None else source.disclaimer,
            items=items,
            evidence_summary=_normalise_summary(summary, items),
            no_results=not items,
            selection_warning=warning,
            source_missing_count=sum(item.source_missing for item in items),
            query=_text(query) if query is not None else source.query,
            year_from=year_from if year_from is not None else source.year_from,
            year_to=year_to if year_to is not None else source.year_to,
            study_types=_string_values(study_types) if study_types is not None else source.study_types,
        )

    cards, raw_summary, _ = _extract_stage4(source)
    cards, warning = _selected_card_rows(cards, selected_ids)
    # Deduplicate repeated guideline IDs while retaining input order.  Cards
    # without an identifier remain separate so their omissions stay visible.
    deduped: list[object] = []
    seen_ids: set[str] = set()
    for index, card in enumerate(cards):
        _, key = _card_identifier(card, index)
        if key.startswith("__missing_") or key not in seen_ids:
            deduped.append(card)
            seen_ids.add(key)

    items = tuple(_build_item(card, index) for index, card in enumerate(deduped))
    summary = _normalise_summary(raw_summary, items)
    return EvidenceBrief(
        title=_text(title, DEFAULT_TITLE),
        disclaimer=disclaimer if disclaimer is not None else MEDICAL_DISCLAIMER,
        items=items,
        evidence_summary=summary,
        no_results=not items,
        selection_warning=warning,
        source_missing_count=sum(item.source_missing for item in items),
        query=_text(query) if query is not None else _extract_query(source),
        year_from=year_from,
        year_to=year_to,
        study_types=_string_values(study_types),
    )


def _line_text(value: object) -> str:
    """Flatten line breaks so one evidence field remains one readable bullet."""
    return " ".join(_text(value).splitlines()).strip()


def _render_brief(brief: EvidenceBrief) -> str:
    lines = [f"# {_display(brief.title)}", "", f"> {_line_text(brief.disclaimer)}", ""]
    if brief.query:
        lines.extend(["## 检索问题", "", f"{_line_text(brief.query)}", ""])
    has_filters = brief.year_from is not None or brief.year_to is not None or bool(brief.study_types)
    no_results_notice = f"没有符合筛选条件的文献。{NO_RESULTS_NOTICE}" if has_filters else NO_RESULTS_NOTICE
    if has_filters:
        year_range = "不限"
        if brief.year_from is not None and brief.year_to is not None:
            year_range = f"{brief.year_from}–{brief.year_to}（含起止年份）"
        elif brief.year_from is not None:
            year_range = f"{brief.year_from} 年及以后"
        elif brief.year_to is not None:
            year_range = f"{brief.year_to} 年及以前"
        study_types = "、".join(_line_text(value) for value in brief.study_types) or "不限"
        lines.extend(["## 筛选条件", "", f"- 发表年份：{year_range}", f"- 研究类型：{study_types}", ""])
    lines.extend(["## Stage 4 证据状态", ""])
    if brief.no_results:
        lines.extend([f"- 检索状态：{no_results_notice}", ""])
    else:
        lines.extend([f"- 检索状态：已返回 {len(brief.items)} 条证据卡。", ""])

    if brief.evidence_summary:
        lines.append("- 证据分级计数：")
        ordered_levels = ["Level I", "Level II", "Level III", "Level IV"]
        summary_keys = list(brief.evidence_summary)
        keys = ordered_levels + [key for key in summary_keys if key not in ordered_levels]
        for key in keys:
            if key in brief.evidence_summary:
                lines.append(f"  - {key}：{brief.evidence_summary[key]} 条")
        lines.append("")
    if brief.selection_warning:
        lines.extend([f"- 筛选提示：{brief.selection_warning}", ""])

    if brief.items:
        lines.extend(["## 证据卡", ""])
        for item in brief.items:
            lines.extend(
                [
                    f"### [{item.citation_id}] {_line_text(item.title)}",
                    f"- 证据标识：{_line_text(item.evidence_id)}",
                    f"- 来源：{_line_text(item.source)}",
                    f"- 年份：{_line_text(item.year)}",
                    f"- 研究类型：{_line_text(item.study_type)}",
                    f"- 证据级别：{_line_text(item.evidence_level)}",
                    f"- Grade：{_line_text(item.grade)}",
                    f"- 关键要点：{_line_text(item.key_points)}",
                    f"- 鉴别提示：{_line_text(item.differential_pearls)}",
                ]
            )
            if item.matched_diseases:
                lines.append(f"- 匹配疾病：{'、'.join(item.matched_diseases)}")
            if item.matched_phenotypes:
                lines.append(f"- 匹配表型：{'、'.join(item.matched_phenotypes)}")
            if item.total_score is not None and _text(item.total_score):
                lines.append(f"- 相关分数：{_text(item.total_score)}")
            lines.append("")
    else:
        # Keep a standalone marker even if a caller only consumes the card
        # section and misses the Stage 4 status line above.
        lines.extend([no_results_notice, ""])

    lines.extend(["## 来源核对", ""])
    if brief.items:
        for item in brief.items:
            reference_parts = [part for part in (item.source, item.title, _text(item.year)) if part and part != "未提供"]
            reference = " · ".join(reference_parts) or "未提供来源信息"
            if item.source_missing:
                lines.append(f"- [{item.citation_id}] {SOURCE_MISSING_NOTICE}")
            else:
                lines.append(f"- [{item.citation_id}] {reference}")
                if item.source_url:
                    lines.append(f"  - 来源链接：{item.source_url}")
                else:
                    lines.append(f"  - {URL_MISSING_NOTICE}")
        lines.append("")
    else:
        lines.extend([f"- {no_results_notice}", ""])

    return "\n".join(lines).rstrip() + "\n"


def render_evidence_brief(
    source: object,
    *,
    selected_ids: Iterable[str] | None = None,
    title: str = DEFAULT_TITLE,
    disclaimer: str | None = None,
    query: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    study_types: Iterable[str] | None = None,
) -> str:
    """Render a Stage 4 evidence source as Markdown."""
    return build_evidence_brief(
        source,
        selected_ids=selected_ids,
        title=title,
        disclaimer=disclaimer,
        query=query,
        year_from=year_from,
        year_to=year_to,
        study_types=study_types,
    ).to_markdown()


def render_markdown(
    source: object,
    *,
    selected_ids: Iterable[str] | None = None,
    title: str = DEFAULT_TITLE,
    disclaimer: str | None = None,
    query: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    study_types: Iterable[str] | None = None,
) -> str:
    """Compatibility alias for :func:`render_evidence_brief`."""
    return render_evidence_brief(
        source,
        selected_ids=selected_ids,
        title=title,
        disclaimer=disclaimer,
        query=query,
        year_from=year_from,
        year_to=year_to,
        study_types=study_types,
    )


def to_markdown(
    source: object,
    *,
    selected_ids: Iterable[str] | None = None,
    title: str = DEFAULT_TITLE,
    disclaimer: str | None = None,
    query: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    study_types: Iterable[str] | None = None,
) -> str:
    """Compatibility alias for :func:`render_evidence_brief`."""
    return render_evidence_brief(
        source,
        selected_ids=selected_ids,
        title=title,
        disclaimer=disclaimer,
        query=query,
        year_from=year_from,
        year_to=year_to,
        study_types=study_types,
    )


__all__ = [
    "DEFAULT_TITLE",
    "NO_RESULTS_NOTICE",
    "SOURCE_MISSING_NOTICE",
    "URL_MISSING_NOTICE",
    "EvidenceBrief",
    "EvidenceBriefItem",
    "build_evidence_brief",
    "render_evidence_brief",
    "render_markdown",
    "to_markdown",
]
