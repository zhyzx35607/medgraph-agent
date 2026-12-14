"""Expose the consultation pipeline's bundled medical catalogs as evidence graphs."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

from evidence_graph.ingest import normalize_label
from evidence_graph.models import Claim, Entity, EvidenceGraph, EvidenceSource, ProvenanceSpan
from medgraph_agent.evidence_retriever import DEFAULT_GUIDELINES_PATH
from medgraph_agent.kg_reasoner import DEFAULT_GRAPH_PATH
from medgraph_agent.knowledge import DIRECTORY, SPECIALTIES, specialty_packs
from medgraph_agent.phenotype_extractor import DEFAULT_PHENOTYPES_PATH
from medgraph_agent.safety import safety_rules


def _catalog_claim(
    source: EvidenceSource,
    subject_id: str,
    predicate: str,
    object_id: str,
    confidence: float,
) -> Claim:
    text = source.metadata["text"]
    return Claim(
        id=f"{source.id}:{predicate}:{subject_id}:{object_id}",
        subject_id=subject_id,
        predicate=predicate,
        object_id=object_id,
        polarity="supports",
        confidence=confidence,
        provenance=(
            ProvenanceSpan(
                source_id=source.id,
                source_version=source.version,
                start=0,
                end=len(text),
                text=text,
            ),
        ),
    )


def _drug_entity(names: list[str]) -> Entity:
    """Use the explicit name groups of the selected bundled safety rules."""
    identity = json.dumps(sorted(set(names)), ensure_ascii=False)
    label = names[0]
    return Entity(
        id=f"DRUG:{sha256(identity.encode('utf-8')).hexdigest()}",
        kind="drug",
        label=label,
        normalized_label=normalize_label(label),
        aliases=tuple(sorted(set(names) - {label})),
    )


def build_builtin_graph() -> EvidenceGraph:
    """Read the bundled consultation catalogs, specialty packs and safety rules.

    Medical identifiers remain intact. Disease associations retain their catalog
    weights. Guideline, workup and safety links have confidence 1 for explicit
    catalog membership.
    Each source is a canonical JSON snapshot of a catalog record, so its spans
    address ``source.metadata["text"]``. Original source references, synthetic
    provenance and document versions accompany the snapshot.
    """
    documents = [
        (path, json.loads(path.read_text(encoding="utf-8")))
        for path in (DEFAULT_PHENOTYPES_PATH, DEFAULT_GRAPH_PATH, DEFAULT_GUIDELINES_PATH)
    ]
    documents.extend(
        (DIRECTORY / f"{code}.json", pack)
        for code, pack in zip(SPECIALTIES, specialty_packs())
    )
    entities: dict[str, Entity] = {}
    sources: list[EvidenceSource] = []
    claims: list[Claim] = []
    catalog_records: list[tuple[str, dict, EvidenceSource]] = []

    for path, document in documents:
        relative_path = path.relative_to(Path(__file__).resolve().parent).as_posix()
        for field, kind in (("phenotypes", "phenotype"), ("diseases", "disease"), ("guidelines", "guideline")):
            for index, row in enumerate(document.get(field, ())):
                label = row.get("name_zh", row.get("title", row["id"]))
                aliases = {row["name_en"]} if row.get("name_en") else set()
                aliases.update(row.get("synonyms", ()))
                aliases.discard(label)
                entities[row["id"]] = Entity(
                    id=row["id"],
                    kind=kind,
                    label=label,
                    normalized_label=normalize_label(label),
                    aliases=tuple(sorted(aliases)),
                )
                text = json.dumps(row, ensure_ascii=False, sort_keys=True, indent=2)
                metadata = {
                    "title": label,
                    "catalog": relative_path,
                    "catalog_field": field,
                    "representation": "canonical_json_record",
                    "text": text,
                    **{str(key): str(value) for key, value in row.get("provenance", {}).items()},
                }
                for key in ("source", "source_url", "year", "evidence_level", "grade"):
                    if key in row:
                        metadata[key] = str(row[key])
                if document.get("disclaimer"):
                    metadata["disclaimer"] = str(document["disclaimer"])
                if kind == "disease":
                    metadata["confidence_semantics"] = (
                        "has_phenotype uses the catalog association weight. "
                        "Absence relations use the absolute absence-rule coefficient. "
                        "recommended_workup uses 1.0 for explicit catalog membership."
                    )
                elif kind == "guideline":
                    metadata["confidence_semantics"] = "explicit catalog membership"
                source = EvidenceSource(
                    id=f"medgraph:{relative_path}#{field}/{row['id']}",
                    version=str(document["version"]),
                    locator=f"medgraph_agent/{relative_path}#/{field}/{index}",
                    metadata=metadata,
                )
                sources.append(source)
                catalog_records.append((kind, row, source))

    for kind, row, source in catalog_records:
        relations: list[tuple[str, str, float]] = []
        if kind == "disease":
            relations.extend(
                (phenotype_id, "has_phenotype", float(edge["weight"]))
                for phenotype_id, edge in row["phenotypes"].items()
            )
            relations.extend(
                (
                    phenotype_id,
                    "absence_penalizes_diagnosis" if coefficient >= 0 else "absence_supports_diagnosis",
                    abs(float(coefficient)),
                )
                for phenotype_id, coefficient in row.get("exclusion_penalties", {}).items()
            )
            for workup in row.get("recommended_workup", ()):
                workup_id = f"WORKUP:{sha256(workup.encode('utf-8')).hexdigest()}"
                entities[workup_id] = Entity(
                    id=workup_id,
                    kind="workup",
                    label=workup,
                    normalized_label=normalize_label(workup),
                )
                relations.append((workup_id, "recommended_workup", 1.0))
        elif kind == "guideline":
            relations.extend((disease_id, "guideline_for_disease", 1.0) for disease_id in row["disease_ids"])
            relations.extend((phenotype_id, "covers_phenotype", 1.0) for phenotype_id in row["phenotype_ids"])

        for target_id, predicate, confidence in relations:
            if target_id not in entities:
                entities[target_id] = Entity(
                    id=target_id,
                    kind="disease" if target_id.startswith("DIS:") else "phenotype",
                    label=target_id,
                    normalized_label=normalize_label(target_id),
                )
            claims.append(
                _catalog_claim(source, row["id"], predicate, target_id, confidence)
            )

    rules = safety_rules()
    canonical_rules = json.dumps(rules, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    safety_version = f"sha256:{sha256(canonical_rules.encode('utf-8')).hexdigest()}"
    for index, rule in enumerate(rules):
        if rule["kind"] not in {"ddi", "disease_drug_contraindication"}:
            continue
        text = json.dumps(rule, ensure_ascii=False, sort_keys=True, indent=2)
        source = EvidenceSource(
            id=f"medgraph:knowledge/safety.json#{rule['id']}",
            version=safety_version,
            locator=f"medgraph_agent/knowledge/safety.json#/{index}",
            metadata={
                "catalog": "knowledge/safety.json",
                "representation": "canonical_json_record",
                "version_semantics": "SHA-256 of the complete canonical safety rule catalog",
                "confidence_semantics": "1.0 denotes an explicitly declared safety rule",
                "text": text,
                **{key: rule[key] for key in ("id", "kind", "title", "detail", "severity")},
            },
        )
        sources.append(source)
        drug = _drug_entity(rule["drugs"])
        entities[drug.id] = drug
        if rule["kind"] == "ddi":
            interacting_drug = _drug_entity(rule["trigger"])
            entities[interacting_drug.id] = interacting_drug
            claims.append(_catalog_claim(source, drug.id, "ddi", interacting_drug.id, 1.0))
        else:
            claims.extend(
                _catalog_claim(source, disease_id, rule["kind"], drug.id, 1.0)
                for disease_id in rule["trigger"]
            )

    return EvidenceGraph(
        entities=tuple(sorted(entities.values(), key=lambda item: item.id)),
        sources=tuple(sorted(sources, key=lambda item: (item.id, item.version))),
        claims=tuple(sorted(claims, key=lambda item: item.id)),
    )
