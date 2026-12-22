"""验证正式 medgraph CLI 的单起点关系路径及 Markdown 导出。"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
SAMPLE_DIRECTORY = REPOSITORY / "examples" / "relation_paths"
START = "虚构模块甲"
BRANCHES = ("虚构模块乙", "虚构模块丁")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run_cli(
    executable: Path,
    directory: Path,
    fixture: Path,
    name: str,
    *arguments: str,
) -> subprocess.CompletedProcess[str]:
    command = [
        str(executable),
        "relation-paths",
        START,
        "--input",
        str(fixture),
        "--max-hops",
        "2",
        *arguments,
    ]
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run(
            command,
            cwd=directory,
            env=environment,
            capture_output=True,
            check=False,
            encoding="utf-8",
            timeout=60,
        )
    except subprocess.TimeoutExpired as error:
        raise AssertionError(f"medgraph {name} 超过 60 秒：{shlex.join(command)}") from error
    require(
        result.returncode == 0,
        f"medgraph {name} 退出码为 {result.returncode}：{result.stderr.strip() or result.stdout.strip()}",
    )
    return result


def assert_relation_paths(output: str, name: str, *, markdown: bool = False) -> None:
    lines = output.splitlines()
    path_starts = [
        index
        for index, line in enumerate(lines)
        if line.lstrip("# ").startswith("路径 ") and "跳）" in line
    ]
    path_blocks = [
        lines[start : path_starts[index + 1] if index + 1 < len(path_starts) else len(lines)]
        for index, start in enumerate(path_starts)
    ]
    expected_records = {
        "虚构模块乙": (
            (
                "虚构模块甲",
                "指向",
                "虚构模块乙",
                "synthetic-relation-path-source-a",
                "完全虚构的演示资料甲记录：虚构模块甲指向虚构模块乙。",
                "examples/relation_paths/source-a.md",
            ),
            (
                "虚构模块乙",
                "汇入",
                "虚构结果丙",
                "synthetic-relation-path-source-a",
                "完全虚构的演示资料甲还记录：虚构模块乙汇入虚构结果丙。",
                "examples/relation_paths/source-a.md",
            ),
        ),
        "虚构模块丁": (
            (
                "虚构模块甲",
                "绕行至",
                "虚构模块丁",
                "synthetic-relation-path-source-b",
                "完全虚构的演示资料乙记录：虚构模块甲绕行至虚构模块丁。",
                "examples/relation_paths/source-b.md",
            ),
            (
                "虚构模块丁",
                "汇入",
                "虚构结果丙",
                "synthetic-relation-path-source-b",
                "完全虚构的演示资料乙还记录：虚构模块丁汇入虚构结果丙。",
                "examples/relation_paths/source-b.md",
            ),
        ),
    }

    for branch in BRANCHES:
        matching_blocks = [
            block
            for block in path_blocks
            if any(
                all(label in line for label in (START, branch, "虚构结果丙"))
                and line.index(START) < line.index(branch) < line.index("虚构结果丙")
                for line in block
            )
        ]
        require(len(matching_blocks) == 1, f"{name} 缺少唯一且顺序正确的经过 {branch} 两跳路径")
        block = matching_blocks[0]
        require(any("2 跳" in line for line in block), f"{name} 经过 {branch} 的路径并非两跳")

        relation_starts = [
            index
            for index, line in enumerate(block)
            if (
                re.fullmatch(r"#### 关系 \d+", line)
                if markdown
                else re.match(r"^\s*关系 \d+：", line) is not None
            )
        ]
        require(len(relation_starts) == 2, f"{name} 经过 {branch} 的路径应有两跳关系明细")
        for hop_index, expected in enumerate(expected_records[branch]):
            subject, predicate, obj, source_id, text, locator = expected
            relation_start = relation_starts[hop_index]
            relation_end = relation_starts[hop_index + 1] if hop_index + 1 < len(relation_starts) else len(block)
            relation_block = block[relation_start:relation_end]
            relation_heading = relation_block[0]
            claim_line = relation_heading
            if markdown:
                claim_line = next((line for line in relation_block[1:] if line.strip()), "")
            require(
                all(label in claim_line for label in (subject, predicate, obj))
                and claim_line.index(subject) < claim_line.index(predicate) < claim_line.index(obj),
                f"{name} 第 {hop_index + 1} 跳关系方向或谓词不符：{subject} → {predicate} → {obj}",
            )
            require(
                any(source_id in line for line in relation_block),
                f"{name} 第 {hop_index + 1} 跳缺少来源引用：{source_id}",
            )
            require(
                any(locator in line for line in relation_block),
                f"{name} 第 {hop_index + 1} 跳缺少来源定位：{locator}",
            )
            require(
                any(text in line for line in relation_block),
                f"{name} 第 {hop_index + 1} 跳缺少原文片段：{source_id}",
            )


def verify(executable: Path, directory: Path) -> None:
    fixture_directory = directory / "examples" / "relation_paths"
    fixture_directory.parent.mkdir(parents=True)
    shutil.copytree(SAMPLE_DIRECTORY, fixture_directory)
    fixture = fixture_directory / "records.jsonl"
    original_fixture = fixture.read_bytes()

    terminal = run_cli(executable, directory, fixture, "默认终端查询")
    require(bool(terminal.stdout.strip()), "默认查询没有输出终端结果")
    require(not terminal.stdout.lstrip().startswith("{"), "默认查询应使用可读终端格式而非 JSON")
    assert_relation_paths(terminal.stdout, "默认终端查询")

    report_path = directory / "relation-paths.md"
    exported = run_cli(
        executable,
        directory,
        fixture,
        "Markdown 导出",
        "--format",
        "markdown",
        "--output",
        str(report_path),
    )
    require(not exported.stdout.strip(), "指定 --output 后 CLI 不应将报告写到标准输出")
    assert_relation_paths(report_path.read_text(encoding="utf-8"), "Markdown 导出", markdown=True)
    require(fixture.read_bytes() == original_fixture, "关系路径查询修改了临时 JSONL 输入")


def main() -> int:
    executable = shutil.which("medgraph")
    if executable is None:
        print("找不到 medgraph 命令，请先安装当前项目。", file=sys.stderr)
        return 1

    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-relation-paths-") as temporary:
            verify(Path(executable).resolve(), Path(temporary))
    except (AssertionError, OSError, subprocess.SubprocessError) as error:
        print(f"关系路径冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("关系路径冒烟验证通过：两条有向路径、逐跳出处及 Markdown 导出。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
