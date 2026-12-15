#!/usr/bin/env python3
"""Verify installed evidence-brief search and Markdown citations in a clean venv."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERY = "脱敏示例：右眼突发剧痛、虹视、角膜水肿与瞳孔散大固定。"
EXPECTED_IDS = ["GL-2024-AACG", "GL-2024-POAG", "GL-2024-RRD", "GL-2024-DR"]
SOURCE_LABEL = (
    "AAO Preferred Practice Pattern: Primary Angle-Closure Disease & "
    "中华医学会眼科学分会青光眼学组共识"
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run(command: list[str], *, cwd: Path, timeout: int) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    _require(
        result.returncode == 0,
        f"命令退出码为 {result.returncode}："
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result


def _venv_executable(environment: Path, name: str) -> Path:
    scripts = "Scripts" if os.name == "nt" else "bin"
    executable = f"{name}.exe" if os.name == "nt" else name
    return environment / scripts / executable


def _run_installed_search(environment: Path, output: Path, cwd: Path) -> str:
    medgraph = _venv_executable(environment, "medgraph")
    _require(medgraph.is_file(), f"安装后未找到 medgraph CLI：{medgraph}")

    child_environment = os.environ.copy()
    child_environment.pop("PYTHONPATH", None)
    child_environment.pop("PYTHONHOME", None)
    command = [
        str(medgraph),
        "evidence-brief",
        "--query",
        QUERY,
        "--year-from",
        "2024",
        "--year-to",
        "2024",
        "--study-type",
        "guideline",
        "--output",
        str(output),
    ]
    result = subprocess.run(
        command,
        cwd=cwd,
        env=child_environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    _require(
        result.returncode == 0,
        f"已安装的 medgraph CLI 退出码为 {result.returncode}："
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    _require("已导出循证证据摘要：" in result.stdout, "CLI 缺少 Markdown 导出提示")
    _require(output.is_file(), "CLI 未创建 Markdown 摘要文件")
    return output.read_text(encoding="utf-8")


def _validate_brief(markdown: str) -> None:
    actual_ids = re.findall(r"^- 证据标识：(.+)$", markdown, flags=re.MULTILINE)
    _require(actual_ids == EXPECTED_IDS, f"组合筛选返回的证据不符：{actual_ids}，预期 {EXPECTED_IDS}")

    first_card = markdown.split("### [E1] ", 1)[-1].split("\n### ", 1)[0]
    for marker in (
        "# 循证证据摘要",
        "## 检索问题",
        QUERY,
        "## 筛选条件",
        "- 发表年份：2024–2024（含起止年份）",
        "- 研究类型：guideline",
        "## 来源核对",
        f"- [E1] {SOURCE_LABEL}",
        "未提供 URL，需根据来源/标题/年份人工核对。",
    ):
        _require(marker in markdown, f"摘要缺少内容：{marker}")

    for marker in (
        "- 来源：" + SOURCE_LABEL,
        "- 年份：2024",
        "- 研究类型：临床指南",
        "- 证据级别：Level I",
        "- Grade：High (A)",
    ):
        _require(marker in first_card, f"首条证据卡缺少内容：{marker}")


def main() -> int:
    tmp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    tmp_root.mkdir(parents=True, exist_ok=True)

    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-ci-search-recovery-", dir=tmp_root) as temporary:
            directory = Path(temporary)
            environment = directory / "venv"
            working_directory = directory / "work"
            working_directory.mkdir()
            output = directory / "evidence-brief.md"

            venv.EnvBuilder(with_pip=True).create(environment)
            python = _venv_executable(environment, "python")
            _run(
                [str(python), "-m", "pip", "install", str(ROOT)],
                cwd=working_directory,
                timeout=300,
            )

            markdown = _run_installed_search(environment, output, working_directory)
            _validate_brief(markdown)
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"CI search recovery smoke failed: {error}", file=sys.stderr)
        return 1

    print("CI search recovery smoke passed: installed CLI filters and exports source-checkable evidence.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
