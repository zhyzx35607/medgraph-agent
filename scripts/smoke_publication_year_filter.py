"""Smoke-test PubMed publication-year filtering and ordering through the CLI."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

NBIB = """PMID- 90000001
TI  - Before Lower Year
AU  - Synthetic Author
DP  - 2019 Jan
JT  - Synthetic Journal
AID - 10.5555/pubyear.2019 [doi]

PMID- 90000002
TI  - Lower Boundary Year
AU  - Synthetic Author
DP  - 2020 Feb
JT  - Synthetic Journal
AID - 10.5555/pubyear.2020 [doi]

PMID- 90000003
TI  - Interior Year Two
AU  - Synthetic Author
DP  - 2022 Mar
JT  - Synthetic Journal
AID - 10.5555/pubyear.2022 [doi]

PMID- 90000004
TI  - Interior Year Three
AU  - Synthetic Author
DP  - 2023 Apr
JT  - Synthetic Journal
AID - 10.5555/pubyear.2023 [doi]

PMID- 90000005
TI  - Upper Boundary Year
AU  - Synthetic Author
DP  - 2024 May
JT  - Synthetic Journal
AID - 10.5555/pubyear.2024 [doi]

PMID- 90000006
TI  - After Upper Year
AU  - Synthetic Author
DP  - 2025 Jun
JT  - Synthetic Journal
AID - 10.5555/pubyear.2025 [doi]

PMID- 90000007
TI  - Missing Publication Date
AU  - Synthetic Author
JT  - Synthetic Journal
AID - 10.5555/pubyear.missing [doi]

PMID- 90000008
TI  - Unparseable Publication Date
AU  - Synthetic Author
DP  - Date Unknown
JT  - Synthetic Journal
AID - 10.5555/pubyear.unparseable [doi]
"""

EXPECTED = {
    "Before Lower Year": ("PMID:90000001", "2019", "90000001", "10.5555/pubyear.2019"),
    "Lower Boundary Year": ("PMID:90000002", "2020", "90000002", "10.5555/pubyear.2020"),
    "Interior Year Two": ("PMID:90000003", "2022", "90000003", "10.5555/pubyear.2022"),
    "Interior Year Three": ("PMID:90000004", "2023", "90000004", "10.5555/pubyear.2023"),
    "Upper Boundary Year": ("PMID:90000005", "2024", "90000005", "10.5555/pubyear.2024"),
    "After Upper Year": ("PMID:90000006", "2025", "90000006", "10.5555/pubyear.2025"),
    "Missing Publication Date": ("PMID:90000007", "未提供", "90000007", "10.5555/pubyear.missing"),
    "Unparseable Publication Date": (
        "PMID:90000008",
        "未提供",
        "90000008",
        "10.5555/pubyear.unparseable",
    ),
}

LIST_ROW = re.compile(
    r"^(?P<record_id>[^ ]+) \| (?P<title>.+?) \| 作者：.* \| 年份：(?P<year>[^ ]+) "
    r"\| PMID：(?P<pmid>[^ ]+) \| DOI：(?P<doi>[^ ]+) \| 阅读状态："
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(store: Path, *arguments: str) -> tuple[str, str]:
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
    environment["PYTHONHASHSEED"] = "0"
    environment["MEDGRAPH_PUBMED_DB"] = str(store)

    print(f"\n$ {shlex.join(command)}", flush=True)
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
    print(f"[exit {result.returncode}]", flush=True)
    print("[stdout]", flush=True)
    print(result.stdout.rstrip() or "<empty>", flush=True)
    print("[stderr]", flush=True)
    print(result.stderr.rstrip() or "<empty>", flush=True)
    _require(
        result.returncode == 0,
        f"CLI 命令失败（退出码 {result.returncode}）："
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout, result.stderr


def _rows(stdout: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for line in stdout.splitlines():
        match = LIST_ROW.match(line)
        if match:
            rows.append(match.groupdict())
    return rows


def _assert_row_fields(rows: list[dict[str, str]], label: str) -> None:
    for row in rows:
        expected_record_id, expected_year, expected_pmid, expected_doi = EXPECTED[row["title"]]
        _require(row["record_id"] == expected_record_id, f"{label}记录 ID 显示错误：{row}")
        _require(row["year"] == expected_year, f"{label}年份显示错误：{row}")
        _require(row["pmid"] == expected_pmid, f"{label}PMID 显示错误：{row}")
        _require(row["doi"] == expected_doi, f"{label}DOI 显示错误：{row}")


def _assert_rows(stdout: str, expected_titles: list[str], label: str) -> list[dict[str, str]]:
    rows = _rows(stdout)
    actual_titles = [row["title"] for row in rows]
    _require(actual_titles == expected_titles, f"{label}结果/顺序不符：{actual_titles}")
    _assert_row_fields(rows, label)
    return rows


def _assert_undated_last(
    stdout: str,
    expected_dated_titles: list[str],
    label: str,
) -> list[dict[str, str]]:
    rows = _rows(stdout)
    titles = [row["title"] for row in rows]
    _require(
        titles[:-2] == expected_dated_titles,
        f"{label}已知年份顺序不符：{titles[:-2]}",
    )
    _require(
        set(titles[-2:]) == {"Missing Publication Date", "Unparseable Publication Date"},
        f"{label}未将两条无年份记录都排在末尾：{titles}",
    )
    _assert_row_fields(rows, label)
    return rows


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-publication-year-") as temporary:
            temporary_path = Path(temporary)
            store = temporary_path / "evidence.sqlite3"
            input_path = temporary_path / "publication-years.nbib"
            references_path = temporary_path / "references.md"
            input_path.write_text(NBIB, encoding="utf-8")

            imported, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("导入完成：新增 8 条" in imported, "NBIB fixture 未完整导入")

            inclusive, _ = _run_cli(
                store,
                "list",
                "--year-from",
                "2020",
                "--year-to",
                "2024",
                "--sort-by-publication-year",
                "asc",
            )
            ranged_rows = _assert_rows(
                inclusive,
                [
                    "Lower Boundary Year",
                    "Interior Year Two",
                    "Interior Year Three",
                    "Upper Boundary Year",
                ],
                "含首尾年份的范围筛选",
            )
            _require(
                [row["year"] for row in ranged_rows] == ["2020", "2022", "2023", "2024"],
                "年份范围未包含 2020 和 2024 两个边界年份",
            )

            ascending, _ = _run_cli(
                store,
                "list",
                "--sort-by-publication-year",
                "asc",
            )
            ascending_rows = _assert_undated_last(
                ascending,
                [
                    "Before Lower Year",
                    "Lower Boundary Year",
                    "Interior Year Two",
                    "Interior Year Three",
                    "Upper Boundary Year",
                    "After Upper Year",
                ],
                "发表年份升序",
            )
            _require(
                [row["year"] for row in ascending_rows[-2:]] == ["未提供", "未提供"],
                "缺失或无法解析的发表年份没有排在升序结果末尾",
            )

            descending, _ = _run_cli(
                store,
                "list",
                "--sort-by-publication-year",
                "desc",
            )
            descending_rows = _assert_undated_last(
                descending,
                [
                    "After Upper Year",
                    "Upper Boundary Year",
                    "Interior Year Three",
                    "Interior Year Two",
                    "Lower Boundary Year",
                    "Before Lower Year",
                ],
                "发表年份降序",
            )
            _require(
                [row["year"] for row in descending_rows[-2:]] == ["未提供", "未提供"],
                "缺失或无法解析的发表年份没有排在降序结果末尾",
            )

            no_match, _ = _run_cli(
                store,
                "list",
                "--year-from",
                "2030",
                "--sort-by-publication-year",
                "asc",
            )
            _require("没有符合条件的本地文献。" in no_match, "无匹配年份时缺少中文提示")
            _require(not _rows(no_match), "无匹配年份时仍返回了文献记录")

            _run_cli(
                store,
                "list",
                "--year-from",
                "2020",
                "--year-to",
                "2024",
                "--sort-by-publication-year",
                "asc",
                "--export-references-markdown",
                str(references_path),
            )
            _require(references_path.is_file(), "参考文献 Markdown 未生成")
            citations = references_path.read_text(encoding="utf-8")
            for marker in (
                "Interior Year Two",
                "*Synthetic Journal*",
                r"DOI: [10\.5555/pubyear\.2022](https://doi.org/10.5555/pubyear.2022).",
                "PMID: 90000003.",
                "Record ID: PMID:90000003.",
            ):
                _require(marker in citations, f"参考文献引用缺少原有书目字段：{marker}")
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"发表年份筛选冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "发表年份筛选冒烟验证通过：本地 NBIB 导入、含端点的年份筛选、升序/降序、"
        "未提供日期显示及末尾排序、无匹配中文提示，以及 PMID/DOI/引文内容。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
