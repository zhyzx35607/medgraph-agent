"""Render selected Stage 4 evidence cards as RIS references."""

from __future__ import annotations

from collections.abc import Iterable

from medgraph_agent.evidence_brief import EvidenceBriefItem, build_evidence_brief

_MISSING_VALUES = {"", "none", "null", "unknown", "n/a", "na", "未提供", "未知"}


def _ris_text(value: object) -> str:
    """Return one safe RIS field value, omitting empty or placeholder values."""
    if value is None:
        return ""
    text = " ".join(str(value).split())
    if text.casefold() in _MISSING_VALUES:
        return ""
    return text


def _requested_ids(selected_ids: Iterable[str] | None) -> list[str] | None:
    """Normalize selected IDs while preserving their first-seen order."""
    if selected_ids is None:
        return None
    raw_ids = [selected_ids] if isinstance(selected_ids, str) else selected_ids
    requested: list[str] = []
    for value in raw_ids:
        if value is None:
            continue
        text = str(value).strip()
        if text and text not in requested:
            requested.append(text)
    return requested


def _render_item(item: EvidenceBriefItem) -> str:
    """Render the bibliographic fields actually available for one card."""
    lines = ["TY  - RPRT"]
    fields = [("ID", item.evidence_id)]
    fields.extend(("AU", author) for author in item.authors)
    fields.extend(
        [
            ("TI", item.title),
            ("JF", item.journal),
            ("T2", item.source),
            ("PY", item.year),
            ("DO", item.doi),
            ("UR", item.source_url),
        ]
    )
    for tag, value in fields:
        text = _ris_text(value)
        if text:
            lines.append(f"{tag}  - {text}")
    lines.append("ER  -")
    return "\n".join(lines)


def render_publications_ris(publications: Iterable[object]) -> str:
    """Render locally imported publication records with the same RIS conventions."""
    rendered = []
    for publication in publications:
        fields = [("ID", publication.record_id), ("AN", publication.pmid)]
        fields.extend(("AU", author) for author in publication.authors)
        fields.extend(
            [
                ("TI", publication.title),
                ("JO", publication.journal),
                ("PY", publication.year),
                ("DO", publication.doi),
                ("AB", publication.abstract),
            ]
        )
        lines = ["TY  - JOUR"]
        lines.extend(f"{tag}  - {text}" for tag, value in fields if (text := _ris_text(value)))
        lines.append("ER  -")
        rendered.append("\n".join(lines))
    return "\n\n".join(rendered)


def render_selected_evidence_ris(
    source: object,
    selected_ids: Iterable[str] | None = None,
) -> str:
    """Render Stage 4 evidence cards as RIS, optionally filtering by guideline ID.

    ``source`` accepts a ``Stage4EvidenceResult``, a response containing one,
    an evidence-card mapping, or an iterable of cards. With ``selected_ids``
    omitted, all available cards are rendered. Supplied IDs must all exist in
    the source. Duplicate IDs and duplicate cards are emitted only once while
    preserving the source order.
    """
    brief = build_evidence_brief(source)
    items = list(brief.items)
    requested = _requested_ids(selected_ids)
    if requested is not None:
        available = {item.evidence_id for item in items if item.evidence_id.strip() != "未提供"}
        unknown = [identifier for identifier in requested if identifier not in available]
        if unknown:
            formatted = ", ".join(unknown)
            raise ValueError(f"Unknown selected guideline ID(s): {formatted}")
        wanted = set(requested)
        items = [item for item in items if item.evidence_id in wanted]

    return "\n\n".join(_render_item(item) for item in items)
