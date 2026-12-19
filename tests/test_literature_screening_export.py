"""Regression tests for the local-literature screening worksheet CSV export."""

import codecs
import csv
import sqlite3
from io import StringIO
from pathlib import Path

import pytest

from medgraph_agent import cli
from medgraph_agent.pubmed_nbib import (
    EvidenceLibrary,
    Publication,
    parse_nbib,
    render_literature_screening_csv,
)

_CSV_COLUMNS = [
    "文献 ID",
    "题名",
    "作者",
    "年份",
    "期刊",
    "PMID",
    "DOI",
    "摘要",
    "检索来源",
    "是否纳入",
    "排除理由",
]
_TITLE = '青光眼, "真实世界"研究'
_ABSTRACT = '第一行, 包含"引号"。\n第二行：保留中文和换行。'


def _read_rows(rendered: str) -> list[dict[str, str]]:
    parsed = list(csv.reader(StringIO(rendered, newline="")))
    assert parsed[0] == _CSV_COLUMNS
    assert all(len(row) == len(_CSV_COLUMNS) for row in parsed)
    return list(csv.DictReader(StringIO(rendered, newline="")))


def _create_library(database_path: Path) -> EvidenceLibrary:
    library = EvidenceLibrary(database_path)
    library.import_records(
        [
            Publication(
                title=_TITLE,
                authors=["张伟", "王芳"],
                year=2021,
                journal="中华眼科杂志",
                pmid="61001",
                doi="10.5555/screening.1",
                abstract=_ABSTRACT,
                source_line=5,
                record_id="PMID:61001",
            ),
            Publication(title="青光眼后续研究", year=2022, pmid="61002", record_id="PMID:61002"),
            Publication(title="青光眼早期研究", year=2020, pmid="61003", record_id="PMID:61003"),
            Publication(title="白内障新研究", year=2021, pmid="61004", record_id="PMID:61004"),
            Publication(title="青光眼待读研究", year=2021, pmid="61005", record_id="PMID:61005"),
            Publication(title="青光眼未来研究", year=2023, pmid="61006", record_id="PMID:61006"),
            Publication(title="缺少书目信息", record_id="LOCAL:missing"),
        ],
        source_name="中文检索.nbib",
    )
    for record_id in ("PMID:61001", "PMID:61002", "PMID:61003", "PMID:61004", "PMID:61006"):
        library.set_reading_status(record_id, "已读")
    library.set_note("PMID:61001", "人工阅读备注不应自动成为排除理由")
    return library


def test_screening_renderer_round_trips_unicode_multiline_and_missing_fields():
    records = [
        Publication(
            title=_TITLE + "\n补充题名",
            authors=[" 张伟 ", "", "王芳"],
            year=2021,
            journal='期刊, "专刊"',
            pmid="61001",
            doi="10.5555/screening.1",
            abstract=_ABSTRACT,
            source_line=5,
            record_id="PMID:61001",
            reading_status="已读",
            note="不应预填是否纳入或排除理由",
        ),
        Publication(title="缺少书目信息", record_id="LOCAL:missing"),
    ]

    rendered = render_literature_screening_csv(iter(records))
    rows = _read_rows(rendered)

    assert rows == [
        {
            "文献 ID": "PMID:61001",
            "题名": _TITLE + "\n补充题名",
            "作者": "张伟；王芳",
            "年份": "2021",
            "期刊": '期刊, "专刊"',
            "PMID": "61001",
            "DOI": "10.5555/screening.1",
            "摘要": _ABSTRACT,
            "检索来源": "第 5 行",
            "是否纳入": "",
            "排除理由": "",
        },
        dict.fromkeys(_CSV_COLUMNS, "")
        | {"文献 ID": "LOCAL:missing", "题名": "缺少书目信息"},
    ]
    assert "不应预填" not in rendered
    assert "未提供" not in rendered


def test_screening_renderer_keeps_input_order_without_extra_deduplication():
    records = [
        Publication(title="相同题名", record_id="LOCAL:second", doi="10.5555/shared"),
        Publication(title="相同题名", record_id="LOCAL:first", doi="10.5555/shared"),
    ]

    rows = _read_rows(render_literature_screening_csv(records))

    assert [row["文献 ID"] for row in rows] == ["LOCAL:second", "LOCAL:first"]


def test_screening_renderer_returns_header_only_for_no_records():
    assert _read_rows(render_literature_screening_csv([])) == []


def test_pubmed_list_exports_filtered_screening_csv_with_utf8_bom(tmp_path: Path, capsys):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    output_path = tmp_path / "nested" / "筛选表.csv"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            "--query",
            "青光眼",
            "--year-from",
            "2021",
            "--year-to",
            "2022",
            "--reading-status",
            "已读",
            "--sort-by-publication-year",
            "asc",
            "--export-screening-csv",
            str(output_path),
        ]
    )

    raw = output_path.read_bytes()
    rows = _read_rows(raw.decode("utf-8-sig"))
    assert exit_code == 0
    assert raw.startswith(codecs.BOM_UTF8)
    assert [row["文献 ID"] for row in rows] == ["PMID:61001", "PMID:61002"]
    assert rows[0]["题名"] == _TITLE
    assert rows[0]["摘要"] == _ABSTRACT
    assert rows[0]["检索来源"] == "中文检索.nbib（第 5 行；记录 ID：PMID:61001）"
    assert all(row["是否纳入"] == row["排除理由"] == "" for row in rows)
    assert "已导出" in capsys.readouterr().out


def test_pubmed_list_exports_all_saved_records_without_changing_library(tmp_path: Path):
    database_path = tmp_path / "evidence.sqlite3"
    library = _create_library(database_path)
    records_before = library.list_records()
    output_path = tmp_path / "all.csv"

    exit_code = cli.main(
        ["pubmed", "--store", str(database_path), "list", "--export-screening-csv", str(output_path)]
    )

    rows = _read_rows(output_path.read_text(encoding="utf-8-sig"))
    assert exit_code == 0
    assert [row["文献 ID"] for row in rows] == [record.record_id for record in records_before]
    missing_row = next(row for row in rows if row["文献 ID"] == "LOCAL:missing")
    assert all(missing_row[column] == "" for column in ("作者", "年份", "期刊", "PMID", "DOI", "摘要"))
    assert all(row["是否纳入"] == row["排除理由"] == "" for row in rows)
    assert library.list_records() == records_before


@pytest.mark.parametrize("path_alias", ["same", "hardlink"])
def test_pubmed_list_rejects_csv_exports_to_same_path(tmp_path: Path, capsys, path_alias: str):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    screening_path = tmp_path / "screening.csv"
    regular_csv_path = screening_path
    screening_path.write_text("keep existing file", encoding="utf-8")
    if path_alias == "hardlink":
        regular_csv_path = tmp_path / "regular.csv"
        regular_csv_path.hardlink_to(screening_path)
    before = screening_path.read_bytes()

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            "--export-csv",
            str(regular_csv_path),
            "--export-screening-csv",
            str(screening_path),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "导出路径不能相同" in captured.err
    assert screening_path.read_bytes() == before
    assert "已导出" not in captured.out


@pytest.mark.parametrize("empty_library", [True, False], ids=["empty-library", "no-filter-matches"])
def test_pubmed_list_exports_header_only_screening_csv_for_empty_results(
    tmp_path: Path, capsys, empty_library: bool
):
    database_path = tmp_path / "evidence.sqlite3"
    if empty_library:
        EvidenceLibrary(database_path)
        filters = []
    else:
        _create_library(database_path)
        filters = ["--query", "没有匹配的记录"]
    output_path = tmp_path / "empty" / "screening.csv"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            *filters,
            "--export-screening-csv",
            str(output_path),
        ]
    )

    raw = output_path.read_bytes()
    assert exit_code == 0
    assert raw.startswith(codecs.BOM_UTF8)
    assert _read_rows(raw.decode("utf-8-sig")) == []
    captured = capsys.readouterr()
    assert "仅含表头" in captured.out
    assert captured.err == ""


@pytest.mark.parametrize("target_kind", ["database", "symlink", "hardlink"])
def test_pubmed_list_rejects_screening_csv_over_database(
    tmp_path: Path, capsys, target_kind: str
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    before = database_path.read_bytes()
    output_path = database_path
    if target_kind == "symlink":
        output_path = tmp_path / "database-link.csv"
        output_path.symlink_to(database_path)
    elif target_kind == "hardlink":
        output_path = tmp_path / "database-link.csv"
        output_path.hardlink_to(database_path)

    exit_code = cli.main(
        ["pubmed", "--store", str(database_path), "list", "--export-screening-csv", str(output_path)]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "CSV" in captured.err and "文献库" in captured.err
    assert database_path.read_bytes() == before
    if target_kind == "symlink":
        assert output_path.is_symlink()


def test_pubmed_list_rejects_screening_csv_over_live_wal_sidecar(tmp_path: Path, capsys):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    writer = sqlite3.connect(database_path)
    try:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute(
            "INSERT INTO publications (record_id, title, authors) VALUES ('LOCAL:pending', '待处理文献', '[]')"
        )
        writer.commit()
        wal_path = Path(f"{database_path}-wal")
        assert wal_path.exists() and wal_path.stat().st_size > 32
        wal_before = wal_path.read_bytes()

        exit_code = cli.main(
            [
                "pubmed",
                "--store",
                str(database_path),
                "list",
                "--export-screening-csv",
                str(wal_path),
            ]
        )

        captured = capsys.readouterr()
        assert exit_code == 2
        assert "CSV" in captured.err and "文献库" in captured.err
        assert wal_path.read_bytes() == wal_before
        assert writer.execute(
            "SELECT title FROM publications WHERE record_id = 'LOCAL:pending'"
        ).fetchone() == ("待处理文献",)
    finally:
        writer.close()


@pytest.mark.parametrize("target_kind", ["blocked-parent", "directory", "permission"])
def test_pubmed_list_reports_screening_csv_write_failures(
    tmp_path: Path, capsys, monkeypatch, target_kind: str
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    output_path = tmp_path / "screening.csv"
    if target_kind == "blocked-parent":
        blocked_parent = tmp_path / "not-a-directory"
        blocked_parent.write_text("occupied", encoding="utf-8")
        output_path = blocked_parent / "screening.csv"
    elif target_kind == "directory":
        output_path.mkdir()
    else:
        original_write_text = Path.write_text

        def deny_screening_write(path: Path, *args, **kwargs):
            if path == output_path:
                raise PermissionError("denied")
            return original_write_text(path, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", deny_screening_write)

    exit_code = cli.main(
        ["pubmed", "--store", str(database_path), "list", "--export-screening-csv", str(output_path)]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "CSV 导出失败" in captured.err
    assert "输出路径" in captured.err
    assert "写入权限" in captured.err
    assert "Traceback" not in captured.err
    assert "已导出" not in captured.out


@pytest.mark.parametrize(
    ("first_identifier", "second_identifier", "expected_id"),
    [
        ("PMID- 61010\n", "PMID- 61010\n", "PMID:61010"),
        (
            "AID - 10.5555/Screening.2 [doi]\n",
            "AID - https://doi.org/10.5555/screening.2 [doi]\n",
            "DOI:10.5555/screening.2",
        ),
        ("", "", None),
    ],
    ids=["pmid", "normalized-doi", "local-id"],
)
def test_reimported_records_export_once_with_merged_search_sources(
    tmp_path: Path, first_identifier: str, second_identifier: str, expected_id: str | None
):
    database_path = tmp_path / "evidence.sqlite3"
    library = EvidenceLibrary(database_path)
    metadata = "TI  - 重复筛选研究\nAU  - 张伟\nDP  - 2021\n"
    first_records, first_issues = parse_nbib(first_identifier + metadata)
    second_records, second_issues = parse_nbib("\n\n" + second_identifier + metadata)
    assert first_issues == second_issues == []
    first_summary = library.import_records(
        first_records, skip_existing=True, source_name="第一次检索.nbib"
    )
    second_summary = library.import_records(
        second_records, skip_existing=True, source_name='第二次检索, "补充".nbib'
    )
    assert first_summary.inserted == 1
    assert second_summary.skipped == 1
    output_path = tmp_path / "deduplicated.csv"

    exit_code = cli.main(
        ["pubmed", "--store", str(database_path), "list", "--export-screening-csv", str(output_path)]
    )

    rows = _read_rows(output_path.read_text(encoding="utf-8-sig"))
    assert exit_code == 0
    assert len(rows) == 1
    assert rows[0]["文献 ID"] == (expected_id or first_records[0].record_id)
    assert "第一次检索.nbib" in rows[0]["检索来源"]
    assert '第二次检索, "补充".nbib' in rows[0]["检索来源"]
    assert "第 1 行" in rows[0]["检索来源"]
    assert "第 3 行" in rows[0]["检索来源"]
    assert rows[0]["是否纳入"] == rows[0]["排除理由"] == ""
    assert len(library.list_records()) == 1
