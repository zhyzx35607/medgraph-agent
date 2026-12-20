"""Read-only DOI candidate review over original NBIB source records."""

import csv
import sqlite3
from io import StringIO
from pathlib import Path

import pytest

from medgraph_agent import cli
from medgraph_agent.pubmed_nbib import (
    EvidenceLibrary,
    parse_nbib,
    render_doi_duplicate_review_csv,
)

_CSV_HEADER = "审阅状态,规范化 DOI,文献 ID,题名,PMID,原始 DOI,年份,来源文件,来源行号,来源记录 ID\n"
_DOI = "10.8123/case.shared"


def _import_sources(database_path: Path, sources: list[tuple[str, str]]) -> EvidenceLibrary:
    library = EvidenceLibrary(database_path)
    for source_name, text in sources:
        publications, issues = parse_nbib(text)
        assert issues == []
        library.import_records(publications, skip_existing=True, source_name=source_name)
    return library


def _database_snapshot(database_path: Path) -> tuple[bytes, tuple[str, ...]]:
    connection = sqlite3.connect(database_path)
    try:
        return database_path.read_bytes(), tuple(connection.iterdump())
    finally:
        connection.close()


@pytest.mark.parametrize(
    ("field_name", "raw_doi"),
    [
        ("AID", "10.8123/Case.Shared.;:"),
        ("LID", "https://doi.org/10.8123/CASE.SHARED"),
        ("DO", "DOI:10.8123/case.shared"),
    ],
)
def test_nbib_preserves_original_doi_while_normalizing_identity(field_name: str, raw_doi: str):
    publications, issues = parse_nbib(
        f"TI  - A source with an original DOI\n{field_name} - {raw_doi} [doi]\n"
    )

    assert issues == []
    assert len(publications) == 1
    assert publications[0].doi == raw_doi
    assert publications[0].record_id == f"DOI:{_DOI}"


def test_review_compares_original_sources_after_import_deduplicates_publications(tmp_path: Path):
    database_path = tmp_path / "evidence.sqlite3"
    first_raw_doi = "https://doi.org/10.8123/Case.Shared.;:"
    second_raw_doi = "10.8123/CASE.SHARED"
    library = _import_sources(
        database_path,
        [
            (
                "first.nbib",
                f"PMID- 7001\nTI  - First source title\nAID - {first_raw_doi} [doi]\n",
            ),
            (
                "second.nbib",
                f"\n\nTI  - Different original title\nDO  - {second_raw_doi}\n",
            ),
        ],
    )

    summary = EvidenceLibrary(database_path, read_only=True).review_doi_duplicates()

    assert len(library.list_records()) == summary.total_records == 1
    assert summary.total_source_records == 2
    assert summary.missing_doi == ()
    assert len(summary.groups) == 1
    group = summary.groups[0]
    assert group.identifier == _DOI
    assert [
        (
            publication.record_id,
            publication.title,
            publication.doi,
            publication.doi_normalized,
            publication.source_name,
            publication.source_line,
            publication.source_record_id,
        )
        for publication in group.publications
    ] == [
        ("PMID:7001", "First source title", first_raw_doi, _DOI, "first.nbib", 1, "PMID:7001"),
        (
            "PMID:7001",
            "Different original title",
            second_raw_doi,
            _DOI,
            "second.nbib",
            3,
            f"DOI:{_DOI}",
        ),
    ]


@pytest.mark.parametrize("source_identifier", ["PMID:7001", f"DOI:{_DOI}"])
def test_missing_source_doi_is_not_inferred_from_canonical_or_source_identity(
    tmp_path: Path, source_identifier: str
):
    database_path = tmp_path / "evidence.sqlite3"
    library = _import_sources(
        database_path,
        [
            ("with-doi.nbib", f"PMID- 7001\nTI  - Canonical source\nDO  - {_DOI}\n"),
            ("without-doi.nbib", "PMID- 7001\nTI  - A source without DOI\n"),
        ],
    )
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "UPDATE publication_sources SET record_id = ? WHERE source_name = ?",
            (source_identifier, "without-doi.nbib"),
        )
    before = _database_snapshot(database_path)

    summary = EvidenceLibrary(database_path, read_only=True).review_doi_duplicates()
    rows = list(csv.DictReader(StringIO(render_doi_duplicate_review_csv(summary))))

    assert len(library.list_records()) == summary.total_records == 1
    assert summary.total_source_records == 2
    assert summary.groups == ()
    assert len(summary.missing_doi) == 1
    missing = summary.missing_doi[0]
    assert missing.source_name == "without-doi.nbib"
    assert missing.doi is None
    assert missing.doi_normalized is None
    assert rows == [
        {
            "审阅状态": "缺少有效 DOI",
            "规范化 DOI": "",
            "文献 ID": "PMID:7001",
            "题名": "A source without DOI",
            "PMID": "7001",
            "原始 DOI": "",
            "年份": "",
            "来源文件": "without-doi.nbib",
            "来源行号": "1",
            "来源记录 ID": source_identifier,
        }
    ]
    assert _database_snapshot(database_path) == before


def test_matching_titles_never_create_doi_candidates(tmp_path: Path):
    library = _import_sources(
        tmp_path / "evidence.sqlite3",
        [
            (
                "matching-titles.nbib",
                (
                    "PMID- 7101\nTI  - A matching title\nDO  - 10.8123/first\n\n"
                    "PMID- 7102\nTI  - A matching title\nDO  - 10.8123/second\n\n"
                    "PMID- 7103\nTI  - A matching title\n\n"
                    "PMID- 7104\nTI  - Ａ MATCHING: title\n"
                ),
            )
        ],
    )

    summary = library.review_doi_duplicates()

    assert summary.total_records == summary.total_source_records == 4
    assert summary.groups == ()
    assert {publication.pmid for publication in summary.missing_doi} == {"7103", "7104"}
    rows = list(csv.DictReader(StringIO(render_doi_duplicate_review_csv(summary))))
    assert len(rows) == 2
    assert {row["审阅状态"] for row in rows} == {"缺少有效 DOI"}


@pytest.mark.parametrize(
    "raw_doi",
    ["10.1234/", "10.1234/...", "10.1234/;"],
    ids=["empty-suffix", "ellipsis", "punctuation"],
)
def test_doi_without_suffix_is_unreviewed_not_grouped(tmp_path: Path, raw_doi: str):
    library = _import_sources(
        tmp_path / "evidence.sqlite3",
        [
            (
                "invalid-dois.nbib",
                (
                    f"PMID- 7501\nTI  - First invalid DOI\nDO  - {raw_doi}\n\n"
                    f"PMID- 7502\nTI  - Second invalid DOI\nDO  - {raw_doi}\n"
                ),
            )
        ],
    )

    summary = library.review_doi_duplicates()
    rows = list(csv.DictReader(StringIO(render_doi_duplicate_review_csv(summary))))

    assert summary.total_records == summary.total_source_records == 2
    assert summary.groups == ()
    assert [(publication.doi, publication.doi_normalized) for publication in summary.missing_doi] == [
        (raw_doi, None),
        (raw_doi, None),
    ]
    assert [row["审阅状态"] for row in rows] == ["缺少有效 DOI", "缺少有效 DOI"]
    assert [row["原始 DOI"] for row in rows] == [raw_doi, raw_doi]


def test_valid_doi_imported_after_invalid_same_pmid_preserves_sources(tmp_path: Path):
    invalid_doi = "10.1234/..."
    valid_doi = "https://doi.org/10.8123/Valid-After-Invalid"
    normalized_valid_doi = "10.8123/valid-after-invalid"
    database_path = tmp_path / "evidence.sqlite3"
    library = _import_sources(
        database_path,
        [
            (
                "invalid-first.nbib",
                f"PMID- 7551\nTI  - Same PMID, invalid DOI first\nDO  - {invalid_doi}\n",
            ),
            (
                "valid-second.nbib",
                f"PMID- 7551\nTI  - Same PMID, valid DOI second\nDO  - {valid_doi}\n",
            ),
        ],
    )

    canonical = library.get_record("PMID:7551")
    summary = library.review_doi_duplicates()

    assert len(library.list_records()) == summary.total_records == 1
    assert canonical.doi == valid_doi
    with sqlite3.connect(database_path) as connection:
        canonical_doi, canonical_doi_normalized = connection.execute(
            "SELECT doi, doi_normalized FROM publications WHERE record_id = ?",
            ("PMID:7551",),
        ).fetchone()
    assert canonical_doi == valid_doi
    assert canonical_doi_normalized == normalized_valid_doi
    assert canonical.sources and [source.doi for source in canonical.sources] == [invalid_doi, valid_doi]
    assert [
        (publication.source_name, publication.doi, publication.doi_normalized)
        for publication in summary.missing_doi
    ] == [("invalid-first.nbib", invalid_doi, None)]
    assert summary.groups == ()


def test_cli_reviews_and_exports_real_nbib_sources_without_changing_user_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    database_path = tmp_path / "evidence.sqlite3"
    output_path = tmp_path / "nested" / "doi-review.csv"
    first_raw_doi = "https://doi.org/10.8123/Case.Shared.;:"
    second_raw_doi = "10.8123/CASE.SHARED"
    first_name = 'first, "source".nbib'
    first_title = '中文题名, with "quotes"'
    sources = [
        (first_name, f"PMID- 7001\nTI  - {first_title}\nAID - {first_raw_doi} [doi]\n"),
        ("second.nbib", f"\n\nTI  - Alternate source title\nDO  - {second_raw_doi}\n"),
        ("missing.nbib", "PMID- 7001\nTI  - A source without DOI\n"),
    ]
    for source_name, text in sources:
        input_path = tmp_path / source_name
        input_path.write_text(text, encoding="utf-8")
        assert cli.main(["pubmed", "--store", str(database_path), "import-nbib", str(input_path)]) == 0
    capsys.readouterr()
    library = EvidenceLibrary(database_path)
    library.set_note("PMID:7001", "保留手工备注, 不应被审阅修改")
    library.set_reading_status("PMID:7001", "已读")
    library.add_to_reading_list()
    library.complete_reading_list("PMID:7001")
    before_records = library.list_records()
    before_database = _database_snapshot(database_path)
    before_inputs = {source_name: (tmp_path / source_name).read_bytes() for source_name, _ in sources}

    result = cli.main(
        ["pubmed", "--store", str(database_path), "doi-duplicate-review", "--export-csv", str(output_path)]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert captured.err == ""
    assert "只读" in captured.out
    assert "不自动合并或删除" in captured.out
    assert _DOI in captured.out
    assert first_raw_doi in captured.out
    assert second_raw_doi in captured.out
    assert first_name in captured.out
    assert "second.nbib" in captured.out
    assert "缺少有效 DOI" in captured.out
    assert "A source without DOI" in captured.out
    rendered = output_path.read_text(encoding="utf-8")
    assert rendered.startswith(_CSV_HEADER)
    rows = list(csv.DictReader(StringIO(rendered)))
    assert len(rows) == 3
    candidate_rows = [row for row in rows if row["审阅状态"] == "重复候选"]
    assert len(candidate_rows) == 2
    assert {row["规范化 DOI"] for row in candidate_rows} == {_DOI}
    assert {row["原始 DOI"] for row in candidate_rows} == {first_raw_doi, second_raw_doi}
    first_row = next(row for row in candidate_rows if row["来源文件"] == first_name)
    assert first_row["题名"] == first_title
    assert first_row["来源行号"] == "1"
    assert first_row["来源记录 ID"] == "PMID:7001"
    assert library.list_records() == before_records
    assert _database_snapshot(database_path) == before_database
    assert {
        source_name: (tmp_path / source_name).read_bytes() for source_name, _ in sources
    } == before_inputs


def test_detail_resolves_valid_doi_once_and_rejects_invalid_doi_link(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    database_path = tmp_path / "evidence.sqlite3"
    valid_doi = "https://doi.org/10.8123/Case.Shared"
    invalid_doi = "10.1234/;"
    _import_sources(
        database_path,
        [
            ("valid.nbib", f"PMID- 7651\nTI  - Valid DOI detail\nDO  - {valid_doi}\n"),
            ("invalid.nbib", f"PMID- 7652\nTI  - Invalid DOI detail\nDO  - {invalid_doi}\n"),
        ],
    )

    assert cli.main(["pubmed", "--store", str(database_path), "detail", "PMID:7651"]) == 0
    valid_output = capsys.readouterr().out
    assert f"DOI 链接：https://doi.org/{_DOI}" in valid_output
    assert valid_output.count("DOI 链接：https://doi.org/") == 1
    assert "https://doi.org/https://doi.org/" not in valid_output

    assert cli.main(["pubmed", "--store", str(database_path), "detail", "PMID:7652"]) == 0
    invalid_output = capsys.readouterr().out
    assert f"DOI：{invalid_doi}" in invalid_output
    assert "DOI 链接：无法生成（DOI 无效）。" in invalid_output
    assert "DOI 链接：https://doi.org/" not in invalid_output


def test_cli_reviews_unique_doi_without_export_and_reports_no_candidates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    database_path = tmp_path / "evidence.sqlite3"
    library = _import_sources(
        database_path,
        [("unique.nbib", "PMID- 7401\nTI  - A unique source\nDO  - 10.8123/unique\n")],
    )
    capsys.readouterr()
    before = _database_snapshot(database_path)

    result = cli.main(["pubmed", "--store", str(database_path), "doi-duplicate-review"])

    captured = capsys.readouterr()
    assert result == 0
    assert "未发现 DOI 相同的重复候选" in captured.out
    assert "未参与判断（缺少有效 DOI）：0 条来源记录" in captured.out
    assert "已导出 DOI 重复候选审阅 CSV" not in captured.out
    assert library.list_records()
    assert _database_snapshot(database_path) == before


def test_review_of_legacy_database_does_not_migrate_or_invent_original_doi(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    database_path = tmp_path / "legacy.sqlite3"
    output_path = tmp_path / "legacy-review.csv"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE publications (record_id TEXT PRIMARY KEY, title TEXT, pmid TEXT, "
            "doi TEXT, doi_normalized TEXT, year INTEGER)"
        )
        connection.executemany(
            "INSERT INTO publications VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("PMID:7201", "Legacy normalized-only DOI", "7201", None, _DOI, 2021),
                (f"DOI:{_DOI}", "Legacy identifier-only DOI", None, None, None, 2022),
            ],
        )
    before = _database_snapshot(database_path)

    result = cli.main(
        ["pubmed", "--store", str(database_path), "doi-duplicate-review", "--export-csv", str(output_path)]
    )

    assert result == 0
    assert "只读" in capsys.readouterr().out
    rows = list(csv.DictReader(StringIO(output_path.read_text(encoding="utf-8"))))
    assert len(rows) == 2
    assert {row["审阅状态"] for row in rows} == {"重复候选"}
    assert {row["规范化 DOI"] for row in rows} == {_DOI}
    assert {row["原始 DOI"] for row in rows} == {""}
    assert {row["来源文件"] for row in rows} == {""}
    assert _database_snapshot(database_path) == before


@pytest.mark.parametrize("create_database", [False, True], ids=["missing", "empty"])
def test_empty_review_exports_only_header_without_creating_or_modifying_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], create_database: bool
):
    database_path = tmp_path / "store" / "evidence.sqlite3"
    output_path = tmp_path / "export" / "review.csv"
    before = None
    if create_database:
        EvidenceLibrary(database_path)
        before = _database_snapshot(database_path)

    result = cli.main(
        ["pubmed", "--store", str(database_path), "doi-duplicate-review", "--export-csv", str(output_path)]
    )

    assert result == 0
    assert "本地文献库为空" in capsys.readouterr().out
    assert output_path.read_text(encoding="utf-8") == _CSV_HEADER
    if create_database:
        assert _database_snapshot(database_path) == before
    else:
        assert not database_path.parent.exists()


@pytest.mark.parametrize("alias", ["direct", "hardlink", "symlink"])
def test_review_rejects_csv_output_that_aliases_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], alias: str
):
    database_path = tmp_path / "evidence.sqlite3"
    _import_sources(database_path, [("source.nbib", "PMID- 7301\nTI  - Saved article\n")])
    output_path = database_path
    if alias != "direct":
        output_path = tmp_path / "alias.csv"
        if alias == "hardlink":
            output_path.hardlink_to(database_path)
        else:
            output_path.symlink_to(database_path)
    before = _database_snapshot(database_path)

    result = cli.main(
        ["pubmed", "--store", str(database_path), "doi-duplicate-review", "--export-csv", str(output_path)]
    )

    assert result == 2
    error = capsys.readouterr().err
    assert "CSV" in error and "文献库" in error
    assert _database_snapshot(database_path) == before


@pytest.mark.parametrize("action", [[], ["doi-duplicate-review"]], ids=["pubmed", "review"])
def test_help_documents_complete_import_review_and_export_workflow(
    capsys: pytest.CaptureFixture[str], action: list[str]
):
    with pytest.raises(SystemExit) as exited:
        cli.main(["pubmed", *action, "--help"])

    assert exited.value.code == 0
    output = capsys.readouterr().out
    assert "import-nbib" in output
    assert "doi-duplicate-review" in output
    assert "--export-csv" in output
    assert "--store" in output
