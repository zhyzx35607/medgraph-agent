"""Tests for filtered CSV exports from the local PubMed library."""

import csv
from pathlib import Path

from medgraph_agent import cli
from medgraph_agent.pubmed_nbib import EvidenceLibrary, Publication

_CSV_HEADER = "文献 ID,题名,作者,年份,期刊,PMID,DOI,摘要,来源记录\n"


def _create_library(database_path: Path) -> None:
    library = EvidenceLibrary(database_path)
    library.import_records(
        [
            Publication(
                title='青光眼研究, "真实世界"疗效分析',
                authors=["张伟", "王芳"],
                year=2021,
                journal="中华眼科杂志",
                pmid="60001",
                doi="10.9999/qingguangyan",
                abstract="评估手术疗效。",
                source_line=5,
                record_id="PMID:60001",
            ),
            Publication(
                title="青光眼旧研究",
                authors=["赵敏"],
                year=2020,
                journal="眼科旧刊",
                pmid="60002",
                source_line=12,
                record_id="PMID:60002",
            ),
            Publication(
                title="白内障新研究",
                authors=["李华"],
                year=2021,
                journal="中华眼科杂志",
                pmid="60003",
                source_line=20,
                record_id="PMID:60003",
            ),
        ],
        source_name="中文导入.nbib",
    )


def test_pubmed_list_cli_exports_filtered_unicode_csv(tmp_path: Path, capsys):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    output_path = tmp_path / "nested" / "filtered.csv"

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
            "2021",
            "--export-csv",
            str(output_path),
        ]
    )

    with output_path.open(encoding="utf-8-sig", newline="") as csv_file:
        reader = csv.DictReader(csv_file)
        assert reader.fieldnames == [
            "文献 ID",
            "题名",
            "作者",
            "年份",
            "期刊",
            "PMID",
            "DOI",
            "摘要",
            "来源记录",
        ]
        rows = list(reader)

    assert exit_code == 0
    assert len(rows) == 1
    assert rows[0] == {
        "文献 ID": "PMID:60001",
        "题名": '青光眼研究, "真实世界"疗效分析',
        "作者": "张伟；王芳",
        "年份": "2021",
        "期刊": "中华眼科杂志",
        "PMID": "60001",
        "DOI": "10.9999/qingguangyan",
        "摘要": "评估手术疗效。",
        "来源记录": "中文导入.nbib（第 5 行；记录 ID：PMID:60001）",
    }
    output = capsys.readouterr().out
    assert "已导出本地文献 CSV" in output
    assert "PMID:60002" not in output
    assert "PMID:60003" not in output


def test_pubmed_list_cli_exports_header_only_csv_when_filters_match_nothing(
    tmp_path: Path, capsys
):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    output_path = tmp_path / "empty.csv"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            "--query",
            "不存在的青光眼记录",
            "--export-csv",
            str(output_path),
        ]
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert output_path.read_text(encoding="utf-8-sig") == _CSV_HEADER
    assert "没有符合条件的本地文献。" in output
    assert "仅含表头的 CSV 空结果文件" in output


def test_pubmed_list_cli_reports_csv_write_failure_in_chinese(tmp_path: Path, capsys):
    database_path = tmp_path / "evidence.sqlite3"
    _create_library(database_path)
    not_a_directory = tmp_path / "not-a-directory"
    not_a_directory.write_text("占用目标目录路径", encoding="utf-8")
    output_path = not_a_directory / "filtered.csv"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "list",
            "--export-csv",
            str(output_path),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "CSV 导出失败，请检查输出路径和写入权限。" in captured.err
    assert not output_path.exists()
