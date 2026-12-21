"""Deterministic bounded ingestion and explicit identity-based graph merging."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from evidence_graph.models import Claim, Diagnostic, Entity, EvidenceGraph, EvidenceSource, ProvenanceSpan


@dataclass(frozen=True)
class IngestionLimits:
    max_records: int = 10_000
    max_record_bytes: int = 64_000
    max_text_chars: int = 16_000
    max_entities_per_record: int = 32


def normalize_label(value: str) -> str:
    """Normalize Unicode, whitespace, and case without guessing clinical synonyms."""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _stable_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:20]
    return f"{prefix}:{digest}"


def _record_diagnostic(code: str, message: str, index: int) -> Diagnostic:
    return Diagnostic(code=code, severity="error", record_index=index, message=message)


def ingest_records(records: Iterable[Mapping[str, object]], limits: IngestionLimits | None = None) -> EvidenceGraph:
    """Ingest versioned claim records. Identity is explicit entity ``identity`` or kind+normalized label."""
    bounds = limits or IngestionLimits()
    sources: dict[tuple[str, str], EvidenceSource] = {}
    entities: dict[str, Entity] = {}
    claims: dict[str, Claim] = {}
    diagnostics: list[Diagnostic] = []

    for index, raw in enumerate(records):
        if index >= bounds.max_records:
            diagnostics.append(_record_diagnostic("record_limit", "Input exceeds configured record limit", index))
            break
        try:
            encoded = json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError):
            diagnostics.append(_record_diagnostic("malformed_record", "Record is not JSON serializable", index))
            continue
        if len(encoded) > bounds.max_record_bytes:
            diagnostics.append(_record_diagnostic("record_too_large", "Record exceeds configured byte limit", index))
            continue
        if not isinstance(raw, Mapping):
            diagnostics.append(_record_diagnostic("malformed_record", "Record must be an object", index))
            continue
        required = {"source_id", "source_version", "text", "subject", "predicate", "object", "polarity", "confidence"}
        if not required <= raw.keys():
            diagnostics.append(_record_diagnostic("missing_fields", f"Missing fields: {', '.join(sorted(required - raw.keys()))}", index))
            continue
        source_id, version, text = raw["source_id"], raw["source_version"], raw["text"]
        if not all(isinstance(value, str) and value.strip() for value in (source_id, version)) or not isinstance(text, str):
            diagnostics.append(_record_diagnostic("invalid_source", "Source ID/version must be nonempty strings and text must be a string", index))
            continue
        if len(text) > bounds.max_text_chars:
            diagnostics.append(_record_diagnostic("text_too_long", "Source text exceeds configured character limit", index))
            continue
        start, end = raw.get("start", 0), raw.get("end", len(text))
        empty_text_sentinel = text == "" and start == 0 and end == 0
        valid_text_span = text != "" and isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(text)
        if not empty_text_sentinel and not valid_text_span:
            diagnostics.append(_record_diagnostic("invalid_span", "Source span must be 0,0 for empty text or satisfy 0 <= start < end <= text length", index))
            continue
        subject, obj, predicate = raw["subject"], raw["object"], raw["predicate"]
        if not all(isinstance(value, str) and value.strip() for value in (subject, obj, predicate)):
            diagnostics.append(_record_diagnostic("invalid_claim", "Subject, predicate, and object must be nonempty strings", index))
            continue
        polarity, confidence = raw["polarity"], raw["confidence"]
        if polarity not in {"supports", "refutes", "uncertain"}:
            diagnostics.append(_record_diagnostic("unsupported_polarity", "Polarity must be supports, refutes, or uncertain", index))
            continue
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
            diagnostics.append(_record_diagnostic("invalid_confidence", "Confidence must be a number between 0 and 1", index))
            continue
        entity_specs = (("concept", subject, raw.get("subject_identity")), ("concept", obj, raw.get("object_identity")))
        if len(entity_specs) > bounds.max_entities_per_record:
            diagnostics.append(_record_diagnostic("entity_limit", "Record exceeds configured entity limit", index))
            continue
        ids: list[str] = []
        for kind, label, identity in entity_specs:
            normalized = normalize_label(label)
            if not normalized:
                diagnostics.append(_record_diagnostic("invalid_entity", "Entity label is empty after normalization", index))
                break
            explicit = identity if isinstance(identity, str) and identity.strip() else normalized
            entity_id = _stable_id("entity", kind, explicit if isinstance(identity, str) and identity.strip() else normalized)
            previous = entities.get(entity_id)
            aliases = set(previous.aliases if previous else ())
            if previous and previous.label != label:
                aliases.add(label)
            entities[entity_id] = Entity(id=entity_id, kind=kind, label=previous.label if previous else label,
                                          normalized_label=normalized if not previous else previous.normalized_label,
                                          aliases=tuple(sorted(aliases)))
            ids.append(entity_id)
        else:
            key = (source_id, version)
            sources.setdefault(key, EvidenceSource(id=source_id, version=version,
                locator=str(raw.get("locator", "")), metadata={str(k): str(v) for k, v in raw.get("metadata", {}).items()} if isinstance(raw.get("metadata", {}), Mapping) else {}))
            span = ProvenanceSpan(
                source_id=source_id, source_version=version, start=start, end=end, text=text[start:end]
            )
            claim_id = _stable_id("claim", ids[0], predicate.strip(), ids[1], polarity, str(confidence), source_id, version, str(start), str(end), span.text)
            claim = Claim(id=claim_id, subject_id=ids[0], predicate=predicate.strip(), object_id=ids[1],
                          polarity=polarity, confidence=float(confidence), provenance=(span,))
            claims.setdefault(claim_id, claim)
            competing = [item for item in claims.values() if (item.subject_id, item.predicate, item.object_id) == (claim.subject_id, claim.predicate, claim.object_id) and item.polarity != claim.polarity]
            if competing:
                diagnostics.append(Diagnostic(code="conflicting_claims", severity="warning", record_index=index,
                    message=f"Contradictory polarity retained for {claim.subject_id} {claim.predicate} {claim.object_id}"))

    return EvidenceGraph(sources=tuple(sorted(sources.values(), key=lambda item: (item.id, item.version))),
        entities=tuple(sorted(entities.values(), key=lambda item: item.id)),
        claims=tuple(sorted(claims.values(), key=lambda item: item.id)), diagnostics=tuple(diagnostics))


def merge_graphs(*graphs: EvidenceGraph) -> EvidenceGraph:
    """Union graph records by stable IDs, retaining all distinct claims and source spans."""
    sources = {(item.id, item.version): item for graph in graphs for item in graph.sources}
    entities = {item.id: item for graph in graphs for item in graph.entities}
    claims = {item.id: item for graph in graphs for item in graph.claims}
    diagnostics = {(item.code, item.severity, item.record_index, item.message): item for graph in graphs for item in graph.diagnostics}
    return EvidenceGraph(sources=tuple(sorted(sources.values(), key=lambda item: (item.id, item.version))),
        entities=tuple(sorted(entities.values(), key=lambda item: item.id)),
        claims=tuple(sorted(claims.values(), key=lambda item: item.id)),
        diagnostics=tuple(sorted(diagnostics.values(), key=lambda item: (item.record_index if item.record_index is not None else -1, item.code, item.message))))
