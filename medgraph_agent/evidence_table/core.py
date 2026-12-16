"""Small, deterministic extraction and export for local medical-paper text."""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from io import StringIO
from pathlib import Path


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
    study_id: str | None = None
    title: str | None = None
    authors: str | None = None
    year: str | None = None
    doi: str | None = None
    pmid: str | None = None
    study_design: str | None = None
    sample_size: str | None = None

    @property
    def id(self) -> str:
        return self.study_id or self.filename

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "filename": self.filename,
            "title": self.title,
            "authors": self.authors,
            "year": self.year,
            "doi": self.doi,
            "pmid": self.pmid,
            "study_design": self.study_design,
            "sample_size": self.sample_size,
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
_SENTENCE_BREAK = re.compile(
    r"(?<=[.!?])\s+(?=(?:[`*_#]*)(?:[-*+]\s+|\d+[.)]\s+)?[A-Z0-9])"
)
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


def _sentences(text: str) -> list[tuple[str, str]]:
    """Return section and exact source-text sentence pairs from plain or Markdown text."""
    section = "Unlabeled"
    result: list[tuple[str, str]] = []

    paragraph_lines: list[str] = []

    def flush_paragraph() -> None:
        if not paragraph_lines:
            return
        paragraph = "".join(paragraph_lines)
        start = 0
        for boundary in _SENTENCE_BREAK.finditer(paragraph):
            sentence = paragraph[start:boundary.start()].strip()
            if sentence:
                result.append((section, sentence))
            start = boundary.end()
        sentence = paragraph[start:].strip()
        if sentence:
            result.append((section, sentence))
        paragraph_lines.clear()

    for raw_line in text.splitlines(keepends=True):
        stripped = raw_line.strip()
        markdown_heading = _MARKDOWN_HEADING.fullmatch(stripped)
        text_heading = _TEXT_HEADING.fullmatch(stripped)
        if markdown_heading or text_heading:
            flush_paragraph()
            section = (markdown_heading.group(1) if markdown_heading else text_heading.group(1)).strip()
            continue
        if not stripped:
            flush_paragraph()
            continue
        paragraph_lines.append(raw_line)
    flush_paragraph()
    return result


def _metadata_text(value: object, field: str, source: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"文献元数据 {source} 中的 {field} 必须是文本或数字")
    normalized = str(value).strip()
    return normalized or None


def _study_metadata(metadata: Mapping[str, object] | None, filename: str) -> dict[str, str | None]:
    if metadata is None:
        return {"study_id": filename, **{field: None for field in _METADATA_FIELDS}}

    source = f"{Path(filename).stem}.json"
    raw_id = metadata.get("id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise ValueError(f"文献元数据 {source} 缺少非空字符串字段 id")
    authors = metadata.get("authors", metadata.get("author"))
    if isinstance(authors, list):
        if any(not isinstance(author, str) for author in authors):
            raise ValueError(f"文献元数据 {source} 中的 authors 必须是文本或文本列表")
        authors = "; ".join(author.strip() for author in authors if author.strip())
    return {
        "study_id": raw_id.strip(),
        "title": _metadata_text(metadata.get("title"), "title", source),
        "authors": _metadata_text(authors, "authors", source),
        "year": _metadata_text(metadata.get("year"), "year", source),
        "doi": _metadata_text(metadata.get("doi"), "doi", source),
        "pmid": _metadata_text(metadata.get("pmid"), "pmid", source),
        "study_design": _metadata_text(metadata.get("study_design"), "study_design", source),
        "sample_size": _metadata_text(metadata.get("sample_size"), "sample_size", source),
    }


_METADATA_FIELDS = ("title", "authors", "year", "doi", "pmid", "study_design", "sample_size")


def extract_paper(
    filename: str,
    text: str,
    *,
    metadata: Mapping[str, object] | None = None,
) -> StudyEvidence:
    """Extract supported fields using sentence-level cues; unrecognized fields stay blank."""
    sentences = _sentences(text)
    study_metadata = _study_metadata(metadata, filename)
    field_names = ("population", "intervention", "comparison", "outcome")
    fields: dict[str, EvidenceClaim | None] = {field: None for field in field_names}
    explicitly_labeled: set[str] = set()
    findings: list[EvidenceClaim] = []
    interpretations: list[EvidenceClaim] = []
    seen: set[tuple[str, str]] = set()

    for section, sentence in sentences:
        analysis_sentence = re.sub(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)", "", sentence)
        label_match = re.match(
            r"^\s*[`*_]*(?P<label>[^:]{1,60}?)[`*_]*\s*:\s*(?P<value>.*)$",
            analysis_sentence,
        )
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
                and pattern.search(analysis_sentence)
                and not _NOT_REPORTED.search(analysis_sentence)
            ):
                fields[field] = EvidenceClaim(sentence, sentence, section)

        is_interpretation = bool(_INTERPRETATION.search(analysis_sentence))
        in_results = section.lower() in {"result", "results", "finding", "findings"}
        if is_interpretation and not in_results:
            key = ("interpretation", sentence)
            if key not in seen:
                interpretations.append(EvidenceClaim(sentence, sentence, section, "interpretation"))
                seen.add(key)
        elif in_results or _FINDING.search(analysis_sentence):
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
        **study_metadata,
    )


def compare_papers(papers: Iterable[tuple[str, str]]) -> EvidenceTable:
    """Compare named source texts, preserving their supplied display filenames."""
    return EvidenceTable(tuple(extract_paper(filename, text) for filename, text in papers))


def extract_papers(papers: Iterable[dict[str, str]]) -> list[dict]:
    """Extract JSON-ready study rows from uploaded ``{filename, text}`` objects."""
    return [extract_paper(paper["filename"], paper["text"]).to_dict() for paper in papers]


def compare_directory(
    directory: str | Path,
    selected_ids: Iterable[str] | None = None,
) -> EvidenceTable:
    """Load local papers and optional same-stem JSON metadata in filename order."""
    path = Path(directory)
    studies: list[StudyEvidence] = []
    for source in sorted(path.iterdir(), key=lambda item: item.name.lower()):
        if not source.is_file() or source.suffix.lower() not in {".txt", ".md", ".markdown"}:
            continue
        metadata_path = source.with_suffix(".json")
        metadata = None
        if metadata_path.is_file():
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"无法读取文献元数据 {metadata_path.name}：{exc}") from exc
            if not isinstance(metadata, dict):
                raise ValueError(f"文献元数据 {metadata_path.name} 必须是 JSON 对象")
        studies.append(
            extract_paper(
                source.name,
                source.read_text(encoding="utf-8-sig"),
                metadata=metadata,
            )
        )

    by_id: dict[str, StudyEvidence] = {}
    for study in studies:
        if study.id in by_id:
            raise ValueError(f"文献 ID 重复：{study.id}")
        by_id[study.id] = study

    requested = list(dict.fromkeys(selected_ids or ()))
    if not requested:
        return EvidenceTable(tuple(studies))
    for study_id in requested:
        if study_id not in by_id:
            raise ValueError(f"未知选文 ID：{study_id}")
    return EvidenceTable(tuple(by_id[study_id] for study_id in requested))


def _claims(study: StudyEvidence, field: str) -> list[EvidenceClaim]:
    if field in {"population", "intervention", "comparison", "outcome"}:
        claim = getattr(study, field)
        return [claim] if claim else []
    return list(getattr(study, field))


def _cell(claims: list[EvidenceClaim], anchor_start: int | None = None) -> str:
    values = []
    for index, claim in enumerate(claims, 1):
        text = claim.text.replace("|", "\\|").replace("\n", "<br>")
        anchor = anchor_start + index - 1 if anchor_start is not None else None
        values.append(f"[{text}](#quote-{anchor})" if anchor else text)
    return "<br>".join(values)


def _markdown_value(value: str | None) -> str:
    return (value or "未提供").replace("|", r"\|").replace("\n", "<br>")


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
    """Render selected-study metadata, PICO fields, and linked source excerpts."""
    fields = ("population", "intervention", "comparison", "outcome")
    labels = {
        "population": "研究人群（P）",
        "intervention": "干预（I）",
        "comparison": "对照（C）",
        "outcome": "结局（O）",
        "reported_findings": "研究结论原文摘录",
        "interpretations": "作者解释原文摘录",
    }
    lines = [
        "# PICO 证据对照表",
        "",
        "元数据来自同名 JSON sidecar，原文摘录来自所给论文文本。“未报告”表示未从文本中提取到 PICO 字段。请通过引文核对原文。",
        "",
        "| 选文 ID | 来源文件 | 标题 | 作者 | 年份 | DOI | PMID | 研究设计 | 样本量 | 研究人群（P） | 干预（I） | 对照（C） | 结局（O） | 研究结论原文摘录 | 作者解释原文摘录 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    references: list[tuple[str, str, str, str, str]] = []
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
                references.append((study.id, study.filename, claim.section, claim.quote, field))
                text = claim.text.replace("|", r"\|").replace("\n", "<br>")
                links.append(f"[{text}](#quote-{anchor})")
            cells.append("<br>".join(links))

        excerpt_cells = []
        for field in ("reported_findings", "interpretations"):
            claims = _claims(study, field)
            if not claims:
                excerpt_cells.append("未报告")
                continue
            links = []
            for claim in claims:
                anchor = len(references) + 1
                references.append((study.id, study.filename, claim.section, claim.quote, field))
                text = claim.text.replace("|", r"\|").replace("\n", "<br>")
                links.append(f"[{text}](#quote-{anchor})")
            excerpt_cells.append("<br>".join(links))

        metadata_cells = [
            _markdown_value(study.id),
            _markdown_value(study.filename),
            *(_markdown_value(getattr(study, field)) for field in _METADATA_FIELDS),
        ]
        lines.append("| " + " | ".join([*metadata_cells, *cells, *excerpt_cells]) + " |")
    lines.extend(["", "## 原文来源", ""])
    if not references:
        lines.append("未提取到可引用的 PICO 字段。")
    for index, (study_id, filename, section, quote, field) in enumerate(references, 1):
        lines.extend([
            f'<a id="quote-{index}"></a>',
            f"**选文 ID：{study_id} · 来源：{filename} · 章节：{section} · 字段：{labels[field]}**",
            "",
            "\n".join(f"> {line}" for line in quote.splitlines()),
            "",
        ])
    return "\n".join(lines).rstrip() + "\n"


def to_csv(table: EvidenceTable) -> str:
    """Render each study as a CSV row, with source quotations alongside each field."""
    fields = ("population", "intervention", "comparison", "outcome", "reported_findings", "interpretations")
    output = StringIO(newline="")
    headers = ["id", "filename", *_METADATA_FIELDS]
    headers.extend(part for field in fields for part in (field, f"{field}_source"))
    headers.extend(("conclusion_excerpt", "conclusion_excerpt_source"))
    writer = csv.DictWriter(output, fieldnames=headers)
    writer.writeheader()
    for study in table.studies:
        row = {
            "id": study.id,
            "filename": study.filename,
            **{field: getattr(study, field) or "未提供" for field in _METADATA_FIELDS},
        }
        for field in fields:
            claims = _claims(study, field)
            row[field] = "\n\n".join(claim.text for claim in claims)
            row[f"{field}_source"] = "\n\n".join(
                f'{study.filename} — {claim.section}: "{claim.quote}"' for claim in claims
            )
        conclusions = _claims(study, "reported_findings")
        row["conclusion_excerpt"] = "\n\n".join(claim.text for claim in conclusions) or "未报告"
        row["conclusion_excerpt_source"] = "\n\n".join(
            f'{study.filename} — {claim.section}: "{claim.quote}"' for claim in conclusions
        )
        writer.writerow(row)
    return output.getvalue()
