"""Regression tests for local BibTeX export behavior."""

import re
import sqlite3
from pathlib import Path

from medgraph_agent import cli
from medgraph_agent.bibtex import render_publications_bibtex
from medgraph_agent.pubmed_nbib import EvidenceLibrary, Publication


def _seed_library(database_path: Path) -> EvidenceLibrary:
    library = EvidenceLibrary(database_path)
    summary = library.import_records(
        [
            Publication(
                title="Target complete study",
                pmid="100",
                doi="10.1234/target-complete",
                authors=["Alice Example", "Bob Sample"],
                year=2024,
                journal="Synthetic Medicine",
                abstract="A complete synthetic abstract.",
                record_id="PMID:100",
            ),
            Publication(
                title="Target sparse study",
                pmid="200",
                record_id="PMID:200",
            ),
            Publication(
                title="Outside control study",
                pmid="300",
                authors=["Control Author"],
                year=2023,
                record_id="PMID:300",
            ),
        ]
    )
    assert summary.inserted == 3
    library.set_note("PMID:100", "keep this note")
    library.set_reading_status("PMID:100", "已读")
    return library


def _database_snapshot(database_path: Path) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Capture all user-owned evidence rows through a read-only SQLite connection."""
    snapshot: dict[str, tuple[tuple[object, ...], ...]] = {}
    uri = f"{database_path.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        for table in ("publications", "publication_sources", "reading_list"):
            rows = connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            snapshot[table] = tuple(tuple(row) for row in rows)
    return snapshot


def _bibtex_entries(rendered: str) -> list[tuple[str, dict[str, str]]]:
    entries: list[tuple[str, dict[str, str]]] = []
    for key, body in re.findall(r"^@article\{([^,]+),\n(.*?)\n\}$", rendered, re.MULTILINE | re.DOTALL):
        fields = dict(
            re.findall(r"^\s+([a-z][a-z0-9_-]*) = \{(.*)\},?$", body, re.MULTILINE)
        )
        entries.append((key, fields))
    return entries


def test_cli_bibtex_export_filters_records_and_preserves_database(
    tmp_path: Path, capsys
):
    database_path = tmp_path / "evidence.sqlite3"
    _seed_library(database_path)
    before = _database_snapshot(database_path)
    output_path = tmp_path / "filtered.bib"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            "--query",
            "Target",
            "--export-bibtex",
            str(output_path),
        ]
    )
    captured = capsys.readouterr()
    rendered = output_path.read_text(encoding="utf-8")
    entries = _bibtex_entries(rendered)

    assert exit_code == 0
    assert _database_snapshot(database_path) == before
    assert len(entries) == 2
    titles = {fields.get("title") for _, fields in entries}
    assert titles == {"Target complete study", "Target sparse study"}
    assert "Outside control study" not in rendered

    complete = next(fields for _, fields in entries if fields.get("title") == "Target complete study")
    assert complete == {
        "author": "Alice Example and Bob Sample",
        "title": "Target complete study",
        "journal": "Synthetic Medicine",
        "year": "2024",
        "doi": "10.1234/target-complete",
        "pmid": "100",
        "abstract": "A complete synthetic abstract.",
    }

    sparse = next(fields for _, fields in entries if fields.get("title") == "Target sparse study")
    assert sparse == {"title": "Target sparse study", "pmid": "200"}
    assert "缺少DOI、作者、年份" in captured.out


def test_cli_bibtex_export_writes_explicit_empty_result_without_mutating_database(
    tmp_path: Path, capsys
):
    database_path = tmp_path / "evidence.sqlite3"
    _seed_library(database_path)
    before = _database_snapshot(database_path)
    output_path = tmp_path / "empty.bib"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            "--query",
            "No such BibTeX record",
            "--export-bibtex",
            str(output_path),
        ]
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert _database_snapshot(database_path) == before
    assert output_path.read_text(encoding="utf-8") == "% 没有匹配记录；当前筛选结果为空。\n"
    assert "没有匹配记录" in captured.out


def test_render_publications_bibtex_suffixes_duplicate_citation_keys():
    publication = Publication(
        title="Repeated publication",
        authors=["Same Author"],
        year=2024,
        doi="10.1234/repeated-publication",
        record_id="PMID:duplicate",
    )

    rendered, missing = render_publications_bibtex([publication, publication])
    keys = re.findall(r"^@article\{([^,]+),$", rendered, flags=re.MULTILINE)

    assert len(keys) == 2
    assert len(set(keys)) == 2
    assert keys[1] == f"{keys[0]}-2"
    assert rendered.count("title = {Repeated publication}") == 2
    assert missing == []
