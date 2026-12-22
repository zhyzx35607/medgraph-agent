"""通过临时安装的正式 medgraph CLI 验证合成引文清单。"""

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
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIRECTORY = ROOT / "examples" / "citation_list"
INPUT_RELATIVE = Path("examples") / "citation_list" / "records.jsonl"
QUERY = "偏头痛"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run(
    artifacts: Path,
    name: str,
    command: list[str],
    environment: dict[str, str],
    *,
    cwd: Path,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    (artifacts / f"{name}.command.txt").write_text(shlex.join(command) + "\n", encoding="utf-8")
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            env=environment,
            capture_output=True,
            check=False,
            encoding="utf-8",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        captured_output = []
        for stream in ("stdout", "stderr"):
            value = getattr(error, stream) or ""
            if isinstance(value, bytes):
                value = value.decode("utf-8", errors="replace")
            (artifacts / f"{name}.{stream}.txt").write_text(value, encoding="utf-8")
            captured_output.append(f"{stream}：\n{value}")
        (artifacts / f"{name}.exit-code.txt").write_text("timeout\n", encoding="utf-8")
        raise RuntimeError(f"命令 {name} 超过 {timeout} 秒：\n" + "\n".join(captured_output)) from error
    except OSError as error:
        (artifacts / f"{name}.stderr.txt").write_text(str(error), encoding="utf-8")
        (artifacts / f"{name}.exit-code.txt").write_text("not-started\n", encoding="utf-8")
        raise
    for stream in ("stdout", "stderr"):
        (artifacts / f"{name}.{stream}.txt").write_text(getattr(result, stream), encoding="utf-8")
    (artifacts / f"{name}.exit-code.txt").write_text(f"{result.returncode}\n", encoding="utf-8")
    require(result.returncode == 0, f"命令 {name} 失败：\n{result.stdout}\n{result.stderr}")
    return result


def install_cli(artifacts: Path, temporary: Path) -> tuple[Path, dict[str, str]]:
    staged_source = temporary / "source"
    staged_source.mkdir()
    for filename in ("pyproject.toml", "README.md"):
        shutil.copy2(ROOT / filename, staged_source / filename)
    for package in ("medgraph_agent", "src"):
        shutil.copytree(
            ROOT / package,
            staged_source / package,
            ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"),
        )

    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment.update(
        TMPDIR=str(temporary),
        PIP_CACHE_DIR=str(temporary / "pip-cache"),
        PYTHONPYCACHEPREFIX=str(temporary / "pycache"),
        PYTHONIOENCODING="utf-8",
        PYTHONNOUSERSITE="1",
    )
    virtual_environment = temporary / "venv"
    run(
        artifacts,
        "create-venv",
        [sys.executable, "-m", "venv", str(virtual_environment)],
        environment,
        cwd=artifacts,
    )
    python = virtual_environment / "bin" / "python"
    wheels = artifacts / "wheels"
    wheels.mkdir()
    run(
        artifacts,
        "build-wheel",
        [
            str(python), "-m", "pip", "wheel", "--disable-pip-version-check", "--no-cache-dir",
            "--no-deps", "--wheel-dir", str(wheels), str(staged_source),
        ],
        environment,
        cwd=artifacts,
        timeout=600,
    )
    built_wheels = list(wheels.glob("medgraph_agent-*.whl"))
    require(len(built_wheels) == 1, "临时源码没有构建出唯一 MedGraph 分发包")
    run(
        artifacts,
        "install-wheel",
        [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", str(built_wheels[0])],
        environment,
        cwd=artifacts,
        timeout=600,
    )
    layout_result = run(
        artifacts,
        "installed-layout",
        [
            str(python), "-I", "-c",
            (
                "import evidence_graph, json, medgraph_agent, sys; "
                "print(json.dumps({'prefix': sys.prefix, 'packages': "
                "[evidence_graph.__file__, medgraph_agent.__file__]}))"
            ),
        ],
        environment,
        cwd=artifacts,
    )
    layout = json.loads(layout_result.stdout)
    require(Path(layout["prefix"]).resolve() == virtual_environment.resolve(), "CLI 没有运行在临时虚拟环境")
    for package_path in layout["packages"]:
        require(
            Path(package_path).resolve().is_relative_to(virtual_environment.resolve()),
            f"MedGraph 导入包来自工作区而非已安装分发包：{package_path}",
        )
    executable = virtual_environment / "bin" / "medgraph"
    require(executable.is_file(), "临时安装后缺少正式 medgraph 命令")
    return executable, environment


def load_records() -> tuple[list[dict[str, Any]], bytes]:
    original = (SAMPLE_DIRECTORY / "records.jsonl").read_bytes()
    records = [json.loads(line) for line in original.decode("utf-8").splitlines() if line.strip()]
    require(len(records) == 2, "引文清单 fixture 应恰有两条关系记录")
    require(all(record["subject"] == QUERY for record in records), "fixture 关系主语与查询实体不一致")
    require(len({record["source_id"] for record in records}) == 2, "fixture 应使用两个不同的来源 ID")
    for record in records:
        require(all(record.get(field) for field in ("source_id", "source_version", "locator", "text")), "fixture 缺少来源、版本、定位或原文")
    return records, original


def relationship_header_pattern(record: dict[str, Any], format_name: str) -> str:
    subject = re.escape(record["subject"])
    predicate = re.escape(record["predicate"])
    obj = re.escape(record["object"])
    if format_name == "markdown":
        return (
            rf"### `{subject}` \(`[^`\n]+`\) → `{predicate}` → "
            rf"`{obj}` \(`[^`\n]+`\)"
        )
    return (
        rf"关系：{subject} \([^)\n]+\) → {predicate} → "
        rf"{obj} \([^)\n]+\)"
    )


def citation_field_values(block: str, label: str) -> list[str]:
    return re.findall(rf"{re.escape(label)}：`?([^`\n]+)`?", block)


def verify_output(output: str, records: list[dict[str, Any]], format_name: str) -> None:
    require(bool(output.strip()), f"{format_name} 输出为空")
    if format_name == "markdown":
        require(output.startswith("# 引文列表："), "Markdown 输出缺少引文清单标题")
        headers = [line for line in output.splitlines() if line.startswith("### ")]
    else:
        require(output.startswith("引文列表："), "默认终端输出缺少引文清单标题")
        require(not any(line.startswith("#") for line in output.splitlines()), "默认终端输出意外使用 Markdown 标题")
        headers = [line for line in output.splitlines() if line.startswith("关系：")]

    expected_patterns = [relationship_header_pattern(record, format_name) for record in records]
    require(
        len(headers) == len(records)
        and all(sum(bool(re.fullmatch(pattern, header)) for header in headers) == 1 for pattern in expected_patterns),
        "关系数量、方向或实体顺序与 fixture 不符",
    )
    header_positions = [output.index(header) for header in headers]
    ordered_headers = [header for _, header in sorted(zip(header_positions, headers, strict=True))]
    blocks: dict[str, str] = {}
    for index, header in enumerate(ordered_headers):
        start = output.index(header)
        end = output.index(ordered_headers[index + 1], start) if index + 1 < len(ordered_headers) else len(output)
        block = output[start:end]
        source_ids = citation_field_values(block, "来源 ID")
        require(len(source_ids) == 1, "每条关系必须且只能列出一条 fixture 引文")
        source_id = source_ids[0].strip()
        require(source_id not in blocks, f"重复列出来源：{source_id}")
        blocks[source_id] = block

    expected_ids = {record["source_id"] for record in records}
    require(set(blocks) == expected_ids, "输出含有 fixture 以外的来源，或遗漏 fixture 来源")
    require(output.count("来源 ID：") == len(records), "输出的来源 ID 条目数量不符")
    require(output.count("原文片段：") == len(records), "输出含有额外或缺失的引文原文条目")
    for record in records:
        block = blocks[record["source_id"]]
        require(
            re.fullmatch(relationship_header_pattern(record, format_name), block.splitlines()[0]) is not None,
            f"来源 {record['source_id']} 关联到错误关系",
        )
        for label, expected in (
            ("来源版本", record["source_version"]),
            ("定位", record["locator"]),
        ):
            values = [value.strip() for value in citation_field_values(block, label)]
            require(values == [expected], f"来源 {record['source_id']} 的{label}不符：{values}")
        require(block.count(record["text"]) == 1, f"来源 {record['source_id']} 未逐字保留原文")
        quote = block.partition("原文片段：\n")[2].strip("\n")
        if format_name == "markdown":
            quote_match = re.fullmatch(r"(?P<fence>`{3,})text\n(?P<text>[\s\S]*)\n(?P=fence)", quote)
            require(quote_match is not None, f"来源 {record['source_id']} 的引文代码块格式不符")
            require(quote_match["text"] == record["text"], f"来源 {record['source_id']} 的引文含有额外内容")
        else:
            expected_quote = "\n".join(f"  {line}" for line in record["text"].splitlines())
            require(quote == expected_quote, f"来源 {record['source_id']} 的引文含有额外内容")
        require("未收录" not in block, f"来源 {record['source_id']} 错误地丢失了已提供的引文")


def verify(executable: Path, artifacts: Path, temporary: Path, environment: dict[str, str]) -> None:
    records, original = load_records()
    fixture_directory = temporary / "examples" / "citation_list"
    fixture_directory.mkdir(parents=True)
    for filename in ("records.jsonl", "source-a.md", "source-b.md"):
        shutil.copy2(SAMPLE_DIRECTORY / filename, fixture_directory / filename)
    fixture = temporary / INPUT_RELATIVE
    require(fixture.read_bytes() == original, "临时 fixture 与仓库 JSONL 不一致")

    for format_name, arguments in (
        ("terminal", []),
        ("markdown", ["--format", "markdown"]),
    ):
        result = run(
            artifacts,
            f"citation-list-{format_name}",
            [str(executable), "citation-list", QUERY, "--input", str(INPUT_RELATIVE), *arguments],
            environment,
            cwd=temporary,
        )
        require(not result.stderr, f"{format_name} 查询产生意外诊断：{result.stderr}")
        verify_output(result.stdout, records, format_name)

    require(fixture.read_bytes() == original, "citation-list 查询修改了 JSONL 输入")


def main() -> int:
    temporary_parent = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    temporary_parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-citation-list-", dir=temporary_parent) as temporary_name:
            temporary = Path(temporary_name)
            artifacts = temporary / "artifacts"
            artifacts.mkdir()
            executable, environment = install_cli(artifacts, temporary)
            verify(executable, artifacts, temporary, environment)
    except (AssertionError, KeyError, OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        print(f"医学图谱引文清单冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("医学图谱引文清单冒烟验证通过：默认终端与 Markdown 输出均逐条保留 fixture 关系及出处。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
