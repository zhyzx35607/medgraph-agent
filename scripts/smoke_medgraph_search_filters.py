#!/usr/bin/env python3
"""Smoke-test local evidence filters through the real CLI with a sanitized query."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERY = "脱敏示例：右眼突发剧痛、虹视、角膜水肿与瞳孔散大固定。"
BASELINE_IDS = ["GL-2024-AACG", "GL-2023-RVO", "GL-2023-DED-CONJ", "GL-2024-POAG"]
FILTERED_IDS = ["GL-2024-AACG", "GL-2024-POAG", "GL-2024-RRD", "GL-2024-DR"]
COMBINED_FILTERS = ("--year-from", "2024", "--year-to", "2024", "--study-type", "guideline")
NO_RESULTS_NOTICE = "未检索到可核对的指南证据（Stage 4 返回 0 条证据卡）。"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(*arguments: str) -> str:
    environment = os.environ.copy()
    python_paths = [str(ROOT), str(ROOT / "src")]
    if environment.get("PYTHONPATH"):
        python_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(python_paths)
    environment["PYTHONHASHSEED"] = "0"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "medgraph_agent.cli",
            "evidence-brief",
            "--query",
            QUERY,
            *arguments,
        ],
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
        f"CLI 退出码为 {result.returncode}："
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout


def _ids(markdown: str) -> list[str]:
    return re.findall(r"^- 证据标识：(.+)$", markdown, flags=re.MULTILINE)


def _require_ids(markdown: str, expected: list[str], label: str) -> None:
    actual = _ids(markdown)
    _require(actual == expected, f"{label}证据或排序不符：{actual}，预期 {expected}")


def _require_first_citation(markdown: str) -> None:
    first_card = markdown.split("### [E1] ", 1)[-1].split("\n### ", 1)[0]
    for marker in (
        "原发性闭角型青光眼急症识别与房角管理临床实践指南要点",
        "- 证据标识：GL-2024-AACG",
        (
            "- 来源：AAO Preferred Practice Pattern: Primary Angle-Closure Disease & "
            "中华医学会眼科学分会青光眼学组共识"
        ),
        "- 年份：2024",
        "- 研究类型：临床指南",
        "- 证据级别：Level I",
        "- Grade：High (A)",
        "- 关键要点：急性闭角型青光眼典型表现",
        "- 鉴别提示：务必与急性前葡萄膜炎鉴别",
    ):
        _require(marker in first_card, f"首条证据缺少引用内容：{marker}")


def main() -> int:
    try:
        baseline = _run_cli()
        _require_ids(baseline, BASELINE_IDS, "无筛选")
        _require("## 筛选条件" not in baseline, "无筛选摘要意外显示筛选条件")
        _require(QUERY in baseline, "摘要缺少脱敏检索问题")
        _require_first_citation(baseline)

        combined = _run_cli(*COMBINED_FILTERS)
        _require_ids(combined, FILTERED_IDS, "年份和类型组合筛选")
        _require("2024–2024（含起止年份）" in combined, "摘要缺少年份范围")
        _require("- 研究类型：guideline" in combined, "摘要缺少研究类型筛选条件")
        _require_first_citation(combined)

        lower_bound = _run_cli("--year-from", "2024")
        _require_ids(lower_bound, FILTERED_IDS, "仅起始年份筛选")
        _require("2024 年及以后" in lower_bound, "摘要缺少单边起始年份")

        repeated_types = _run_cli(
            "--year-to",
            "2023",
            "--study-type",
            "guideline",
            "--study-type",
            "consensus",
            "--study-type",
            "guideline",
        )
        _require_ids(
            repeated_types,
            ["GL-2023-RVO", "GL-2023-DED-CONJ", "GL-2023-AAU", "GL-2023-ON-TED"],
            "单边结束年份与重复研究类型筛选",
        )
        for marker in ("2023 年及以前", "- 研究类型：guideline、consensus", "- 研究类型：专家共识"):
            _require(marker in repeated_types, f"重复类型摘要缺少内容：{marker}")

        empty = _run_cli("--study-type", "无匹配的脱敏研究类型")
        _require(not _ids(empty), "无匹配筛选仍返回证据卡")
        _require(NO_RESULTS_NOTICE in empty, "无匹配筛选缺少中文提示")

        with tempfile.TemporaryDirectory(prefix="medgraph-search-filters-smoke-") as temporary:
            output = Path(temporary) / "filtered-evidence.md"
            notice = _run_cli(*COMBINED_FILTERS, "--output", str(output))
            _require(output.is_file(), "CLI 未导出 Markdown 文件")
            _require("已导出循证证据摘要：" in notice, "CLI 缺少 Markdown 导出提示")
            exported = output.read_text(encoding="utf-8")
            _require(exported.strip() == combined.strip(), "Markdown 导出与筛选后的 CLI 摘要不一致")
            _require_first_citation(exported)
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"MedGraph 检索筛选冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("MedGraph 检索筛选冒烟验证通过：默认排序、年份、重复类型、无匹配及 Markdown 导出。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
