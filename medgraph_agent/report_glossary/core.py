"""Deterministic, source-linked terminology lookup for report text."""

from __future__ import annotations

import re
from datetime import datetime

_MEDLINEPLUS = "MedlinePlus, U.S. National Library of Medicine"
_TERMS = (
    {
        "id": "anemia",
        "label": "Anemia",
        "aliases": (("anemia", False), ("anaemia", False), ("贫血", False)),
        "explanation": "A condition in which the blood has too few healthy red blood cells or too little hemoglobin to carry oxygen well.",
        "source": _MEDLINEPLUS,
        "source_url": "https://medlineplus.gov/anemia.html",
    },
    {
        "id": "blood-pressure",
        "label": "Blood pressure",
        "aliases": (("high blood pressure", False), ("blood pressure", False), ("BP", True), ("血压", False)),
        "explanation": "The force of blood pushing against artery walls. A report may give separate readings for when the heart beats and rests.",
        "source": _MEDLINEPLUS,
        "source_url": "https://medlineplus.gov/highbloodpressure.html",
    },
    {
        "id": "chronic-kidney-disease",
        "label": "Chronic kidney disease",
        "aliases": (("chronic kidney disease", False), ("CKD", True), ("慢性肾病", False)),
        "explanation": "A long-term condition in which the kidneys are damaged or do not filter blood as well as usual.",
        "source": _MEDLINEPLUS,
        "source_url": "https://medlineplus.gov/chronickidneydisease.html",
    },
    {
        "id": "diabetes",
        "label": "Diabetes",
        "aliases": (("diabetes", False), ("diabetes mellitus", False), ("糖尿病", False)),
        "explanation": "A condition that causes blood glucose, also called blood sugar, to be too high.",
        "source": _MEDLINEPLUS,
        "source_url": "https://medlineplus.gov/diabetes.html",
    },
    {
        "id": "edema",
        "label": "Edema",
        "aliases": (("edema", False), ("oedema", False), ("水肿", False)),
        "explanation": "Swelling caused by fluid collecting in body tissues.",
        "source": _MEDLINEPLUS,
        "source_url": "https://medlineplus.gov/edema.html",
    },
    {
        "id": "heart-attack",
        "label": "Heart attack (myocardial infarction)",
        "aliases": (("myocardial infarction", False), ("heart attack", False), ("心肌梗死", False)),
        "explanation": "Damage to heart muscle that happens when its blood supply is blocked, usually by a blood clot.",
        "source": _MEDLINEPLUS,
        "source_url": "https://medlineplus.gov/heartattack.html",
    },
    {
        "id": "hypertension",
        "label": "Hypertension",
        "aliases": (("hypertension", False), ("高血压", False)),
        "explanation": "Blood pressure that stays higher than the healthy range over time.",
        "source": _MEDLINEPLUS,
        "source_url": "https://medlineplus.gov/highbloodpressure.html",
    },
    {
        "id": "magnetic-resonance-imaging",
        "label": "Magnetic resonance imaging (MRI)",
        "aliases": (("magnetic resonance imaging", False), ("MRI", True), ("磁共振成像", False)),
        "explanation": "An imaging test that uses magnets and radio waves to create pictures of structures inside the body.",
        "source": _MEDLINEPLUS,
        "source_url": "https://medlineplus.gov/mriscans.html",
    },
)

_AMBIGUOUS_ABBREVIATIONS = {"MS", "PT", "RA"}
_ABBREVIATION = re.compile(r"(?<![A-Za-z0-9])[A-Z][A-Z0-9]{1,7}(?![A-Za-z0-9])")


def _alias_pattern(alias: str, case_sensitive: bool) -> re.Pattern[str]:
    flags = 0 if case_sensitive else re.IGNORECASE
    escaped = re.escape(alias)
    if alias.isascii():
        return re.compile(r"(?<![A-Za-z0-9])" + escaped + r"(?![A-Za-z0-9])", flags)
    return re.compile(escaped, flags)


def _sentence_excerpt(text: str, start: int, end: int) -> tuple[str, int, int]:
    """Return the original sentence containing a matched term and its offsets."""
    left = start
    while left > 0 and text[left - 1] not in ".!?。！？\n\r":
        left -= 1
    while left < start and text[left].isspace():
        left += 1

    right = end
    while right < len(text) and text[right] not in ".!?。！？\n\r":
        right += 1
    if right < len(text) and text[right] in ".!?。！？":
        right += 1
    return text[left:right], left, right


def read_report(text: str, source: str = "Uploaded report") -> dict:
    """Find exact term occurrences without changing the supplied report text."""
    candidates: list[dict] = []
    definitions = {item["id"]: item for item in _TERMS}

    for definition in _TERMS:
        for alias, case_sensitive in definition["aliases"]:
            for match in _alias_pattern(alias, case_sensitive).finditer(text):
                candidates.append(
                    {
                        "start": match.start(),
                        "end": match.end(),
                        "term_id": definition["id"],
                    }
                )

    recognized = sorted(candidates, key=lambda item: (item["start"], -(item["end"] - item["start"])))
    non_overlapping: list[dict] = []
    for candidate in recognized:
        if non_overlapping and candidate["start"] < non_overlapping[-1]["end"]:
            continue
        non_overlapping.append(candidate)

    for match in _ABBREVIATION.finditer(text):
        overlaps_known_term = any(
            match.start() < item["end"] and item["start"] < match.end() for item in non_overlapping
        )
        if not overlaps_known_term:
            abbreviation = match.group()
            non_overlapping.append(
                {
                    "start": match.start(),
                    "end": match.end(),
                    "term_id": f"abbreviation:{abbreviation}",
                    "abbreviation": abbreviation,
                }
            )
    non_overlapping.sort(key=lambda item: (item["start"], item["end"]))

    retrieved_at = datetime.now().astimezone().date().isoformat()
    occurrences: list[dict] = []
    terms_by_id: dict[str, dict] = {}
    for index, match in enumerate(non_overlapping, start=1):
        term_id = match["term_id"]
        matched_text = text[match["start"]:match["end"]]
        excerpt, excerpt_start, excerpt_end = _sentence_excerpt(text, match["start"], match["end"])
        occurrence_id = f"occurrence-{index:03d}"
        definition = definitions.get(term_id)
        if definition:
            term = terms_by_id.setdefault(
                term_id,
                {
                    "id": term_id,
                    "label": definition["label"],
                    "status": "explained",
                    "explanation": definition["explanation"],
                    "source": definition["source"],
                    "source_url": definition["source_url"],
                    "retrieved_at": retrieved_at,
                    "occurrence_ids": [],
                },
            )
        else:
            abbreviation = match["abbreviation"]
            status = "ambiguous" if abbreviation in _AMBIGUOUS_ABBREVIATIONS else "unresolved"
            message = (
                "This abbreviation has more than one possible meaning. Its meaning cannot be determined from this report excerpt."
                if status == "ambiguous"
                else "No explanation is available for this abbreviation in the bundled terminology sources."
            )
            term = terms_by_id.setdefault(
                term_id,
                {
                    "id": term_id,
                    "label": abbreviation,
                    "status": status,
                    "explanation": message,
                    "source": None,
                    "source_url": None,
                    "retrieved_at": None,
                    "occurrence_ids": [],
                },
            )
        term["occurrence_ids"].append(occurrence_id)
        occurrences.append(
            {
                "id": occurrence_id,
                "term_id": term_id,
                "term": matched_text,
                "start": match["start"],
                "end": match["end"],
                "excerpt": excerpt,
                "excerpt_start": excerpt_start,
                "excerpt_end": excerpt_end,
            }
        )

    return {
        "text": text,
        "source": source.strip() or "Uploaded report",
        "occurrences": occurrences,
        "terms": list(terms_by_id.values()),
    }
