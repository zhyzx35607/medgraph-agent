"""Import locally downloaded PubMed NBIB records into a small evidence library."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from collections.abc import Iterable
from csv import writer
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from urllib.parse import quote

_TAG_LINE = re.compile(r"^([A-Z][A-Z0-9]{1,3})\s*-\s?(.*)$")
_YEAR = re.compile(r"\b(1[0-9]{3}|20[0-9]{2}|2100)\b")
_DOI = re.compile(r"10\.[0-9]{4,9}/[^\s\[\]<>]+", re.IGNORECASE)
READING_STATUSES = ("待读", "阅读中", "已读")


def default_library_path() -> Path:
    """Return the per-user evidence database path, honoring a local override."""
    configured = os.environ.get("MEDGRAPH_PUBMED_DB")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".local" / "share" / "medgraph-agent" / "evidence.sqlite3"


@dataclass(frozen=True)
class PublicationSource:
    source_name: str
    source_line: int
    record_id: str
    title: str
    authors: list[str]
    year: int | None
    journal: str | None
    abstract: str | None
    pmid: str | None
    doi: str | None


@dataclass(frozen=True)
class Publication:
    title: str
    pmid: str | None = None
    doi: str | None = None
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    journal: str | None = None
    abstract: str | None = None
    source_line: int = 0
    record_id: str = ""
    note: str = ""
    sources: tuple[PublicationSource, ...] = ()
    reading_status: str = "待读"


@dataclass(frozen=True)
class ImportIssue:
    record_number: int
    source_line: int
    message: str


@dataclass(frozen=True)
class ImportDuplicate:
    source_line: int
    identifier: str
    record_id: str


@dataclass(frozen=True)
class ImportSummary:
    records: list[Publication]
    inserted: int
    updated: int
    unchanged: int
    skipped: int = 0
    duplicates: list[ImportDuplicate] = field(default_factory=list)


@dataclass(frozen=True)
class PublicationComparison:
    """The bibliographic fields needed to compare one selected publication."""

    record_id: str
    title: str
    abstract: str | None
    year: int | None
    journal: str | None
    pmid: str | None
    doi: str | None
    missing_fields: tuple[str, ...]

    def to_dict(self) -> dict[str, str | int | list[str] | None]:
        """Return a JSON-ready representation while preserving absent values as null."""
        return {
            "record_id": self.record_id,
            "title": self.title,
            "abstract": self.abstract,
            "year": self.year,
            "journal": self.journal,
            "pmid": self.pmid,
            "doi": self.doi,
            "missing_fields": list(self.missing_fields),
        }


@dataclass(frozen=True)
class LiteratureComparison:
    """Selected publications in caller-supplied order, prepared for comparison."""

    records: tuple[PublicationComparison, ...]

    def to_dict(self) -> dict[str, list[dict[str, str | int | list[str] | None]]]:
        """Return the comparison as a JSON-ready object."""
        return {"records": [record.to_dict() for record in self.records]}


@dataclass(frozen=True)
class CitationCompletenessRecord:
    """Missing required citation fields for one saved publication."""

    record_id: str
    title: str
    missing_fields: tuple[str, ...]


@dataclass(frozen=True)
class DuplicateAuditPublication:
    """Bibliographic fields shown for one record in a duplicate-audit group."""

    record_id: str
    title: str
    pmid: str | None
    doi: str | None
    year: int | None
    sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class DuplicateAuditGroup:
    """Records connected by one or more shared DOI or PMID identifiers."""

    match_type: str
    identifier: str
    publications: tuple[DuplicateAuditPublication, ...]
    conflicts: tuple[str, ...] = ()


@dataclass(frozen=True)
class DuplicateAuditSummary:
    """Duplicate groups found among locally saved publications."""

    total_records: int
    groups: tuple[DuplicateAuditGroup, ...]


_COMPARISON_FIELDS = ("title", "abstract", "year", "journal", "pmid", "doi")
_CHECKLIST_FIELDS = (
    ("PMID", "pmid"),
    ("DOI", "doi"),
    ("年份", "year"),
    ("期刊", "journal"),
)


def _publication_comparison(publication: Publication) -> PublicationComparison:
    missing_fields = tuple(
        field_name
        for field_name in _COMPARISON_FIELDS
        if not (value := getattr(publication, field_name))
        or (isinstance(value, str) and not value.strip())
    )
    return PublicationComparison(
        record_id=publication.record_id,
        title=publication.title,
        abstract=publication.abstract,
        year=publication.year,
        journal=publication.journal,
        pmid=publication.pmid,
        doi=publication.doi,
        missing_fields=missing_fields,
    )


def render_citation_completeness_csv(
    records: Iterable[CitationCompletenessRecord],
) -> str:
    """Render citation completeness rows as UTF-8 CSV text."""
    output = StringIO(newline="")
    csv_writer = writer(output, lineterminator="\n")
    csv_writer.writerow(("文献 ID", "题名", "缺失字段", "完整度"))
    for record in records:
        csv_writer.writerow(
            (
                record.record_id,
                record.title,
                "、".join(record.missing_fields),
                "完整" if not record.missing_fields else "缺少信息",
            )
        )
    return output.getvalue()


def render_duplicate_audit_csv(groups: Iterable[DuplicateAuditGroup]) -> str:
    """Render duplicate groups as UTF-8 CSV, with one row for each publication."""
    output = StringIO(newline="")
    csv_writer = writer(output, lineterminator="\n")
    csv_writer.writerow(
        ("匹配依据", "匹配值", "标识冲突", "文献 ID", "题名", "PMID", "DOI", "年份", "来源")
    )
    for group in groups:
        for publication in group.publications:
            csv_writer.writerow(
                (
                    group.match_type,
                    group.identifier,
                    "；".join(group.conflicts),
                    publication.record_id,
                    publication.title,
                    publication.pmid or "",
                    publication.doi or "",
                    publication.year if publication.year is not None else "",
                    "；".join(publication.sources) or "未记录来源",
                )
            )
    return output.getvalue()


def render_publications_csv(publications: Iterable[Publication]) -> str:
    """Render bibliographic records and their import provenance as UTF-8 CSV."""
    output = StringIO(newline="")
    csv_writer = writer(output, lineterminator="\n")
    csv_writer.writerow(
        ("文献 ID", "题名", "作者", "年份", "期刊", "PMID", "DOI", "摘要", "来源记录")
    )
    for publication in publications:
        authors = "；".join(
            author.strip() for author in publication.authors if author.strip()
        )
        source_references: list[str] = []
        for source in publication.sources:
            details = []
            if source.source_line:
                details.append(f"第 {source.source_line} 行")
            if source.record_id:
                details.append(f"记录 ID：{source.record_id}")
            source_reference = source.source_name
            if details:
                detail_text = "；".join(details)
                source_reference = (
                    f"{source_reference}（{detail_text}）"
                    if source_reference
                    else detail_text
                )
            if source_reference:
                source_references.append(source_reference)
        if not publication.sources and publication.source_line:
            source_references.append(f"第 {publication.source_line} 行")

        csv_writer.writerow(
            (
                publication.record_id,
                publication.title,
                authors,
                publication.year if publication.year is not None else "",
                publication.journal or "",
                publication.pmid or "",
                publication.doi or "",
                publication.abstract or "",
                "；".join(source_references),
            )
        )
    return output.getvalue()


def _markdown_cell(value: str | int | None) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return "未提供"
    normalized = str(value).replace("\r\n", "\n").replace("\r", "\n")
    return normalized.replace("\\", "\\\\").replace("|", r"\|").replace("\n", "<br>")


_MARKDOWN_CITATION_ESCAPES = frozenset(r"\`*_{}[]<>()#+-.!|")


def _markdown_citation_value(value: object) -> str:
    if value is None:
        return ""
    normalized = " ".join(str(value).split())
    return "".join(
        f"\\{character}" if character in _MARKDOWN_CITATION_ESCAPES else character
        for character in normalized
    )


def render_publications_markdown(publications: Iterable[Publication]) -> str:
    """Render compact citations, omitting bibliographic fields that are unavailable."""
    lines: list[str] = []
    for publication in publications:
        citation_parts: list[str] = []

        authors = ", ".join(
            author for value in publication.authors if (author := _markdown_citation_value(value))
        )
        if authors:
            citation_parts.append(f"{authors}.")

        year = _markdown_citation_value(publication.year)
        if year:
            citation_parts.append(f"({year}).")

        title = _markdown_citation_value(publication.title)
        if title:
            citation_parts.append(f"{title}.")

        journal = _markdown_citation_value(publication.journal)
        if journal:
            citation_parts.append(f"*{journal}*.")

        normalized_doi = _normalized_doi(publication.doi)
        if normalized_doi:
            doi = _markdown_citation_value(normalized_doi)
            doi_url = f"https://doi.org/{quote(normalized_doi, safe='/')}"
            citation_parts.append(f"DOI: [{doi}]({doi_url}).")
        else:
            doi = _markdown_citation_value(publication.doi)
            if doi:
                citation_parts.append(f"DOI: {doi}.")

        pmid = _markdown_citation_value(publication.pmid)
        if pmid:
            citation_parts.append(f"PMID: {pmid}.")

        record_id = _markdown_citation_value(publication.record_id)
        if record_id:
            citation_parts.append(f"Record ID: {record_id}.")

        if citation_parts:
            lines.append("- " + " ".join(citation_parts))

    return "\n".join(lines) + ("\n" if lines else "")


def render_evidence_checklist_markdown(publications: list[Publication]) -> str:
    """Render saved bibliographic records without implying external verification."""
    lines = [
        "# 本地文献证据核对清单",
        "",
        "以下信息来自本地已保存记录；是否提供均不代表已外部核实，缺失项仅表示本地记录未提供。",
        "",
        "| 文献 ID | 题名 | 作者 | PMID | DOI | 年份 | 期刊 | 缺失字段 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for publication in publications:
        authors = ", ".join(publication.authors)
        missing_fields = [
            label
            for label, field_name in _CHECKLIST_FIELDS
            if (value := getattr(publication, field_name)) is None
            or (isinstance(value, str) and not value.strip())
        ]
        lines.append(
            "| "
            + " | ".join(
                (
                    _markdown_cell(publication.record_id),
                    _markdown_cell(publication.title),
                    _markdown_cell(authors),
                    _markdown_cell(publication.pmid),
                    _markdown_cell(publication.doi),
                    _markdown_cell(publication.year),
                    _markdown_cell(publication.journal),
                    _markdown_cell("、".join(missing_fields) if missing_fields else "无"),
                )
            )
            + " |"
        )
    if not publications:
        lines.append("| — | 无符合条件的本地文献 | — | — | — | — | — | — |")
    return "\n".join(lines) + "\n"


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned or None


def _normalized_doi(value: str | None) -> str | None:
    if not value:
        return None
    match = _DOI.search(value)
    if not match:
        return None
    return match.group(0).rstrip(".,;:").casefold()


def _row_doi(row: sqlite3.Row) -> str | None:
    """Resolve older and current DOI representations in their preferred order."""
    return (
        _normalized_doi(row["doi_normalized"])
        or _normalized_doi(row["doi"])
        or (
            _normalized_doi(row["record_id"].removeprefix("DOI:"))
            if row["record_id"].startswith("DOI:")
            else None
        )
    )


def _normalized_title(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = unicodedata.normalize("NFKC", normalized)
    without_punctuation = "".join(
        " " if unicodedata.category(character).startswith("P") else character
        for character in normalized
    )
    return " ".join(without_punctuation.split())


def _display_doi(row: sqlite3.Row) -> str | None:
    """Keep the original DOI for display, with stable identity values as fallbacks."""
    doi = row["doi"]
    if isinstance(doi, str) and doi.strip():
        return doi
    doi = row["doi_normalized"]
    if isinstance(doi, str) and doi.strip():
        return doi
    record_id = row["record_id"]
    if record_id.startswith("DOI:"):
        fallback = record_id.removeprefix("DOI:")
        return fallback or None
    return None


def _normalized_pmid(value: str | None) -> str | None:
    normalized = _clean(value)
    return normalized if normalized and normalized.isdigit() else None


def _publication_identifiers(publication: Publication) -> list[tuple[str, str]]:
    identifiers: list[tuple[str, str]] = []
    pmid = _normalized_pmid(publication.pmid)
    if pmid:
        identifiers.append(("PMID", pmid))
    doi = _normalized_doi(publication.doi)
    if doi:
        identifiers.append(("DOI", doi))
    return identifiers


def _decoded_authors(value: str | None) -> list[str]:
    try:
        authors = json.loads(value or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(authors, list):
        return []
    return [author for author in authors if isinstance(author, str)]


def _validate_publication_filters(
    year_from: int | None, year_to: int | None, reading_status: str | None
) -> None:
    if year_from is not None and year_to is not None and year_from > year_to:
        raise ValueError("发表年份下限不能大于上限")
    if reading_status is not None and reading_status not in READING_STATUSES:
        raise ValueError(f"阅读状态必须为：{'、'.join(READING_STATUSES)}")


def _matches_publication_filters(
    publication: Publication,
    *,
    normalized_query: str,
    year_from: int | None,
    year_to: int | None,
    reading_status: str | None,
) -> bool:
    if reading_status is not None and publication.reading_status != reading_status:
        return False
    if year_from is not None and (
        not isinstance(publication.year, int) or publication.year < year_from
    ):
        return False
    if year_to is not None and (
        not isinstance(publication.year, int) or publication.year > year_to
    ):
        return False
    if not normalized_query:
        return True
    searchable = " ".join(
        (
            publication.record_id,
            publication.title,
            " ".join(publication.authors),
            str(publication.year or ""),
            publication.journal or "",
            publication.pmid or "",
            publication.doi or "",
            publication.abstract or "",
        )
    )
    return normalized_query in searchable.casefold()


def _row_identifiers(row: sqlite3.Row) -> list[tuple[str, str]]:
    identifiers: list[tuple[str, str]] = []
    pmid = _normalized_pmid(row["pmid"])
    if pmid:
        identifiers.append(("PMID", pmid))
    doi = _normalized_doi(row["doi_normalized"]) or _normalized_doi(row["doi"])
    if doi:
        identifiers.append(("DOI", doi))

    record_id = row["record_id"]
    if record_id.startswith("PMID:"):
        if not pmid:
            record_pmid = _normalized_pmid(record_id.removeprefix("PMID:"))
            if record_pmid:
                identifiers.append(("PMID", record_pmid))
    elif record_id.startswith("DOI:"):
        if not doi:
            record_doi = _normalized_doi(record_id.removeprefix("DOI:"))
            if record_doi:
                identifiers.append(("DOI", record_doi))
    return list(dict.fromkeys(identifiers))


def _record_id(pmid: str | None, doi: str | None, title: str, authors: list[str], year: int | None) -> str:
    normalized_pmid = _normalized_pmid(pmid)
    if normalized_pmid:
        return f"PMID:{normalized_pmid}"
    normalized_doi = _normalized_doi(doi)
    if normalized_doi:
        return f"DOI:{normalized_doi}"
    identity = "|".join(
        [
            " ".join(title.casefold().split()),
            "|".join(" ".join(author.casefold().split()) for author in authors),
            str(year or ""),
        ]
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    return f"LOCAL:{digest}"


def _field_values(lines: list[tuple[int, str]]) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    last_tag: str | None = None
    for _, line in lines:
        if not line.strip():
            if last_tag == "AB" and values.get("AB"):
                abstract = values["AB"][-1].rstrip("\n")
                if abstract:
                    values["AB"][-1] = f"{abstract}\n\n"
            else:
                last_tag = None
            continue
        match = _TAG_LINE.match(line)
        if match:
            last_tag = match.group(1)
            if last_tag == "AB":
                value = match.group(2).strip()
                values.setdefault(last_tag, []).append(value)
            else:
                value = _clean(match.group(2))
                if value is not None:
                    values.setdefault(last_tag, []).append(value)
        elif line[:1].isspace() and last_tag and values.get(last_tag):
            if last_tag == "AB":
                continuation = line.strip()
                if continuation:
                    separator = "" if values[last_tag][-1].endswith("\n") else "\n"
                    values[last_tag][-1] = f"{values[last_tag][-1]}{separator}{continuation}"
            else:
                continuation = _clean(line)
                if continuation:
                    values[last_tag][-1] = f"{values[last_tag][-1]} {continuation}"
        else:
            last_tag = None
    return values


def _field_line(lines: list[tuple[int, str]], field_name: str) -> int:
    for line_number, line in lines:
        match = _TAG_LINE.match(line)
        if match and match.group(1) == field_name:
            return line_number
    return lines[0][0]


def _split_records(text: str) -> list[list[tuple[int, str]]]:
    records: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    lines = text.lstrip("\ufeff").splitlines()
    last_tag: str | None = None
    for index, line in enumerate(lines):
        line_number = index + 1
        if not line.strip():
            next_index = index + 1
            while next_index < len(lines) and not lines[next_index].strip():
                next_index += 1
            if (
                last_tag == "AB"
                and next_index < len(lines)
                and lines[next_index][:1].isspace()
            ):
                current.append((line_number, line))
                continue
            if current:
                records.append(current)
                current = []
            last_tag = None
            continue
        current.append((line_number, line.rstrip()))
        match = _TAG_LINE.match(line)
        if match:
            last_tag = match.group(1)
    if current:
        records.append(current)
    return records


def parse_nbib(text: str) -> tuple[list[Publication], list[ImportIssue]]:
    """Parse PubMed's tagged NBIB/Medline text without inferring absent fields."""
    publications: list[Publication] = []
    issues: list[ImportIssue] = []
    for record_number, lines in enumerate(_split_records(text), start=1):
        values = _field_values(lines)
        source_line = lines[0][0]
        titles = values.get("TI", [])
        title = _clean(" ".join(titles))
        if not title:
            issues.append(ImportIssue(record_number, source_line, "缺少标题，记录未导入"))
            continue

        raw_pmid = _clean((values.get("PMID") or [None])[0])
        pmid = raw_pmid if raw_pmid and raw_pmid.isdigit() else None
        if raw_pmid and pmid is None:
            issues.append(
                ImportIssue(
                    record_number,
                    _field_line(lines, "PMID"),
                    f"PMID 格式无效：{raw_pmid}；改用其他书目字段识别",
                )
            )

        doi = None
        for field_name in ("AID", "LID", "DO"):
            for candidate in values.get(field_name, []):
                doi = _normalized_doi(candidate)
                if doi:
                    break
            if doi:
                break

        authors = [author for value in values.get("AU", []) if (author := _clean(value))]
        if not authors:
            authors = [author for value in values.get("FAU", []) if (author := _clean(value))]

        year = None
        for date_value in values.get("DP", []) + values.get("DEP", []):
            year_match = _YEAR.search(date_value)
            if year_match:
                year = int(year_match.group(1))
                break

        journal = _clean(
            next(
                (value for field_name in ("JT", "TA", "JA") for value in values.get(field_name, [])),
                None,
            )
        )
        abstract_text = "\n".join(value for value in values.get("AB", []) if value.strip()).strip()
        abstract = abstract_text or None
        record_id = _record_id(pmid, doi, title, authors, year)
        publications.append(
            Publication(
                title=title,
                pmid=pmid,
                doi=doi,
                authors=authors,
                year=year,
                journal=journal,
                abstract=abstract,
                source_line=source_line,
                record_id=record_id,
            )
        )
    return publications, issues


class EvidenceLibrary:
    """Persist bibliographic metadata while keeping researcher notes user-owned."""

    def __init__(self, path: str | Path | None = None, *, read_only: bool = False):
        self.path = Path(path) if path is not None else default_library_path()
        self._read_only = read_only
        if read_only:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS publications (
                    record_id TEXT PRIMARY KEY,
                    pmid TEXT,
                    doi TEXT,
                    doi_normalized TEXT,
                    title TEXT NOT NULL,
                    authors TEXT NOT NULL,
                    year INTEGER,
                    journal TEXT,
                    abstract TEXT,
                    note TEXT NOT NULL DEFAULT '',
                    reading_status TEXT NOT NULL DEFAULT '待读'
                        CHECK (reading_status IN ('待读', '阅读中', '已读'))
                )
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(publications)").fetchall()
            }
            if "abstract" not in columns:
                connection.execute("ALTER TABLE publications ADD COLUMN abstract TEXT")
            if "reading_status" not in columns:
                connection.execute(
                    """
                    ALTER TABLE publications
                    ADD COLUMN reading_status TEXT NOT NULL DEFAULT '待读'
                        CHECK (reading_status IN ('待读', '阅读中', '已读'))
                    """
                )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS publication_sources (
                    source_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    canonical_record_id TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    source_line INTEGER NOT NULL,
                    record_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    authors TEXT NOT NULL,
                    year INTEGER,
                    journal TEXT,
                    abstract TEXT,
                    pmid TEXT,
                    doi TEXT
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS publication_sources_record_id_idx
                ON publication_sources(canonical_record_id)
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS publications_pmid_idx ON publications(pmid)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS publications_doi_idx ON publications(doi_normalized)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS reading_list (
                    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    record_id TEXT NOT NULL UNIQUE,
                    completed INTEGER NOT NULL DEFAULT 0 CHECK (completed IN (0, 1))
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        if self._read_only:
            connection = sqlite3.connect(
                f"{self.path.resolve().as_uri()}?mode=ro", uri=True, timeout=10
            )
        else:
            connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _sources_for_record(
        connection: sqlite3.Connection, record_id: str
    ) -> tuple[PublicationSource, ...]:
        rows = connection.execute(
            """
            SELECT source_name, source_line, record_id, title, authors, year,
                   journal, abstract, pmid, doi
            FROM publication_sources
            WHERE canonical_record_id = ?
            ORDER BY source_id
            """,
            (record_id,),
        ).fetchall()
        return tuple(
            PublicationSource(
                source_name=source_row["source_name"],
                source_line=source_row["source_line"],
                record_id=source_row["record_id"],
                title=source_row["title"],
                authors=json.loads(source_row["authors"]),
                year=source_row["year"],
                journal=source_row["journal"],
                abstract=source_row["abstract"],
                pmid=source_row["pmid"],
                doi=source_row["doi"],
            )
            for source_row in rows
        )

    @staticmethod
    def _save_source(
        connection: sqlite3.Connection,
        publication: Publication,
        source_name: str,
        canonical_record_id: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO publication_sources
            (canonical_record_id, source_name, source_line, record_id, title, authors,
             year, journal, abstract, pmid, doi)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                canonical_record_id,
                source_name,
                publication.source_line,
                publication.record_id,
                publication.title,
                json.dumps(publication.authors, ensure_ascii=False),
                publication.year,
                publication.journal,
                publication.abstract,
                publication.pmid,
                publication.doi,
            ),
        )

    @classmethod
    def _from_row(cls, connection: sqlite3.Connection, row: sqlite3.Row) -> Publication:
        return Publication(
            title=row["title"],
            pmid=row["pmid"],
            doi=row["doi"],
            authors=_decoded_authors(row["authors"]),
            year=row["year"],
            journal=row["journal"],
            abstract=row["abstract"],
            record_id=row["record_id"],
            note=row["note"],
            reading_status=row["reading_status"],
            sources=cls._sources_for_record(connection, row["record_id"]),
        )

    def import_records(
        self,
        publications: list[Publication],
        *,
        skip_existing: bool = False,
        source_name: str | None = None,
        keep_duplicates: bool = False,
    ) -> ImportSummary:
        """Import records, optionally preserving every input as a separate publication.

        Preserved duplicates retain their PMID and DOI; colliding record IDs receive
        unique LOCAL IDs. This mode cannot be combined with skip_existing.
        """
        if skip_existing and keep_duplicates:
            raise ValueError("保留重复记录不能与跳过已有记录同时启用")
        inserted = 0
        updated = 0
        unchanged = 0
        skipped = 0
        duplicates: list[ImportDuplicate] = []
        imported: list[Publication] = []
        normalized_source_name = source_name or "unspecified"
        with self._connect() as connection:
            existing_by_identifier: dict[tuple[str, str], sqlite3.Row] = {}
            existing_by_record_id: dict[str, sqlite3.Row] = {}
            batch_by_identifier: dict[tuple[str, str], sqlite3.Row] = {}
            batch_by_record_id: dict[str, sqlite3.Row] = {}
            if skip_existing:
                for row in connection.execute("SELECT * FROM publications").fetchall():
                    for identity in _row_identifiers(row):
                        existing_by_identifier.setdefault(identity, row)
                    if row["record_id"].startswith("LOCAL:"):
                        existing_by_record_id.setdefault(row["record_id"], row)

            for publication in publications:
                normalized_doi = _normalized_doi(publication.doi)
                identities = _publication_identifiers(publication)
                duplicate_row = None
                duplicate_identifier = None
                if skip_existing:
                    for identity in identities:
                        duplicate_row = existing_by_identifier.get(identity)
                        if duplicate_row is None:
                            duplicate_row = batch_by_identifier.get(identity)
                        if duplicate_row is not None:
                            duplicate_identifier = f"{identity[0]}:{identity[1]}"
                            break
                    if duplicate_row is None:
                        duplicate_row = existing_by_record_id.get(publication.record_id)
                        if duplicate_row is None:
                            duplicate_row = batch_by_record_id.get(publication.record_id)
                        if duplicate_row is not None:
                            duplicate_identifier = publication.record_id

                if duplicate_row is not None:
                    skipped += 1
                    duplicates.append(
                        ImportDuplicate(
                            source_line=publication.source_line,
                            identifier=duplicate_identifier or publication.record_id,
                            record_id=duplicate_row["record_id"],
                        )
                    )
                    self._save_source(
                        connection, publication, normalized_source_name, duplicate_row["record_id"]
                    )
                    imported.append(self._from_row(connection, duplicate_row))
                    for identity in identities:
                        batch_by_identifier.setdefault(identity, duplicate_row)
                    batch_by_record_id.setdefault(publication.record_id, duplicate_row)
                    continue

                matches = (
                    []
                    if keep_duplicates
                    else connection.execute(
                        """
                        SELECT * FROM publications
                        WHERE record_id = ?
                           OR (? IS NOT NULL AND pmid = ?)
                           OR (? IS NOT NULL AND doi_normalized = ?)
                        ORDER BY CASE WHEN pmid = ? THEN 0 WHEN doi_normalized = ? THEN 1 ELSE 2 END
                        """,
                        (
                            publication.record_id,
                            publication.pmid,
                            publication.pmid,
                            normalized_doi,
                            normalized_doi,
                            publication.pmid,
                            normalized_doi,
                        ),
                    ).fetchall()
                )
                if not matches:
                    record_id = publication.record_id or _record_id(
                        publication.pmid,
                        publication.doi,
                        publication.title,
                        publication.authors,
                        publication.year,
                    )
                    if keep_duplicates and connection.execute(
                        "SELECT 1 FROM publications WHERE record_id = ?", (record_id,)
                    ).fetchone():
                        local_record_id = _record_id(
                            None,
                            None,
                            publication.title,
                            publication.authors,
                            publication.year,
                        )
                        record_id = local_record_id
                        suffix = 2
                        while connection.execute(
                            "SELECT 1 FROM publications WHERE record_id = ?", (record_id,)
                        ).fetchone():
                            record_id = f"{local_record_id}:{suffix}"
                            suffix += 1
                    connection.execute(
                        """
                        INSERT INTO publications
                        (record_id, pmid, doi, doi_normalized, title, authors, year, journal, abstract, note)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '')
                        """,
                        (
                            record_id,
                            publication.pmid,
                            publication.doi,
                            normalized_doi,
                            publication.title,
                            json.dumps(publication.authors, ensure_ascii=False),
                            publication.year,
                            publication.journal,
                            publication.abstract,
                        ),
                    )
                    row = connection.execute(
                        "SELECT * FROM publications WHERE record_id = ?", (record_id,)
                    ).fetchone()
                    inserted += 1
                else:
                    row = matches[0]
                    matched_pmids = {match["pmid"] for match in matches if match["pmid"]}
                    matched_dois = {
                        match["doi_normalized"] for match in matches if match["doi_normalized"]
                    }
                    if publication.pmid:
                        matched_pmids.add(publication.pmid)
                    if normalized_doi:
                        matched_dois.add(normalized_doi)
                    ambiguous_identity = len(matched_pmids) > 1 or len(matched_dois) > 1
                    if ambiguous_identity:
                        matches = matches[:1]

                    matched_rows = list(matches)
                    imported_pmid = publication.pmid
                    imported_doi = publication.doi
                    imported_normalized_doi = normalized_doi
                    if ambiguous_identity:
                        if row["pmid"] and row["pmid"] != publication.pmid:
                            imported_pmid = None
                        if row["doi_normalized"] and row["doi_normalized"] != normalized_doi:
                            imported_doi = None
                            imported_normalized_doi = None
                    values_by_field = {
                        "pmid": [match["pmid"] for match in matched_rows] + [imported_pmid],
                        "doi": [match["doi"] for match in matched_rows] + [imported_doi],
                        "doi_normalized": [
                            match["doi_normalized"] for match in matched_rows
                        ]
                        + [imported_normalized_doi],
                        "title": [match["title"] for match in matched_rows]
                        + [publication.title],
                        "authors": [
                            match["authors"]
                            for match in matched_rows
                            if json.loads(match["authors"])
                        ]
                        + [json.dumps(publication.authors, ensure_ascii=False)],
                        "year": [match["year"] for match in matched_rows]
                        + [publication.year],
                        "journal": [match["journal"] for match in matched_rows]
                        + [publication.journal],
                        "abstract": [match["abstract"] for match in matched_rows]
                        + [publication.abstract],
                    }
                    changes = {
                        key: next((value for value in candidates if value), None)
                        for key, candidates in values_by_field.items()
                    }
                    note_values = dict.fromkeys(
                        match["note"] for match in matched_rows if match["note"]
                    )
                    note = "\n".join(note_values)
                    reading_status = max(
                        (match["reading_status"] for match in matched_rows),
                        key=READING_STATUSES.index,
                    )
                    changed = (
                        any(changes[key] != row[key] for key in changes)
                        or note != row["note"]
                        or reading_status != row["reading_status"]
                        or len(matched_rows) > 1
                    )
                    if changed:
                        connection.execute(
                            """
                            UPDATE publications
                            SET pmid = ?, doi = ?, doi_normalized = ?, title = ?, authors = ?, year = ?, journal = ?, abstract = ?, note = ?, reading_status = ?
                            WHERE record_id = ?
                            """,
                            (
                                changes["pmid"],
                                changes["doi"],
                                changes["doi_normalized"],
                                changes["title"],
                                changes["authors"],
                                changes["year"],
                                changes["journal"],
                                changes["abstract"],
                                note,
                                reading_status,
                                row["record_id"],
                            ),
                        )
                        if len(matched_rows) > 1:
                            connection.executemany(
                                """
                                UPDATE publication_sources
                                SET canonical_record_id = ?
                                WHERE canonical_record_id = ?
                                """,
                                [
                                    (row["record_id"], match["record_id"])
                                    for match in matched_rows[1:]
                                ],
                            )
                            connection.executemany(
                                "DELETE FROM publications WHERE record_id = ?",
                                [(match["record_id"],) for match in matched_rows[1:]],
                            )
                        row = connection.execute(
                            "SELECT * FROM publications WHERE record_id = ?", (row["record_id"],)
                        ).fetchone()
                        updated += 1
                    else:
                        if skip_existing and not identities and row["record_id"] == publication.record_id:
                            skipped += 1
                            duplicates.append(
                                ImportDuplicate(
                                    source_line=publication.source_line,
                                    identifier=publication.record_id,
                                    record_id=row["record_id"],
                                )
                            )
                        else:
                            unchanged += 1
                self._save_source(connection, publication, normalized_source_name, row["record_id"])
                imported.append(self._from_row(connection, row))
                if skip_existing:
                    for identity in identities:
                        batch_by_identifier.setdefault(identity, row)
                        existing_by_identifier.setdefault(identity, row)
                    batch_by_record_id.setdefault(publication.record_id, row)
        return ImportSummary(imported, inserted, updated, unchanged, skipped, duplicates)

    def list_records(self) -> list[Publication]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM publications ORDER BY COALESCE(year, 0) DESC, title COLLATE NOCASE, record_id"
            ).fetchall()
            return [self._from_row(connection, row) for row in rows]

    def audit_duplicates(
        self,
        *,
        query: str | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        reading_status: str | None = None,
    ) -> DuplicateAuditSummary:
        """Find duplicate DOI or PMID identifiers within the filtered library scope."""
        _validate_publication_filters(year_from, year_to, reading_status)
        if not self.path.exists():
            return DuplicateAuditSummary(0, ())

        normalized_query = query.strip().casefold() if query else ""
        with self._connect() as connection:
            columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(publications)")
            }
            selected_columns = (
                "record_id",
                "title",
                "pmid",
                "doi",
                "doi_normalized",
                "year",
                "authors",
                "journal",
                "abstract",
                "reading_status",
            )
            column_expressions = []
            for column in selected_columns:
                if column in columns:
                    column_expressions.append(column)
                elif column == "reading_status":
                    column_expressions.append("'待读' AS reading_status")
                elif column == "authors":
                    column_expressions.append("'[]' AS authors")
                else:
                    column_expressions.append(f"NULL AS {column}")
            rows = connection.execute(
                f"SELECT {', '.join(column_expressions)} "
                "FROM publications ORDER BY record_id"
            ).fetchall()
            table_exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'publication_sources'"
            ).fetchone()
            source_rows = (
                connection.execute(
                    """
                    SELECT canonical_record_id, source_name, source_line, record_id
                    FROM publication_sources ORDER BY source_id
                    """
                ).fetchall()
                if table_exists
                else ()
            )

        rows = [
            row
            for row in rows
            if _matches_publication_filters(
                Publication(
                    record_id=row["record_id"],
                    title=row["title"],
                    authors=_decoded_authors(row["authors"]),
                    year=row["year"],
                    journal=row["journal"],
                    pmid=row["pmid"],
                    doi=row["doi"],
                    abstract=row["abstract"],
                    reading_status=row["reading_status"],
                ),
                normalized_query=normalized_query,
                year_from=year_from,
                year_to=year_to,
                reading_status=reading_status,
            )
        ]

        sources_by_record: dict[str, list[str]] = {}
        for source_row in source_rows:
            source_name = source_row["source_name"]
            details = []
            if source_row["source_line"]:
                details.append(f"第 {source_row['source_line']} 行")
            if source_row["record_id"]:
                details.append(f"源记录 ID：{source_row['record_id']}")
            source = source_name
            if details:
                source = f"{source}（{'；'.join(details)}）" if source else "；".join(details)
            if source:
                sources_by_record.setdefault(source_row["canonical_record_id"], []).append(source)

        parents = list(range(len(rows)))

        def find(index: int) -> int:
            while parents[index] != index:
                parents[index] = parents[parents[index]]
                index = parents[index]
            return index

        def union(left: int, right: int) -> None:
            left_root = find(left)
            right_root = find(right)
            if left_root != right_root:
                parents[right_root] = left_root

        identifier_rows: dict[tuple[str, str], list[int]] = {}
        identifiers_by_index: list[tuple[tuple[str, str], ...]] = []
        for index, row in enumerate(rows):
            identifiers = tuple(_row_identifiers(row))
            identifiers_by_index.append(identifiers)
            for identifier in identifiers:
                identifier_rows.setdefault(identifier, []).append(index)

        for matching_rows in identifier_rows.values():
            for index in matching_rows[1:]:
                union(matching_rows[0], index)

        components: dict[int, list[int]] = {}
        for index in range(len(rows)):
            components.setdefault(find(index), []).append(index)

        groups: list[DuplicateAuditGroup] = []
        for indices in components.values():
            duplicated_identifiers = [
                (kind, value)
                for (kind, value), matching_rows in identifier_rows.items()
                if len(matching_rows) > 1 and matching_rows[0] in indices
            ]
            if not duplicated_identifiers:
                continue
            duplicated_identifiers.sort(key=lambda item: (0 if item[0] == "DOI" else 1, item[1]))
            match_types = tuple(dict.fromkeys(kind for kind, _ in duplicated_identifiers))
            match_type = "、".join(match_types)
            identifier = (
                duplicated_identifiers[0][1]
                if len(duplicated_identifiers) == 1
                else "；".join(f"{kind}：{value}" for kind, value in duplicated_identifiers)
            )
            identifiers = {
                identifier
                for index in indices
                for identifier in identifiers_by_index[index]
            }
            normalized_dois = sorted(value for kind, value in identifiers if kind == "DOI")
            normalized_pmids = sorted(value for kind, value in identifiers if kind == "PMID")
            conflicts = []
            if len(normalized_dois) > 1:
                conflicts.append(f"DOI 不一致：{'、'.join(normalized_dois)}")
            if len(normalized_pmids) > 1:
                conflicts.append(f"PMID 不一致：{'、'.join(normalized_pmids)}")
            publications = tuple(
                DuplicateAuditPublication(
                    record_id=rows[index]["record_id"],
                    title=rows[index]["title"],
                    pmid=rows[index]["pmid"],
                    doi=_display_doi(rows[index]),
                    year=rows[index]["year"],
                    sources=tuple(sources_by_record.get(rows[index]["record_id"], ())),
                )
                for index in indices
            )
            groups.append(
                DuplicateAuditGroup(match_type, identifier, publications, tuple(conflicts))
            )
        groups.sort(key=lambda group: (group.match_type, group.identifier))
        return DuplicateAuditSummary(len(rows), tuple(groups))

    def merge_duplicates(
        self, keep_id: str, remove_ids: Iterable[str]
    ) -> Publication:
        """Merge duplicate records into one keeper without dropping user-owned data."""
        if not isinstance(keep_id, str) or not keep_id.strip():
            raise ValueError("合并文献 ID 不能为空")
        normalized_keep_id = keep_id.strip()
        if isinstance(remove_ids, str):
            remove_values = (remove_ids,)
        else:
            try:
                remove_values = tuple(remove_ids)
            except TypeError as error:
                raise ValueError("请至少指定一个要合并的文献 ID") from error
        if not remove_values or any(
            not isinstance(record_id, str) or not record_id.strip()
            for record_id in remove_values
        ):
            raise ValueError("请至少指定一个非空要合并的文献 ID")

        normalized_remove_ids = tuple(record_id.strip() for record_id in remove_values)
        record_ids = (normalized_keep_id, *normalized_remove_ids)
        if len(set(record_ids)) != len(record_ids):
            raise ValueError("合并文献 ID 必须互不相同")
        if self._read_only:
            raise RuntimeError("只读文献库不能合并记录")

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            all_rows = connection.execute(
                "SELECT record_id, title, pmid, doi, doi_normalized, authors, year, "
                "journal, abstract, note, reading_status FROM publications"
            ).fetchall()
            rows_by_id = {row["record_id"]: row for row in all_rows}
            missing_ids = [record_id for record_id in record_ids if record_id not in rows_by_id]
            if missing_ids:
                raise ValueError(f"找不到文献 ID：{'、'.join(missing_ids)}")

            duplicate_groups: dict[tuple[str, str], set[str]] = {}
            for row in all_rows:
                doi = _row_doi(row)
                if doi:
                    group_key = ("DOI", doi)
                else:
                    title = _normalized_title(row["title"])
                    if not title:
                        continue
                    group_key = ("标题", title)
                duplicate_groups.setdefault(group_key, set()).add(row["record_id"])

            if not any(
                len(group_ids) > 1 and all(record_id in group_ids for record_id in record_ids)
                for group_ids in duplicate_groups.values()
            ):
                raise ValueError("指定的文献不属于同一重复组")

            selected_rows = [rows_by_id[record_id] for record_id in record_ids]

            def is_usable(value: object) -> bool:
                return value is not None and (
                    not isinstance(value, str) or bool(value.strip())
                )

            def field_value(row: sqlite3.Row, field_name: str) -> object:
                if field_name == "pmid":
                    pmid = _normalized_pmid(row["pmid"])
                    if pmid:
                        return pmid
                    if row["record_id"].startswith("PMID:"):
                        return _normalized_pmid(row["record_id"].removeprefix("PMID:"))
                    return None
                if field_name == "doi":
                    if _normalized_doi(row["doi"]):
                        return row["doi"]
                    if _normalized_doi(row["doi_normalized"]):
                        return row["doi_normalized"]
                    if row["record_id"].startswith("DOI:"):
                        return _normalized_doi(row["record_id"].removeprefix("DOI:"))
                    return None
                return row[field_name]

            def bibliographic_value(field_name: str) -> object:
                for row in selected_rows:
                    value = field_value(row, field_name)
                    if is_usable(value):
                        return value
                return None

            title = bibliographic_value("title")
            if title is None:
                title = rows_by_id[normalized_keep_id]["title"]
            pmid = bibliographic_value("pmid")
            doi = bibliographic_value("doi")
            year = bibliographic_value("year")
            journal = bibliographic_value("journal")
            abstract = bibliographic_value("abstract")
            normalized_doi = _normalized_doi(doi if isinstance(doi, str) else None)

            authors: list[str] = []
            seen_authors: set[str] = set()
            for row in selected_rows:
                for author in json.loads(row["authors"]):
                    if not isinstance(author, str) or not author.strip():
                        continue
                    author_key = " ".join(
                        unicodedata.normalize("NFKC", author).casefold().split()
                    )
                    if author_key not in seen_authors:
                        seen_authors.add(author_key)
                        authors.append(author)

            notes = list(
                dict.fromkeys(
                    row["note"]
                    for row in selected_rows
                    if isinstance(row["note"], str) and row["note"].strip()
                )
            )
            note = "\n".join(notes)
            reading_status = max(
                (row["reading_status"] for row in selected_rows),
                key=READING_STATUSES.index,
            )

            connection.execute(
                """
                UPDATE publications
                SET pmid = ?, doi = ?, doi_normalized = ?, title = ?, authors = ?,
                    year = ?, journal = ?, abstract = ?, note = ?, reading_status = ?
                WHERE record_id = ?
                """,
                (
                    pmid,
                    doi,
                    normalized_doi,
                    title,
                    json.dumps(authors, ensure_ascii=False),
                    year,
                    journal,
                    abstract,
                    note,
                    reading_status,
                    normalized_keep_id,
                ),
            )

            reading_entries = [
                row
                for row in connection.execute(
                    "SELECT entry_id, record_id, completed FROM reading_list"
                ).fetchall()
                if row["record_id"] in record_ids
            ]
            if reading_entries:
                entry_id = min(row["entry_id"] for row in reading_entries)
                completed = int(any(row["completed"] for row in reading_entries))
                connection.executemany(
                    "DELETE FROM reading_list WHERE record_id = ?",
                    [(record_id,) for record_id in record_ids],
                )
                connection.execute(
                    "INSERT INTO reading_list (entry_id, record_id, completed) "
                    "VALUES (?, ?, ?)",
                    (entry_id, normalized_keep_id, completed),
                )

            for record_id in normalized_remove_ids:
                connection.execute(
                    "UPDATE publication_sources SET canonical_record_id = ? "
                    "WHERE canonical_record_id = ?",
                    (normalized_keep_id, record_id),
                )
                connection.execute(
                    "DELETE FROM publications WHERE record_id = ?", (record_id,)
                )

            keeper = connection.execute(
                "SELECT * FROM publications WHERE record_id = ?", (normalized_keep_id,)
            ).fetchone()
            return self._from_row(connection, keeper)

    def citation_completeness_report(self) -> tuple[CitationCompletenessRecord, ...]:
        """Return required citation fields missing from every saved record."""
        report: list[CitationCompletenessRecord] = []
        for publication in self.list_records():
            missing_fields: list[str] = []
            if not any(isinstance(author, str) and author.strip() for author in publication.authors):
                missing_fields.append("作者")
            if publication.year is None:
                missing_fields.append("年份")
            if not publication.journal or not publication.journal.strip():
                missing_fields.append("期刊")
            if not publication.doi or not publication.doi.strip():
                missing_fields.append("DOI")
            report.append(
                CitationCompletenessRecord(
                    record_id=publication.record_id,
                    title=publication.title,
                    missing_fields=tuple(missing_fields),
                )
            )
        return tuple(report)

    def filter_records(
        self,
        *,
        query: str | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        reading_status: str | None = None,
        publication_year_order: str | None = None,
    ) -> list[Publication]:
        """Filter locally saved publications by text, year, and reading status."""
        _validate_publication_filters(year_from, year_to, reading_status)
        if publication_year_order not in (None, "asc", "desc"):
            raise ValueError("发表年份排序必须为 asc 或 desc")
        normalized_query = query.strip().casefold() if query else ""
        filtered = [
            publication
            for publication in self.list_records()
            if _matches_publication_filters(
                publication,
                normalized_query=normalized_query,
                year_from=year_from,
                year_to=year_to,
                reading_status=reading_status,
            )
        ]
        if publication_year_order is not None:
            year_direction = 1 if publication_year_order == "asc" else -1

            def sort_key(publication: Publication) -> tuple[bool, int, str, str]:
                year = publication.year
                title = publication.title.casefold()
                if not isinstance(year, int) or isinstance(year, bool):
                    return True, 0, title, publication.record_id
                return (
                    False,
                    year_direction * year,
                    title,
                    publication.record_id,
                )

            filtered.sort(key=sort_key)
        return filtered

    def add_to_reading_list(
        self,
        query: str | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
    ) -> tuple[int, int]:
        """Add matching locally saved publications to the persistent reading list."""
        publications = self.filter_records(query=query, year_from=year_from, year_to=year_to)
        added = 0
        with self._connect() as connection:
            for publication in publications:
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO reading_list (record_id) VALUES (?)",
                    (publication.record_id,),
                )
                added += cursor.rowcount
        return len(publications), added

    def list_reading_list(self, status: str = "全部") -> list[tuple[Publication, bool]]:
        """Return saved reading-list records, optionally filtered by completion state."""
        if status not in ("待读", "已完成", "全部"):
            raise ValueError("阅读清单状态必须为：待读、已完成、全部")
        conditions = "WHERE rl.completed = ?" if status != "全部" else ""
        parameters = (0 if status == "待读" else 1,) if conditions else ()
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT p.*, rl.completed FROM reading_list AS rl "
                "JOIN publications AS p ON p.record_id = rl.record_id "
                f"{conditions} ORDER BY rl.entry_id",
                parameters,
            ).fetchall()
            return [
                (self._from_row(connection, row), bool(row["completed"])) for row in rows
            ]

    def complete_reading_list(self, identifier: str) -> Publication:
        """Mark a matching reading-list entry complete and return its publication."""
        normalized_identifier = identifier.strip()
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE reading_list SET completed = 1 WHERE record_id = ?",
                (normalized_identifier,),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"阅读清单中找不到文献 ID：{identifier}")
            row = connection.execute(
                "SELECT p.* FROM reading_list AS rl "
                "JOIN publications AS p ON p.record_id = rl.record_id "
                "WHERE rl.record_id = ?",
                (normalized_identifier,),
            ).fetchone()
            if row is None:
                raise KeyError(f"找不到文献 ID：{identifier}")
            return self._from_row(connection, row)

    def get_record(self, identifier: str) -> Publication:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM publications WHERE record_id = ?", (identifier.strip(),)
            ).fetchone()
            if row is None:
                raise ValueError(f"找不到文献 ID：{identifier}")
            return self._from_row(connection, row)

    def select_records(self, identifiers: list[str]) -> list[Publication]:
        """Load selected records in input order, ignoring repeated IDs after the first."""
        if not identifiers or any(not identifier.strip() for identifier in identifiers):
            raise ValueError("请至少指定一个非空文献 ID")

        unique_ids = list(dict.fromkeys(identifier.strip() for identifier in identifiers))
        by_id: dict[str, sqlite3.Row] = {}
        with self._connect() as connection:
            for start in range(0, len(unique_ids), 500):
                selected_ids = unique_ids[start : start + 500]
                placeholders = ",".join("?" for _ in selected_ids)
                rows = connection.execute(
                    f"SELECT * FROM publications WHERE record_id IN ({placeholders})",
                    selected_ids,
                ).fetchall()
                by_id.update({row["record_id"]: row for row in rows})
            missing = [identifier for identifier in unique_ids if identifier not in by_id]
            if missing:
                raise ValueError(f"找不到所选文献 ID：{', '.join(missing)}")
            return [self._from_row(connection, by_id[identifier]) for identifier in unique_ids]

    def compare_records(self, identifiers: list[str]) -> LiteratureComparison:
        """Build a stable, selection-ordered comparison from local publication IDs."""
        records = self.select_records(identifiers)
        return LiteratureComparison(tuple(_publication_comparison(record) for record in records))

    def set_note(self, identifier: str, note: str) -> Publication:
        normalized_note = note.strip()
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE publications SET note = ? WHERE record_id = ?", (normalized_note, identifier)
            )
            if cursor.rowcount == 0:
                raise ValueError(f"找不到文献 ID：{identifier}")
            row = connection.execute(
                "SELECT * FROM publications WHERE record_id = ?", (identifier,)
            ).fetchone()
            return self._from_row(connection, row)

    def set_reading_status(self, identifier: str, status: str) -> Publication:
        if status not in READING_STATUSES:
            raise ValueError(f"阅读状态必须为：{'、'.join(READING_STATUSES)}")
        normalized_identifier = identifier.strip()
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE publications SET reading_status = ? WHERE record_id = ?",
                (status, normalized_identifier),
            )
            if cursor.rowcount == 0:
                raise ValueError(f"找不到文献 ID：{identifier}")
            row = connection.execute(
                "SELECT * FROM publications WHERE record_id = ?", (normalized_identifier,)
            ).fetchone()
            return self._from_row(connection, row)

    def export_ris(self, identifiers: list[str]) -> str:
        from medgraph_agent.evidence_ris import render_publications_ris

        publications = self.select_records(identifiers)
        return render_publications_ris(publications)
