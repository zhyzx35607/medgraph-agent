"""Build a patient-facing brief while keeping record facts, guideline context, and questions separate."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from html import escape

from medgraph_agent.treatment_timeline.core import TreatmentEvent

NON_DIAGNOSTIC_NOTICE = (
    "For discussion with your care team. This brief is not a diagnosis, treatment recommendation, "
    "or substitute for advice from a qualified clinician. Do not start, stop, or change medication "
    "based on this document."
)


@dataclass(frozen=True)
class SourceCitation:
    """A source excerpt and the date/uncertainty needed to interpret it."""

    label: str
    reference: str
    date: str
    quote: str
    uncertainty: str
    evidence_level: str = ""
    grade: str = ""


@dataclass(frozen=True)
class BriefFact:
    """A fact copied from a source excerpt, never an inferred patient status."""

    text: str
    kind: str
    citation: SourceCitation


@dataclass(frozen=True)
class EvidenceExcerpt:
    """Guideline text kept distinct from facts documented about the patient."""

    text: str
    citation: SourceCitation


@dataclass(frozen=True)
class DiscussionQuestion:
    """A prompt for the care team; it is not presented as a documented fact."""

    text: str
    citation: SourceCitation | None = None
    status_label: str = "Question to discuss; not a documented fact"


@dataclass(frozen=True)
class BriefSection:
    id: str
    title: str
    intro: str = ""
    facts: tuple[BriefFact, ...] = ()
    evidence: tuple[EvidenceExcerpt, ...] = ()
    questions: tuple[DiscussionQuestion, ...] = ()
    context_notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class PatientBrief:
    title: str
    notice: str
    sections: tuple[BriefSection, ...]


def _value(row: object, key: str, default: object = "") -> object:
    if isinstance(row, Mapping):
        return row.get(key, default)
    return getattr(row, key, default)


def _string(row: object, key: str, default: str = "") -> str:
    value = _value(row, key, default)
    return str(value) if value is not None else default


def _items(values: Iterable[object] | object | None) -> list[object]:
    if values is None:
        return []
    if isinstance(values, (str, bytes, Mapping)):
        return [values]
    try:
        return list(values)  # type: ignore[arg-type]
    except TypeError:
        return [values]


def _has_date(value: str) -> bool:
    return bool(
        value
        and value.lower()
        not in {"unknown", "undated", "none", "not recorded", "date not supplied", "n/a"}
    )


def _display_date(value: str) -> str:
    return value if _has_date(value) else "Date not recorded / timing uncertain"


def _event_citation(event: object) -> SourceCitation | None:
    quote = _string(event, "source_quote").strip()
    if not quote:
        return None
    date = _string(event, "date", "Unknown").strip() or "Unknown"
    return SourceCitation(
        label="Timeline record",
        reference=_string(event, "source_reference", "Source reference not supplied") or "Source reference not supplied",
        date=date,
        quote=quote,
        uncertainty=(
            "Date not recorded in the source; this excerpt does not establish current status."
            if not _has_date(date)
            else "This is a dated record excerpt; it does not establish current status."
        ),
    )


def _citation_key(citation: SourceCitation) -> tuple[str, ...]:
    return (
        citation.label,
        citation.reference,
        citation.date,
        citation.quote,
        citation.uncertainty,
        citation.evidence_level,
        citation.grade,
    )


def build_patient_brief(
    events: Iterable[TreatmentEvent | Mapping[str, object]],
    evidence_cards: Iterable[object] = (),
    questions: Iterable[str | Mapping[str, object]] = (),
    current_medications: Iterable[str | Mapping[str, object]] = (),
    sections: Mapping[str, str] | None = None,
) -> PatientBrief:
    """Create editable, source-linked sections from selected timeline and guideline rows.

    ``sections`` supplies editable clinician-written introductory notes. A plain medication string
    is shown as unverified context, never as a record fact. Medication mappings become facts only
    when they include a source excerpt.
    """
    event_rows = _items(events)
    evidence_rows = _items(evidence_cards)
    edits = sections or {}
    event_facts: list[BriefFact] = []
    medication_facts: list[BriefFact] = []
    event_citations: list[SourceCitation | None] = []
    omitted_event_count = 0

    for event in event_rows:
        citation = _event_citation(event)
        event_citations.append(citation)
        if citation is None:
            omitted_event_count += 1
            continue
        event_facts.append(BriefFact(citation.quote, "Documented timeline entry", citation))
        treatment = _string(event, "treatment").strip()
        if treatment:
            medication_facts.append(BriefFact(treatment, "Recorded treatment", citation))

    # The newest dated selected entry is useful context, but is explicitly not a claim about today.
    dated_events = [
        (index, event, event_citations[index])
        for index, event in enumerate(event_rows)
        if event_citations[index] and _has_date(event_citations[index].date)
    ]
    latest = max(dated_events, key=lambda row: (row[2].date, row[0])) if dated_events else None
    status_facts = (
        (BriefFact(latest[2].quote, "Most recent selected dated record", latest[2]),)
        if latest
        else ()
    )
    status_notes = () if latest else ("No dated selected record excerpt is available to describe status.",)

    medication_notes: list[str] = []
    for row in _items(current_medications):
        if isinstance(row, Mapping):
            text = str(row.get("text", row.get("name", ""))).strip()
            quote = str(row.get("source_quote", "")).strip()
            reference = str(row.get("source_reference", row.get("reference", ""))).strip()
            if text and quote:
                date = str(row.get("date", "Unknown")) or "Unknown"
                citation = SourceCitation(
                    "Medication context",
                    reference or "Clinician-supplied source excerpt",
                    date,
                    quote,
                    "Confirm whether this medicine is current and prescribed to this person; the excerpt may be incomplete."
                    if not _has_date(date)
                    else "Confirm whether this medicine is current and prescribed to this person.",
                )
                medication_facts.append(BriefFact(text, "Medication context from cited excerpt", citation))
            elif text:
                medication_notes.append(f"{text} — clinician-entered; not source-verified")
        else:
            text = str(row).strip()
            if text:
                medication_notes.append(f"{text} — clinician-entered; not source-verified")
    if medication_notes:
        medication_notes.insert(0, "These entries are context only and are not documented facts in this brief.")
    if omitted_event_count:
        medication_notes.append(
            f"{omitted_event_count} selected timeline entr{'y was' if omitted_event_count == 1 else 'ies were'} "
            "omitted from cited facts because no source excerpt was supplied."
        )

    evidence: list[EvidenceExcerpt] = []
    for card in evidence_rows:
        quote = _string(card, "key_points").strip()
        if not quote:
            continue
        guideline_id = _string(card, "guideline_id", "Guideline")
        title = _string(card, "title", guideline_id)
        source = _string(card, "source", "Source not supplied")
        year = _string(card, "year", "Date not supplied")
        level = _string(card, "evidence_level")
        grade = _string(card, "grade")
        reference = f"{source} · {title} · {guideline_id}"
        label = "Guideline context (not a patient-specific fact)"
        evidence.append(
            EvidenceExcerpt(
                quote,
                SourceCitation(
                    label,
                    reference,
                    year,
                    quote,
                    "Guideline context is not an individualized recommendation; confirm applicability with the care team.",
                    level,
                    grade,
                ),
            )
        )

    discussion: list[DiscussionQuestion] = []
    for question in _items(questions):
        if isinstance(question, Mapping):
            text = str(question.get("text", "")).strip()
            event_index = question.get("event_index")
            citation = None
            if isinstance(event_index, int) and 0 <= event_index < len(event_citations):
                citation = event_citations[event_index]
            if text:
                discussion.append(
                    DiscussionQuestion(
                        text,
                        citation,
                        "Question to discuss; not a documented fact" if citation else "Suggested question; not evidence",
                    )
                )
        else:
            text = str(question).strip()
            if text:
                discussion.append(DiscussionQuestion(text))

    def intro(section_id: str) -> str:
        return str(edits.get(section_id, "")).strip()

    result_sections = (
        BriefSection(
            "current_status",
            "Current status in selected records",
            intro("current_status"),
            facts=status_facts,
            context_notes=status_notes,
        ),
        BriefSection(
            "timeline",
            "Selected treatment timeline",
            intro("timeline"),
            facts=tuple(event_facts),
            context_notes=("Each entry repeats a source excerpt; a record entry may not describe the current situation.",),
        ),
        BriefSection(
            "medication_context",
            "Medication and treatment context",
            intro("medication_context"),
            facts=tuple(medication_facts),
            context_notes=tuple(medication_notes),
        ),
        BriefSection(
            "guideline_evidence",
            "Guideline evidence to review",
            intro("guideline_evidence"),
            evidence=tuple(evidence),
            context_notes=("These excerpts describe guideline context, not facts about this person or a treatment recommendation.",),
        ),
        BriefSection(
            "questions",
            "Questions to discuss with your care team",
            intro("questions"),
            questions=tuple(discussion),
            context_notes=("Questions are prompts only and do not state a diagnosis or treatment plan.",),
        ),
    )
    return PatientBrief("Patient-Friendly Treatment Brief", NON_DIAGNOSTIC_NOTICE, result_sections)


def _citations(brief: PatientBrief) -> tuple[list[SourceCitation], dict[tuple[str, ...], int]]:
    sources: list[SourceCitation] = []
    indexes: dict[tuple[str, ...], int] = {}

    def add(citation: SourceCitation | None) -> None:
        if citation is None:
            return
        key = _citation_key(citation)
        if key not in indexes:
            indexes[key] = len(sources) + 1
            sources.append(citation)

    for section in brief.sections:
        for fact in section.facts:
            add(fact.citation)
        for evidence in section.evidence:
            add(evidence.citation)
        for question in section.questions:
            add(question.citation)
    return sources, indexes


def render_html(brief: PatientBrief) -> str:
    """Render a printable HTML document with inline links to verbatim source excerpts."""
    sources, indexes = _citations(brief)

    def cite_link(citation: SourceCitation | None) -> str:
        if citation is None:
            return '<span class="no-citation">No linked source excerpt</span>'
        number = indexes[_citation_key(citation)]
        return f'<a class="citation" href="#source-{number}">[{number}]</a>'

    parts = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{escape(brief.title)}</title>",
        (
            "<style>"
            "body{font:16px/1.55 system-ui,sans-serif;max-width:850px;margin:2rem auto;padding:0 1rem;color:#18212b}"
            "h1,h2{line-height:1.2}h2{margin-top:1.8rem;border-bottom:1px solid #ccd4dc;padding-bottom:.35rem}"
            ".notice{border:2px solid #9c2525;background:#fff4f1;padding:1rem;font-weight:700}"
            ".edited{background:#f4f7fa;padding:.7rem;border-left:3px solid #678}"
            ".item{margin:.8rem 0;padding:.8rem;background:#f7f9fb;border-radius:.35rem}"
            ".label{font-size:.88rem;font-weight:700;color:#31465c}.meta{color:#465563;font-size:.9rem}"
            ".quote{margin:.5rem 0 0;padding:.6rem .8rem;border-left:3px solid #94a4b5;background:white;white-space:pre-wrap}"
            ".citation{font-weight:700}.no-citation{color:#744}.sources{break-before:page}"
            ".print-control{position:fixed;right:1.25rem;top:1rem;padding:.55rem .85rem;cursor:pointer}"
            "li{margin:.5rem 0}@media print{body{max-width:none;margin:0;padding:0}.notice{break-inside:avoid}"
            ".print-control{display:none}a{color:inherit;text-decoration:none}a[href^='#source-']::after{content:''}}"
            "</style></head><body>"
        ),
        f"<h1>{escape(brief.title)}</h1>",
        '<button class="print-control" type="button" onclick="window.print()">Print / Save as PDF</button>',
        f'<p class="notice">{escape(brief.notice)}</p>',
    ]
    for section in brief.sections:
        parts.append(f'<section id="{escape(section.id)}"><h2>{escape(section.title)}</h2>')
        if section.intro:
            parts.append(
                '<p class="edited"><strong>Clinician-edited note (not source-linked):</strong> '
                f'{escape(section.intro)}</p>'
            )
        for note in section.context_notes:
            parts.append(f'<p class="meta">{escape(note)}</p>')
        for fact in section.facts:
            number = indexes[_citation_key(fact.citation)]
            parts.append(
                '<article class="item">'
                f'<div class="label">{escape(fact.kind)} {cite_link(fact.citation)}</div>'
                f'<p>{escape(fact.text)}</p>'
                f'<div class="meta">Date: {escape(_display_date(fact.citation.date))} · Uncertainty: '
                f'{escape(fact.citation.uncertainty)}</div>'
                f'<div class="meta">Source: <a href="#source-{number}">{escape(fact.citation.reference)}</a></div>'
                "</article>"
            )
        for excerpt in section.evidence:
            citation = excerpt.citation
            number = indexes[_citation_key(citation)]
            evidence_meta = " · ".join(
                f"{label}: {value}" for label, value in (("Level", citation.evidence_level), ("Grade", citation.grade)) if value
            )
            parts.append(
                '<article class="item"><div class="label">Guideline context (not a patient-specific fact) '
                f'{cite_link(citation)}</div><p>{escape(excerpt.text)}</p>'
                f'<div class="meta">Evidence date: {escape(_display_date(citation.date))}'
                f'{" · " + escape(evidence_meta) if evidence_meta else ""} · Uncertainty: {escape(citation.uncertainty)}</div>'
                f'<div class="meta">Source: <a href="#source-{number}">{escape(citation.reference)}</a></div></article>'
            )
        if section.questions:
            parts.append("<ul>")
            for question in section.questions:
                parts.append(
                    f'<li><strong>{escape(question.status_label)}:</strong> {escape(question.text)} '
                    f'{cite_link(question.citation)}</li>'
                )
            parts.append("</ul>")
        parts.append("</section>")

    parts.append('<section class="sources"><h2>Source excerpts</h2>')
    if not sources:
        parts.append("<p>No source excerpts were supplied.</p>")
    for number, citation in enumerate(sources, 1):
        metadata = [citation.reference, f"Date: {_display_date(citation.date)}"]
        if citation.evidence_level:
            metadata.append(f"Evidence level: {citation.evidence_level}")
        if citation.grade:
            metadata.append(f"Grade: {citation.grade}")
        parts.append(
            f'<article class="item" id="source-{number}"><div class="label">[{number}] '
            f'{escape(citation.label)}</div><div class="meta">{escape(" · ".join(metadata))}</div>'
            f'<blockquote class="quote">{escape(citation.quote)}</blockquote>'
            f'<div class="meta">Uncertainty: {escape(citation.uncertainty)}</div></article>'
        )
    parts.extend(["</section>", "</body></html>"])
    return "\n".join(parts)


def render_text(brief: PatientBrief) -> str:
    """Render a concise secure-sharing text brief with citation keys and supporting excerpts."""
    sources, indexes = _citations(brief)
    lines = [brief.title.upper(), "", f"NOTICE: {brief.notice}", ""]
    for section in brief.sections:
        lines.extend([section.title.upper(), "-" * len(section.title)])
        if section.intro:
            lines.append(f"Clinician-edited note (not source-linked): {section.intro}")
        lines.extend(section.context_notes)
        for fact in section.facts:
            number = indexes[_citation_key(fact.citation)]
            if fact.kind == "Recorded treatment":
                lines.append(f"{fact.kind}: {fact.text} [{number}]")
            else:
                lines.append(f"{fact.kind}: see source excerpt [{number}]")
            lines.append(f"  Date: {_display_date(fact.citation.date)}. Uncertainty: {fact.citation.uncertainty}")
        for excerpt in section.evidence:
            number = indexes[_citation_key(excerpt.citation)]
            citation = excerpt.citation
            labels = [f"Evidence date: {_display_date(citation.date)}"]
            if citation.evidence_level:
                labels.append(f"Level: {citation.evidence_level}")
            if citation.grade:
                labels.append(f"Grade: {citation.grade}")
            lines.append(f"Guideline context (not a patient-specific fact): see guideline excerpt [{number}]")
            lines.append(f"  {'; '.join(labels)}. Uncertainty: {citation.uncertainty}")
        for question in section.questions:
            number = f" [{indexes[_citation_key(question.citation)]}]" if question.citation else ""
            lines.append(f"{question.status_label}: {question.text}{number}")
        lines.append("")
    if sources:
        lines.extend(["SOURCE EXCERPTS", "---------------"])
        for number, citation in enumerate(sources, 1):
            metadata = f"{citation.reference}; date: {_display_date(citation.date)}"
            if citation.evidence_level:
                metadata += f"; evidence level: {citation.evidence_level}"
            if citation.grade:
                metadata += f"; grade: {citation.grade}"
            lines.extend([f"[{number}] {citation.label} — {metadata}", f'    "{citation.quote}"', f"    Uncertainty: {citation.uncertainty}"])
    return "\n".join(lines).rstrip() + "\n"
