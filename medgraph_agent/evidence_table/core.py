"""Small, deterministic extraction and export for local medical-paper text."""

from __future__ import annotations

import csv
import html
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from io import StringIO
from pathlib import Path
from urllib.parse import quote as quote_url

from medgraph_agent.pubmed_nbib import Publication


@dataclass(frozen=True)
class EvidenceClaim:
    """One extracted statement and the exact source text that supports it."""

    text: str
    quote: str
    section: str
    kind: str = "reported finding"

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class StudyEvidence:
    filename: str
    population: EvidenceClaim | None
    intervention: EvidenceClaim | None
    comparison: EvidenceClaim | None
    outcome: EvidenceClaim | None
    reported_findings: tuple[EvidenceClaim, ...]
    interpretations: tuple[EvidenceClaim, ...]

    def to_dict(self) -> dict:
        return {
            "filename": self.filename,
            "population": self.population.to_dict() if self.population else None,
            "intervention": self.intervention.to_dict() if self.intervention else None,
            "comparison": self.comparison.to_dict() if self.comparison else None,
            "outcome": self.outcome.to_dict() if self.outcome else None,
            "reported_findings": [claim.to_dict() for claim in self.reported_findings],
            "interpretations": [claim.to_dict() for claim in self.interpretations],
        }


@dataclass(frozen=True)
class EvidenceTable:
    studies: tuple[StudyEvidence, ...]

    def to_dict(self) -> dict:
        return {"studies": [study.to_dict() for study in self.studies]}


_MARKDOWN_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*$")
_TEXT_HEADING = re.compile(
    r"^(abstract|background|introduction|methods?|materials and methods|participants|"
    r"population|study design|intervention|outcomes?|results?|findings|discussion|"
    r"conclusion|limitations?)\s*:?[ \t]*$",
    re.IGNORECASE,
)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")
_FIELD_PATTERNS = {
    "population": re.compile(
        r"\b(?:patients?|participants?|subjects?|adults?|children|people|individuals|"
        r"volunteers?|cohort|population|enrolled|randomi[sz]ed)\b|\bn\s*=\s*\d+",
        re.IGNORECASE,
    ),
    "intervention": re.compile(
        r"\b(?:intervention|treated|treatment|therapy|received|assigned|randomi[sz]ed to|"
        r"compared (?:with|to)|versus|placebo|usual care|control group)\b",
        re.IGNORECASE,
    ),
    "comparison": re.compile(
        r"\b(?:compared (?:with|to)|versus|vs\.?|placebo|control (?:group|condition|arm)|"
        r"usual care|standard care|no intervention)\b",
        re.IGNORECASE,
    ),
    "outcome": re.compile(
        r"\b(?:primary|secondary) outcome\b|\boutcomes?\b|\bendpoints?\b|"
        r"\b(?:was|were) measured\b|\bmeasured (?:at|after|using)\b",
        re.IGNORECASE,
    ),
}
_PICO_LABELS = {
    "population": {"population", "study population", "participants", "population/participants"},
    "intervention": {"intervention", "treatment", "intervention/treatment"},
    "comparison": {
        "comparison", "comparator", "control", "comparison/control", "comparison/comparator",
    },
    "outcome": {"outcome", "endpoint", "outcome/endpoint"},
}
_NOT_REPORTED = re.compile(
    r"\b(?:not reported|not specified|not provided|not stated|not assessed|not measured|"
    r"not available|unknown|n/?a)\b|未报告|未提供|未说明|未知",
    re.IGNORECASE,
)
_INTERPRETATION = re.compile(
    r"\b(?:suggest(?:s|ed)?|interpret(?:s|ed|ation)?|may indicate|might indicate|"
    r"could indicate|supports? the possibility|implications? of|we believe|we conclude)\b",
    re.IGNORECASE,
)
_FINDING = re.compile(
    r"\b(?:results? (?:show|suggest|indicate|demonstrate)|found that|"
    r"was associated|were associated|increased|decreased|reduced|improved|worsened|"
    r"no significant|significantly|higher|lower|difference|hazard ratio|odds ratio|"
    r"confidence interval|p\s*[<=>])\b",
    re.IGNORECASE,
)
_ABSTRACT_SECTION = re.compile(
    r"^(?P<section>background|objectives?|aims?|purpose|methods?|materials and methods|"
    r"study design|design|participants|setting|results?(?: and conclusions?)?|"
    r"conclusions?|interpretation|findings|limitations?)\s*:\s*(?P<body>.*)$",
    re.IGNORECASE,
)
_ABSTRACT_SECTION_HEADING = re.compile(
    r"^(background|objectives?|aims?|purpose|methods?|materials and methods|"
    r"study design|design|participants|setting|results?(?: and conclusions?)?|"
    r"conclusions?|interpretation|findings|limitations?)\s*:?$",
    re.IGNORECASE,
)
_ABSTRACT_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")
_STUDY_DESIGN_CUE = re.compile(
    r"\b(?:study design|randomi[sz](?:ed|ation)|randomly assign(?:ed|ing)|"
    r"assigned at random|clinical trial|controlled trial|cohort study|cohort|"
    r"case[- ]control|cross[- ]sectional|case series|case report|observational|"
    r"prospective|retrospective|longitudinal|quasi[- ]experimental|noninferiority|"
    r"open[- ]label|double[- ]blind|systematic review|meta-analysis|qualitative study)\b",
    re.IGNORECASE,
)
_SAMPLE_CUE = re.compile(
    r"\bn\s*=\s*\d[\d,]*\b|\b\d[\d,]*\s+(?:patients?|participants?|subjects?|"
    r"adults?|children|individuals?|people|volunteers?|cases?|controls?|records?|"
    r"persons?|women|men|samples?)\b|\b(?:a total of|total of|we enrolled|enrolled|"
    r"recruited|included|sample comprised|consisted of|randomi[sz]ed)\s+"
    r"(?:a total of\s+)?\d[\d,]*\b|\bparticipants?\s+(?:were|who were|aged)\b",
    re.IGNORECASE,
)
_PUBLICATION_INTERVENTION_CUE = re.compile(
    r"\b(?:intervention|treatments?|therap(?:y|ies)|treated|received|administered|"
    r"assigned to|randomi[sz]ed to|medications?|drugs?|placebo|usual care|standard care)\b",
    re.IGNORECASE,
)
_ABSTRACT_RESULT_CUE = re.compile(
    r"\b(?:results?\s+(?:show(?:ed|s)?|suggest(?:ed|s)?|indicat(?:ed|es)?|"
    r"demonstrat(?:ed|es)?)|found that|showed that|demonstrated that|observed|"
    r"occurred|was associated|were associated|increased|decreased|reduced|improved|"
    r"worsened|higher|lower|no significant|significantly|difference|hazard ratio|"
    r"odds ratio|risk ratio|confidence interval|p\s*[<=>])\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _AbstractSentence:
    section: str
    section_position: int
    abstract_position: int
    quote: str


def _sentences(text: str) -> list[tuple[str, str]]:
    """Return (section, exact trimmed sentence) pairs from plain or Markdown text."""
    section = "Unlabeled"
    result: list[tuple[str, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        markdown_heading = _MARKDOWN_HEADING.fullmatch(stripped)
        text_heading = _TEXT_HEADING.fullmatch(stripped)
        if markdown_heading or text_heading:
            section = (markdown_heading.group(1) if markdown_heading else text_heading.group(1)).strip()
            continue
        for paragraph in (part.strip() for part in re.split(r"\n\s*\n", line)):
            if not paragraph:
                continue
            paragraph = re.sub(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)", "", paragraph)
            for sentence in _SENTENCE_BREAK.split(paragraph):
                sentence = sentence.strip()
                if sentence:
                    result.append((section, sentence))
    return result


def extract_paper(filename: str, text: str) -> StudyEvidence:
    """Extract supported fields using sentence-level cues; unrecognized fields stay blank."""
    sentences = _sentences(text)
    field_names = ("population", "intervention", "comparison", "outcome")
    fields: dict[str, EvidenceClaim | None] = {field: None for field in field_names}
    explicitly_labeled: set[str] = set()
    findings: list[EvidenceClaim] = []
    interpretations: list[EvidenceClaim] = []
    seen: set[tuple[str, str]] = set()

    for section, sentence in sentences:
        label_match = re.match(r"^\s*[`*_]*(?P<label>[^:]{1,60}?)[`*_]*\s*:\s*(?P<value>.*)$", sentence)
        if not label_match:
            continue
        label = re.sub(r"[`*_]", "", label_match.group("label")).strip().casefold()
        field = next((name for name, labels in _PICO_LABELS.items() if label in labels), None)
        if field is None:
            continue
        explicitly_labeled.add(field)
        if fields[field] is None and not _NOT_REPORTED.search(label_match.group("value")):
            fields[field] = EvidenceClaim(sentence, sentence, section)

    for section, sentence in sentences:
        for field, pattern in _FIELD_PATTERNS.items():
            if (
                fields[field] is None
                and field not in explicitly_labeled
                and pattern.search(sentence)
                and not _NOT_REPORTED.search(sentence)
            ):
                fields[field] = EvidenceClaim(sentence, sentence, section)

        is_interpretation = bool(_INTERPRETATION.search(sentence))
        in_results = section.lower() in {"result", "results", "finding", "findings"}
        if is_interpretation and not in_results:
            key = ("interpretation", sentence)
            if key not in seen:
                interpretations.append(EvidenceClaim(sentence, sentence, section, "interpretation"))
                seen.add(key)
        elif in_results or _FINDING.search(sentence):
            key = ("reported finding", sentence)
            if key not in seen:
                findings.append(EvidenceClaim(sentence, sentence, section, "reported finding"))
                seen.add(key)

    return StudyEvidence(
        filename=filename,
        population=fields["population"],
        intervention=fields["intervention"],
        comparison=fields["comparison"],
        outcome=fields["outcome"],
        reported_findings=tuple(findings),
        interpretations=tuple(interpretations),
    )


def compare_papers(papers: Iterable[tuple[str, str]]) -> EvidenceTable:
    """Compare named source texts, preserving their supplied display filenames."""
    return EvidenceTable(tuple(extract_paper(filename, text) for filename, text in papers))


def extract_papers(papers: Iterable[dict[str, str]]) -> list[dict]:
    """Extract JSON-ready study rows from uploaded ``{filename, text}`` objects."""
    return [extract_paper(paper["filename"], paper["text"]).to_dict() for paper in papers]


def compare_directory(directory: str | Path) -> EvidenceTable:
    """Load TXT and Markdown files directly from a directory in filename order."""
    path = Path(directory)
    papers = (
        (source.name, source.read_text(encoding="utf-8-sig"))
        for source in sorted(path.iterdir(), key=lambda item: item.name.lower())
        if source.is_file() and source.suffix.lower() in {".txt", ".md", ".markdown"}
    )
    return compare_papers(papers)


def _claims(study: StudyEvidence, field: str) -> list[EvidenceClaim]:
    if field in {"population", "intervention", "comparison", "outcome"}:
        claim = getattr(study, field)
        return [claim] if claim else []
    return list(getattr(study, field))


def _publication_abstract_sentences(abstract: str | None) -> list[_AbstractSentence]:
    if not abstract:
        return []
    section = "未分节摘要"
    section_positions: dict[str, int] = {}
    sentences: list[_AbstractSentence] = []
    for line in abstract.splitlines():
        content = line.strip()
        if not content:
            continue
        labeled_section = _ABSTRACT_SECTION.fullmatch(content)
        heading = _ABSTRACT_SECTION_HEADING.fullmatch(content)
        if labeled_section:
            section = labeled_section.group("section").strip()
            content = labeled_section.group("body").strip()
        elif heading:
            section = heading.group(1).strip()
            continue
        if not content:
            continue
        for sentence in _ABSTRACT_SENTENCE_BREAK.split(content):
            sentence = sentence.strip()
            if not sentence:
                continue
            section_key = section.casefold()
            section_positions[section_key] = section_positions.get(section_key, 0) + 1
            sentences.append(
                _AbstractSentence(
                    section=section,
                    section_position=section_positions[section_key],
                    abstract_position=len(sentences) + 1,
                    quote=sentence,
                )
            )
    return sentences


def _is_results_section(section: str) -> bool:
    return bool(re.match(r"^results?\b", section.strip(), re.IGNORECASE))


def _is_research_question_section(section: str) -> bool:
    return bool(re.match(r"^(?:objectives?|aims?|purpose)\b", section.strip(), re.IGNORECASE))


def _markdown_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace("|", r"\|").replace("[", r"\[").replace("]", r"\]")


def _publication_doi(publication: Publication) -> str | None:
    if not publication.doi:
        return None
    match = re.search(r"10\.\d{4,9}/[^\s<>]+", publication.doi, re.IGNORECASE)
    return match.group(0).rstrip(".,;:") if match else None


def _publication_identifiers(publication: Publication) -> tuple[str | None, str | None]:
    pmid = publication.pmid.strip() if publication.pmid else None
    if pmid and not pmid.isdigit():
        pmid = None
    return pmid, _publication_doi(publication)


def _identifier_url(pmid: str | None, doi: str | None) -> str | None:
    if pmid:
        return f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
    if doi:
        return f"https://doi.org/{quote_url(doi, safe='/-._')}"
    return None


def _publication_title(publication: Publication) -> str:
    title = str(publication.title or "").strip()
    if not title:
        return "未提供"
    pmid, doi = _publication_identifiers(publication)
    url = _identifier_url(pmid, doi)
    escaped_title = _markdown_text(title)
    return f"[{escaped_title}]({url})" if url else escaped_title


def _publication_record_id(publication: Publication) -> str:
    record_id = str(publication.record_id or "").strip()
    pmid, doi = _publication_identifiers(publication)
    linked_id: str | None = None
    if pmid and record_id.casefold() == f"pmid:{pmid}".casefold():
        linked_id = _identifier_url(pmid, None)
    elif doi and record_id.casefold() == f"doi:{doi}".casefold():
        linked_id = _identifier_url(None, doi)
    rendered_id = (
        f"[{_markdown_text(record_id)}]({linked_id})"
        if record_id and linked_id
        else _markdown_text(record_id) if record_id else "未提供"
    )
    linked_identifiers = []
    if pmid and record_id.casefold() != f"pmid:{pmid}".casefold():
        linked_identifiers.append(f"[PMID: {pmid}]({_identifier_url(pmid, None)})")
    if doi and record_id.casefold() != f"doi:{doi}".casefold():
        linked_identifiers.append(
            f"[DOI: {_markdown_text(doi)}]({_identifier_url(None, doi)})"
        )
    values = ([rendered_id] if rendered_id else []) + linked_identifiers
    return "<br>".join(values) if values else "未提供"


def _abstract_cell(
    sentences: list[_AbstractSentence],
    field: str,
    publication: Publication,
    references: list[tuple[Publication, str, _AbstractSentence]],
) -> str:
    if not sentences:
        return "未提供"
    links = []
    for sentence in sentences:
        anchor = len(references) + 1
        references.append((publication, field, sentence))
        links.append(f"[{_markdown_text(sentence.quote)}](#quote-{anchor})")
    return "<br>".join(links)


def to_study_markdown(publications: Iterable[Publication]) -> str:
    """Render PubMed-style records as conservative, source-linked Chinese evidence rows."""
    lines = [
        "# 研究证据表",
        "",
        "研究问题仅摘录摘要中明确标为 Objective(s)、Aim(s) 或 Purpose 的原句，不作推断；其他字段也仅从所给摘要逐句摘取。未提供表示未从摘要提取到，不代表原文明确声明缺失。",
        "本表用于文献核对，不构成诊断、治疗建议或其他医疗建议；请核对原文。",
        "",
        "| 题名 | 来源 ID（record_id） | 研究问题 | 研究设计 | 样本信息 | 主要结果 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    references: list[tuple[Publication, str, _AbstractSentence]] = []
    fields = (
        ("研究问题", lambda sentence: _is_research_question_section(sentence.section)),
        ("研究设计", lambda sentence: bool(_STUDY_DESIGN_CUE.search(sentence.quote))),
        ("样本信息", lambda sentence: bool(_SAMPLE_CUE.search(sentence.quote))),
        (
            "主要结果",
            lambda sentence: _is_results_section(sentence.section)
            or bool(_ABSTRACT_RESULT_CUE.search(sentence.quote)),
        ),
    )
    for publication in publications:
        abstract_sentences = _publication_abstract_sentences(publication.abstract)
        cells = [
            _publication_title(publication),
            _publication_record_id(publication),
        ]
        for label, predicate in fields:
            selected = [sentence for sentence in abstract_sentences if predicate(sentence)]
            cells.append(_abstract_cell(selected, label, publication, references))
        lines.append("| " + " | ".join(cells) + " |")
    lines.extend(["", "## 摘要原文定位", ""])
    if not references:
        lines.append("未提取到可引用的摘要句子。")
    for index, (publication, field, sentence) in enumerate(references, 1):
        record_id = str(publication.record_id or "未提供").strip() or "未提供"
        locator = (
            f"{sentence.section}第 {sentence.section_position} 句；"
            f"摘要第 {sentence.abstract_position} 句"
        )
        lines.extend(
            [
                f'<a id="quote-{index}"></a>',
                f"**来源 ID：{_markdown_text(record_id)} · 字段：{field} · 摘要定位：{_markdown_text(locator)}**",
                "",
                f"> {sentence.quote}",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def to_publication_comparison_markdown(
    publications: Iterable[Publication], *, differences_only: bool = False
) -> str:
    """Compare local records without inferring unavailable structured study fields."""
    introduction = (
        "仅比较本地已导入记录，完整展示摘要，不从摘要关键词推断结构化研究信息。"
        "本地记录无研究类型、研究对象、样本量和主要结局的结构化字段，因此标为“未提取”；"
        "“未提取”不等于论文未报告。来源出处保留每条导入快照的 source_name 与 source_line。"
        "原文链接优先使用 PMID 对应的 PubMed 页面，无 PMID 时使用 DOI 页面；均无时显示“未提供”。"
        "本表仅用于文献资料整理，不构成诊断、治疗或其他医疗建议。"
    )
    if differences_only:
        introduction = (
            "仅省略所有所选文献均已提供且内容相同的字段；含缺失值的字段继续显示。"
            "文献标识、来源出处和原文链接始终保留。"
            + introduction
        )
    lines = [
        "# 文献并列比较表",
        "",
        introduction,
        "",
    ]
    records = list(publications)
    if not records:
        lines.append("未提供文献。")
        return "\n".join(lines) + "\n"

    def render_text(value: str) -> str:
        normalized = value.replace("\r\n", "\n").replace("\r", "\n")
        return html.escape(_escape_matrix_markdown(normalized), quote=False).replace("\n", "<br>")

    bibliographic_fields = (
        ("标题", "title", "未提供标题"),
        ("摘要", "abstract", "未提供摘要"),
        ("期刊", "journal", "未提供期刊"),
        ("年份", "year", "未提供年份"),
        ("PMID", "pmid", "未提供 PMID"),
        ("DOI", "doi", "未提供 DOI"),
    )
    study_fields = ("研究类型", "研究对象", "样本量", "主要结局")
    row_labels = (
        *(label for label, _, _ in bibliographic_fields),
        *study_fields,
        "来源出处",
        "原文链接",
        "缺失提示",
    )
    headers: list[str] = []
    columns: list[list[str]] = []
    comparison_values: list[list[str | None]] = []
    for publication in records:
        missing: list[str] = []
        record_id = str(publication.record_id or "").strip()
        headers.append(f"文献 ID：{render_text(record_id) if record_id else '未提供'}")
        if not record_id:
            missing.append("文献 ID")
        cells: list[str] = []
        field_values: list[str | None] = []
        for label, field_name, missing_marker in bibliographic_fields:
            value = getattr(publication, field_name)
            if value is None or (isinstance(value, str) and not value.strip()):
                cells.append(missing_marker)
                field_values.append(None)
                missing.append(label)
            else:
                cells.append(render_text(str(value)))
                field_values.append(render_text(str(value)))
        cells.extend("未提取（本地记录无结构化字段）" for _ in study_fields)
        field_values.extend(None for _ in study_fields)
        missing.extend(study_fields)

        source_entries: list[str] = []
        source_missing = not publication.sources
        for source in publication.sources or ():
            source_name = str(source.source_name or "")
            rendered_name = render_text(source_name) if source_name.strip() else "未提供"
            source_line = (
                str(source.source_line)
                if isinstance(source.source_line, int) and source.source_line > 0
                else "未提供"
            )
            if (
                not source_name.strip()
                or source_name.strip().casefold() == "unspecified"
                or source_line == "未提供"
            ):
                source_missing = True
            source_entries.append(
                f"source_name：{rendered_name}；source_line：{source_line}"
            )
        if not source_entries:
            source_entries.append("source_name：未提供；source_line：未提供")
        if source_missing:
            missing.append("来源出处（source_name、source_line）")
        cells.append("<br>".join(source_entries))

        pmid, doi = _publication_identifiers(publication)
        original_url = _identifier_url(pmid, doi)
        if original_url:
            label = "PubMed" if pmid else "DOI"
            cells.append(f"[原文链接（{label}）]({original_url})")
        else:
            cells.append("未提供")
            missing.append("原文链接")
        cells.append(render_text("、".join(missing)))
        columns.append(cells)
        comparison_values.append(field_values)

    lines.append("| 字段 | " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join("---" for _ in range(len(headers) + 1)) + " |")
    rendered_rows = [
        (position, label)
        for position, label in enumerate(row_labels)
        if not differences_only
        or position >= len(bibliographic_fields) + len(study_fields)
        or not (
            all(values[position] is not None for values in comparison_values)
            and len({values[position] for values in comparison_values}) == 1
        )
    ]
    for position, label in rendered_rows:
        lines.append("| " + " | ".join([label, *(column[position] for column in columns)]) + " |")
    if differences_only and not any(
        len({values[position] for values in comparison_values}) > 1
        for position in range(len(bibliographic_fields) + len(study_fields))
    ):
        lines.extend(["", "已有字段未发现差异，不代表研究结论相同。"])
    return "\n".join(lines) + "\n"


def _is_results_or_conclusion_section(section: str) -> bool:
    return bool(
        re.match(
            r"^(?:results?|conclusions?|interpretation|findings)\b",
            section.strip(),
            re.IGNORECASE,
        )
    )


def _matrix_question_groups(
    publications: Iterable[Publication], research_question: str | None
) -> list[tuple[str, list[tuple[Publication, _AbstractSentence | None]]]]:
    publications = list(publications)
    manual_question = " ".join(research_question.split()) if research_question else ""
    if manual_question:
        return (
            [(manual_question, [(publication, None) for publication in publications])]
            if publications
            else []
        )

    groups: dict[str, list[tuple[Publication, _AbstractSentence | None]]] = {}
    for publication in publications:
        questions = [
            sentence
            for sentence in _publication_abstract_sentences(publication.abstract)
            if _is_research_question_section(sentence.section)
        ]
        unique_questions = dict.fromkeys(sentence.quote for sentence in questions)
        if unique_questions:
            for question in unique_questions:
                sentence = next(item for item in questions if item.quote == question)
                groups.setdefault(question, []).append((publication, sentence))
        else:
            groups.setdefault("未提供研究问题", []).append((publication, None))
    return list(groups.items())


def _matrix_authors(publication: Publication) -> str:
    authors = [
        str(author).strip()
        for author in (publication.authors or [])
        if str(author).strip()
    ]
    return "<br>".join(_matrix_text(author) for author in authors) if authors else "未提供"


def _matrix_text(value: str) -> str:
    """Keep metadata on one Markdown table row and escape table delimiters."""
    return html.escape(_escape_matrix_markdown(" ".join(value.split())), quote=False)


def _escape_matrix_markdown(value: str) -> str:
    escaped = value.replace("\\", "\\\\")
    for character in "`*_{}[]()#+-.!|~":
        escaped = escaped.replace(character, "\\" + character)
    return escaped


def _matrix_title(publication: Publication) -> str:
    title = str(publication.title or "").strip()
    if not title:
        return "未提供"
    pmid, doi = _publication_identifiers(publication)
    url = _identifier_url(pmid, doi)
    escaped_title = _matrix_text(title)
    return f"[{escaped_title}]({url})" if url else escaped_title


def _matrix_record_id(publication: Publication) -> str:
    record_id = " ".join(str(publication.record_id or "").split())
    pmid, doi = _publication_identifiers(publication)
    linked_id = None
    if pmid and record_id.casefold() == f"pmid:{pmid}".casefold():
        linked_id = _identifier_url(pmid, None)
    elif doi and record_id.casefold() == f"doi:{doi}".casefold():
        linked_id = _identifier_url(None, doi)
    rendered_id = (
        f"[{_matrix_text(record_id)}]({linked_id})"
        if record_id and linked_id
        else _matrix_text(record_id) if record_id else "未提供"
    )
    linked_identifiers = []
    if pmid and record_id.casefold() != f"pmid:{pmid}".casefold():
        linked_identifiers.append(f"[PMID: {pmid}]({_identifier_url(pmid, None)})")
    if doi and record_id.casefold() != f"doi:{doi}".casefold():
        linked_identifiers.append(
            f"[DOI: {_matrix_text(doi)}]({_identifier_url(None, doi)})"
        )
    values = ([rendered_id] if rendered_id else []) + linked_identifiers
    return "<br>".join(values) if values else "未提供"


def _matrix_source_status(publication: Publication, source) -> str:
    if source.abstract is None:
        return "来源摘要未提供"
    if not publication.abstract:
        return "当前摘要未提供，无法核对快照"
    if source.abstract != publication.abstract:
        return "摘要快照与当前摘要不匹配"
    return "摘要快照匹配当前摘要"


def _matrix_source_reference(publication: Publication) -> str:
    if not publication.sources:
        return " · 来源文件未提供（无本地导入来源）"
    entries = []
    for source in publication.sources:
        source_name = str(source.source_name or "").strip()
        rendered_name = (
            "未指定（source_name: unspecified）"
            if not source_name or source_name.casefold() == "unspecified"
            else _matrix_text(source_name)
        )
        source_line = (
            str(source.source_line)
            if isinstance(source.source_line, int) and source.source_line > 0
            else "未提供"
        )
        status = _matrix_source_status(publication, source)
        if status != "摘要快照匹配当前摘要":
            status += "，未关联原文"
        entries.append(f"{rendered_name}（第 {source_line} 行；{status}）")
    return " · 来源文件：" + "<br>".join(entries)


def _matrix_source_entries(publication: Publication) -> list[str]:
    entries = []
    for source in publication.sources:
        source_name = str(source.source_name or "").strip()
        if not source_name or source_name.casefold() == "unspecified":
            rendered_name = "未指定（source_name: unspecified）"
        else:
            rendered_name = _matrix_text(source_name)
        source_line = (
            str(source.source_line)
            if isinstance(source.source_line, int) and source.source_line > 0
            else "未提供"
        )
        if source.abstract is None:
            snapshot_status = "来源摘要未提供"
        elif not publication.abstract:
            snapshot_status = "当前摘要未提供，无法核对快照"
        elif source.abstract != publication.abstract:
            snapshot_status = "摘要快照与当前摘要不匹配"
        else:
            snapshot_status = "摘要快照匹配当前摘要"
        entries.append(f"来源文件：{rendered_name} · 行号：{source_line} · {snapshot_status}")
    return entries


def _matrix_source_cell(publication: Publication) -> str:
    pmid, doi = _publication_identifiers(publication)
    identifiers = []
    if pmid:
        identifiers.append(f"[PMID: {pmid}]({_identifier_url(pmid, None)})")
    if doi:
        identifiers.append(f"[DOI: {_markdown_text(doi)}]({_identifier_url(None, doi)})")
    if not identifiers:
        identifiers.append("PMID/DOI：未提供")

    source_entries = _matrix_source_entries(publication)
    if source_entries:
        identifiers.extend(source_entries)
    else:
        identifiers.append("来源文件：未提供（无匹配摘要来源快照） · 行号：未提供")
    return "<br>".join(identifiers)


def _matrix_abstract_cell(
    sentences: list[_AbstractSentence],
    field: str,
    publication: Publication,
    references: list[tuple[Publication, str, _AbstractSentence]],
) -> str:
    links = []
    for sentence in sentences:
        if not sentence.quote.strip():
            continue
        anchor = len(references) + 1
        references.append((publication, field, sentence))
        links.append(f"[{_matrix_text(sentence.quote)}](#quote-{anchor})")
    return "<br>".join(links) if links else "未提供"


def _matrix_quote_text(value: str) -> str:
    return html.escape(_escape_matrix_markdown(value), quote=False)


def to_evidence_matrix_markdown(
    publications: Iterable[Publication], *, research_question: str | None = None
) -> str:
    """Render publications as research-question groups with abstract quote anchors."""
    lines = [
        "# 研究问题证据矩阵",
        "",
        "研究问题按摘要中明确标记的 Objective(s)、Aim(s) 或 Purpose 原句分组；也可由调用者提供统一研究问题。设计、样本及结果/结论仅摘录摘要内容，不作研究问题推断。",
        "未提供表示未从摘要提取到相应内容。摘要原句链接可定位到下方引用锚点。",
        "",
    ]
    references: list[tuple[Publication, str, _AbstractSentence]] = []
    groups = _matrix_question_groups(publications, research_question)
    if not groups:
        lines.append("未提供文献。")
    for question, members in groups:
        lines.extend(
            [
                f"## 研究问题：{_matrix_text(question)}",
                "",
                "| LOCAL/PMID/DOI ID | 题名 | 作者 | 年份 | 期刊 | 研究问题 | 研究设计 | 样本信息 | 结果/结论 | 出处 |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for publication, question_sentence in members:
            abstract_sentences = _publication_abstract_sentences(publication.abstract)
            if question_sentence is not None:
                question_cell = _matrix_abstract_cell(
                    [question_sentence], "研究问题", publication, references
                )
            elif research_question and research_question.strip():
                question_cell = _matrix_text(" ".join(research_question.split()))
            else:
                question_cell = "未提供"

            design_sentences = [
                sentence
                for sentence in abstract_sentences
                if _STUDY_DESIGN_CUE.search(sentence.quote)
            ]
            sample_sentences = [
                sentence
                for sentence in abstract_sentences
                if _SAMPLE_CUE.search(sentence.quote)
            ]
            result_sentences = [
                sentence
                for sentence in abstract_sentences
                if _is_results_or_conclusion_section(sentence.section)
                or _ABSTRACT_RESULT_CUE.search(sentence.quote)
            ]
            cells = [
                _matrix_record_id(publication),
                _matrix_title(publication),
                _matrix_authors(publication),
                _matrix_text(str(publication.year))
                if publication.year is not None
                else "未提供",
                _matrix_text(str(publication.journal).strip())
                if publication.journal and str(publication.journal).strip()
                else "未提供",
                question_cell,
                _matrix_abstract_cell(design_sentences, "研究设计", publication, references),
                _matrix_abstract_cell(sample_sentences, "样本信息", publication, references),
                _matrix_abstract_cell(result_sentences, "结果/结论", publication, references),
                _matrix_source_cell(publication),
            ]
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")

    lines.extend(["## 摘要原文定位", ""])
    if not references:
        lines.append("未提取到可引用的摘要句子。")
    for index, (publication, field, sentence) in enumerate(references, 1):
        record_id = str(publication.record_id or "未提供").strip() or "未提供"
        locator = (
            f"{sentence.section}第 {sentence.section_position} 句；"
            f"摘要第 {sentence.abstract_position} 句"
        )
        lines.extend(
            [
                f'<a id="quote-{index}"></a>',
                f"**来源 ID：{_matrix_text(record_id)} · 字段：{_matrix_text(field)} · 摘要定位：{_matrix_text(locator)}{_matrix_source_reference(publication)}**",
                "",
                f"> {_matrix_quote_text(sentence.quote)}",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def _cell(claims: list[EvidenceClaim], anchor_start: int | None = None) -> str:
    values = []
    for index, claim in enumerate(claims, 1):
        text = claim.text.replace("|", "\\|")
        anchor = anchor_start + index - 1 if anchor_start is not None else None
        values.append(f"[{text}](#quote-{anchor})" if anchor else text)
    return "<br>".join(values)


def to_markdown(table: EvidenceTable) -> str:
    """Render an editable-friendly comparison table with source quote links."""
    columns = ("population", "intervention", "outcome", "reported_findings", "interpretations")
    lines = [
        "# Evidence Table",
        "",
        "Extracted statements are for research comparison only; this table makes no treatment recommendations.",
        "Reported findings and interpretations are shown separately. Blank cells mean no matching text was extracted.",
        "",
        "| Filename | Population | Intervention | Outcome | Reported findings | Interpretation |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    references: list[tuple[str, str, str, str, str]] = []
    for study in table.studies:
        cells = []
        for column in columns:
            claims = _claims(study, column)
            start = len(references) + 1
            cells.append(_cell(claims, anchor_start=start) if claims else "")
            references.extend((study.filename, claim.section, claim.quote, column, str(i))
                              for i, claim in enumerate(claims, start))
        lines.append("| " + " | ".join([study.filename, *cells]) + " |")
    lines.extend(["", "## Supporting quotations", ""])
    if not references:
        lines.append("No supported claims were extracted.")
    for index, (filename, section, quote, field, _) in enumerate(references, 1):
        lines.extend([
            f'<a id="quote-{index}"></a>',
            f"**{filename} · {section} · {field.replace('_', ' ')}**",
            "",
            f"> {quote}",
            "",
        ])
    return "\n".join(lines).rstrip() + "\n"


def to_pico_markdown(table: EvidenceTable) -> str:
    """Render a PICO comparison with clickable links to verbatim source quotations."""
    fields = ("population", "intervention", "comparison", "outcome")
    labels = {
        "population": "研究人群（P）",
        "intervention": "干预（I）",
        "comparison": "对照（C）",
        "outcome": "结局（O）",
    }
    lines = [
        "# PICO 证据对照表",
        "",
        "“未报告”表示未从所给文本中提取到该字段，不代表原文明确声明未报告。请通过引文核对原文。",
        "",
        "| 来源文件 | 研究人群（P） | 干预（I） | 对照（C） | 结局（O） |",
        "| --- | --- | --- | --- | --- |",
    ]
    references: list[tuple[str, str, str, str]] = []
    for study in table.studies:
        cells = []
        for field in fields:
            claims = _claims(study, field)
            if not claims:
                cells.append("未报告")
                continue
            links = []
            for claim in claims:
                anchor = len(references) + 1
                references.append((study.filename, claim.section, claim.quote, field))
                text = claim.text.replace("|", r"\|")
                links.append(f"[{text}](#quote-{anchor})")
            cells.append("<br>".join(links))
        lines.append("| " + " | ".join([study.filename.replace("|", r"\|"), *cells]) + " |")
    lines.extend(["", "## 原文来源", ""])
    if not references:
        lines.append("未提取到可引用的 PICO 字段。")
    for index, (filename, section, quote, field) in enumerate(references, 1):
        lines.extend([
            f'<a id="quote-{index}"></a>',
            f"**来源：{filename} · 章节：{section} · 字段：{labels[field]}**",
            "",
            f"> {quote}",
            "",
        ])
    return "\n".join(lines).rstrip() + "\n"


def to_csv(table: EvidenceTable) -> str:
    """Render each study as a CSV row, with source quotations alongside each field."""
    fields = ("population", "intervention", "comparison", "outcome", "reported_findings", "interpretations")
    output = StringIO(newline="")
    headers = ["filename"] + [part for field in fields for part in (field, f"{field}_source")]
    writer = csv.DictWriter(output, fieldnames=headers)
    writer.writeheader()
    for study in table.studies:
        row = {"filename": study.filename}
        for field in fields:
            claims = _claims(study, field)
            row[field] = "\n\n".join(claim.text for claim in claims)
            row[f"{field}_source"] = "\n\n".join(
                f'{study.filename} — {claim.section}: "{claim.quote}"' for claim in claims
            )
        writer.writerow(row)
    return output.getvalue()
