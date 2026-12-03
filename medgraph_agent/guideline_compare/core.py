"""Deterministic extraction and rendering for local guideline comparisons."""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from io import StringIO
from pathlib import Path


@dataclass
class ComparisonRow:
    topic: str
    guideline: str
    recommendation: str
    population: str
    intervention: str
    evidence_wording: str
    strength: str
    publication_date: str
    source_quote: str
    source_filename: str
    section: str
    line_number: int
    conflict: bool = False


@dataclass
class ComparisonBoard:
    rows: list[ComparisonRow]


@dataclass(frozen=True)
class _SourceLine:
    number: int
    raw: str
    text: str
    section: str
    heading: bool = False


_MARKDOWN_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_PLAIN_HEADING = re.compile(
    r"^(recommendations?|population|populations|intervention|evidence(?:\s+(?:quality|wording))?|"
    r"strength(?:\s+of\s+recommendation)?|methods?|scope|target population|clinical question)\s*:?[ \t]*$",
    re.IGNORECASE,
)
_LABEL = re.compile(
    r"^\s*(?:[-*+]\s*)?(?P<label>target population|populations?|intervention|"
    r"recommended intervention|recommendation(?:\s+strength)?|strength(?:\s+of\s+recommendation)?|"
    r"evidence(?:\s+(?:wording|quality|certainty|strength))?|certainty(?:\s+of\s+evidence)?|"
    r"grade|publication date|date published|published|updated|topic)\s*[:\u2013\u2014-]\s*(?P<value>.*)$",
    re.IGNORECASE,
)
_DATE_VALUE = re.compile(
    r"\b(?:19|20|21)\d{2}\b(?:[-/]\d{1,2}(?:[-/]\d{1,2})?|\s+[A-Za-z]+(?:\s+\d{1,2}(?:,)?\s+(?:19|20|21)\d{2})?)?"
)
_RECOMMENDATION = re.compile(
    r"\b(?:recommend(?:s|ed|ation)?|should|must|ought\s+to|suggest(?:s|ed)?|"
    r"may\s+be\s+considered|not\s+recommended|avoid|contraindicated|"
    r"offer(?:ed|s)?|provide(?:d|s)?|use(?:d|s)?)\b",
    re.IGNORECASE,
)
_POPULATION = re.compile(
    r"\b(?:adults?|children|adolescents?|infants?|pregnan\w+|patients?|people|"
    r"individuals?|participants?|population|with\s+[\w-]+)\b",
    re.IGNORECASE,
)
_INTERVENTION = re.compile(
    r"\b(?:intervention|treatment|therapy|therap(?:y|ies)|medication|procedure|"
    r"mobilization|exercise|screening|vaccination|surgery|care)\b",
    re.IGNORECASE,
)
_NEGATIVE_STANCE = re.compile(
    r"\b(?:recommend\w*\s+(?:strongly\s+)?against|do\s+not\s+recommend|"
    r"recommend\w*\s+not\s+to|should\s+not|must\s+not|ought\s+not|"
    r"not\s+recommended|not\s+be\s+used|avoid|contraindicated|"
    r"no\s+recommendation\s+(?:for|to)|recommend\w*\s+against)\b",
    re.IGNORECASE,
)
_POSITIVE_STANCE = re.compile(
    r"\b(?:recommend\w*|should|must|ought\s+to|suggest\w*|may\s+be\s+considered|"
    r"offer\w*|provide\w*|use\w*)\b",
    re.IGNORECASE,
)
_STRENGTH = re.compile(
    r"\b(?:strong(?:ly)?|conditional|weak|moderate|good practice|GRADE\s*[1-2][A-D]?)\b",
    re.IGNORECASE,
)


def _source_lines(text: str) -> list[_SourceLine]:
    section = "Unlabeled"
    result: list[_SourceLine] = []
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        markdown_heading = _MARKDOWN_HEADING.fullmatch(stripped)
        plain_heading = _PLAIN_HEADING.fullmatch(stripped)
        heading_match = markdown_heading or plain_heading
        if heading_match:
            section = heading_match.group(1).strip().strip("# ")
            result.append(_SourceLine(number, raw, section, section, heading=True))
            continue
        text_value = re.sub(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)", "", stripped)
        result.append(_SourceLine(number, raw, text_value, section))
    return result


def _label_value(line: _SourceLine) -> tuple[str, str] | None:
    match = _LABEL.match(line.text)
    if not match:
        return None
    label = re.sub(r"\s+", " ", match.group("label").casefold())
    return label, match.group("value").strip()


def _field_label(line: _SourceLine, field: str) -> bool:
    parsed = _label_value(line)
    if not parsed:
        return False
    label, _ = parsed
    if field == "population":
        return label in {"population", "populations", "target population"}
    if field == "intervention":
        return label in {"intervention", "recommended intervention"}
    if field == "evidence_wording":
        return label.startswith("evidence") or label in {"certainty of evidence"}
    if field == "strength":
        return label in {
            "strength", "strength of recommendation", "recommendation strength", "grade", "evidence strength"
        }
    return False


def _recommendation_line(line: _SourceLine) -> bool:
    parsed = _label_value(line)
    if parsed and parsed[0] in {"recommendation", "recommendation strength"}:
        return bool(parsed[1])
    if not line.text:
        return False
    if "recommendation" in line.section.casefold():
        return True
    return bool(_RECOMMENDATION.search(line.text))


def _recommendation_text(line: _SourceLine) -> str:
    parsed = _label_value(line)
    if parsed and parsed[0] in {"recommendation", "recommendation strength"}:
        return parsed[1]
    return line.text.strip()


def _field_value(lines: list[_SourceLine], candidate: _SourceLine, field: str) -> str:
    nearby = [
        line for line in lines
        if not line.heading and line.section == candidate.section and abs(line.number - candidate.number) <= 6
    ]
    labeled = [(abs(line.number - candidate.number), line.number, _label_value(line))
               for line in nearby if _field_label(line, field)]
    labeled.sort(key=lambda item: (item[0], item[1]))
    if labeled:
        return labeled[0][2][1]

    section_names = {
        "population": {"population", "populations", "target population"},
        "intervention": {"intervention", "recommended intervention"},
        "evidence_wording": {"evidence", "evidence quality", "evidence wording", "certainty of evidence"},
        "strength": {"strength", "strength of recommendation", "recommendation strength", "evidence strength"},
    }
    field_section_lines = [
        line for line in lines
        if not line.heading
        and line.section.casefold().strip() in section_names[field]
        and line.text
        and abs(line.number - candidate.number) <= 20
        and not _recommendation_line(line)
    ]
    if field_section_lines:
        return min(field_section_lines, key=lambda line: (abs(line.number - candidate.number), line.number)).text

    if field == "population":
        pattern = _POPULATION
    elif field == "intervention":
        intervention = _INTERVENTION.search(candidate.text)
        if intervention:
            return intervention.group(0)
        pattern = _INTERVENTION
    else:
        return ""
    contextual = [
        line for line in nearby
        if line.number != candidate.number and not _recommendation_line(line) and pattern.search(line.text)
    ]
    if not contextual:
        return ""
    return min(contextual, key=lambda line: (abs(line.number - candidate.number), line.number)).text


def _publication_date(lines: list[_SourceLine]) -> str:
    for line in lines:
        parsed = _label_value(line)
        if parsed and parsed[0] in {"publication date", "date published", "published", "updated"}:
            match = _DATE_VALUE.search(parsed[1])
            return match.group(0) if match else parsed[1]
    for line in lines:
        if re.search(r"\b(?:publication date|published|last updated|updated)\b", line.text, re.IGNORECASE):
            match = _DATE_VALUE.search(line.text)
            if match:
                return match.group(0)
    return ""


def _display_name(filename: str, lines: list[_SourceLine]) -> str:
    for line in lines:
        if line.heading and line.raw.lstrip().startswith("# "):
            return line.section
    first_line = next((line for line in lines if line.text), None)
    if first_line and not _label_value(first_line):
        return first_line.text
    return Path(filename).stem or filename


def _topic_matches(text: str, topic: str) -> bool:
    return bool(topic) and topic.casefold() in text.casefold()


def _candidate_matches_topic(
    candidate: _SourceLine, lines: list[_SourceLine], topic: str
) -> bool:
    if _topic_matches(candidate.text, topic) or _topic_matches(candidate.section, topic):
        return True
    nearby = [
        line for line in lines
        if not line.heading and line.section == candidate.section and abs(line.number - candidate.number) <= 6
    ]
    topic_lines = [line for line in nearby if _topic_matches(line.text, topic)]
    if not topic_lines:
        return False
    nearby_recommendations = [line for line in nearby if _recommendation_line(line)]
    return len(nearby_recommendations) <= 1 or any(line.number == candidate.number for line in topic_lines)


def _strength_for(text: str, lines: list[_SourceLine], candidate: _SourceLine) -> str:
    value = _field_value(lines, candidate, "strength")
    if value:
        return value
    match = _STRENGTH.search(text)
    return match.group(0) if match else ""


def _stance(recommendation: str) -> str:
    if re.search(r"\bno\s+recommendation\b", recommendation, re.IGNORECASE):
        return "neutral"
    if _NEGATIVE_STANCE.search(recommendation):
        return "negative"
    if _POSITIVE_STANCE.search(recommendation):
        return "positive"
    return "neutral"


def compare_guidelines(
    sources: Iterable[tuple[str, str]], topics: Iterable[str]
) -> ComparisonBoard:
    """Extract topic-specific recommendation rows from named guideline text."""
    topic_list: list[str] = []
    seen_topics: set[str] = set()
    for topic in topics:
        clean_topic = topic.strip()
        if clean_topic and clean_topic.casefold() not in seen_topics:
            topic_list.append(clean_topic)
            seen_topics.add(clean_topic.casefold())

    documents: list[tuple[str, list[_SourceLine], str, str]] = []
    for filename, text in sources:
        lines = _source_lines(text)
        documents.append((filename, lines, _display_name(filename, lines), _publication_date(lines)))

    rows: list[ComparisonRow] = []
    row_stances: list[str] = []
    for topic in topic_list:
        for filename, lines, guideline, publication_date in documents:
            for line in lines:
                if line.heading or not _recommendation_line(line):
                    continue
                if not _candidate_matches_topic(line, lines, topic):
                    continue
                recommendation = _recommendation_text(line)
                if not recommendation:
                    continue
                row = ComparisonRow(
                    topic=topic,
                    guideline=guideline,
                    recommendation=recommendation,
                    population=_field_value(lines, line, "population"),
                    intervention=_field_value(lines, line, "intervention"),
                    evidence_wording=_field_value(lines, line, "evidence_wording"),
                    strength=_strength_for(recommendation, lines, line),
                    publication_date=publication_date,
                    source_quote=line.raw.strip(),
                    source_filename=filename,
                    section=line.section,
                    line_number=line.number,
                )
                rows.append(row)
                row_stances.append(_stance(recommendation))

    by_topic_guideline: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for row, stance in zip(rows, row_stances):
        if stance in {"positive", "negative"}:
            by_topic_guideline[row.topic][row.source_filename].add(stance)
    for row, stance in zip(rows, row_stances):
        if stance not in {"positive", "negative"}:
            continue
        other_stances = {
            other_stance
            for filename, stances in by_topic_guideline[row.topic].items()
            if filename != row.source_filename
            for other_stance in stances
        }
        row.conflict = ("positive" if stance == "negative" else "negative") in other_stances

    return ComparisonBoard(rows)


def _filtered_rows(
    board: ComparisonBoard, topic_filter: str | None, guideline_filter: str | None
) -> list[ComparisonRow]:
    topic_value = topic_filter.casefold().strip() if topic_filter else ""
    guideline_value = guideline_filter.casefold().strip() if guideline_filter else ""
    return [
        row for row in board.rows
        if (not topic_value or row.topic.casefold() == topic_value)
        and (
            not guideline_value
            or guideline_value in row.guideline.casefold()
            or guideline_value in row.source_filename.casefold()
        )
    ]


def _markdown_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\r", " ").replace("\n", "<br>")


def to_markdown(
    board: ComparisonBoard,
    topic_filter: str | None = None,
    guideline_filter: str | None = None,
) -> str:
    """Render an editable Markdown board with recommendation quotations and locations."""
    columns = (
        "Topic", "Guideline", "Recommendation", "Population", "Intervention", "Evidence wording",
        "Strength", "Publication date", "Source quotation", "Source location", "Conflict",
    )
    lines = [
        "# Guideline comparison board",
        "",
        "| " + " | ".join(columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    rows = _filtered_rows(board, topic_filter, guideline_filter)
    for row in rows:
        location = f"{row.source_filename} · line {row.line_number}"
        if row.section and row.section != "Unlabeled":
            location += f" · {row.section}"
        linked_location = f"[{_markdown_cell(location)}]({row.source_filename}#L{row.line_number})"
        values = (
            row.topic,
            row.guideline,
            row.recommendation,
            row.population,
            row.intervention,
            row.evidence_wording,
            row.strength,
            row.publication_date,
            row.source_quote,
            linked_location,
            "⚠️ CONFLICT" if row.conflict else "",
        )
        lines.append("| " + " | ".join(_markdown_cell(value) for value in values) + " |")
    if not rows:
        lines.extend(["", "No recommendations matched the selected topics and filters."])
    return "\n".join(lines) + "\n"


def to_csv(
    board: ComparisonBoard,
    topic_filter: str | None = None,
    guideline_filter: str | None = None,
) -> str:
    """Render editable CSV rows, retaining the exact quote and source line."""
    fields = (
        "topic", "guideline", "recommendation", "population", "intervention", "evidence_wording",
        "strength", "publication_date", "source_quote", "source_filename", "section", "line_number",
        "conflict",
    )
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for row in _filtered_rows(board, topic_filter, guideline_filter):
        writer.writerow({
            **{field: getattr(row, field) for field in fields if field != "conflict"},
            "conflict": "true" if row.conflict else "false",
        })
    return output.getvalue()
