"""用合成 NBIB 验证本地研究比较筛选及 Markdown 来源追溯。"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FULL_ID = "PMID:81002022"
COHORT_ID = "PMID:81002024"
CROSS_SECTIONAL_ID = "PMID:81002026"
MISSING_ID = "PMID:81002099"

FULL_TITLE = "TrialSmoke: Complete Synthetic Study"
COHORT_TITLE = "TrialSmoke: Prospective Cohort Study"
CROSS_SECTIONAL_TITLE = "TrialSmoke: Cross-Sectional Survey"
FULL_DOI = "10.5555/trial-smoke"

FULL_ABSTRACT = (
    "This randomized controlled trial enrolled 120 adults with hypertension.\n"
    "Participants received Drug X daily.\n"
    "Drug X was compared with usual care.\n"
    "The primary outcome was blood pressure control at 12 weeks.\n"
    "Results: Blood pressure control improved with Drug X."
)
COHORT_ABSTRACT = (
    "We conducted a prospective cohort study of 86 adults with asthma.\n"
    "The primary outcome was exacerbation frequency at 12 months.\n"
    "Results: Exacerbation frequency increased during follow-up."
)
CROSS_SECTIONAL_ABSTRACT = (
    "This cross-sectional survey assessed adults with chronic migraine.\n"
    "The primary outcome was self-reported sleep quality.\n"
    "Results: Poorer sleep quality was associated with greater symptom burden."
)
STUDY_FIELDS = ("研究类型", "研究对象", "样本量", "主要结局")
COMPARISON_FIELDS = (
    "标题",
    "摘要",
    "期刊",
    "年份",
    "PMID",
    "DOI",
    *STUDY_FIELDS,
    "来源出处",
    "原文链接",
    "缺失提示",
)
NOT_EXTRACTED = "未提取（本地记录无结构化字段）"

SOURCE_NAME = "studies.nbib"
SYNTHETIC_NBIB = f"""PMID- 81002022
TI  - TrialSmoke: Complete Synthetic Study
AB  - This randomized controlled trial enrolled 120 adults with hypertension.
      Participants received Drug X daily.
      Drug X was compared with usual care.
      The primary outcome was blood pressure control at 12 weeks.
      Results: Blood pressure control improved with Drug X.
DP  - 2022 Jan
AID - {FULL_DOI} [doi]

PMID- 81002024
TI  - TrialSmoke: Prospective Cohort Study
AB  - We conducted a prospective cohort study of 86 adults with asthma.
      The primary outcome was exacerbation frequency at 12 months.
      Results: Exacerbation frequency increased during follow-up.
DP  - 2023 Mar

PMID- 81002026
TI  - TrialSmoke: Cross-Sectional Survey
AB  - This cross-sectional survey assessed adults with chronic migraine.
      The primary outcome was self-reported sleep quality.
      Results: Poorer sleep quality was associated with greater symptom burden.
DP  - 2024 Mar
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(
    store: Path, *arguments: str, expected_exit_code: int = 0
) -> tuple[str, str]:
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

    print(f"\n运行命令：{shlex.join(command)}", flush=True)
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
    print(f"退出码：{result.returncode}", flush=True)
    print("标准输出：", flush=True)
    print(result.stdout.rstrip() or "<空>", flush=True)
    print("标准错误：", flush=True)
    print(result.stderr.rstrip() or "<空>", flush=True)
    _require(
        result.returncode == expected_exit_code,
        f"CLI 命令退出码为 {result.returncode}，预期 {expected_exit_code}："
        f"{result.stderr.strip() or result.stdout.strip() or '没有诊断信息'}",
    )
    return result.stdout, result.stderr


def _markdown_cells(line: str) -> list[str]:
    stripped = line.strip()
    _require(stripped.startswith("|") and stripped.endswith("|"),
             f"不是 Markdown 表格行：{line!r}")
    cells: list[str] = []
    cell: list[str] = []
    escaped = False
    for character in stripped[1:-1]:
        if escaped:
            cell.append(character)
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == "|":
            cells.append("".join(cell).strip())
            cell = []
        else:
            cell.append(character)
    if escaped:
        cell.append("\\")
    cells.append("".join(cell).strip())
    return cells


def _comparison_rows(markdown: str, identifiers: tuple[str, ...]) -> dict[str, list[str]]:
    lines = [line for line in markdown.splitlines() if line.strip().startswith("|")]
    _require(len(lines) == len(COMPARISON_FIELDS) + 2, "Markdown 对照表字段数量不正确")
    header = _markdown_cells(lines[0])
    expected_header = ["字段", *(f"文献 ID：{identifier}" for identifier in identifiers)]
    _require(header == expected_header, "Markdown 文献列未按 --select 的 ID 顺序精确导出")
    _require(len(_markdown_cells(lines[1])) == len(header), "Markdown 表头分隔行列数不一致")
    rows: dict[str, list[str]] = {}
    for line in lines[2:]:
        cells = _markdown_cells(line)
        _require(len(cells) == len(header), "Markdown 字段行与表头列数不一致")
        rows[cells[0]] = cells[1:]
    _require(tuple(rows) == COMPARISON_FIELDS, "Markdown 对照表字段或字段顺序不正确")
    return rows


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-study-comparison-") as temporary:
            temporary_path = Path(temporary)
            store = temporary_path / "evidence.sqlite3"
            nbib_input = temporary_path / SOURCE_NAME
            markdown_output = temporary_path / "study-comparison.md"
            nbib_input.write_text(SYNTHETIC_NBIB, encoding="utf-8")

            imported, _ = _run_cli(store, "import-nbib", str(nbib_input))
            _require("新增 3 条" in imported, "合成 NBIB 文件未导入三篇文献")

            comparison, _ = _run_cli(
                store,
                "compare",
                "--select",
                CROSS_SECTIONAL_ID,
                "--select",
                COHORT_ID,
                "--select",
                FULL_ID,
                "--export-markdown",
                str(markdown_output),
            )
            _require(markdown_output.is_file(), "研究对照 Markdown 文件未生成")
            _require("已导出文献对照 Markdown" in comparison, "CLI 未确认 Markdown 导出")
            selected_records = (
                (CROSS_SECTIONAL_ID, CROSS_SECTIONAL_TITLE),
                (COHORT_ID, COHORT_TITLE),
                (FULL_ID, FULL_TITLE),
            )
            for identifier, _ in selected_records:
                _require(identifier in comparison, f"CLI 对照结果缺少文献标识 {identifier}")

            markdown = markdown_output.read_text(encoding="utf-8")
            rows = _comparison_rows(
                markdown, tuple(identifier for identifier, _ in selected_records)
            )
            _require(
                rows["标题"] == [title for _, title in selected_records],
                "Markdown 对照表标题与所选文献不一致",
            )
            terminal_markdown = comparison.split("已导出文献对照 Markdown：", maxsplit=1)[0]
            _require(terminal_markdown == markdown, "终端比较结果与 Markdown 导出内容不一致")

            source_lines = {
                identifier: SYNTHETIC_NBIB.splitlines().index(
                    f"PMID- {identifier.removeprefix('PMID:')}"
                )
                + 1
                for identifier, _ in selected_records
            }
            for index, (identifier, _) in enumerate(selected_records):
                source_reference = (
                    f"source_name：{SOURCE_NAME}；source_line：{source_lines[identifier]}"
                )
                _require(rows["来源出处"][index] == source_reference,
                         f"文献 {identifier} 未保留 NBIB 来源文件及起始行号")

            for field in STUDY_FIELDS:
                _require(
                    rows[field] == [NOT_EXTRACTED] * len(selected_records),
                    f"{field} 未明确标记未提取，或将摘要线索误当结构化事实",
                )
            _require(
                [abstract.replace("<br>", "\n") for abstract in rows["摘要"]]
                == [CROSS_SECTIONAL_ABSTRACT, COHORT_ABSTRACT, FULL_ABSTRACT],
                "Markdown 未完整保留三篇不同研究设计的摘要原文",
            )
            _require(
                rows["PMID"] == [identifier.removeprefix("PMID:") for identifier, _ in selected_records],
                "Markdown PMID 与所选文献不一致",
            )
            _require(rows["DOI"] == ["未提供 DOI", "未提供 DOI", FULL_DOI],
                     "Markdown DOI 或缺失标记与原始记录不一致")
            for index, (identifier, _) in enumerate(selected_records):
                for field in STUDY_FIELDS:
                    _require(field in rows["缺失提示"][index],
                             f"文献 {identifier} 的缺失提示未标记{field}")
                _require("摘要" not in rows["缺失提示"][index],
                         f"文献 {identifier} 的完整摘要被误报为缺失")
                if identifier != FULL_ID:
                    _require("DOI" in rows["缺失提示"][index],
                             f"文献 {identifier} 的缺失提示未标记 DOI")
                expected_link = (
                    "[原文链接（PubMed）]"
                    f"(https://pubmed.ncbi.nlm.nih.gov/{identifier.removeprefix('PMID:')}/)"
                )
                _require(rows["原文链接"][index] == expected_link,
                         f"文献 {identifier} 未生成可核对的原文链接")

            detail, _ = _run_cli(store, "detail", FULL_ID)
            _require(f"摘要：\n{FULL_ABSTRACT}\n" in detail,
                     "文献详情未完整保留 NBIB 摘要原文及换行")
            _require(
                f"PubMed 链接：https://pubmed.ncbi.nlm.nih.gov/{FULL_ID.removeprefix('PMID:')}/"
                in detail,
                "文献详情未生成可核对的 PubMed 链接",
            )
            _require(
                f"DOI 链接：https://doi.org/{FULL_DOI}" in detail,
                "文献详情未生成可核对的 DOI 链接",
            )

            _, missing_id_error = _run_cli(
                store,
                "compare",
                "--select",
                FULL_ID,
                "--select",
                MISSING_ID,
                expected_exit_code=2,
            )
            _require("找不到所选文献 ID" in missing_id_error,
                     "不存在的文献 ID 未返回中文错误提示")
            _require(MISSING_ID in missing_id_error,
                     "不存在的文献 ID 错误提示未指出具体 ID")
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError, ValueError) as error:
        print(f"研究对照冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "研究对照冒烟验证通过：真实 CLI 导入三篇合成 NBIB 并按 ID 比较；"
        "完整摘要、来源行号、PubMed/DOI 链接、研究字段未提取提示、"
        "缺失样本量不推断及缺失 ID 中文错误均符合预期。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
