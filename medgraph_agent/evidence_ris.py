"""Render selected Stage 4 evidence cards as RIS references."""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import quote

from medgraph_agent.evidence_brief import EvidenceBriefItem, build_evidence_brief
from medgraph_agent.pubmed_nbib import (
    Publication,
    _normalized_doi,
    _normalized_pmid,
    _publication_identifiers,
)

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


def unique_publications_for_ris(publications: Iterable[Publication]) -> list[Publication]:
    """Keep the first selected record per local ID, normalized PMID, or DOI.

    Titles never establish identity, and duplicate metadata is not merged into
    the first record.
    """
    selected: list[Publication] = []
    seen: set[tuple[str, str]] = set()
    for publication in publications:
        identifiers = _publication_identifiers(publication)
        record_id = publication.record_id.strip()
        if record_id:
            identifiers.append(("ID", record_id))
        duplicate = any(identifier in seen for identifier in identifiers)
        seen.update(identifiers)
        if not duplicate:
            selected.append(publication)
    return selected


def _publication_url(publication: Publication) -> str:
    pmid = _normalized_pmid(publication.pmid)
    if pmid:
        return f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
    doi = _normalized_doi(publication.doi)
    if doi:
        return f"https://doi.org/{quote(doi, safe='/')}"
    return ""


def render_publications_ris(publications: Iterable[Publication]) -> str:
    """Render unique local publications without inferring missing metadata or type."""
    rendered = []
    for publication in unique_publications_for_ris(publications):
        fields = [("ID", publication.record_id), ("AN", publication.pmid)]
        fields.extend(("AU", author) for author in publication.authors)
        fields.extend(
            [
                ("TI", publication.title),
                ("JO", publication.journal),
                ("PY", publication.year),
                ("DO", publication.doi),
                ("AB", publication.abstract),
                ("UR", _publication_url(publication)),
            ]
        )
        lines = ["TY  - GEN"]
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
