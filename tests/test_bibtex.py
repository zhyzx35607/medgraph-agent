"""Tests for exporting local publications as BibTeX."""

import re

from medgraph_agent.bibtex import render_publications_bibtex
from medgraph_agent.pubmed_nbib import Publication


def test_render_publications_bibtex_only_writes_available_fields():
    publication = Publication(
        title="Sparse title",
        record_id="PMID:100",
    )

    rendered, missing = render_publications_bibtex([publication])

    assert re.findall(r"^\s+([a-z]+) = ", rendered, flags=re.MULTILINE) == ["title"]
    assert "title = {Sparse title}" in rendered
    assert "author =" not in rendered
    assert "journal =" not in rendered
    assert "year =" not in rendered
    assert "doi =" not in rendered
    assert "pmid =" not in rendered
    assert "abstract =" not in rendered
    assert missing == [("PMID:100", ("DOI", "作者", "年份"))]


def test_render_publications_bibtex_escapes_special_characters_in_text_fields():
    publication = Publication(
        title=r"A {trial} & 50%_safe",
        authors=[r"O\Neil, Jane", "Smith, Doe & Co."],
        journal="Journal_{Clinical} & Trials",
        year=2024,
        doi="10.1234/example",
        record_id="DOI:10.1234/example",
    )

    rendered, missing = render_publications_bibtex([publication])

    assert r"title = {A \{trial\} \& 50\%\_safe}" in rendered
    assert r"author = {O\textbackslash{}Neil, Jane and Smith, Doe \& Co.}" in rendered
    assert r"journal = {Journal\_\{Clinical\} \& Trials}" in rendered
    assert "year = {2024}" in rendered
    assert "doi = {10.1234/example}" in rendered
    assert missing == []


def test_render_publications_bibtex_preserves_doi_text_exactly():
    doi = "10.1234/MixedCase.Reference-1"
    publication = Publication(
        title="A DOI record",
        doi=doi,
        record_id="DOI:10.1234/mixedcase.reference-1",
    )

    rendered, missing = render_publications_bibtex([publication])

    assert f"doi = {{{doi}}}" in rendered
    assert missing == [("DOI:10.1234/mixedcase.reference-1", ("作者", "年份"))]


def test_render_publications_bibtex_does_not_mutate_publication_or_authors():
    authors = ["  Ada Lovelace  ", "Grace Hopper"]
    publication = Publication(
        title="An unchanged record",
        authors=authors,
        doi="10.1234/unchanged",
        record_id="PMID:200",
    )
    original_publication = Publication(
        title=publication.title,
        authors=list(publication.authors),
        doi=publication.doi,
        record_id=publication.record_id,
    )
    original_authors = list(authors)

    render_publications_bibtex([publication])

    assert publication == original_publication
    assert authors == original_authors


def test_render_publications_bibtex_citation_keys_are_stable_and_unique():
    publications = [
        Publication(
            title="Repeated title",
            authors=["Alex Author"],
            year=2020,
            record_id="PMID:101",
        ),
        Publication(
            title="Repeated title",
            authors=["Alex Author"],
            year=2020,
            record_id="PMID:102",
        ),
    ]

    first_render, _ = render_publications_bibtex(publications)
    second_render, _ = render_publications_bibtex(publications)
    citation_keys = re.findall(r"^@article\{([^,]+),$", first_render, flags=re.MULTILINE)

    assert first_render == second_render
    assert len(citation_keys) == len(publications)
    assert len(set(citation_keys)) == len(publications)


def test_render_publications_bibtex_empty_list_returns_empty_output():
    rendered, missing = render_publications_bibtex([])

    assert rendered == ""
    assert missing == []


def test_render_publications_bibtex_preserves_unicode_and_disambiguates_same_name_records():
    publications = [
        Publication(
            title="治疗效果对比",
            authors=["张伟"],
            year=2024,
            record_id="PMID:201",
        ),
        Publication(
            title="治疗效果对比",
            authors=["张伟"],
            year=2024,
            record_id="PMID:202",
        ),
    ]

    rendered, _ = render_publications_bibtex(publications)
    reversed_render, _ = render_publications_bibtex(reversed(publications))
    citation_keys = re.findall(r"^@article\{([^,]+),$", rendered, flags=re.MULTILINE)
    reversed_keys = re.findall(r"^@article\{([^,]+),$", reversed_render, flags=re.MULTILINE)

    assert rendered.count("title = {治疗效果对比}") == 2
    assert rendered.count("author = {张伟}") == 2
    assert len(set(citation_keys)) == 2
    assert all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_-]*", key) for key in citation_keys)
    assert reversed_keys == list(reversed(citation_keys))
