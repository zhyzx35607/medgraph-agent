"""Smoke-test PubMed search, year filtering, and bibliography exports."""

from __future__ import annotations

import csv
import os
import re
import shlex
import subprocess
import sys
import tempfile
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERY = "Synthetic Bibliography Smoke"
COMPLETE_TITLE = "Synthetic Bibliography Smoke Complete Study"
SPARSE_TITLE = "Synthetic Bibliography Smoke Sparse Study"
OLDER_TITLE = "Synthetic Bibliography Smoke Older Study"
DISTRACTOR_TITLE = "Unrelated Synthetic Control Study"
COMPLETE_ID = "PMID:31415926"
SPARSE_ID = "PMID:27182818"
OLDER_ID = "PMID:16180339"
DISTRACTOR_ID = "PMID:14142135"
COMPLETE_DOI = "10.5555/bibliography-smoke.2024"
SCREENING_CSV_HEADER = (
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
)
NBIB = f"""PMID- 31415926
TI  - {COMPLETE_TITLE}
AU  - Alex Example
AU  - Blair Sample
DP  - 2024 Apr 12
JT  - Journal of Synthetic Medicine
AID - {COMPLETE_DOI} [doi]
AB  - Synthetic complete abstract for RIS export verification.

PMID- 27182818
TI  - {SPARSE_TITLE}
JT  - Journal of Synthetic Medicine

PMID- 16180339
TI  - {OLDER_TITLE}
AU  - Casey Example
DP  - 2021 Oct
JT  - Journal of Synthetic Medicine
AID - 10.5555/bibliography-smoke.2021 [doi]

PMID- 14142135
TI  - {DISTRACTOR_TITLE}
AU  - Drew Example
DP  - 2024 May
JT  - Journal of Unrelated Medicine
AID - 10.5555/unrelated-smoke.2024 [doi]
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(store: Path, *arguments: str) -> str:
    command = [
        sys.executable,
        "-m",
        "medgraph_agent.cli",
        "pubmed",
        "--store",
        str(store),
        *arguments,
    ]
    environment = os.environ.copy()
    python_paths = [str(ROOT), str(ROOT / "src")]
    if environment.get("PYTHONPATH"):
        python_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(python_paths)
    environment["MEDGRAPH_PUBMED_DB"] = str(store)

    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    _require(
        result.returncode == 0,
        f"CLI 命令失败：{shlex.join(command)}\n"
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    print(f"$ {shlex.join(command)}")
    if result.stdout.strip():
        print(result.stdout.strip())
    return result.stdout


def _listing_records(listing: str) -> dict[str, str]:
    records: dict[str, str] = {}
    for line in listing.splitlines():
        record_id, separator, details = line.partition(" | ")
        if not separator or not record_id.startswith("PMID:"):
            continue
        title, title_separator, _ = details.partition(" | ")
        if title_separator:
            records[record_id] = title
    return records


def _parse_bibtex(text: str) -> list[dict[str, str]]:
    """Read generated BibTeX entries and fields without using the renderer."""
    records: list[dict[str, str]] = []
    lines = text.splitlines()
    line_number = 0

    while line_number < len(lines):
        line = lines[line_number].strip()
        line_number += 1
        if not line:
            continue
        header = re.fullmatch(r"@([A-Za-z]+)\{([^,\s]+),", line)
        _require(header is not None, f"BibTeX 第 {line_number} 行条目开头无效：{line!r}")
        entry_type, citation_key = header.groups()
        record = {"entry_type": entry_type.casefold(), "citation_key": citation_key}

        while line_number < len(lines):
            field_line = lines[line_number].strip()
            line_number += 1
            if not field_line:
                continue
            if field_line == "}":
                break
            field = re.fullmatch(r"([A-Za-z][A-Za-z0-9_-]*)\s*=\s*\{(.*)\},?", field_line)
            _require(field is not None, f"BibTeX 第 {line_number} 行字段格式无效：{field_line!r}")
            name, value = field.groups()
            name = name.casefold()
            _require(name not in record, f"BibTeX 字段重复：{name}")
            record[name] = value
        else:
            raise AssertionError(f"BibTeX 条目 {citation_key} 缺少结束大括号")

        records.append(record)

    return records


def _parse_ris(text: str) -> list[dict[str, list[str]]]:
    """Read RIS tags independently of the exporter."""
    records: list[dict[str, list[str]]] = []
    for block in (block for block in text.strip().split("\n\n") if block):
        fields: dict[str, list[str]] = {}
        for line in block.splitlines():
            field = re.fullmatch(r"([A-Z0-9]{2})  -(?: (.*))?", line)
            _require(field is not None, f"RIS 行格式无效：{line!r}")
            tag, value = field.groups()
            fields.setdefault(tag, []).append(value or "")
        _require(fields.get("TY") == ["GEN"], "RIS 记录类型无效")
        _require(fields.get("ER") == [""], "RIS 记录缺少唯一结束标记")
        records.append(fields)
    return records


def _read_screening_csv(path: Path) -> list[dict[str, str]]:
    _require(path.is_file(), f"CLI 未生成文献筛选工作表：{path.name}")
    raw = path.read_bytes()
    _require(raw.startswith(b"\xef\xbb\xbf"), "文献筛选工作表缺少 UTF-8 BOM")
    text = raw.decode("utf-8-sig", errors="strict")
    _require("\ufffd" not in text, "文献筛选工作表包含 Unicode 替换字符")
    reader = csv.DictReader(StringIO(text, newline=""), strict=True)
    _require(reader.fieldnames == list(SCREENING_CSV_HEADER), f"文献筛选工作表列名不符：{reader.fieldnames!r}")
    rows = list(reader)
    _require(
        all(set(row) == set(SCREENING_CSV_HEADER) and all(value is not None for value in row.values()) for row in rows),
        "文献筛选工作表包含缺失或额外的 CSV 列",
    )
    return rows


def _write_screening_csv(path: Path, rows: list[dict[str, str]]) -> None:
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=SCREENING_CSV_HEADER, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    path.write_text("\ufeff" + output.getvalue(), encoding="utf-8")


def _read_export(path: Path, description: str) -> str:
    _require(path.is_file(), f"CLI 未生成{description}文件：{path.name}")
    text = path.read_text(encoding="utf-8")
    _require("\ufffd" not in text, f"{description}文件包含 Unicode 替换字符")
    return text


def _check_checklist(text: str, expected: dict[str, str]) -> None:
    rows = {
        columns[1]: columns
        for line in text.splitlines()
        if line.startswith("| PMID:") and (columns := [column.strip() for column in line.split("|")])[1]
    }
    _require(set(rows) == set(expected), f"核对清单文献 ID 不符：{set(rows)!r}")
    for record_id, title in expected.items():
        row = rows[record_id]
        _require(title in row[2], f"核对清单缺少题名：{record_id}")

    complete = rows[COMPLETE_ID]
    _require("Alex Example, Blair Sample" in complete[3], "核对清单作者字段错误")
    _require(complete[4] == "31415926", "核对清单 PMID 字段错误")
    _require(COMPLETE_DOI in complete[5], "核对清单 DOI 字段错误")
    _require(complete[6] == "2024", "核对清单年份字段错误")
    _require(complete[7] == "Journal of Synthetic Medicine", "核对清单期刊字段错误")

    if SPARSE_ID in expected:
        sparse = rows[SPARSE_ID]
        _require(sparse[3] == "未提供", "稀疏记录的作者缺失提示错误")
        _require(sparse[4] == "27182818", "稀疏记录 PMID 字段未保留")
        _require(sparse[5] == "未提供", "稀疏记录 DOI 缺失提示错误")
        _require(sparse[6] == "未提供", "稀疏记录年份缺失提示错误")
        _require(sparse[7] == "Journal of Synthetic Medicine", "稀疏记录期刊字段未保留")
        _require(sparse[8] == "DOI、年份", "核对清单缺失字段列表与空缺的 DOI/年份不符")


def _check_references_markdown(text: str, expected: dict[str, str]) -> None:
    citations = [line for line in text.splitlines() if line.startswith("- ")]
    _require(len(citations) == len(expected), "参考文献 Markdown 条目数与筛选结果不符")
    by_id = {
        record_id: line
        for line in citations
        for record_id in expected
        if f"Record ID: {record_id}." in line
    }
    _require(set(by_id) == set(expected), f"参考文献 Markdown 文献 ID 不符：{set(by_id)!r}")
    for record_id, title in expected.items():
        _require(title in by_id[record_id], f"参考文献 Markdown 缺少题名：{record_id}")

    complete = by_id[COMPLETE_ID]
    for field in (
        "Alex Example, Blair Sample.",
        "(2024).",
        "*Journal of Synthetic Medicine*.",
        "DOI: [",
        f"https://doi.org/{COMPLETE_DOI}",
        "PMID: 31415926.",
    ):
        _require(field in complete, f"参考文献 Markdown 完整记录缺少字段：{field}")

    if SPARSE_ID in expected:
        sparse = by_id[SPARSE_ID]
        for field in ("*Journal of Synthetic Medicine*.", "PMID: 27182818.", f"Record ID: {SPARSE_ID}."):
            _require(field in sparse, f"参考文献 Markdown 稀疏记录缺少可用字段：{field}")
        _require(
            "未提供" not in sparse and "None" not in sparse,
            "参考文献 Markdown 为稀疏记录生成了缺失字段占位",
        )
        _require("DOI:" not in sparse, "参考文献 Markdown 为稀疏记录生成了 DOI")
        _require(not re.search(r"\(\d{4}\)", sparse), "参考文献 Markdown 为稀疏记录生成了年份")
        _require(
            "Alex Example" not in sparse and "Blair Sample" not in sparse,
            "参考文献 Markdown 为稀疏记录生成了作者",
        )


def _check_bibtex(text: str, expected: dict[str, str]) -> None:
    entries = _parse_bibtex(text)
    _require(len(entries) == len(expected), "BibTeX 条目数与筛选结果不符")
    by_pmid = {entry.get("pmid", ""): entry for entry in entries}
    expected_pmids = {record_id.removeprefix("PMID:") for record_id in expected}
    _require(set(by_pmid) == expected_pmids, f"BibTeX PMID/文献 ID 不符：{set(by_pmid)!r}")
    for record_id, title in expected.items():
        entry = by_pmid[record_id.removeprefix("PMID:")]
        _require(entry.get("entry_type") == "article", f"BibTeX 条目类型错误：{record_id}")
        _require(entry.get("title") == title, f"BibTeX 题名错误：{record_id}")

    complete = by_pmid["31415926"]
    _require(complete.get("author") == "Alex Example and Blair Sample", "BibTeX 完整记录作者字段错误")
    _require(complete.get("year") == "2024", "BibTeX 完整记录年份字段错误")
    _require(complete.get("doi") == COMPLETE_DOI, "BibTeX 完整记录 DOI 字段错误")
    _require(complete.get("journal") == "Journal of Synthetic Medicine", "BibTeX 完整记录期刊字段错误")

    if OLDER_ID in expected:
        older = by_pmid[OLDER_ID.removeprefix("PMID:")]
        _require(older.get("author") == "Casey Example", "BibTeX 较早记录作者字段错误")
        _require(older.get("year") == "2021", "BibTeX 较早记录年份字段错误")
        _require(
            older.get("doi") == "10.5555/bibliography-smoke.2021",
            "BibTeX 较早记录 DOI 字段错误",
        )

    if "27182818" in by_pmid:
        sparse = by_pmid["27182818"]
        _require(sparse.get("journal") == "Journal of Synthetic Medicine", "BibTeX 稀疏记录期刊字段未保留")
        _require(
            not {"author", "year", "doi"}.intersection(sparse),
            f"BibTeX 稀疏记录不应生成缺失字段：{sparse}",
        )
        _require(
            not any(value in sparse.values() for value in ("未提供", "None", "null")),
            "BibTeX 为稀疏记录生成了缺失字段占位",
        )


def _check_ris(text: str, expected_ids: list[str]) -> None:
    records = _parse_ris(text)
    _require(len(records) == len(expected_ids), "RIS 记录数与关键词筛选结果数不符")
    records_by_id = {record.get("ID", [""])[0]: record for record in records}
    _require(
        [record.get("ID", [""])[0] for record in records]
        == expected_ids,
        "RIS 文献 ID 或筛选结果顺序不符",
    )

    complete = records_by_id[COMPLETE_ID]
    sparse = records_by_id[SPARSE_ID]
    _require(
        complete
        == {
            "TY": ["GEN"],
            "ID": [COMPLETE_ID],
            "AN": ["31415926"],
            "AU": ["Alex Example", "Blair Sample"],
            "TI": [COMPLETE_TITLE],
            "JO": ["Journal of Synthetic Medicine"],
            "PY": ["2024"],
            "DO": [COMPLETE_DOI],
            "AB": ["Synthetic complete abstract for RIS export verification."],
            "UR": ["https://pubmed.ncbi.nlm.nih.gov/31415926/"],
            "ER": [""],
        },
        f"RIS 完整记录未保留正确书目字段：{complete!r}",
    )
    _require(
        sparse
        == {
            "TY": ["GEN"],
            "ID": [SPARSE_ID],
            "AN": ["27182818"],
            "TI": [SPARSE_TITLE],
            "JO": ["Journal of Synthetic Medicine"],
            "UR": ["https://pubmed.ncbi.nlm.nih.gov/27182818/"],
            "ER": [""],
        },
        f"RIS 稀疏记录未保留可用字段或生成了缺失字段：{sparse!r}",
    )
    older = records_by_id[OLDER_ID]
    _require(
        older
        == {
            "TY": ["GEN"],
            "ID": [OLDER_ID],
            "AN": ["16180339"],
            "AU": ["Casey Example"],
            "TI": [OLDER_TITLE],
            "JO": ["Journal of Synthetic Medicine"],
            "PY": ["2021"],
            "DO": ["10.5555/bibliography-smoke.2021"],
            "UR": ["https://pubmed.ncbi.nlm.nih.gov/16180339/"],
            "ER": [""],
        },
        f"RIS 第三条记录未保留正确书目字段：{older!r}",
    )


def _check_reviewed_ris(text: str, expected: dict[str, str]) -> None:
    records = _parse_ris(text)
    record_ids = [record.get("ID", [""])[0] for record in records]
    _require(record_ids == list(expected), f"已筛选 RIS 文献 ID 或顺序错误：{record_ids!r}")
    _require(len(records) == 2, f"已筛选 RIS 应包含两条记录，实际为 {len(records)} 条")
    for record, (record_id, title) in zip(records, expected.items(), strict=True):
        _require(record.get("TI") == [title], f"已筛选 RIS 题名错误：{record_id}")
    complete = records[0]
    _require(complete.get("AU") == ["Alex Example", "Blair Sample"], "已筛选 RIS 完整记录作者字段错误")
    _require(complete.get("PY") == ["2024"], "已筛选 RIS 完整记录年份字段错误")
    _require(complete.get("DO") == [COMPLETE_DOI], "已筛选 RIS 完整记录 DOI 字段错误")
    older = records[1]
    _require(older.get("AU") == ["Casey Example"], "已筛选 RIS 较早记录作者字段错误")
    _require(older.get("PY") == ["2021"], "已筛选 RIS 较早记录年份字段错误")
    _require(
        older.get("DO") == ["10.5555/bibliography-smoke.2021"],
        "已筛选 RIS 较早记录 DOI 字段错误",
    )
    _require(SPARSE_ID not in record_ids, "已排除的稀疏文献仍出现在 RIS 导出中")
    _require(DISTRACTOR_ID not in record_ids, "查询范围外的文献出现在 RIS 导出中")


def _report_screening_rows(rows: list[dict[str, str]], path: Path) -> None:
    print(f"输入筛选记录：{path}")
    for row in rows:
        print(
            "  "
            f"{row['文献 ID']} | 是否纳入={row['是否纳入'] or '空白'} | "
            f"题名={row['题名']} | 作者={row['作者']} | 年份={row['年份']} | DOI={row['DOI']}"
        )


def _report_reviewed_exports(bibtex_path: Path, ris_path: Path) -> None:
    bibtex_records = _parse_bibtex(_read_export(bibtex_path, "已筛选 BibTeX"))
    print(f"解析结果：{bibtex_path}")
    for entry in bibtex_records:
        print(
            "  "
            f"PMID:{entry['pmid']} | 题名={entry['title']} | 作者={entry['author']} | "
            f"年份={entry['year']} | DOI={entry['doi']}"
        )

    ris_records = _parse_ris(_read_export(ris_path, "已筛选 RIS"))
    print(f"解析结果：{ris_path}")
    for record in ris_records:
        print(
            "  "
            f"{record['ID'][0]} | 题名={record['TI'][0]} | "
            f"作者={'、'.join(record['AU'])} | 年份={record['PY'][0]} | DOI={record['DO'][0]}"
        )


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-bibliography-smoke-") as temporary:
            directory = Path(temporary)
            store = directory / "evidence.sqlite3"
            input_path = directory / "synthetic.nbib"
            checklist_path = directory / "query-checklist.md"
            references_path = directory / "query-references.md"
            bibtex_path = directory / "query.bib"
            ris_path = directory / "query.ris"
            screening_path = directory / "screening.csv"
            reviewed_screening_path = directory / "reviewed-screening.csv"
            reviewed_bibtex_path = directory / "reviewed-selected.bib"
            reviewed_ris_path = directory / "reviewed-selected.ris"
            input_path.write_text(NBIB, encoding="utf-8")

            imported = _run_cli(store, "import-nbib", str(input_path))
            _require("新增 4 条" in imported, "未通过真实 CLI 导入四条合成文献")
            _require(
                all(
                    title in imported
                    for title in (COMPLETE_TITLE, SPARSE_TITLE, OLDER_TITLE, DISTRACTOR_TITLE)
                ),
                "NBIB 导入预览缺少合成题名",
            )

            query_listing = _run_cli(
                store,
                "list",
                "--query",
                QUERY,
                "--export-markdown",
                str(checklist_path),
                "--export-references-markdown",
                str(references_path),
                "--export-bibtex",
                str(bibtex_path),
                "--export-screening-csv",
                str(screening_path),
                "--export-ris",
                str(ris_path),
            )
            query_expected = {
                COMPLETE_ID: COMPLETE_TITLE,
                SPARSE_ID: SPARSE_TITLE,
                OLDER_ID: OLDER_TITLE,
            }
            query_records = _listing_records(query_listing)
            _require(query_records == query_expected, f"关键词筛选记录不符：{query_records!r}")
            _require(DISTRACTOR_ID not in query_records, "关键词筛选包含无关文献")
            _check_checklist(_read_export(checklist_path, "Markdown 核对清单"), query_expected)
            _check_references_markdown(_read_export(references_path, "参考文献 Markdown"), query_expected)
            _check_bibtex(_read_export(bibtex_path, "BibTeX"), query_expected)
            _check_ris(_read_export(ris_path, "RIS"), list(query_records))
            print(f"核对：{ris_path.name} — 关键词筛选顺序及完整、稀疏 RIS 书目字段")

            screening_rows = _read_screening_csv(screening_path)
            screening_ids = [row["文献 ID"] for row in screening_rows]
            _require(screening_ids == list(query_records), f"筛选 CSV 文献 ID 或顺序错误：{screening_ids!r}")
            _require(
                all(not row["是否纳入"] and not row["排除理由"] for row in screening_rows),
                "原始筛选工作表应保留空白的人工决策列",
            )
            decisions = {
                COMPLETE_ID: ("是", ""),
                SPARSE_ID: ("否", "合成排除理由"),
                OLDER_ID: ("是", ""),
            }
            reviewed_rows = []
            for row in screening_rows:
                reviewed_row = row.copy()
                reviewed_row["是否纳入"], reviewed_row["排除理由"] = decisions[reviewed_row["文献 ID"]]
                reviewed_rows.append(reviewed_row)
            _write_screening_csv(reviewed_screening_path, reviewed_rows)
            reviewed_rows = _read_screening_csv(reviewed_screening_path)
            _require(
                [row["文献 ID"] for row in reviewed_rows] == screening_ids,
                "已填写筛选工作表未保留原始文献顺序",
            )
            _require(
                all(
                    all(row[field] == original[field] for field in SCREENING_CSV_HEADER if field not in ("是否纳入", "排除理由"))
                    for row, original in zip(reviewed_rows, screening_rows, strict=True)
                ),
                "已填写筛选工作表意外修改了书目字段",
            )
            selected_ids = [row["文献 ID"] for row in reviewed_rows if row["是否纳入"] == "是"]
            _require(
                selected_ids == [COMPLETE_ID, OLDER_ID],
                f"筛选 CSV 的纳入决定不符：{selected_ids!r}",
            )
            _report_screening_rows(reviewed_rows, reviewed_screening_path)
            _run_cli(
                store,
                "export-screening",
                str(reviewed_screening_path),
                "--format",
                "bibtex",
                "--output",
                str(reviewed_bibtex_path),
            )
            _check_bibtex(
                _read_export(reviewed_bibtex_path, "已筛选 BibTeX"),
                {
                    COMPLETE_ID: COMPLETE_TITLE,
                    OLDER_ID: OLDER_TITLE,
                },
            )
            _run_cli(
                store,
                "export-screening",
                str(reviewed_screening_path),
                "--format",
                "ris",
                "--output",
                str(reviewed_ris_path),
            )
            _check_reviewed_ris(_read_export(reviewed_ris_path, "已筛选 RIS"), {
                COMPLETE_ID: COMPLETE_TITLE,
                OLDER_ID: OLDER_TITLE,
            })
            _require(
                all(not row["是否纳入"] and not row["排除理由"] for row in _read_screening_csv(screening_path)),
                "处理已填写副本时不应修改原始筛选工作表",
            )
            _report_reviewed_exports(reviewed_bibtex_path, reviewed_ris_path)
            print(
                f"核对：{reviewed_bibtex_path.name} 与 {reviewed_ris_path.name} — "
                "人工决策驱动的 BibTeX/RIS 选择、顺序和书目字段"
            )

            year_checklist_path = directory / "year-checklist.md"
            year_references_path = directory / "year-references.md"
            year_bibtex_path = directory / "year.bib"
            year_listing = _run_cli(
                store,
                "list",
                "--query",
                QUERY,
                "--year-from",
                "2024",
                "--year-to",
                "2024",
                "--export-markdown",
                str(year_checklist_path),
                "--export-references-markdown",
                str(year_references_path),
                "--export-bibtex",
                str(year_bibtex_path),
            )
            year_expected = {COMPLETE_ID: COMPLETE_TITLE}
            year_records = _listing_records(year_listing)
            _require(year_records == year_expected, f"年份与关键词筛选记录不符：{year_records!r}")
            _check_checklist(_read_export(year_checklist_path, "年份筛选 Markdown 核对清单"), year_expected)
            _check_references_markdown(
                _read_export(year_references_path, "年份筛选参考文献 Markdown"), year_expected
            )
            _check_bibtex(_read_export(year_bibtex_path, "年份筛选 BibTeX"), year_expected)

            empty_bibtex_path = directory / "empty-filtered.bib"
            empty_ris_path = directory / "empty-filtered.ris"
            empty_listing = _run_cli(
                store,
                "list",
                "--query",
                "No Matching Bibliography Record",
                "--export-bibtex",
                str(empty_bibtex_path),
                "--export-ris",
                str(empty_ris_path),
            )
            _require(not _listing_records(empty_listing), "空筛选不应列出文献")
            _require(empty_bibtex_path.is_file(), "空筛选未生成 BibTeX 文件")
            empty_text = empty_bibtex_path.read_text(encoding="utf-8")
            _require(empty_text.strip(), "空筛选导出文件应包含可读注释")
            _require("\ufffd" not in empty_text, "空筛选文件包含 Unicode 替换字符")
            _require(
                all(line.lstrip().startswith("%") for line in empty_text.splitlines() if line.strip()),
                "空筛选导出文件应仅包含 BibTeX 注释",
            )
            _require("@article" not in empty_text.casefold(), "空筛选不应生成 BibTeX 条目")
            _require(
                "没有匹配记录" in empty_listing and "空结果" in empty_listing,
                "空筛选未显示明确的中文空结果提示",
            )
            _require(empty_ris_path.is_file(), "空筛选未生成 RIS 文件")
            _require(
                empty_ris_path.read_text(encoding="utf-8") == "",
                "空筛选 RIS 文件不应生成虚构记录",
            )
            _require(
                "已生成 RIS 空结果文件" in empty_listing,
                "空筛选未显示明确的 RIS 空结果提示",
            )
            print(f"核对：{empty_bibtex_path.name} 与 {empty_ris_path.name} — 空结果提示且无 RIS 条目")
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"书目导出冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "书目冒烟验证通过：真实 CLI 检索、年份与空结果筛选及核对清单/"
        "参考文献 Markdown/BibTeX/RIS 导出，并按已填写筛选 CSV 选择 RIS 记录。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
