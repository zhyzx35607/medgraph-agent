"""用合成 NBIB 和真实 CLI 验证研究比较的仅看差异输出。"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRST_ID = "PMID:92000011"
SECOND_ID = "PMID:92000012"
FIRST_TITLE = "ComparisonDifferencesSmoke: First Study"
SECOND_TITLE = "ComparisonDifferencesSmoke: Different Study"
SHARED_ABSTRACT = "Synthetic abstract shared by both local records."
SOURCE_NAME = "comparison-differences.nbib"
NOT_EXTRACTED = "未提取（本地记录无结构化字段）"
STUDY_FIELDS = ("研究类型", "研究对象", "样本量", "主要结局")
ALL_FIELDS = (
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
SYNTHETIC_NBIB = f"""PMID- 92000011
TI  - {FIRST_TITLE}
AB  - {SHARED_ABSTRACT}
DP  - 2022
JT  - Journal of Synthetic Comparisons
AID - 10.5555/comparison-differences [doi]

PMID- 92000012
TI  - {SECOND_TITLE}
AB  - {SHARED_ABSTRACT}
DP  - 2022
JT  - Journal of Synthetic Comparisons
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
    _require(
        result.returncode == 0,
        f"CLI 命令退出码为 {result.returncode}：{result.stderr.strip() or result.stdout.strip()}",
    )
    _require(not result.stderr, f"CLI 标准错误不为空：{result.stderr.strip()}")
    print(result.stdout.rstrip(), flush=True)
    return result.stdout


def _markdown_rows(markdown: str) -> dict[str, list[str]]:
    lines = [line for line in markdown.splitlines() if line.startswith("|")]
    _require(len(lines) >= 3, "比较 Markdown 未包含表格")
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    _require(
        header == ["字段", f"文献 ID：{FIRST_ID}", f"文献 ID：{SECOND_ID}"],
        "文献标识或列顺序不正确",
    )
    rows: dict[str, list[str]] = {}
    for line in lines[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        _require(len(cells) == len(header), f"Markdown 行列数不一致：{line}")
        rows[cells[0]] = cells[1:]
    return rows


def main() -> int:
    try:
        temporary_root = os.environ.get("TMPDIR")
        with tempfile.TemporaryDirectory(
            prefix="medgraph-study-comparison-differences-", dir=temporary_root
        ) as temporary:
            temporary_path = Path(temporary)
            store = temporary_path / "evidence.sqlite3"
            nbib_input = temporary_path / SOURCE_NAME
            full_output = temporary_path / "study-comparison.md"
            differences_output = temporary_path / "study-differences.md"
            nbib_input.write_text(SYNTHETIC_NBIB, encoding="utf-8")

            imported = _run_cli(store, "import-nbib", str(nbib_input))
            _require("新增 2 条" in imported, "合成 NBIB 文件未导入两篇文献")

            selected = ("--select", FIRST_ID, "--select", SECOND_ID)
            full = _run_cli(
                store, "compare", *selected, "--export-markdown", str(full_output)
            )
            _require(full_output.is_file(), "完整比较未生成 Markdown 文件")
            full_markdown = full_output.read_text(encoding="utf-8")
            _require(
                full.split("已导出文献对照 Markdown：", maxsplit=1)[0] == full_markdown,
                "完整比较的终端输出与 Markdown 文件不一致",
            )
            full_rows = _markdown_rows(full_markdown)
            _require(tuple(full_rows) == ALL_FIELDS, "默认完整比较字段发生变化")
            _require(full_rows["标题"] == [FIRST_TITLE, SECOND_TITLE], "完整比较缺少不同标题")

            differences = _run_cli(
                store,
                "compare",
                *selected,
                "--differences-only",
                "--export-markdown",
                str(differences_output),
            )
            _require(differences_output.is_file(), "仅看差异未生成 Markdown 文件")
            markdown = differences_output.read_text(encoding="utf-8")
            _require(
                differences.split("已导出文献对照 Markdown：", maxsplit=1)[0] == markdown,
                "仅看差异的终端输出与 Markdown 文件不一致",
            )
            rows = _markdown_rows(markdown)
            _require(
                {"标题", "PMID", "DOI", *STUDY_FIELDS, "来源出处", "原文链接", "缺失提示"}
                == set(rows),
                "仅看差异错误保留了相同字段或隐藏了差异、缺失字段",
            )
            _require(rows["标题"] == [FIRST_TITLE, SECOND_TITLE], "标题差异未保留")
            _require(rows["PMID"] == ["92000011", "92000012"], "文献 PMID 差异未保留")
            _require(
                rows["DOI"] == [r"10\.5555/comparison\-differences", "未提供 DOI"],
                "缺失 DOI 未保留",
            )
            _require(rows["研究类型"] == [NOT_EXTRACTED, NOT_EXTRACTED], "未提取字段未保留")
            _require(
                "期刊" not in rows and "年份" not in rows,
                "所有文献内容相同的期刊或年份字段未隐藏",
            )
            source_lines = SYNTHETIC_NBIB.splitlines()
            expected_sources = [
                source_lines.index(f"PMID- {identifier.removeprefix('PMID:')}") + 1
                for identifier in (FIRST_ID, SECOND_ID)
            ]
            escaped_source_name = SOURCE_NAME.replace("-", "\\-").replace(".", "\\.")
            _require(
                rows["来源出处"]
                == [
                    f"source_name：{escaped_source_name}；source_line：{line}"
                    for line in expected_sources
                ],
                "仅看差异未保留文献来源文件及行号",
            )
            _require(
                all("https://pubmed.ncbi.nlm.nih.gov/" in link for link in rows["原文链接"]),
                "仅看差异未保留原文来源链接",
            )
            _require(
                "DOI" in rows["缺失提示"][1], "缺失 DOI 未在缺失提示中标注"
            )
            _require(
                full_rows["摘要"]
                == [SHARED_ABSTRACT.replace(".", "\\.")] * 2
                and "摘要" not in rows,
                "相同摘要未在完整比较显示或仅看差异中隐藏",
            )
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError, ValueError) as error:
        print(f"仅看差异冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "仅看差异冒烟验证通过：真实 CLI 保留不同字段、缺失提示、文献标识和来源定位，"
        "隐藏相同字段，且终端与 Markdown 导出一致。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
