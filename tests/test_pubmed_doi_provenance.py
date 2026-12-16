"""Tests for preserving NBIB source records across publication deduplication."""

from pathlib import Path

import pytest

from medgraph_agent import cli
from medgraph_agent.pubmed_nbib import EvidenceLibrary, parse_nbib


def test_normalized_doi_merge_retains_source_snapshots_and_detail_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    database_path = tmp_path / "evidence.sqlite3"
    library = EvidenceLibrary(database_path)
    first_batch, first_issues = parse_nbib(
        "AID - 10.1234/Example.1. [doi]\n"
        "TI  - Original title\n"
        "AU  - First Source Author\n"
        "DP  - 2021\n"
        "JT  - First Source Journal\n"
        "AB  - First source abstract\n"
    )
    second_batch, second_issues = parse_nbib(
        "\n\n\n"
        "DO  - https://doi.org/10.1234/example.1\n"
        "TI  - Alternate source title\n"
        "AU  - Second Source Author\n"
        "DP  - 2022\n"
        "JT  - Second Source Journal\n"
        "AB  - Second source abstract\n"
    )

    first_summary = library.import_records(
        first_batch, skip_existing=True, source_name="first-batch.nbib"
    )
    second_summary = library.import_records(
        second_batch, skip_existing=True, source_name="second-batch.nbib"
    )
    records = library.list_records()

    assert first_issues == second_issues == []
    assert first_summary.inserted == 1
    assert second_summary.skipped == 1
    assert len(records) == 1
    canonical = records[0]
    assert canonical.record_id == "DOI:10.1234/example.1"
    assert canonical.title == "Original title"
    assert [
        (
            source.source_name,
            source.source_line,
            source.record_id,
            source.title,
            source.authors,
            source.year,
            source.journal,
            source.abstract,
            source.pmid,
            source.doi,
        )
        for source in canonical.sources
    ] == [
        (
            "first-batch.nbib",
            1,
            first_batch[0].record_id,
            "Original title",
            ["First Source Author"],
            2021,
            "First Source Journal",
            "First source abstract",
            None,
            first_batch[0].doi,
        ),
        (
            "second-batch.nbib",
            4,
            second_batch[0].record_id,
            "Alternate source title",
            ["Second Source Author"],
            2022,
            "Second Source Journal",
            "Second source abstract",
            None,
            second_batch[0].doi,
        ),
    ]

    exit_code = cli.main(
        ["pubmed", "--store", str(database_path), "detail", canonical.record_id]
    )
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "first-batch.nbib" in output
    assert "second-batch.nbib" in output
    assert "第 1 行" in output
    assert "第 4 行" in output
    assert "Original title" in output
    assert "Alternate source title" in output
    assert str(first_batch[0].doi) in output
    assert str(second_batch[0].doi) in output


@pytest.mark.parametrize(
    ("first_nbib", "second_nbib", "identity_kind"),
    [
        (
            "PMID- 7654321\nTI  - First PMID title\n",
            "PMID- 7654321\nTI  - Alternate PMID title\n",
            "pmid",
        ),
        (
            "TI  - Local-only title\nAU  - Local Author\nDP  - 2020\nAB  - First abstract\n",
            "TI  - Local-only title\nAU  - Local Author\nDP  - 2020\nAB  - Alternate abstract\n",
            "local",
        ),
    ],
)
def test_missing_doi_keeps_pmid_or_local_identity_and_sources(
    tmp_path: Path,
    first_nbib: str,
    second_nbib: str,
    identity_kind: str,
):
    library = EvidenceLibrary(tmp_path / f"{identity_kind}.sqlite3")
    first_batch, first_issues = parse_nbib(first_nbib)
    second_batch, second_issues = parse_nbib("\n\n" + second_nbib)

    first_summary = library.import_records(
        first_batch, skip_existing=True, source_name="without-doi-first.nbib"
    )
    second_summary = library.import_records(
        second_batch, skip_existing=True, source_name="without-doi-second.nbib"
    )
    stored = library.list_records()

    assert first_issues == second_issues == []
    assert first_summary.inserted == 1
    assert second_summary.skipped == 1
    assert len(stored) == 1
    canonical = stored[0]
    if identity_kind == "pmid":
        assert canonical.record_id == "PMID:7654321"
    else:
        assert canonical.record_id.startswith("LOCAL:")
        assert canonical.record_id == first_batch[0].record_id == second_batch[0].record_id
    assert canonical.doi is None
    assert [
        (source.source_name, source.source_line, source.record_id, source.title, source.pmid, source.doi)
        for source in canonical.sources
    ] == [
        (
            "without-doi-first.nbib",
            1,
            first_batch[0].record_id,
            first_batch[0].title,
            first_batch[0].pmid,
            None,
        ),
        (
            "without-doi-second.nbib",
            3,
            second_batch[0].record_id,
            second_batch[0].title,
            second_batch[0].pmid,
            None,
        ),
    ]
