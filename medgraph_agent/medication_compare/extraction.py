"""Small, deterministic extraction of source-linked medication regimen facts."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Evidence:
    """A field value tied to the exact line that supports it."""

    value: str
    quote: str
    source: str
    line: int


@dataclass
class Regimen:
    """Medication evidence found in one selected source."""

    medication: str
    source: str
    indication: list[Evidence] = field(default_factory=list)
    dose: list[Evidence] = field(default_factory=list)
    schedule: list[Evidence] = field(default_factory=list)
    outcome: list[Evidence] = field(default_factory=list)


_MED_LABEL = re.compile(r"^\s*(?:[-*]\s*)?(?:medication|medications|drug|regimen)\s*:\s*(.+?)\s*$", re.IGNORECASE)
_FIELD_LABELS = {
    "indication": re.compile(r"^\s*(?:[-*]\s*)?(?:indication|reason|for)\s*:\s*(.*?)\s*$", re.IGNORECASE),
    "dose": re.compile(r"^\s*(?:[-*]\s*)?(?:dose|dosage)\s*:\s*(.*?)\s*$", re.IGNORECASE),
    "schedule": re.compile(r"^\s*(?:[-*]\s*)?(?:schedule|timing|frequency|administration)\s*:\s*(.*?)\s*$", re.IGNORECASE),
    "outcome": re.compile(r"^\s*(?:[-*]\s*)?(?:outcome|response|result)\s*:\s*(.*?)\s*$", re.IGNORECASE),
}
_DOSE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:mcg|μg|µg|mg|g|kg|ml|mL|units?|IU)\b(?:\s*/\s*(?:day|dose|kg))?", re.IGNORECASE)
_SCHEDULE = re.compile(
    r"\b(?:once|twice|three times|four times|\d+\s*times?)\s+(?:daily|a day|per day|weekly|a week)\b"
    r"|\b(?:daily|weekly|nightly|every\s+\d+\s+hours?|q\d+h|q\.\s*\d+\s*h|as needed|PRN|BID|TID|QID|OD|BD)\b"
    r"|\b(?:morning|evening|bedtime|with meals|before meals|after meals)\b",
    re.IGNORECASE,
)
_OUTCOME = re.compile(
    r"\b(?:improv\w*|worsen\w*|stable|unchanged|resolved|persist\w*|tolerat\w*|"
    r"respond\w*|no benefit|no change|adverse effect\w*|side effect\w*|discontinued because)\b"
    r"|缓解|好转|改善|减轻|加重|恶化|稳定|消退|复发|无效|不良反应",
    re.IGNORECASE,
)
_INDICATION = re.compile(r"\bfor\s+([^.;,]+)", re.IGNORECASE)


def _clean(value: str) -> str:
    return value.strip().strip(" \\t:;,.，；。")


def _evidence(value: str, quote: str, source: str, line: int) -> Evidence | None:
    value = _clean(value)
    if not value:
        return None
    return Evidence(value=value, quote=quote, source=source, line=line)


def _add(regimen: Regimen, field_name: str, value: str, quote: str, line: int) -> None:
    evidence = _evidence(value, quote, regimen.source, line)
    if evidence and evidence not in getattr(regimen, field_name):
        getattr(regimen, field_name).append(evidence)


def _medication_from_dose_line(line: str) -> str:
    """Infer a name from the short, common form “Drug 5 mg …”; labels remain preferred."""
    dose = _DOSE.search(line)
    if not dose:
        return ""
    prefix = line[:dose.start()].strip(" \t:-–—")
    prefix = re.sub(r"^(?:patient\s+)?(?:started|taking|takes|took|prescribed|received|given|continued|on)\s+", "", prefix, flags=re.IGNORECASE)
    prefix = re.sub(r"^(?:the\s+)?(?:patient|pt)\s+(?:was\s+)?(?:started|taking|prescribed|given)\s+", "", prefix, flags=re.IGNORECASE)
    # In narrative clauses, retain the final one or two name-like words before the dose.
    words = re.findall(r"[A-Za-z][A-Za-z0-9'’-]*", prefix)
    if not words:
        return ""
    if len(words) <= 2:
        return " ".join(words)
    return " ".join(words[-2:])


def _capture_narrative_fields(regimen: Regimen, quote: str, line: int) -> None:
    """Pull only explicit, compact evidence phrases from an already associated line."""
    if not regimen.dose and (match := _DOSE.search(quote)):
        _add(regimen, "dose", match[0], quote, line)
    if not regimen.schedule and (match := _SCHEDULE.search(quote)):
        _add(regimen, "schedule", match[0], quote, line)
    if not regimen.outcome and (match := _OUTCOME.search(quote)):
        # Preserve a short clause around the outcome term, including negation/context.
        start = quote.rfind(";", 0, match.start()) + 1
        end = next((p for p in (quote.find(";", match.end()), quote.find(".", match.end())) if p >= 0), len(quote))
        _add(regimen, "outcome", quote[start:end], quote, line)
    if not regimen.indication and (match := _INDICATION.search(quote)):
        _add(regimen, "indication", match[1], quote, line)


def extract_regimens(sources: Iterable[str | Path]) -> list[Regimen]:
    """Extract medication facts from selected UTF-8 text files.

    Each returned regimen belongs to one source. Labeled lines (``Medication:``,
    ``Dose:``, ``Schedule:``, etc.) are preferred; compact prose such as
    ``Metformin 500 mg twice daily for diabetes`` is also recognized. Unstated
    fields remain empty so consumers can display them as unknown. No treatment
    recommendations or inferred clinical conclusions are produced.
    """
    result: list[Regimen] = []
    for source_path in sources:
        path = Path(source_path)
        text = path.read_text(encoding="utf-8")
        source = path.name
        by_name: dict[str, Regimen] = {}
        active: Regimen | None = None
        for line_number, raw in enumerate(text.splitlines(), 1):
            quote = raw.strip()
            if not quote:
                continue
            medication_match = _MED_LABEL.match(quote)
            if medication_match:
                medication = _clean(medication_match[1])
                if not medication:
                    active = None
                    continue
                key = medication.casefold()
                active = by_name.get(key)
                if active is None:
                    active = Regimen(medication=medication, source=source)
                    by_name[key] = active
                result_line = _evidence(medication, quote, source, line_number)
                # Medication identity is retained in the quote, but not duplicated as a comparison field.
                del result_line
                _capture_narrative_fields(active, quote, line_number)
                continue

            matched_field = False
            for field_name, pattern in _FIELD_LABELS.items():
                match = pattern.match(quote)
                if match:
                    matched_field = True
                    value = match[1]
                    if field_name == "dose" and not value and (dose := _DOSE.search(quote)):
                        value = dose[0]
                    if active:
                        _add(active, field_name, value, quote, line_number)
                    break
            if matched_field:
                continue

            if active:
                _capture_narrative_fields(active, quote, line_number)
            elif _DOSE.search(quote):
                medication = _medication_from_dose_line(quote)
                if medication:
                    active = by_name.get(medication.casefold())
                    if active is None:
                        active = Regimen(medication=medication, source=source)
                        by_name[medication.casefold()] = active
                    _capture_narrative_fields(active, quote, line_number)
        result.extend(by_name.values())
    return result
