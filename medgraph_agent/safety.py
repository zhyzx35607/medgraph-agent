"""Data-driven synthetic medication conflict checks shared by EMR and workbench."""

import json
import re
from functools import lru_cache
from pathlib import Path

from medgraph_agent.schemas import PatientProfile, QualityIssue


@lru_cache(maxsize=1)
def safety_rules() -> tuple[dict, ...]:
    return tuple(json.loads(Path(__file__).with_name("knowledge").joinpath("safety.json").read_text(
        encoding="utf-8"
    )))


@lru_cache(maxsize=512)
def _ascii_term(term: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", re.IGNORECASE)


def mentions(text: str, terms: list[str]) -> bool:
    return any(
        bool(_ascii_term(term).search(text))
        if term.isascii() else term in text
        for term in terms
    )


def medication_conflicts(profile: PatientProfile, plan: list[str], disease_ids=()) -> list[QualityIssue]:
    medications = (*plan, *profile.current_medications)

    def treatments(terms: list[str]) -> bool:
        return any(mentions(item, terms) for item in medications)

    if not medications:
        return []

    issues = []
    for rule in safety_rules():
        kind = rule["kind"]
        if not treatments(rule["drugs"]):
            continue
        trigger = rule["trigger"]
        if kind == "ddi":
            matched = treatments(trigger)
        elif kind == "allergy_cross_reactivity":
            matched = any(mentions(item, trigger) for item in profile.allergies)
        elif kind == "comorbidity_contraindication":
            matched = any(mentions(item, trigger) for item in profile.past_history)
        elif kind == "disease_drug_contraindication":
            matched = any(did in trigger for did in disease_ids)
        elif trigger == ["pregnancy"]:
            matched = profile.pregnant
        else:
            matched = profile.age is not None and profile.age < int(trigger[0])
        if matched:
            issues.append(QualityIssue(
                rule_id=rule["id"], category=kind, severity=rule["severity"],
                title=rule["title"], detail=rule["detail"],
                recommendation="请由临床医生与药师复核适应证、用药记录和适用说明书。",
            ))
    return issues
