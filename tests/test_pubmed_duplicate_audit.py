"""Tests for read-only duplicate audits of the local PubMed library."""

import csv
import sqlite3
from io import StringIO
from pathlib import Path

import pytest

from medgraph_agent import cli
from medgraph_agent.pubmed_nbib import EvidenceLibrary, Publication, render_duplicate_audit_csv

_CSV_HEADER = "匹配依据,匹配值,文献 ID,题名,PMID,DOI,年份\n"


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


def test_audit_matches_normalized_dois_and_titles_without_valid_doi(tmp_path: Path):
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
        ("标题", "a study with matching title"): {"PMID:201", "PMID:202"},
    }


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
            "文献 ID": "LOCAL:12",
            "题名": "A second title",
            "PMID": "",
            "DOI": "https://doi.org/10.1234/Shared",
            "年份": "",
        },
        {
            "匹配依据": "DOI",
            "匹配值": "10.1234/shared",
            "文献 ID": "PMID:11",
            "题名": 'A title, with "quotes"',
            "PMID": "11",
            "DOI": "10.1234/shared",
            "年份": "2021",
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
    library = _seed_records(
        database_path,
        [
            ("PMID:11", "11", "10.1234/shared", None, "Shared DOI article one", 2021),
            ("PMID:12", "12", "10.1234/shared", None, "Shared DOI article two", 2022),
            ("PMID:21", "21", None, None, "Shared title", None),
            ("PMID:22", "22", None, None, "SHARED: title", None),
        ],
    )
    library.set_note("PMID:11", "保留备注")
    library.set_reading_status("PMID:11", "已读")
    before = library.list_records()

    result = cli.main(
        ["pubmed", "--store", str(database_path), "duplicate-audit", "--export-csv", str(output_path)]
    )

    assert result == 0
    captured = capsys.readouterr()
    assert "发现 2 组重复项" in captured.out
    assert "匹配依据：DOI | 匹配值：10.1234/shared" in captured.out
    assert "匹配依据：规范化标题 | 匹配值：shared title" in captured.out
    assert "PMID:11 | Shared DOI article one | DOI：10.1234/shared | PMID：11" in captured.out
    assert "PMID:22 | SHARED: title | DOI：未提供 | PMID：22" in captured.out
    assert "已导出重复记录审计 CSV" in captured.out
    assert library.list_records() == before
    assert output_path.read_text(encoding="utf-8") == render_duplicate_audit_csv(
        library.audit_duplicates().groups
    )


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
    assert "发现 2 组重复项，重复组中包含 4 条文献记录。" in captured.out
    assert "匹配依据：DOI | 匹配值：10.1234/shared" in captured.out
    assert "匹配依据：规范化标题 | 匹配值：a shared title" in captured.out
    assert list(csv.reader(StringIO(output_path.read_text(encoding="utf-8")))) == [
        _CSV_HEADER.rstrip("\n").split(","),
        [
            "DOI", "10.1234/shared", "PMID:101", "First DOI record", "101",
            "https://doi.org/10.1234/SHARED", "2020",
        ],
        ["DOI", "10.1234/shared", "PMID:102", "Second DOI record", "102", "10.1234/shared", "2021"],
        ["标题", "a shared title", "PMID:201", "A shared title!", "201", "", "2022"],
        ["标题", "a shared title", "PMID:202", "Ａ SHARED title", "202", "", "2023"],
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
