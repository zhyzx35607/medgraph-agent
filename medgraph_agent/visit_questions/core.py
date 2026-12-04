"""Editable, source-linked questions to take to a clinical visit."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from html import escape
from pathlib import Path

_PRIORITIES = ("high", "normal", "low")
_PRIORITY_ORDER = {priority: index for index, priority in enumerate(_PRIORITIES)}
_NOTICE = "For discussion with your clinician. This checklist is not medical advice or a diagnosis."


@dataclass
class VisitQuestion:
    """A question prompt with optional source context."""

    id: str
    text: str
    priority: str = "normal"
    source_reference: str = ""
    source_quote: str = ""
    origin: str = "user"


@dataclass
class VisitQuestionDraft:
    """A visit checklist that can be edited and exported."""

    title: str
    questions: list[VisitQuestion]


def _validate_priority(priority: str) -> None:
    if priority not in _PRIORITIES:
        raise ValueError(f"priority must be one of: {', '.join(_PRIORITIES)}")


def _ordered_questions(draft: VisitQuestionDraft) -> list[VisitQuestion]:
    return sorted(
        draft.questions,
        key=lambda question: (_PRIORITY_ORDER.get(question.priority, len(_PRIORITY_ORDER)), question.id),
    )


def create_draft(
    sources: Sequence[Path],
    suggestions: Sequence[str] = (),
    title: str | None = None,
) -> VisitQuestionDraft:
    """Create editable prompts from selected text excerpts and optional uncited questions.

    Each nonblank source line is preserved verbatim as context and cited by file and line.
    Suggestions are user-authored prompts and never receive an evidence citation.
    """
    questions: list[VisitQuestion] = []
    for source in sources:
        path = Path(source)
        content = path.read_text(encoding="utf-8-sig")
        # Keep references useful as local links without embedding a host-specific absolute path.
        reference_path = path.as_posix() if not path.is_absolute() else path.name
        for line_number, line in enumerate(content.splitlines(), start=1):
            quote = line.strip()
            if quote:
                questions.append(
                    VisitQuestion(
                        id=f"Q{len(questions) + 1:03d}",
                        text="What does this finding mean for my care?",
                        priority="normal",
                        source_reference=f"{reference_path}:{line_number}",
                        source_quote=quote,
                        origin="evidence",
                    )
                )

    for suggestion in suggestions:
        text = suggestion.strip()
        if text:
            questions.append(
                VisitQuestion(
                    id=f"Q{len(questions) + 1:03d}",
                    text=text,
                    priority="normal",
                    origin="user",
                )
            )

    draft_title = title or (Path(sources[0]).stem.replace("_", " ").title() if sources else "Visit questions")
    return VisitQuestionDraft(title=draft_title, questions=questions)


def load_draft(path: Path) -> VisitQuestionDraft:
    """Load a draft written by :func:`save_draft`."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    questions = [VisitQuestion(**question) for question in data["questions"]]
    return VisitQuestionDraft(title=data["title"], questions=questions)


def save_draft(draft: VisitQuestionDraft, path: Path) -> None:
    """Write a draft as editable, portable JSON."""
    Path(path).write_text(
        json.dumps(asdict(draft), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def edit_question(
    draft: VisitQuestionDraft,
    question_id: str,
    *,
    text: str | None = None,
    priority: str | None = None,
) -> VisitQuestionDraft:
    """Edit a question in place and return the draft."""
    question = next((item for item in draft.questions if item.id == question_id), None)
    if question is None:
        raise ValueError(f"question not found: {question_id}")
    if text is not None:
        if not text.strip():
            raise ValueError("question text cannot be empty")
        question.text = text.strip()
        # Editing a prompt makes its wording user-authored while retaining cited context.
        question.origin = "user"
    if priority is not None:
        _validate_priority(priority)
        question.priority = priority
    return draft


def add_user_question(
    draft: VisitQuestionDraft,
    text: str,
    priority: str = "normal",
) -> VisitQuestionDraft:
    """Append a clearly uncited, user-authored question."""
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("question text cannot be empty")
    _validate_priority(priority)
    draft.questions.append(
        VisitQuestion(
            id=f"Q{len(draft.questions) + 1:03d}",
            text=clean_text,
            priority=priority,
            origin="user",
        )
    )
    return draft


def render_markdown(draft: VisitQuestionDraft) -> str:
    """Render a print-ready Markdown checklist."""
    lines = [f"# {draft.title}", "", f"> {_NOTICE}", ""]
    for question in _ordered_questions(draft):
        label = _question_label(question)
        lines.extend(
            [
                f"- [ ] **{question.text}**",
                f"  - {label} · Priority: {question.priority}",
            ]
        )
        if question.source_quote:
            lines.append(f"  - Cited context: “{question.source_quote}”")
            lines.append(f"  - Source: `{question.source_reference}`")
        lines.append("")
    if not draft.questions:
        lines.extend(["No questions yet.", ""])
    return "\n".join(lines)


def render_html(draft: VisitQuestionDraft) -> str:
    """Render a self-contained, print-friendly HTML checklist."""
    items: list[str] = []
    for question in _ordered_questions(draft):
        label = _question_label(question)
        context = ""
        if question.source_quote:
            context = (
                '<div class="context"><strong>Cited context:</strong> '
                f'<q>{escape(question.source_quote)}</q><br>'
                f'<strong>Source:</strong> <code>{escape(question.source_reference)}</code></div>'
            )
        items.append(
            '<li class="question">'
            '<div class="check" aria-hidden="true">☐</div>'
            '<div class="body">'
            f'<p class="text">{escape(question.text)}</p>'
            f'<p class="meta">{escape(label)} · Priority: {escape(question.priority)}</p>'
            f"{context}</div></li>"
        )
    if not items:
        items.append('<li class="empty">No questions yet.</li>')
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>""" + escape(draft.title) + """</title>
<style>
body{font:16px/1.5 system-ui,sans-serif;color:#17212b;max-width:760px;margin:2rem auto;padding:0 1rem}
h1{font-size:1.7rem}.notice{color:#4b5563;border-left:3px solid #94a3b8;padding:.5rem .8rem}
ol{padding:0;list-style:none}.question{display:flex;gap:.8rem;border-bottom:1px solid #d8dee5;padding:1rem 0;break-inside:avoid}.check{font-size:1.5rem}.body{flex:1}.text{font-weight:650;margin:0}.meta{font-size:.9rem;color:#475569;margin:.35rem 0}.context{background:#f5f7fa;padding:.6rem .8rem;font-size:.92rem}.empty{padding:1rem 0}
@media print{body{max-width:none;margin:0;padding:0}.question{break-inside:avoid}.context{background:#fff}}
</style>
</head>
<body>
<h1>""" + escape(draft.title) + """</h1>
<p class="notice">""" + escape(_NOTICE) + """</p>
<ol>
""" + "\n".join(items) + """
</ol>
</body>
</html>
"""


def _question_label(question: VisitQuestion) -> str:
    if question.origin == "evidence":
        return "Evidence-linked prompt"
    return "Your edited question · linked context" if question.source_quote else "Your question · uncited"
