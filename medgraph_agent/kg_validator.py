"""Structural, referential, synonym, safety-rule and IC validation for bundled knowledge."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from itertools import product
from pathlib import Path

from jsonschema import Draft202012Validator

from medgraph_agent.kg_reasoner import KnowledgeGraphReasoner
from medgraph_agent.knowledge import DIRECTORY, SPECIALTIES

BASE = Path(__file__).resolve().parent / "data"


def validate_knowledge_with_counts() -> tuple[list[str], dict[str, tuple[int, int]]]:
    errors: list[str] = []
    phenotypes = json.loads((BASE / "phenotypes.json").read_text(encoding="utf-8"))["phenotypes"]
    diseases = json.loads((BASE / "disease_graph.json").read_text(encoding="utf-8"))["diseases"]
    guidelines = json.loads((BASE / "guidelines.json").read_text(encoding="utf-8"))["guidelines"]
    packs = [json.loads((DIRECTORY / f"{code}.json").read_text(encoding="utf-8")) for code in SPECIALTIES]
    schema = json.loads((DIRECTORY / "schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    for code, pack in zip(SPECIALTIES, packs):
        errors.extend(f"{code}/{error.json_path}: {error.message}" for error in validator.iter_errors(pack))
    if errors:
        return errors, {}
    # Every synthetic specialty datum declares its stable source family and content hash.
    for code, pack in zip(SPECIALTIES, packs):
        for field, base_rows in (("phenotypes", phenotypes), ("diseases", diseases), ("guidelines", guidelines)):
            for row in pack[field]:
                provenance = row.get("provenance")
                expected_hash = hashlib.sha256(
                    json.dumps({key: value for key, value in row.items() if key != "provenance"},
                               ensure_ascii=False, sort_keys=True).encode("utf-8")
                ).hexdigest()
                if not provenance or provenance.get("source_type") != "public_synthetic":
                    errors.append(f"{code}/{field}/{row['id']} missing synthetic source provenance")
                elif provenance.get("content_sha256") != expected_hash:
                    errors.append(f"{code}/{field}/{row['id']} provenance hash mismatch")
            base_rows.extend(pack[field])

    legacy = json.loads((BASE / "disease_graph.json").read_text(encoding="utf-8"))["diseases"]
    expected_legacy_ids = {row["id"] for row in legacy}
    actual_ids = {row["id"] for row in diseases}
    if not expected_legacy_ids <= actual_ids:
        errors.append(f"missing legacy disease IDs: {sorted(expected_legacy_ids - actual_ids)}")
    actual_by_id = {row["id"]: row for row in diseases}
    for legacy_row in legacy:
        if legacy_row["id"] in actual_by_id and actual_by_id[legacy_row["id"]] != legacy_row:
            errors.append(f"legacy disease content changed: {legacy_row['id']}")
    legacy_count = sum(row.get("source") != "public_synthetic" for row in diseases)
    if legacy_count < 24:
        errors.append(f"expected at least 24 retained legacy diseases, found {legacy_count}")

    pids = {item["id"] for item in phenotypes}
    dids = {item["id"] for item in diseases}
    gids = {item["id"] for item in guidelines}
    for field, rows in (("phenotype", phenotypes), ("disease", diseases), ("guideline", guidelines)):
        ids = [item["id"] for item in rows]
        if len(ids) != len(set(ids)):
            errors.append(f"duplicate {field} IDs")
    synonym_owners: dict[str, set[str]] = defaultdict(set)
    for item in phenotypes:
        terms = [item["name_zh"], item["name_en"], *item.get("synonyms", [])]
        for term in terms:
            normalized = " ".join(term.casefold().split())
            synonym_owners[normalized].add(item["id"])
        if len(item.get("synonyms", [])) != len({x.casefold() for x in item.get("synonyms", [])}):
            errors.append(f"{item['id']} has duplicate synonyms")
    errors.extend(f"ambiguous synonym {term!r}: {sorted(owners)}"
                  for term, owners in synonym_owners.items() if len(owners) > 1)
    for disease in diseases:
        if not disease.get("phenotypes"):
            errors.append(f"{disease['id']} has no phenotype edges")
        if len(disease.get("phenotypes", {})) < 3:
            errors.append(f"{disease['id']} has insufficient differential features")
        if not 0 < disease.get("prior", 0) <= 1:
            errors.append(f"{disease['id']} has invalid prior")
        for pid, edge in disease.get("phenotypes", {}).items():
            if pid not in pids:
                errors.append(f"{disease['id']} references unknown phenotype {pid}")
            if not 0 < edge.get("weight", 0) <= 1:
                errors.append(f"{disease['id']} has invalid IC edge weight {pid}")
        for pid, penalty in disease.get("exclusion_penalties", {}).items():
            if pid not in disease.get("phenotypes", {}) or not 0 <= penalty <= 1:
                errors.append(f"{disease['id']} has contradictory exclusion rule {pid}")
    for guideline in guidelines:
        errors.extend(f"{guideline['id']} references unknown disease {did}"
                      for did in guideline.get("disease_ids", []) if did not in dids)
        errors.extend(f"{guideline['id']} references unknown phenotype {pid}"
                      for pid in guideline.get("phenotype_ids", []) if pid not in pids)
    seen_conditions: dict[tuple[str, tuple[str, ...]], str] = {}
    rule_ids = set()
    rules = json.loads((DIRECTORY / "safety.json").read_text(encoding="utf-8"))
    safety_schema = {"type": "array", "items": {"$ref": "#/$defs/safety_rule"}, "$defs": schema["$defs"]}
    errors.extend(f"safety/{error.json_path}: {error.message}"
                  for error in Draft202012Validator(safety_schema).iter_errors(rules))
    if errors:
        return errors, {}
    for rule in rules:
        kind, trigger, drugs = rule["kind"], rule["trigger"], rule["drugs"]
        rule_id = rule["id"]
        if rule_id in rule_ids:
            errors.append(f"duplicate safety rule ID {rule_id}")
        for drug, operand in product(drugs, trigger):
            terms = (drug.casefold().strip(), operand.casefold().strip())
            if kind == "ddi":
                terms = tuple(sorted(terms))
                if terms[0] == terms[1]:
                    errors.append(f"self-interaction in {rule_id}")
            condition = (kind, terms)
            previous_rule = seen_conditions.setdefault(condition, rule_id)
            if previous_rule != rule_id:
                errors.append(f"overlapping safety condition in {previous_rule} and {rule_id}: {terms}")
        if kind == "disease_drug_contraindication" and not set(trigger) <= dids:
            errors.append(f"unknown disease in {rule_id}")
        rule_ids.add(rule_id)
    counts = {
        "diseases": (len(dids), 120),
        "phenotypes": (len(pids), 450),
        "guidelines": (len(gids), 80),
        "safety rules": (len(rule_ids), 60),
    }
    for label, (actual, minimum) in counts.items():
        if actual < minimum:
            errors.append(f"expected at least {minimum} {label}, found {actual}")

    reasoner = KnowledgeGraphReasoner()
    specificity_by_frequency = defaultdict(set)
    for pid in pids:
        specificity_by_frequency[reasoner.phenotype_doc_freq[pid]].add(reasoner.get_ic(pid))
    previous = float("inf")
    for frequency, weights in sorted(specificity_by_frequency.items()):
        weight = min(weights)
        if len(weights) != 1 or not 0 < weight < previous:
            errors.append(f"IC monotonicity failed at document frequency {frequency}")
        previous = weight
    by_signature: dict[frozenset[str], str] = {}
    for disease in diseases:
        distinctive = frozenset(
            pid for pid, edge in disease["phenotypes"].items()
            if edge["weight"] >= 0.5 and reasoner.get_ic(pid) >= 1
        )
        if len(distinctive) < 2:
            errors.append(f"{disease['id']} has fewer than two high-specificity features")
        other = by_signature.setdefault(distinctive, disease["id"])
        if other != disease["id"]:
            errors.append(f"{disease['id']} and {other} have identical high-specificity feature sets")
    return errors, counts


def validate_knowledge() -> list[str]:
    return validate_knowledge_with_counts()[0]


def validate_or_raise() -> None:
    errors = validate_knowledge()
    if errors:
        raise ValueError("Knowledge graph validation failed:\n" + "\n".join(errors))
