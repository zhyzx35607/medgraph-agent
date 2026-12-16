"""Render locally saved publications as BibTeX entries."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable

from medgraph_agent.pubmed_nbib import Publication

_BIBTEX_ESCAPES = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    "&": r"\&",
    "#": r"\#",
    "%": r"\%",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_KEY_CHARS = re.compile(r"[^A-Za-z0-9]+")


def _text(value: object) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _bibtex_text(value: str) -> str:
    return "".join(_BIBTEX_ESCAPES.get(character, character) for character in value)


def _slug(value: str) -> str:
    return _KEY_CHARS.sub("-", value).strip("-").lower()


def _citation_key(publication: Publication, used_keys: set[str]) -> str:
    record_id = _text(publication.record_id)
    readable = _slug(record_id or _text(publication.title))[:64] or "publication"
    identity = record_id or json.dumps(
        [
            _text(publication.title),
            [_text(author) for author in publication.authors if _text(author)],
            publication.year,
            _text(publication.journal),
            _text(publication.doi),
            _text(publication.pmid),
        ],
        ensure_ascii=False,
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    base = f"{readable}-{digest[:10]}"
    key = base
    suffix = 2
    while key in used_keys:
        key = f"{base}-{suffix}"
        suffix += 1
    used_keys.add(key)
    return key


def render_publications_bibtex(
    publications: Iterable[Publication],
) -> tuple[str, list[tuple[str, tuple[str, ...]]]]:
    """Render publications and list records missing DOI, author, or year metadata."""
    entries: list[str] = []
    missing_records: list[tuple[str, tuple[str, ...]]] = []
    used_keys: set[str] = set()

    for publication in publications:
        authors = [_text(author) for author in publication.authors if _text(author)]
        title = _text(publication.title)
        journal = _text(publication.journal)
        doi = _text(publication.doi)
        pmid = _text(publication.pmid)
        abstract = _text(publication.abstract)
        year = _text(publication.year)

        fields: list[tuple[str, str]] = []
        if authors:
            fields.append(("author", " and ".join(authors)))
        if title:
            fields.append(("title", title))
        if journal:
            fields.append(("journal", journal))
        if year:
            fields.append(("year", year))
        if doi:
            fields.append(("doi", doi))
        if pmid:
            fields.append(("pmid", pmid))
        if abstract:
            fields.append(("abstract", abstract))

        key = _citation_key(publication, used_keys)
        rendered_fields = ",\n".join(
            f"  {field_name} = {{{_bibtex_text(value)}}}" for field_name, value in fields
        )
        entries.append(f"@article{{{key},\n{rendered_fields}\n}}")

        missing_fields = tuple(
            label
            for label, value in (("DOI", doi), ("作者", authors), ("年份", year))
            if not value
        )
        if missing_fields:
            missing_records.append((publication.record_id or "", missing_fields))

    return "\n\n".join(entries), missing_records
