"""Tests for local PubMed comparison output and Markdown exports."""

import re
from pathlib import Path

import pytest

from medgraph_agent import cli
from medgraph_agent.evidence_table.core import to_publication_comparison_markdown
from medgraph_agent.pubmed_nbib import EvidenceLibrary, Publication, parse_nbib

STUDY_FIELDS = ("研究类型", "研究对象", "样本量", "主要结局")
UNEXTRACTED = "未提取（本地记录无结构化字段）"


def _comparison_rows(markdown: str) -> dict[str, list[str]]:
    rows = {}
    for line in markdown.splitlines():
        if not line.startswith("| ") or line.startswith("| ---"):
            continue
        cells = [
            re.sub(r"\\([\\|`*_{}\[\]()#+\-.!>])", r"\1", cell.strip())
            for cell in re.split(r"(?<!\\)\|", line[1:-1])
        ]
        rows[cells[0]] = cells[1:]
    return rows


def _create_library(database_path: Path, nbib_path: Path) -> tuple[EvidenceLibrary, int, int]:
    nbib_text = (
        "PMID- 51001\n"
        "TI  - Glaucoma randomized trial\n"
        "AB  - Methods: This randomized controlled trial enrolled 120 adults with glaucoma.\n"
        "      Participants received Drug X compared with placebo.\n"
        "      Primary outcome was intraocular pressure at 12 weeks.\n"
        "      Results: Drug X reduced intraocular pressure compared with placebo.\n"
        "DP  - 2022\n"
        "JT  - Journal Alpha\n"
        "AID - 10.1234/glaucoma-trial [doi]\n"
        "\n"
        "TI  - Glaucoma sparse study\n"
        "DP  - 2023\n"
    )
    nbib_path.write_text(nbib_text, encoding="utf-8")
    publications, issues = parse_nbib(nbib_text)
    assert issues == []
    library = EvidenceLibrary(database_path)
    library.import_records(publications, source_name=nbib_path.name)
    lines = nbib_text.splitlines()
    return library, lines.index("PMID- 51001") + 1, lines.index("TI  - Glaucoma sparse study") + 1


def test_pubmed_compare_cli_filters_and_exports_study_comparison_markdown(
    tmp_path: Path, capsys
):
    database_path = tmp_path / "evidence.sqlite3"
    nbib_path = tmp_path / "glaucoma-studies.nbib"
    library, complete_source_line, sparse_source_line = _create_library(database_path, nbib_path)
    sparse_record_id = next(
        publication.record_id
        for publication in library.list_records()
        if publication.title == "Glaucoma sparse study"
    )
    output_path = tmp_path / "nested" / "study-comparison.md"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "compare",
            "--query",
            "glaucoma",
            "--year-from",
            "2022",
            "--year-to",
            "2023",
            "--export-markdown",
            str(output_path),
        ]
    )
    captured = capsys.readouterr()
    markdown = output_path.read_text(encoding="utf-8")

    assert exit_code == 0
    assert captured.err == ""
    assert captured.out == markdown + f"已导出文献对照 Markdown：{output_path}\n"
    assert "文献并列比较表" in markdown
    rows = _comparison_rows(markdown)
    assert set(rows["字段"]) == {"文献 ID：PMID:51001", f"文献 ID：{sparse_record_id}"}
    complete_column = rows["字段"].index("文献 ID：PMID:51001")
    sparse_column = rows["字段"].index(f"文献 ID：{sparse_record_id}")
    assert rows["标题"][complete_column] == "Glaucoma randomized trial"
    assert rows["摘要"][complete_column] == (
        "Methods: This randomized controlled trial enrolled 120 adults with glaucoma.<br>"
        "Participants received Drug X compared with placebo.<br>"
        "Primary outcome was intraocular pressure at 12 weeks.<br>"
        "Results: Drug X reduced intraocular pressure compared with placebo."
    )
    assert rows["期刊"][complete_column] == "Journal Alpha"
    assert rows["年份"][complete_column] == "2022"
    assert rows["PMID"][complete_column] == "51001"
    assert rows["DOI"][complete_column] == "10.1234/glaucoma-trial"
    assert rows["来源出处"][complete_column] == (
        f"source_name：glaucoma-studies.nbib；source_line：{complete_source_line}"
    )
    assert rows["来源出处"][sparse_column] == (
        f"source_name：glaucoma-studies.nbib；source_line：{sparse_source_line}"
    )
    assert rows["标题"][sparse_column] == "Glaucoma sparse study"
    assert rows["摘要"][sparse_column] == "未提供摘要"
    assert rows["年份"][sparse_column] == "2023"
    assert rows["PMID"][sparse_column] == "未提供 PMID"
    assert rows["DOI"][sparse_column] == "未提供 DOI"
    assert "未提供" in rows["原文链接"][sparse_column]
    assert "https://" not in rows["原文链接"][sparse_column]
    for field in STUDY_FIELDS:
        assert rows[field] == [UNEXTRACTED, UNEXTRACTED]
    for field in ("摘要", "期刊", "PMID", "DOI", *STUDY_FIELDS):
        assert field in rows["缺失提示"][sparse_column]


def test_pubmed_compare_cli_differences_only_filters_rows_and_exports(
    tmp_path: Path, capsys
):
    database_path = tmp_path / "evidence.sqlite3"
    nbib_path = tmp_path / "glaucoma-studies.nbib"
    library, _, _ = _create_library(database_path, nbib_path)
    sparse_record_id = next(
        publication.record_id
        for publication in library.list_records()
        if publication.title == "Glaucoma sparse study"
    )
    output_path = tmp_path / "differences.md"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "compare",
            "--select",
            "PMID:51001",
            "--select",
            sparse_record_id,
            "--differences-only",
            "--export-markdown",
            str(output_path),
        ]
    )
    captured = capsys.readouterr()
    markdown = output_path.read_text(encoding="utf-8")
    rows = _comparison_rows(markdown)

    assert exit_code == 0
    assert captured.err == ""
    assert captured.out == markdown + f"已导出文献对照 Markdown：{output_path}\n"
    assert "仅省略所有所选文献均已提供且内容相同的字段" in markdown
    assert set(rows["字段"]) == {"文献 ID：PMID:51001", f"文献 ID：{sparse_record_id}"}
    assert {"标题", "摘要", "期刊", "年份", "PMID", "DOI", "来源出处", "原文链接"} <= set(rows)
    assert set(STUDY_FIELDS) <= set(rows)
    assert all(rows[field] == [UNEXTRACTED, UNEXTRACTED] for field in STUDY_FIELDS)
    assert rows["DOI"][1] == "未提供 DOI"


def test_comparison_differences_only_reports_when_all_displayed_fields_match():
    markdown = to_publication_comparison_markdown(
        [
            Publication(title="Same study", record_id="local:one"),
            Publication(title="Same study", record_id="local:two"),
        ],
        differences_only=True,
    )

    assert "已有字段未发现差异，不代表研究结论相同。" in markdown
    assert "| 标题 |" not in markdown


def test_pubmed_compare_selected_studies_preserve_abstracts_and_do_not_infer_fields(
    tmp_path: Path, capsys
):
    database_path = tmp_path / "evidence.sqlite3"
    nbib_path = tmp_path / "three-studies.nbib"
    nbib_text = (
        "PMID- 61001\n"
        "TI  - Randomized glaucoma study\n"
        "AB  - Study design: randomized controlled trial. We enrolled 120 adults with glaucoma.\n"
        "      Intervention: participants received Drug X daily. Drug X was compared with placebo.\n"
        "      Results: the primary outcome was blood pressure at 12 weeks.\n"
        "DP  - 2021\n"
        "JT  - Journal of Randomized Studies\n"
        "AID - 10.1234/randomized-glaucoma [doi]\n"
        "\n"
        "PMID- 61002\n"
        "TI  - Prospective glaucoma cohort\n"
        "AB  - Design: prospective cohort study. Adults with glaucoma were followed for one year.\n"
        "      Results: disease progression was lower among participants receiving Drug Y.\n"
        "DP  - 2022\n"
        "JT  - Journal of Cohort Studies\n"
        "AID - 10.1234/glaucoma-cohort [doi]\n"
        "\n"
        "PMID- 61003\n"
        "TI  - Glaucoma record without an abstract\n"
        "DP  - 2023\n"
    )
    nbib_path.write_text(nbib_text, encoding="utf-8")
    publications, issues = parse_nbib(nbib_text)
    assert issues == []
    library = EvidenceLibrary(database_path)
    library.import_records(publications, source_name=nbib_path.name)
    source_lines = {
        record_id: nbib_text.splitlines().index(f"PMID- {record_id.removeprefix('PMID:')}") + 1
        for record_id in ("PMID:61001", "PMID:61002", "PMID:61003")
    }
    output_path = tmp_path / "selected-studies.md"

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "compare",
            "--select",
            "PMID:61003",
            "--select",
            "PMID:61002",
            "--select",
            "PMID:61001",
            "--export-markdown",
            str(output_path),
        ]
    )
    captured = capsys.readouterr()
    markdown = output_path.read_text(encoding="utf-8")
    terminal_table = captured.out.split("已导出文献对照 Markdown：", maxsplit=1)[0]

    assert exit_code == 0
    assert captured.err == ""
    assert terminal_table == markdown
    rows = _comparison_rows(markdown)
    selected_ids = ["PMID:61003", "PMID:61002", "PMID:61001"]
    assert rows["字段"] == [f"文献 ID：{record_id}" for record_id in selected_ids]
    assert tuple(rows)[1:7] == ("标题", "摘要", "期刊", "年份", "PMID", "DOI")
    assert rows["标题"] == [
        "Glaucoma record without an abstract",
        "Prospective glaucoma cohort",
        "Randomized glaucoma study",
    ]
    assert rows["摘要"] == [
        "未提供摘要",
        (
            "Design: prospective cohort study. Adults with glaucoma were followed for one year.<br>"
            "Results: disease progression was lower among participants receiving Drug Y."
        ),
        (
            "Study design: randomized controlled trial. We enrolled 120 adults with glaucoma.<br>"
            "Intervention: participants received Drug X daily. Drug X was compared with placebo.<br>"
            "Results: the primary outcome was blood pressure at 12 weeks."
        ),
    ]
    assert rows["期刊"] == [
        "未提供期刊",
        "Journal of Cohort Studies",
        "Journal of Randomized Studies",
    ]
    assert rows["年份"] == ["2023", "2022", "2021"]
    assert rows["PMID"] == ["61003", "61002", "61001"]
    assert rows["DOI"] == [
        "未提供 DOI",
        "10.1234/glaucoma-cohort",
        "10.1234/randomized-glaucoma",
    ]
    for column, record_id in enumerate(selected_ids):
        assert rows["原文链接"][column] == (
            "[原文链接（PubMed）]"
            f"(https://pubmed.ncbi.nlm.nih.gov/{record_id.removeprefix('PMID:')}/)"
        )
        assert rows["来源出处"][column] == (
            f"source_name：three-studies.nbib；source_line：{source_lines[record_id]}"
        )
        for field in STUDY_FIELDS:
            assert field in rows["缺失提示"][column]
    for field in STUDY_FIELDS:
        assert rows[field] == [UNEXTRACTED] * 3
    for field in ("摘要", "期刊", "DOI"):
        assert field in rows["缺失提示"][0]

    exit_code = cli.main(
        [
            "pubmed",
            "--store",
            str(database_path),
            "compare",
            "--select",
            "PMID:99999",
            "--select",
            "PMID:61001",
        ]
    )
    captured = capsys.readouterr()

    assert exit_code == 2
    assert captured.out == ""
    assert "找不到所选文献 ID：PMID:99999" in captured.err


@pytest.mark.parametrize("selection_mode", ["selected", "filtered"])
@pytest.mark.parametrize(
    ("selection_count", "expected_error"),
    [
        (1, "至少需要选择两篇不同的文献进行对照"),
        (2, None),
        (5, None),
        (6, "最多只能选择五篇不同的文献进行对照"),
    ],
)
def test_pubmed_compare_cli_enforces_two_to_five_distinct_records(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    selection_mode: str,
    selection_count: int,
    expected_error: str | None,
):
    database_path = tmp_path / "evidence.sqlite3"
    nbib_text = "\n\n".join(
        f"PMID- {62000 + index}\n"
        f"TI  - {'Boundary' if index <= selection_count else 'Other'} study {index}\n"
        "AB  - A locally stored synthetic abstract.\n"
        for index in range(1, 7)
    )
    publications, issues = parse_nbib(nbib_text)
    assert issues == []
    library = EvidenceLibrary(database_path)
    library.import_records(publications, source_name="limits.nbib")
    selected_ids = [f"PMID:{62000 + index}" for index in range(selection_count, 0, -1)]
    arguments = ["pubmed", "--store", str(database_path), "compare"]
    if selection_mode == "selected":
        for record_id in [*selected_ids, selected_ids[0]]:
            arguments.extend(["--select", record_id])
    else:
        arguments.extend(["--query", "Boundary"])
    output_path = tmp_path / "comparison.md"
    arguments.extend(["--export-markdown", str(output_path)])

    exit_code = cli.main(arguments)
    captured = capsys.readouterr()

    if expected_error is not None:
        assert exit_code == 2
        assert captured.out == ""
        assert expected_error in captured.err
        assert not output_path.exists()
    else:
        assert exit_code == 0
        assert captured.err == ""
        markdown = output_path.read_text(encoding="utf-8")
        assert captured.out == markdown + f"已导出文献对照 Markdown：{output_path}\n"
        columns = _comparison_rows(markdown)["字段"]
        assert len(columns) == selection_count
        assert set(columns) == {f"文献 ID：{record_id}" for record_id in selected_ids}
        if selection_mode == "selected":
            assert columns == [f"文献 ID：{record_id}" for record_id in selected_ids]
