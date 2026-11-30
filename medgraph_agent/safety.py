"""Data-driven synthetic medication conflict checks shared by EMR and workbench."""

import json
import re
from functools import lru_cache
from pathlib import Path

from medgraph_agent.aho import AhoCorasick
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


# The four non-ASCII characters matched by Python's case-insensitive [a-z].
_ASCII_FOLD = str.maketrans("İıſK", "iisk")


@lru_cache(maxsize=1)
def _drug_matchers():
    rules = safety_rules()
    rule_indices: dict[str, set[int]] = {}
    terms = set()
    for index, rule in enumerate(rules):
        for term in rule["drugs"]:
            key = term.lower() if term.isascii() else term
            rule_indices.setdefault(key, set()).add(index)
            terms.add(key)
        if rule["kind"] == "ddi":
            terms.update(term.lower() if term.isascii() else term for term in rule["trigger"])
    return (
        AhoCorasick(term for term in terms if term.isascii()),
        AhoCorasick(term for term in terms if not term.isascii()),
        rule_indices,
    )


def medication_conflicts(profile: PatientProfile, plan: list[str], disease_ids=()) -> list[QualityIssue]:
    medications = (*plan, *profile.current_medications)

    if not medications:
        return []

    ascii_matcher, literal_matcher, rule_indices = _drug_matchers()
    found = set()
    for item in medications:
        normalized = item.lower() if item.isascii() else item.translate(_ASCII_FOLD).lower()
        for start, end, term in ascii_matcher.matches(normalized):
            if (not start or not normalized[start - 1].isascii() or not normalized[start - 1].isalnum()) and (
                end == len(normalized) or not normalized[end].isascii() or not normalized[end].isalnum()
            ):
                found.add(term)
        found.update(term for _, _, term in literal_matcher.matches(item))

    def treatment(term: str) -> bool:
        return (term.lower() if term.isascii() else term) in found

    issues = []
    rules = safety_rules()
    for index in sorted({index for term in found for index in rule_indices.get(term, ())}):
        rule = rules[index]
        kind = rule["kind"]
        trigger = rule["trigger"]
        if kind == "ddi":
            matched = any(map(treatment, trigger))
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
