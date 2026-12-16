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
SPARSE_ID = "PMID:81002024"
BEFORE_ID = "PMID:81002021"
AFTER_ID = "PMID:81002025"
UNRELATED_ID = "PMID:81002023"

FULL_TITLE = "TrialSmoke: Complete Synthetic Study"
SPARSE_TITLE = "TrialSmoke: Sparse Synthetic Study"
BEFORE_TITLE = "TrialSmoke: Below-Range Synthetic Study"
AFTER_TITLE = "TrialSmoke: Above-Range Synthetic Study"
UNRELATED_TITLE = "Unrelated Synthetic Study"

FULL_NBIB = """PMID- 81002022
TI  - TrialSmoke: Complete Synthetic Study
AB  - Study design: randomized controlled trial. We enrolled 120 adults with hypertension.
      Intervention: participants received Drug X daily. Drug X was compared with usual care.
      Results: the primary outcome was blood pressure control; results showed improvement.
DP  - 2022 Jan
AID - 10.5555/trial-smoke.complete [doi]

PMID- 81002021
TI  - TrialSmoke: Below-Range Synthetic Study
DP  - 2021 Dec

PMID- 81002023
TI  - Unrelated Synthetic Study
DP  - 2023 Jun
"""

SPARSE_NBIB = """PMID- 81002024
TI  - TrialSmoke: Sparse Synthetic Study
DP  - 2024 Mar

PMID- 81002025
TI  - TrialSmoke: Above-Range Synthetic Study
DP  - 2025 Jan
"""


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
        result.returncode == 0,
        f"CLI 命令失败（退出码 {result.returncode}）："
        f"{result.stderr.strip() or result.stdout.strip() or '没有诊断信息'}",
    )
    return result.stdout, result.stderr


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-study-comparison-") as temporary:
            temporary_path = Path(temporary)
            store = temporary_path / "evidence.sqlite3"
            full_input = temporary_path / "complete.nbib"
            sparse_input = temporary_path / "sparse.nbib"
            markdown_output = temporary_path / "study-comparison.md"
            full_input.write_text(FULL_NBIB, encoding="utf-8")
            sparse_input.write_text(SPARSE_NBIB, encoding="utf-8")

            full_import, _ = _run_cli(store, "import-nbib", str(full_input))
            _require("新增 3 条" in full_import, "完整 NBIB 文件未导入三条合成记录")
            sparse_import, _ = _run_cli(store, "import-nbib", str(sparse_input))
            _require("新增 2 条" in sparse_import, "稀疏 NBIB 文件未导入两条合成记录")

            comparison, _ = _run_cli(
                store,
                "compare",
                "--query",
                "TrialSmoke",
                "--year-from",
                "2022",
                "--year-to",
                "2024",
                "--export-markdown",
                str(markdown_output),
            )
            _require(markdown_output.is_file(), "研究对照 Markdown 文件未生成")
            _require("已导出文献对照 Markdown" in comparison, "CLI 未确认 Markdown 导出")
            for identifier, title in ((FULL_ID, FULL_TITLE), (SPARSE_ID, SPARSE_TITLE)):
                _require(identifier in comparison, f"CLI 对照结果缺少文献标识 {identifier}")
                _require(title in comparison, f"CLI 对照结果缺少目标文献题名 {title}")
            for excluded_id, excluded_title in (
                (BEFORE_ID, BEFORE_TITLE),
                (AFTER_ID, AFTER_TITLE),
                (UNRELATED_ID, UNRELATED_TITLE),
            ):
                _require(excluded_id not in comparison, f"筛选结果意外包含文献 {excluded_id}")
                _require(excluded_title not in comparison, f"筛选结果意外包含文献 {excluded_title}")

            markdown = markdown_output.read_text(encoding="utf-8")
            _require("| record_id | 题名 | PMID-DOI | 研究设计 | 样本 | 干预 | 对照 | 结局或结果 | 来源出处 | 缺失提示 |" in markdown,
                     "Markdown 对照表缺少预期研究字段")
            for identifier, title in ((FULL_ID, FULL_TITLE), (SPARSE_ID, SPARSE_TITLE)):
                _require(identifier in markdown, f"Markdown 对照表缺少文献标识 {identifier}")
                _require(title in markdown, f"Markdown 对照表缺少目标文献题名 {title}")
            _require(r"source_name：complete\.nbib；source_line：1" in markdown,
                     "完整记录未保留 NBIB 文件名及起始行号")
            _require(r"source_name：sparse\.nbib；source_line：1" in markdown,
                     "稀疏记录未保留 NBIB 文件名及起始行号")
            for expected_text, field in (
                ("randomized controlled trial", "研究设计"),
                ("120 adults with hypertension", "样本"),
                ("received Drug X", "干预"),
                ("compared with usual care", "对照"),
                ("primary outcome", "结局或结果"),
            ):
                _require(expected_text in markdown, f"完整摘要未提取出{field}信息")
            for missing_field in ("研究设计", "样本", "干预", "对照", "结局或结果"):
                _require(missing_field in markdown, f"缺失提示中未标记{missing_field}")
            _require("摘要未提供" in markdown, "稀疏记录的缺失摘要未明确提示")
            sparse_rows = [line for line in markdown.splitlines() if SPARSE_ID in line]
            _require(len(sparse_rows) == 1, "Markdown 对照表未生成唯一的稀疏记录行")
            sparse_cells = [cell.strip() for cell in sparse_rows[0].strip("|").split("|")]
            _require(
                sparse_cells[-1] == "DOI、研究设计、样本、干预、对照、结局或结果",
                "稀疏记录的缺失提示未准确标记 DOI 及摘要缺失字段",
            )
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError, ValueError) as error:
        print(f"研究对照冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "研究对照冒烟验证通过：真实 CLI 导入完整与稀疏 NBIB、关键词及年份筛选、"
        "摘要字段提取、缺失提示和来源文件行号追溯均符合预期。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
