"""验证正式 medgraph CLI 的关系路径、概念路径及 Markdown 导出。"""

from __future__ import annotations

import json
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
    return run_command(executable, directory, name, command)


def run_command(
    executable: Path,
    directory: Path,
    name: str,
    command: list[str],
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    repository_paths = (str(REPOSITORY), str(REPOSITORY / "src"))
    existing_pythonpath = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = os.pathsep.join(
        (*repository_paths, *((existing_pythonpath,) if existing_pythonpath else ()))
    )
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


def run_concept_path(
    executable: Path,
    directory: Path,
    fixture: Path,
    name: str,
    start: str,
    end: str,
    *arguments: str,
) -> subprocess.CompletedProcess[str]:
    command = [
        str(executable),
        "concept-path",
        start,
        end,
        "--input",
        str(fixture),
        "--format",
        "terminal",
        *arguments,
    ]
    return run_command(executable, directory, f"concept-path {name}", command)


def write_synthetic_fixture(directory: Path) -> tuple[Path, bytes]:
    records = (
        (
            "synthetic-path-direct",
            "合成路径起点",
            "demo:path:start",
            "直接到达",
            "直接路径终点",
            "demo:path:direct-end",
            "synthetic/direct.md",
            "纯合成记录：合成路径起点直接到达直接路径终点。",
        ),
        (
            "synthetic-path-hop-one",
            "合成路径起点",
            "demo:path:start",
            "进入中转",
            "合成中转点",
            "demo:path:middle",
            "synthetic/hop-one.md",
            "纯合成记录：合成路径起点进入合成中转点。",
        ),
        (
            "synthetic-path-hop-two",
            "合成中转点",
            "demo:path:middle",
            "到达终点",
            "多跳路径终点",
            "demo:path:end",
            "synthetic/hop-two.md",
            "纯合成记录：合成中转点到达多跳路径终点。",
        ),
        (
            "synthetic-path-detour-one",
            "合成路径起点",
            "demo:path:start",
            "进入长绕行",
            "长绕行中转甲",
            "demo:path:detour-one",
            "synthetic/detour-one.md",
            "纯合成记录：合成路径起点进入长绕行中转甲。",
        ),
        (
            "synthetic-path-detour-two",
            "长绕行中转甲",
            "demo:path:detour-one",
            "继续绕行",
            "长绕行中转乙",
            "demo:path:detour-two",
            "synthetic/detour-two.md",
            "纯合成记录：长绕行中转甲继续绕行至长绕行中转乙。",
        ),
        (
            "synthetic-path-detour-three",
            "长绕行中转乙",
            "demo:path:detour-two",
            "绕行抵达",
            "多跳路径终点",
            "demo:path:end",
            "synthetic/detour-three.md",
            "纯合成记录：长绕行中转乙绕行抵达多跳路径终点。",
        ),
        (
            "synthetic-path-cycle",
            "合成中转点",
            "demo:path:middle",
            "返回起点",
            "合成路径起点",
            "demo:path:start",
            "synthetic/cycle.md",
            "纯合成记录：合成中转点返回合成路径起点。",
        ),
        (
            "synthetic-path-tie-one-a",
            "合成路径起点",
            "demo:path:start",
            "并列路线甲",
            "并列中转甲",
            "demo:path:tie-middle-a",
            "synthetic/tie-one-a.md",
            "纯合成记录：合成路径起点经并列中转甲前往并列最短终点。",
        ),
        (
            "synthetic-path-tie-one-b",
            "并列中转甲",
            "demo:path:tie-middle-a",
            "并列路线甲终点",
            "并列最短终点",
            "demo:path:tie-end",
            "synthetic/tie-one-b.md",
            "纯合成记录：并列中转甲到达并列最短终点。",
        ),
        (
            "synthetic-path-tie-two-a",
            "合成路径起点",
            "demo:path:start",
            "并列路线乙",
            "并列中转乙",
            "demo:path:tie-middle-b",
            "synthetic/tie-two-a.md",
            "纯合成记录：合成路径起点经并列中转乙前往并列最短终点。",
        ),
        (
            "synthetic-path-tie-two-b",
            "并列中转乙",
            "demo:path:tie-middle-b",
            "并列路线乙终点",
            "并列最短终点",
            "demo:path:tie-end",
            "synthetic/tie-two-b.md",
            "纯合成记录：并列中转乙到达并列最短终点。",
        ),
        (
            "synthetic-path-ambiguous-one",
            "歧义来源甲",
            "demo:path:ambiguous-source-a",
            "提及",
            "重名端点",
            "demo:path:ambiguous-end-a",
            "synthetic/ambiguous-a.md",
            "纯合成记录：歧义来源甲提及重名端点。",
        ),
        (
            "synthetic-path-ambiguous-two",
            "歧义来源乙",
            "demo:path:ambiguous-source-b",
            "提及",
            "重名端点",
            "demo:path:ambiguous-end-b",
            "synthetic/ambiguous-b.md",
            "纯合成记录：歧义来源乙提及重名端点。",
        ),
        (
            "synthetic-path-isolated",
            "孤立来源",
            "demo:path:isolated-source",
            "提及",
            "孤立终点",
            "demo:path:isolated-end",
            "synthetic/isolated.md",
            "纯合成记录：孤立来源提及孤立终点。",
        ),
    )
    fixture = directory / "synthetic-concept-paths.jsonl"
    content = "".join(
        json.dumps(
            {
                "source_id": source_id,
                "source_version": "1",
                "subject": subject,
                "subject_identity": subject_identity,
                "predicate": predicate,
                "object": obj,
                "object_identity": object_identity,
                "polarity": "supports",
                "confidence": 0.9,
                "text": text,
                "locator": locator,
            },
            ensure_ascii=False,
        )
        + "\n"
        for source_id, subject, subject_identity, predicate, obj, object_identity, locator, text in records
    ).encode("utf-8")
    fixture.write_bytes(content)
    return fixture, content


def assert_concept_paths(
    output: str,
    name: str,
    expected_paths: tuple[tuple[tuple[str, str, str, str, str], ...], ...],
) -> None:
    lines = output.splitlines()
    path_starts = [
        index
        for index, line in enumerate(lines)
        if re.fullmatch(r"路径 \d+（\d+ 跳）", line)
    ]
    require(len(path_starts) == len(expected_paths), f"{name} 路径数量不符")
    remaining_expected_paths = list(expected_paths)
    for path_index, path_start in enumerate(path_starts):
        path_end = path_starts[path_index + 1] if path_index + 1 < len(path_starts) else len(lines)
        path_block = lines[path_start:path_end]
        node_lines = [line for line in path_block if " → " in line]
        rendered_labels = (
            [node.partition(" (")[0] for node in node_lines[0].split(" → ")]
            if node_lines
            else []
        )
        expected_records = next(
            (
                records
                for records in remaining_expected_paths
                if [records[0][0], *(record[2] for record in records)] == rendered_labels
            ),
            None,
        )
        require(expected_records is not None, f"{name} 出现了 fixture 未定义的路径节点")
        remaining_expected_paths.remove(expected_records)
        hop_count = len(expected_records)
        require(
            path_block[0] == f"路径 {path_index + 1}（{hop_count} 跳）",
            f"{name} 第 {path_index + 1} 条路径跳数不符",
        )
        labels = [expected_records[0][0], *(record[2] for record in expected_records)]
        require(
            len(node_lines) == 1 and rendered_labels == labels,
            f"{name} 第 {path_index + 1} 条路径节点或方向不符，应为 {' → '.join(labels)}，"
            f"实际为 {' → '.join(rendered_labels)}",
        )

        hop_starts = [
            index for index, line in enumerate(path_block) if re.match(r"^  第 \d+ 跳：", line)
        ]
        require(
            len(hop_starts) == hop_count,
            f"{name} 第 {path_index + 1} 条路径应仅输出 {hop_count} 条 Claim",
        )
        for hop_index, (subject, predicate, obj, source_id, locator) in enumerate(expected_records):
            hop_end = hop_starts[hop_index + 1] if hop_index + 1 < len(hop_starts) else len(path_block)
            hop_block = path_block[hop_starts[hop_index] : hop_end]
            require(
                hop_block[0] == f"  第 {hop_index + 1} 跳：{subject} --[{predicate}]--> {obj}",
                f"{name} 第 {path_index + 1} 条路径第 {hop_index + 1} 跳 Claim 与 fixture 不符",
            )
            require(
                [line for line in hop_block if line.startswith("      来源 ID：")]
                == [f"      来源 ID：{source_id}"],
                f"{name} 第 {path_index + 1} 条路径第 {hop_index + 1} 跳来源与 fixture 不符",
            )
            require(
                [line for line in hop_block if line.startswith("      定位：")]
                == [f"      定位：{locator}"],
                f"{name} 第 {path_index + 1} 条路径第 {hop_index + 1} 跳定位与 fixture 不符",
            )
    require(not remaining_expected_paths, f"{name} 未输出所有预期路径")


def verify_concept_paths(executable: Path, directory: Path) -> tuple[Path, bytes]:
    fixture, original_fixture = write_synthetic_fixture(directory)

    direct = run_concept_path(
        executable,
        directory,
        fixture,
        "直接路径",
        "合成路径起点",
        "直接路径终点",
        "--max-hops",
        "1",
    )
    require("状态：ok" in direct.stdout, "直接概念路径未返回成功状态")
    assert_concept_paths(
        direct.stdout,
        "直接路径",
        ((
            (
                "合成路径起点",
                "直接到达",
                "直接路径终点",
                "synthetic-path-direct",
                "synthetic/direct.md",
            ),
        ),),
    )

    multi_hop = run_concept_path(
        executable,
        directory,
        fixture,
        "多跳及环路",
        "合成路径起点",
        "多跳路径终点",
        "--max-hops",
        "5",
    )
    require("状态：ok" in multi_hop.stdout, "多跳概念路径未返回成功状态")
    assert_concept_paths(
        multi_hop.stdout,
        "多跳及环路",
        ((
            ("合成路径起点", "进入中转", "合成中转点", "synthetic-path-hop-one", "synthetic/hop-one.md"),
            ("合成中转点", "到达终点", "多跳路径终点", "synthetic-path-hop-two", "synthetic/hop-two.md"),
        ),),
    )

    tied = run_concept_path(
        executable,
        directory,
        fixture,
        "并列最短路径",
        "合成路径起点",
        "并列最短终点",
        "--max-hops",
        "2",
    )
    require("状态：ok" in tied.stdout, "并列最短概念路径未返回成功状态")
    assert_concept_paths(
        tied.stdout,
        "并列最短路径",
        (
            (
                (
                    "合成路径起点",
                    "并列路线甲",
                    "并列中转甲",
                    "synthetic-path-tie-one-a",
                    "synthetic/tie-one-a.md",
                ),
                (
                    "并列中转甲",
                    "并列路线甲终点",
                    "并列最短终点",
                    "synthetic-path-tie-one-b",
                    "synthetic/tie-one-b.md",
                ),
            ),
            (
                (
                    "合成路径起点",
                    "并列路线乙",
                    "并列中转乙",
                    "synthetic-path-tie-two-a",
                    "synthetic/tie-two-a.md",
                ),
                (
                    "并列中转乙",
                    "并列路线乙终点",
                    "并列最短终点",
                    "synthetic-path-tie-two-b",
                    "synthetic/tie-two-b.md",
                ),
            ),
        ),
    )

    reverse = run_concept_path(
        executable,
        directory,
        fixture,
        "反向不可达",
        "多跳路径终点",
        "合成路径起点",
    )
    require(
        "状态：no_path" in reverse.stdout and "无路径" in reverse.stdout,
        "反向查询应输出中文无路径提示",
    )
    require("当前范围内没有可列出的路径。" in reverse.stdout, "反向查询应说明没有可列出的路径")

    ambiguous = run_concept_path(
        executable,
        directory,
        fixture,
        "同名端点歧义",
        "重名端点",
        "合成路径起点",
    )
    require(
        "状态：ambiguous" in ambiguous.stdout and "匹配实体不唯一" in ambiguous.stdout,
        "同名端点查询应输出中文歧义提示",
    )
    candidate_line = next(
        (line for line in ambiguous.stdout.splitlines() if line.startswith("起点候选 ID：")),
        "",
    )
    require(len(candidate_line.partition("：")[2].split("、")) == 2, "同名端点应列出两个候选 ID")

    missing = run_concept_path(
        executable,
        directory,
        fixture,
        "无路径提示",
        "合成路径起点",
        "孤立终点",
    )
    require(
        "状态：no_path" in missing.stdout and "无路径：" in missing.stdout,
        "不可达概念应输出中文无路径说明",
    )

    unknown = run_concept_path(
        executable,
        directory,
        fixture,
        "不存在端点",
        "合成路径起点",
        "从未收录的合成端点",
    )
    require(
        "状态：no_match" in unknown.stdout
        and "未找到匹配实体：终点" in unknown.stdout
        and "从未收录的合成端点" in unknown.stdout,
        "不存在的查询端点应输出中文未匹配说明",
    )
    return fixture, original_fixture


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
    synthetic_fixture, original_synthetic_fixture = verify_concept_paths(executable, directory)
    require(fixture.read_bytes() == original_fixture, "正式 CLI 查询修改了关系路径 JSONL 输入")
    require(
        synthetic_fixture.read_bytes() == original_synthetic_fixture,
        "正式 CLI 查询修改了概念路径合成 JSONL 输入",
    )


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

    print("路径冒烟验证通过：关系路径导出、概念路径方向、歧义提示及逐跳出处。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
