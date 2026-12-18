"""Tests for read-only duplicate audits of the local PubMed library."""

import csv
import sqlite3
from dataclasses import replace
from io import StringIO
from pathlib import Path

import pytest

from medgraph_agent import cli
from medgraph_agent.pubmed_nbib import (
    EvidenceLibrary,
    Publication,
    PublicationSource,
    parse_nbib,
    render_duplicate_audit_csv,
)

_CSV_HEADER = "匹配依据,匹配值,标识冲突,文献 ID,题名,PMID,DOI,年份,来源\n"
_DUPLICATE_NBIB = (
    "PMID- 00011\n"
    "TI  - Original title\n"
    "AU  - Doe J\n"
    "DP  - 2021\n"
    "JT  - Original Journal\n"
    "AID - 10.1234/shared [doi]\n"
    "AB  - Original abstract.\n"
    "\n"
    "PMID- 00011\n"
    "TI  - Revised title\n"
    "AU  - Smith A\n"
    "DP  - 2022\n"
    "JT  - Revised Journal\n"
    "AID - https://doi.org/10.1234/SHARED [doi]\n"
    "AB  - Revised abstract.\n"
)
_AUDIT_NBIB = (
    "PMID- 11\n"
    "TI  - Shared DOI article one\n"
    "DP  - 2021\n"
    "AID - 10.1234/shared [doi]\n"
    "\n"
    "PMID- 12\n"
    "TI  - Shared DOI article two\n"
    "DP  - 2022\n"
    "AID - 10.1234/shared [doi]\n"
    "\n"
    "PMID- 21\n"
    "TI  - Shared title!\n"
    "\n"
    "PMID- 22\n"
    "TI  - SHARED: title\n"
)


def _seed_records(
    database_path: Path,
    rows: list[tuple[str, str | None, str | None, str | None, str, int | None]],
) -> EvidenceLibrary:
    library = EvidenceLibrary(database_path)
    with sqlite3.connect(database_path) as connection:
        connection.executemany(
            """
            INSERT INTO publications (record_id, pmid, doi, doi_normalized, title, year, authors)
            VALUES (?, ?, ?, ?, ?, ?, '[]')
            """,
            rows,
        )
    return library


def _database_snapshot(database_path: Path) -> tuple[str, ...]:
    with sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True) as connection:
        return tuple(connection.iterdump())


def _expected_source(publication: Publication, source_name: str) -> PublicationSource:
    return PublicationSource(
        source_name=source_name,
        source_line=publication.source_line,
        record_id=publication.record_id,
        title=publication.title,
        authors=publication.authors,
        year=publication.year,
        journal=publication.journal,
        abstract=publication.abstract,
        pmid=publication.pmid,
        doi=publication.doi,
    )


def test_audit_matches_legacy_doi_representations_but_not_similar_titles(tmp_path: Path):
    library = _seed_records(
        tmp_path / "evidence.sqlite3",
        [
            ("PMID:101", "101", "https://doi.org/10.1234/Example.1", None, "First DOI title", 2024),
            ("PMID:102", "102", None, "10.1234/EXAMPLE.1.", "Second DOI title", 2024),
            ("DOI:10.1234/example.1", None, None, None, "Third DOI title", None),
            ("PMID:201", "201", "invalid DOI", None, "A study — with (matching) title!", 2020),
            ("PMID:202", "202", None, None, "Ａ STUDY\twith matching title", 2021),
            ("PMID:203", "203", "10.1234/unique", None, "A study with matching title", 2021),
            ("PMID:301", "301", "10.1234/first", None, "Same title, different DOI", 2022),
            ("PMID:302", "302", "10.1234/second", None, "Same title, different DOI", 2023),
        ],
    )

    summary = library.audit_duplicates()

    assert summary.total_records == 8
    assert {
        (group.match_type, group.identifier): {publication.record_id for publication in group.publications}
        for group in summary.groups
    } == {
        ("DOI", "10.1234/example.1"): {"PMID:101", "PMID:102", "DOI:10.1234/example.1"},
    }
    assert summary.groups[0].conflicts == ("PMID 不一致：101、102",)


def test_audit_does_not_use_record_id_when_bibliographic_identifier_is_valid(
    tmp_path: Path,
):
    library = _seed_records(
        tmp_path / "evidence.sqlite3",
        [
            ("PMID:11", "99", None, None, "Conflicting PMID record", 2020),
            ("LOCAL:pmid-match", "11", None, None, "PMID fallback match", 2021),
            (
                "DOI:10.1234/old",
                None,
                "10.1234/new",
                None,
                "Conflicting DOI record",
                2022,
            ),
            (
                "LOCAL:doi-match",
                None,
                "10.1234/old",
                None,
                "DOI fallback match",
                2023,
            ),
        ],
    )

    summary = library.audit_duplicates()

    assert summary.total_records == 4
    assert summary.groups == ()


@pytest.mark.parametrize(
    "doi",
    [
        "10.1234/SHARED",
        " doi:10.1234/Shared ",
        "https://doi.org/10.1234/Shared",
        "http://doi.org/10.1234/Shared.",
        "https://dx.doi.org/10.1234/Shared",
        "http://dx.doi.org/10.1234/Shared",
    ],
    ids=["case", "doi-prefix", "https", "http-punctuation", "https-dx", "http-dx"],
)
def test_audit_normalizes_common_doi_prefixes_and_case(tmp_path: Path, doi: str):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    library.import_records(
        [
            Publication(title="First article", doi="10.1234/shared", record_id="LOCAL:first"),
            Publication(title="Second article", doi=doi, record_id="LOCAL:second"),
        ],
        keep_duplicates=True,
        source_name="prefixes.nbib",
    )

    summary = library.audit_duplicates()

    assert summary.total_records == 2
    assert len(summary.groups) == 1
    group = summary.groups[0]
    assert (group.match_type, group.identifier, group.conflicts) == ("DOI", "10.1234/shared", ())
    assert {record.record_id: record.doi for record in group.publications} == {
        "LOCAL:first": "10.1234/shared",
        "LOCAL:second": doi,
    }


@pytest.mark.parametrize(
    ("pmid", "doi"),
    [(None, None), ("", ""), (" \t ", " \t "), ("unknown", "invalid DOI"), ("123x", "not a DOI")],
    ids=["missing", "empty", "whitespace", "invalid", "nonnumeric-pmid"],
)
def test_audit_excludes_empty_invalid_identifiers_and_similar_titles(
    tmp_path: Path, pmid: str | None, doi: str | None
):
    library = _seed_records(
        tmp_path / "evidence.sqlite3",
        [
            ("LOCAL:first", pmid, doi, None, "A study — with (matching) title!", 2020),
            ("LOCAL:second", pmid, doi, None, "Ａ STUDY\twith matching title", 2021),
            ("LOCAL:third", pmid, doi, None, "A study — with (matching) title!", 2020),
        ],
    )

    summary = library.audit_duplicates()

    assert summary.total_records == 3
    assert summary.groups == ()


def test_audit_matches_equal_pmids_without_discarding_leading_zeros(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    library.import_records(
        [
            Publication(title="First article", pmid="00042", record_id="LOCAL:first"),
            Publication(title="Second article", pmid=" 00042\t", record_id="LOCAL:second"),
            Publication(title="Different identifier", pmid="42", record_id="LOCAL:third"),
        ],
        keep_duplicates=True,
    )

    summary = library.audit_duplicates()

    assert summary.total_records == 3
    assert len(summary.groups) == 1
    group = summary.groups[0]
    assert (group.match_type, group.identifier, group.conflicts) == ("PMID", "00042", ())
    assert {record.record_id: record.pmid for record in group.publications} == {
        "LOCAL:first": "00042",
        "LOCAL:second": " 00042\t",
    }


def test_audit_reports_one_connected_component_and_all_identifier_conflicts(tmp_path: Path):
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")
    library.import_records(
        [
            Publication(title="First", pmid="001", doi="10.1234/alpha", record_id="LOCAL:a"),
            Publication(title="Second", pmid="002", doi="10.1234/ALPHA", record_id="LOCAL:b"),
            Publication(title="Third", pmid="002", doi="10.1234/beta", record_id="LOCAL:c"),
            Publication(title="Fourth", pmid="003", doi="10.1234/beta", record_id="LOCAL:d"),
        ],
        keep_duplicates=True,
        source_name="connected.nbib",
    )

    summary = library.audit_duplicates()

    assert summary.total_records == 4
    assert len(summary.groups) == 1
    group = summary.groups[0]
    assert group.match_type == "DOI、PMID"
    assert group.identifier == "DOI：10.1234/alpha；DOI：10.1234/beta；PMID：002"
    assert {record.record_id for record in group.publications} == {
        "LOCAL:a", "LOCAL:b", "LOCAL:c", "LOCAL:d"
    }
    assert group.conflicts == (
        "DOI 不一致：10.1234/alpha、10.1234/beta",
        "PMID 不一致：001、002、003",
    )
    rows = list(csv.DictReader(StringIO(render_duplicate_audit_csv(summary.groups))))
    assert len(rows) == 4
    assert {row["标识冲突"] for row in rows} == {"；".join(group.conflicts)}


def test_import_records_keeps_default_merge_behavior_and_all_sources(tmp_path: Path):
    publications, issues = parse_nbib(_DUPLICATE_NBIB)
    assert issues == []
    library = EvidenceLibrary(tmp_path / "evidence.sqlite3")

    summary = library.import_records(publications, source_name="default.nbib")

    assert (summary.inserted, summary.updated, summary.unchanged, summary.skipped) == (1, 0, 1, 0)
    assert library.list_records() == [
        replace(
            publications[0],
            source_line=0,
            sources=tuple(_expected_source(record, "default.nbib") for record in publications),
        )
    ]
    assert library.audit_duplicates().groups == ()


def test_keep_duplicates_preserves_each_import_and_complete_provenance(tmp_path: Path):
    database_path = tmp_path / "evidence.sqlite3"
    publications, issues = parse_nbib(_DUPLICATE_NBIB)
    assert issues == []
    library = EvidenceLibrary(database_path)
    imported_records = []
    for source_name in ("first.nbib", "second.nbib", "third.nbib"):
        summary = library.import_records(publications, source_name=source_name, keep_duplicates=True)
        assert (summary.inserted, summary.updated, summary.unchanged, summary.skipped) == (2, 0, 0, 0)
        for original, stored in zip(publications, summary.records):
            assert stored == replace(
                original,
                record_id=stored.record_id,
                source_line=0,
                sources=(_expected_source(original, source_name),),
            )
        imported_records.extend(summary.records)
    assert len(library.list_records()) == len({record.record_id for record in imported_records}) == 6
    before_contents = _database_snapshot(database_path)
    before_bytes = database_path.read_bytes()

    audit = library.audit_duplicates()

    assert audit.total_records == 6
    assert len(audit.groups) == 1
    group = audit.groups[0]
    assert (group.match_type, group.identifier, group.conflicts) == (
        "DOI、PMID", "DOI：10.1234/shared；PMID：00011", ()
    )
    assert {record.record_id: record.sources for record in group.publications} == {
        record.record_id: (
            f"{record.sources[0].source_name}（第 {record.sources[0].source_line} 行；"
            f"源记录 ID：{record.sources[0].record_id}）",
        )
        for record in imported_records
    }
    assert _database_snapshot(database_path) == before_contents
    assert database_path.read_bytes() == before_bytes
    assert {record.record_id: record for record in library.list_records()} == {
        record.record_id: record for record in imported_records
    }


@pytest.mark.parametrize("keep_duplicates", [False, True], ids=["default-skip", "keep-duplicates"])
def test_cli_import_preserves_default_skip_and_supports_duplicate_retention(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], keep_duplicates: bool
):
    database_path = tmp_path / "evidence.sqlite3"
    input_path = tmp_path / "records.nbib"
    input_path.write_text(_DUPLICATE_NBIB, encoding="utf-8")
    arguments = ["pubmed", "--store", str(database_path), "import-nbib", str(input_path)]
    if keep_duplicates:
        arguments.append("--keep-duplicates")

    result = cli.main(arguments)

    assert result == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    if keep_duplicates:
        assert "新增 2 条" in captured.out
        assert "已保留重复书目记录供人工审计；未自动合并记录" in captured.out
    else:
        assert "新增 1 条，跳过 1 条重复记录" in captured.out
    publications, issues = parse_nbib(_DUPLICATE_NBIB)
    assert issues == []
    library = EvidenceLibrary(database_path, read_only=True)
    saved = library.list_records()
    assert len(saved) == (2 if keep_duplicates else 1)
    assert sorted(
        (source for record in saved for source in record.sources),
        key=lambda source: source.source_line,
    ) == [_expected_source(record, "records.nbib") for record in publications]
    assert len(library.audit_duplicates().groups) == (1 if keep_duplicates else 0)


def test_duplicate_audit_csv_contains_one_row_per_publication(tmp_path: Path):
    library = _seed_records(
        tmp_path / "evidence.sqlite3",
        [
            ("PMID:11", "11", "10.1234/shared", None, 'A title, with "quotes"', 2021),
            ("LOCAL:12", None, "https://doi.org/10.1234/Shared", None, "A second title", None),
        ],
    )

    rendered = render_duplicate_audit_csv(library.audit_duplicates().groups)

    assert rendered.startswith(_CSV_HEADER)
    rows = list(csv.DictReader(StringIO(rendered)))
    assert sorted(rows, key=lambda row: row["文献 ID"]) == [
        {
            "匹配依据": "DOI",
            "匹配值": "10.1234/shared",
            "标识冲突": "",
            "文献 ID": "LOCAL:12",
            "题名": "A second title",
            "PMID": "",
            "DOI": "https://doi.org/10.1234/Shared",
            "年份": "",
            "来源": "未记录来源",
        },
        {
            "匹配依据": "DOI",
            "匹配值": "10.1234/shared",
            "标识冲突": "",
            "文献 ID": "PMID:11",
            "题名": 'A title, with "quotes"',
            "PMID": "11",
            "DOI": "10.1234/shared",
            "年份": "2021",
            "来源": "未记录来源",
        },
    ]


@pytest.mark.parametrize(
    ("publications", "message"),
    [
        ([], "本地文献库为空"),
        ([Publication(title="A unique study", pmid="1")], "未发现重复记录"),
    ],
    ids=["empty", "no-duplicates"],
)
def test_duplicate_audit_cli_reports_empty_and_nonduplicate_libraries(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], publications: list[Publication], message: str
):
    database_path = tmp_path / "evidence.sqlite3"
    output_path = tmp_path / "duplicate-audit.csv"
    library = EvidenceLibrary(database_path)
    library.import_records(publications)

    result = cli.main(
        ["pubmed", "--store", str(database_path), "duplicate-audit", "--export-csv", str(output_path)]
    )

    assert result == 0
    assert message in capsys.readouterr().out
    summary = library.audit_duplicates()
    assert summary.total_records == len(publications)
    assert summary.groups == ()
    assert output_path.read_text(encoding="utf-8") == _CSV_HEADER


def test_duplicate_audit_cli_exports_csv_without_changing_publications(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    database_path = tmp_path / "evidence.sqlite3"
    output_path = tmp_path / "nested" / "duplicate-audit.csv"
    publications, issues = parse_nbib(_AUDIT_NBIB)
    assert issues == []
    library = EvidenceLibrary(database_path)
    library.import_records(publications, source_name="audit.nbib", keep_duplicates=True)
    library.set_note("PMID:11", "保留备注")
    library.set_reading_status("PMID:11", "已读")
    before = library.list_records()
    before_contents = _database_snapshot(database_path)
    before_bytes = database_path.read_bytes()

    result = cli.main(
        ["pubmed", "--store", str(database_path), "duplicate-audit", "--export-csv", str(output_path)]
    )

    assert result == 0
    captured = capsys.readouterr()
    assert "发现 1 组重复项，重复组中包含 2 条文献记录。" in captured.out
    assert "匹配依据：DOI | 匹配值：10.1234/shared" in captured.out
    assert "标识冲突：PMID 不一致：11、12（请人工核对；未修改记录）" in captured.out
    assert "PMID:11 | Shared DOI article one | DOI：10.1234/shared | PMID：11" in captured.out
    assert "PMID:12 | Shared DOI article two | DOI：10.1234/shared | PMID：12" in captured.out
    assert "来源：audit.nbib（第 1 行；源记录 ID：PMID:11）" in captured.out
    assert "来源：audit.nbib（第 6 行；源记录 ID：PMID:12）" in captured.out
    assert "PMID:21" not in captured.out
    assert "PMID:22" not in captured.out
    assert "已导出重复记录审计 CSV" in captured.out
    assert library.list_records() == before
    assert _database_snapshot(database_path) == before_contents
    assert database_path.read_bytes() == before_bytes
    assert output_path.read_text(encoding="utf-8") == render_duplicate_audit_csv(
        library.audit_duplicates().groups
    )


@pytest.mark.parametrize(
    ("bridge_year", "filters"),
    [
        (2021, {"query": "  tArGeT  "}),
        (2019, {"year_from": 2022}),
        (2024, {"year_to": 2022}),
        (2021, {"reading_status": "已读"}),
        (2019, {"query": "target", "year_from": 2022, "year_to": 2022, "reading_status": "已读"}),
    ],
    ids=["query", "year-from", "year-to", "reading-status", "combined"],
)
def test_duplicate_audit_filters_records_before_building_identifier_groups(
    tmp_path: Path, bridge_year: int, filters: dict[str, object]
):
    database_path = tmp_path / "evidence.sqlite3"
    library = EvidenceLibrary(database_path)
    library.import_records(
        [
            Publication(
                title="Target first",
                pmid="11",
                doi="10.1234/alpha",
                year=2022,
                record_id="LOCAL:first",
            ),
            Publication(
                title="Bridge only",
                pmid="22",
                doi="10.1234/alpha",
                year=bridge_year,
                record_id="LOCAL:bridge",
            ),
            Publication(
                title="Target last",
                pmid="22",
                doi="10.1234/beta",
                year=2022,
                record_id="LOCAL:last",
            ),
            Publication(title="Unrelated undated", pmid="99", record_id="LOCAL:undated"),
        ],
        keep_duplicates=True,
    )
    library.set_reading_status("LOCAL:first", "已读")
    library.set_reading_status("LOCAL:bridge", "待读")
    library.set_reading_status("LOCAL:last", "已读")
    before_records = library.list_records()
    before_contents = _database_snapshot(database_path)
    before_bytes = database_path.read_bytes()

    unfiltered = library.audit_duplicates()
    assert unfiltered.total_records == 4
    assert len(unfiltered.groups) == 1
    assert {record.record_id for record in unfiltered.groups[0].publications} == {
        "LOCAL:first", "LOCAL:bridge", "LOCAL:last"
    }

    filtered = library.audit_duplicates(**filters)

    assert filtered.total_records == 2
    assert filtered.groups == ()
    assert library.list_records() == before_records
    assert _database_snapshot(database_path) == before_contents
    assert database_path.read_bytes() == before_bytes


def test_duplicate_audit_cli_combines_filters_in_csv_without_mutating_library(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    database_path = tmp_path / "evidence.sqlite3"
    output_path = tmp_path / "filtered-audit.csv"
    library = EvidenceLibrary(database_path)
    library.import_records(
        [
            Publication(title="Target first", pmid="11", doi="10.1234/shared", year=2022),
            Publication(title="Target second", pmid="12", doi="10.1234/shared", year=2022),
            Publication(title="Other article", pmid="13", doi="10.1234/shared", year=2022),
            Publication(title="Target older", pmid="14", doi="10.1234/shared", year=2021),
            Publication(title="Target unread", pmid="15", doi="10.1234/shared", year=2022),
        ],
        source_name="filters.nbib",
        keep_duplicates=True,
    )
    for record_id in ("PMID:11", "PMID:12", "PMID:13", "PMID:14"):
        library.set_reading_status(record_id, "已读")
    before_records = library.list_records()
    before_contents = _database_snapshot(database_path)
    before_bytes = database_path.read_bytes()

    result = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "duplicate-audit",
            "--query",
            "TARGET",
            "--year-from",
            "2022",
            "--year-to",
            "2022",
            "--reading-status",
            "已读",
            "--export-csv",
            str(output_path),
        ]
    )

    assert result == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "筛选范围内的重复审计结果：发现 1 组重复项，重复组中包含 2 条文献记录。" in captured.out
    assert "PMID:11 | Target first" in captured.out
    assert "PMID:12 | Target second" in captured.out
    assert "PMID:13" not in captured.out
    assert "PMID:14" not in captured.out
    assert "PMID:15" not in captured.out
    rows = list(csv.DictReader(StringIO(output_path.read_text(encoding="utf-8"))))
    assert {row["文献 ID"] for row in rows} == {"PMID:11", "PMID:12"}
    assert all(row["匹配值"] == "10.1234/shared" for row in rows)
    assert all(row["来源"].startswith("filters.nbib") for row in rows)
    assert library.list_records() == before_records
    assert _database_snapshot(database_path) == before_contents
    assert database_path.read_bytes() == before_bytes


@pytest.mark.parametrize("use_hardlink", [False, True], ids=["store-path", "hardlink"])
def test_duplicate_audit_cli_rejects_export_over_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], use_hardlink: bool
):
    database_path = tmp_path / "evidence.sqlite3"
    library = EvidenceLibrary(database_path)
    library.import_records([Publication(title="Saved study", pmid="1")])
    output_path = database_path
    if use_hardlink:
        output_path = tmp_path / "database-link.csv"
        output_path.hardlink_to(database_path)
    before = database_path.read_bytes()

    result = cli.main(
        ["pubmed", "--store", str(database_path), "duplicate-audit", "--export-csv", str(output_path)]
    )

    assert result == 2
    error = capsys.readouterr().err
    assert "CSV" in error and "文献库" in error
    assert database_path.read_bytes() == before


@pytest.mark.parametrize(
    ("sidecar_suffix", "alias"),
    [
        ("-wal", "direct"),
        ("-wal", "hardlink"),
        ("-wal", "symlink"),
        ("-shm", "direct"),
        ("-shm", "hardlink"),
        ("-shm", "symlink"),
        ("-journal", "direct"),
    ],
    ids=["wal", "wal-hardlink", "wal-symlink", "shm", "shm-hardlink", "shm-symlink", "journal"],
)
def test_duplicate_audit_cli_rejects_export_over_sqlite_sidecars(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    sidecar_suffix: str,
    alias: str,
):
    database_path = tmp_path / "evidence.sqlite3"
    _seed_records(
        database_path,
        [("PMID:11", "11", "10.1234/shared", None, "First shared article", 2021)],
    )
    writer = sqlite3.connect(database_path)
    try:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute(
            """
            INSERT INTO publications (record_id, pmid, doi, doi_normalized, title, year, authors)
            VALUES ('PMID:12', '12', '10.1234/shared', '10.1234/shared', 'Second shared article', 2022, '[]')
            """
        )
        writer.commit()

        wal_path = Path(f"{database_path}-wal")
        sidecar_path = Path(f"{database_path}{sidecar_suffix}")
        assert wal_path.exists() and wal_path.stat().st_size > 32
        wal_before = wal_path.read_bytes()
        sidecar_before = sidecar_path.read_bytes() if sidecar_path.exists() else None
        if sidecar_suffix != "-journal":
            assert sidecar_before is not None

        output_path = sidecar_path
        if alias != "direct":
            output_path = tmp_path / f"export-{sidecar_suffix[1:]}-{alias}.csv"
            if alias == "hardlink":
                output_path.hardlink_to(sidecar_path)
            else:
                output_path.symlink_to(sidecar_path)

        result = cli.main(
            ["pubmed", "--store", str(database_path), "duplicate-audit", "--export-csv", str(output_path)]
        )

        assert result == 2
        error = capsys.readouterr().err
        assert "CSV" in error and "文献库" in error
        assert wal_path.read_bytes() == wal_before
        if sidecar_suffix == "-journal":
            assert not sidecar_path.exists()
        else:
            assert not sidecar_path.read_bytes().startswith(_CSV_HEADER.encode("utf-8"))
        assert writer.execute(
            "SELECT record_id FROM publications ORDER BY record_id"
        ).fetchall() == [("PMID:11",), ("PMID:12",)]
    finally:
        writer.close()


@pytest.mark.parametrize("has_normalized_doi", [True, False], ids=["normalized-doi", "raw-doi"])
def test_duplicate_audit_cli_reads_legacy_libraries_without_migration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], has_normalized_doi: bool
):
    database_path = tmp_path / "legacy.sqlite3"
    output_path = tmp_path / "exports" / "duplicate-audit.csv"
    normalized_doi_column = "doi_normalized TEXT," if has_normalized_doi else ""
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            f"""
            CREATE TABLE publications (
                record_id TEXT PRIMARY KEY,
                pmid TEXT,
                doi TEXT,
                {normalized_doi_column}
                title TEXT NOT NULL,
                authors TEXT NOT NULL,
                year INTEGER,
                journal TEXT,
                note TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.executemany(
            """
            INSERT INTO publications (record_id, pmid, doi, title, authors, year)
            VALUES (?, ?, ?, ?, '[]', ?)
            """,
            [
                ("PMID:101", "101", "https://doi.org/10.1234/SHARED", "First DOI record", 2020),
                ("PMID:102", "102", "10.1234/shared", "Second DOI record", 2021),
                ("PMID:201", "201", None, "A shared title!", 2022),
                ("PMID:202", "202", None, "Ａ SHARED title", 2023),
            ],
        )
        before_schema = connection.execute("SELECT * FROM sqlite_master ORDER BY type, name").fetchall()
    before_bytes = database_path.read_bytes()

    result = cli.main(
        ["pubmed", "--store", str(database_path), "duplicate-audit", "--export-csv", str(output_path)]
    )

    assert result == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "发现 1 组重复项，重复组中包含 2 条文献记录。" in captured.out
    assert "匹配依据：DOI | 匹配值：10.1234/shared" in captured.out
    assert "标识冲突：PMID 不一致：101、102（请人工核对；未修改记录）" in captured.out
    assert "PMID:201" not in captured.out
    assert "PMID:202" not in captured.out
    assert list(csv.reader(StringIO(output_path.read_text(encoding="utf-8")))) == [
        _CSV_HEADER.rstrip("\n").split(","),
        [
            "DOI", "10.1234/shared", "PMID 不一致：101、102", "PMID:101", "First DOI record", "101",
            "https://doi.org/10.1234/SHARED", "2020", "未记录来源",
        ],
        [
            "DOI", "10.1234/shared", "PMID 不一致：101、102", "PMID:102", "Second DOI record", "102",
            "10.1234/shared", "2021", "未记录来源",
        ],
    ]
    assert database_path.read_bytes() == before_bytes
    with sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True) as connection:
        after_schema = connection.execute("SELECT * FROM sqlite_master ORDER BY type, name").fetchall()
    assert after_schema == before_schema


@pytest.mark.parametrize("export_csv", [False, True], ids=["without-export", "with-export"])
def test_duplicate_audit_cli_does_not_create_missing_library(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], export_csv: bool
):
    missing_directory = tmp_path / "missing"
    database_path = missing_directory / "nested" / "evidence.sqlite3"
    output_path = tmp_path / "exports" / "duplicate-audit.csv"
    arguments = ["pubmed", "--store", str(database_path), "duplicate-audit"]
    if export_csv:
        arguments.extend(["--export-csv", str(output_path)])

    result = cli.main(arguments)

    assert result == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "本地文献库为空" in captured.out
    assert not database_path.exists()
    assert not missing_directory.exists()
    if export_csv:
        assert output_path.read_text(encoding="utf-8") == _CSV_HEADER
    else:
        assert not output_path.parent.exists()


def test_duplicate_audit_cli_rejects_export_over_missing_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    missing_directory = tmp_path / "missing"
    database_path = missing_directory / "nested" / "evidence.sqlite3"

    result = cli.main(
        ["pubmed", "--store", str(database_path), "duplicate-audit", "--export-csv", str(database_path)]
    )

    assert result == 2
    error = capsys.readouterr().err
    assert "CSV" in error and "文献库" in error
    assert not database_path.exists()
    assert not missing_directory.exists()


def test_read_only_library_rejects_writes(tmp_path: Path):
    database_path = tmp_path / "evidence.sqlite3"
    library = EvidenceLibrary(database_path)
    library.import_records([Publication(title="Saved study", pmid="1")])
    before_bytes = database_path.read_bytes()
    read_only_library = EvidenceLibrary(database_path, read_only=True)

    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        read_only_library.set_note("PMID:1", "Do not persist")

    assert database_path.read_bytes() == before_bytes
