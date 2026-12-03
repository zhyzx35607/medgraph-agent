"""Extract source-linked treatment and outcome statements from clinical text."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class TreatmentEvent:
    date: str
    treatment: str
    outcome: str
    source_quote: str
    source_reference: str


# Input month names are English regardless of the host locale.
_MONTHS = {
    name: n for n, name in enumerate(
        [
            "january", "february", "march", "april", "may", "june", "july",
            "august", "september", "october", "november", "december",
        ],
        1,
    )
}
_MONTHS.update({name[:3]: n for name, n in _MONTHS.items()} | {"sept": 9})
_MONTH = r"(?:" + "|".join(_MONTHS) + r")\.?"
_YEAR = r"(?:19|20)\d{2}"
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_UNKNOWN = (
    r"(?:date\s*:?\s*(?:(?:is|was)\s+)?(?:unknown|unclear|unspecified|not (?:known|recorded|reported|provided))"
    r"|unknown date|undated|no date (?:given|documented|reported)|日期不[详明]|时间不[详明])"
)
_DATE = re.compile(
    rf"(?<![a-z0-9])(?:{_YEAR}(?:[-/]\d{{1,2}}){{0,2}}(?![-/]\d)"
    rf"|\d{{1,2}}/\d{{1,2}}/{_YEAR}|{_MONTH}\s+(?:{_DAY},?\s+)?{_YEAR}"
    rf"|{_DAY}\s+{_MONTH},?\s+{_YEAR})(?![a-z0-9年])"
    rf"|(?<!\d){_YEAR}年(?:\d{{1,2}}月(?:\d{{1,2}}日)?)?|{_UNKNOWN}",
    re.IGNORECASE,
)
_DATE_PREFIX = r"(?:(?:on|in|by|at)\s+|[于在])?"
_NEW_CLAUSE = re.compile(
    rf"(?P<separator>[;；,，]\s*(?:(?:and(?: then)?|then|but)\s+)?|\s+(?:and(?: then)?|but|then)\s+)"
    rf"{_DATE_PREFIX}$", re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|(?<=[。！？])\s*")
_ABBREVIATION = re.compile(rf"(?:\b(?:{_MONTH}|Dr|Mr|Mrs|Ms|vs)|e\.g|i\.e)\.$", re.IGNORECASE)
_TREATMENT = re.compile(
    r"\b(?:start(?:ed|ing)?|began|initiated|commenced|received|administered|prescribed|treated with|"
    r"given|took|taking|underwent|performed|continued|discontinued|stopped|switched|tapered|"
    r"increased|reduced|resumed|restarted|placed on|therapy|medications?|treatment|therapies|"
    r"antibiotics?|surgery|dialysis|chemotherapy|radiotherapy|immunotherapy|transplant|"
    r"metformin|insulin|aspirin|warfarin|prednisone|ibuprofen)\b|"
    r"\d(?:\.\d+)?\s*(?:mg|mcg|μg|g|ml|units?)\b|"
    r"开始服用|给予|予以|给药|服用|口服|静滴|静注|静脉注射|接受|继续|停用|调整|改用|手术|治疗",
    re.IGNORECASE,
)
_OUTCOME = re.compile(
    r"\b(?:improv(?:ed|ement|ing)|resolv(?:ed|ing)|resolution|responded|response|"
    r"worsen(?:ed|ing)|progress(?:ed|ion)|remission|stable|unchanged|persisted|"
    r"recurr(?:ed|ence)|relaps(?:e|ed)|recovered|tolerated|died|discharged|"
    r"adverse (?:effect|event)s?|side effects?|no (?:benefit|change)|decreased|normalized|subsided|"
    r"(?:did not|failed to) (?:improve|respond|resolve))\b|"
    r"缓解|好转|改善|减轻|加重|恶化|稳定|消退|复发|痊愈|无效|不良反应|恢复正常",
    re.IGNORECASE,
)
_CLAUSE_BREAK = re.compile(r"\s*(?:[;,，；]|\b(?:and|but|with)\b)\s*", re.IGNORECASE)
_SECTION = re.compile(
    r"^(?:baseline|initial visit|follow[- ]up|history|treatment(?: history)?|medications?|"
    r"hospital course|clinical course|methods?|results?|outcomes?|discussion|assessment|plan|"
    r"病史|治疗经过|用药史|随访|结果)(?:\s+[-—–]\s+.*)?$", re.IGNORECASE,
)


def _normalized_date(token: str) -> str:
    """Keep the source precision. An invalid or unstated calendar date stays unknown."""
    numbers = [int(value) for value in re.findall(r"\d+", token)]
    if not numbers:
        return "Unknown"
    if match := re.search(_MONTH, token, re.IGNORECASE):
        month = _MONTHS[match[0].lower().rstrip(".")]
        year = numbers.pop()
        parts = [year, month, *numbers]
    elif re.match(r"\d{1,2}/", token):
        month, day, year = numbers
        parts = [year, month, day]
    else:
        parts = numbers
    year, month, day = (parts + [1, 1])[:3]
    try:
        iso = date(year, month, day).isoformat()
    except ValueError:
        return "Unknown"
    return "-".join(iso.split("-")[:len(parts)])


def _statements(line: str) -> Iterator[str]:
    start = 0
    for boundary in _SENTENCE_END.finditer(line):
        if _ABBREVIATION.search(line[start:boundary.start()]):
            continue
        yield from _dated_clauses(line[start:boundary.start()])
        start = boundary.end()
    yield from _dated_clauses(line[start:])


def _dated_clauses(sentence: str) -> Iterator[str]:
    """Split at a clause introducing another date, keeping commas inside written dates."""
    start = 0
    previous_end = 0
    for stamp in _DATE.finditer(sentence):
        separator = _NEW_CLAUSE.search(sentence, previous_end, stamp.start())
        if separator:
            yield sentence[start:separator.start()]
            start = separator.end("separator")
        previous_end = stamp.end()
    yield sentence[start:]


def _event_parts(statement: str) -> tuple[str, str]:
    # Keep subjects, negation and plans verbatim, including passive forms such as “aspirin was stopped”.
    statement = statement.strip(" \t.,;:，；：。！？!?")
    treatment = _TREATMENT.search(statement)
    outcome = _OUTCOME.search(statement)
    if treatment and outcome:
        left, right = sorted((treatment, outcome), key=lambda match: match.start())
        boundaries = list(_CLAUSE_BREAK.finditer(statement, left.end(), right.start()))
        if boundaries:
            separator = boundaries[-1]
            before = statement[:separator.start()].rstrip(" ,;，；")
            after = statement[separator.end():]
            return (before, after) if left is treatment else (after, before)
    return statement if treatment else "", statement if outcome else ""


def extract_timeline(text: str, source: str = "<text>") -> list[TreatmentEvent]:
    """Sort dated events chronologically, preserving source order for ties and unknown dates."""
    events = []
    section = ""
    section_date = "Unknown"
    for number, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", raw.strip())
        if not line:
            continue
        heading = line.strip("# ").rstrip(":：").strip()
        if (line.startswith("#") or line.endswith((":", "："))
                or _SECTION.fullmatch(heading) or _DATE.fullmatch(heading)):
            section = heading
            stamp = _DATE.search(heading)
            section_date = _normalized_date(stamp[0]) if stamp else "Unknown"
            continue
        reference = f"{source} · {section} · line {number}" if section else f"{source} · line {number}"
        for quote in _statements(line):
            quote = quote.strip()
            statement = quote
            event_date = section_date
            if stamp := _DATE.search(quote):
                event_date = _normalized_date(stamp[0])
                if re.fullmatch(_DATE_PREFIX, quote[:stamp.start()], re.IGNORECASE):
                    statement = quote[stamp.end():].lstrip(" \t,;:—–-，；：")
            treatment, outcome = _event_parts(statement)
            if treatment or outcome:
                events.append(TreatmentEvent(event_date, treatment, outcome, quote, reference))
    return sorted(events, key=lambda event: (event.date == "Unknown", event.date))
