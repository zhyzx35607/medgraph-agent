"""Integration tests for provenance-preserving Markdown citation lists."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[1]


def _record(
    source_id: str,
    object_label: str,
    *,
    subject_label: str = "偏头痛",
    source_version: str = "rev-2026-04",
    locator: str = "",
    text: str = "",
) -> dict[str, object]:
    return {
        "source_id": source_id,
        "source_version": source_version,
        "locator": locator,
        "metadata": {"title": f"Synthetic source {source_id}"},
        "text": text,
        "start": 0,
        "end": len(text),
        "subject": subject_label,
        "predicate": "演示关联",
        "object": object_label,
        "polarity": "uncertain",
        "confidence": 0.5,
    }


def _write_records(path: Path, records: list[dict[str, object]]) -> Path:
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    return path


def _run_cli(*arguments: object) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    import_paths = [str(REPOSITORY / "src"), str(REPOSITORY)]
    if environment.get("PYTHONPATH"):
        import_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(import_paths)
    return subprocess.run(
        [sys.executable, "-m", "medgraph_agent.cli", *map(str, arguments)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=REPOSITORY,
        env=environment,
        timeout=30,
        check=False,
    )


def test_citation_list_markdown_preserves_supplied_provenance(tmp_path):
    quote = "【合成引文】这条记录只用于验证原文引用可以逐字保留。"
    locator = "synthetic-source-a.md#section-4"
    graph = _write_records(
        tmp_path / "evidence.jsonl",
        [
            _record(
                "synthetic-source-a",
                "恶心",
                source_version="revision-17",
                locator=locator,
                text=quote,
            )
        ],
    )

    result = _run_cli("citation-list", "偏头痛", "--input", graph, "--format", "markdown")

    assert result.returncode == 0, result.stderr
    assert result.stdout.lstrip().startswith("#")
    for supplied_value in ("synthetic-source-a", "revision-17", locator, quote):
        assert supplied_value in result.stdout


@pytest.mark.parametrize("output_format", ("terminal", "markdown"))
def test_citation_list_does_not_invent_an_excerpt_or_locator(tmp_path, output_format):
    graph = _write_records(
        tmp_path / "evidence-without-citation-details.jsonl",
        [_record("source-without-citation-details", "畏光")],
    )

    result = _run_cli("citation-list", "偏头痛", "--input", graph, "--format", output_format)

    assert result.returncode == 0, result.stderr
    assert "source-without-citation-details" in result.stdout
    assert "rev-2026-04" in result.stdout
    assert "定位：未收录" in result.stdout
    assert "原文片段：未收录。" in result.stdout
    assert "https://" not in result.stdout
    assert "【合成引文】" not in result.stdout


def test_citation_list_defaults_to_terminal_output(tmp_path):
    quote = "【纯合成引文】默认终端格式的原文。"
    locator = "terminal-source.md#record-1"
    graph = _write_records(
        tmp_path / "terminal-evidence.jsonl",
        [_record("terminal-source", "恶心", locator=locator, text=quote)],
    )

    result = _run_cli("citation-list", "偏头痛", "--input", graph)

    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("引文列表：偏头痛\n")
    assert "状态：已找到关系" in result.stdout
    assert "来源 ID：terminal-source" in result.stdout
    assert "来源版本：rev-2026-04" in result.stdout
    assert f"定位：{locator}" in result.stdout
    assert quote in result.stdout


@pytest.mark.parametrize("depth", (None, 1, 2))
def test_citation_list_respects_relationship_expansion_depth(tmp_path, depth):
    sources = ("source-hop-one", "source-hop-two", "source-hop-three")
    graph = _write_records(
        tmp_path / "chain.jsonl",
        [
            _record(sources[0], "恶心", text="【纯合成引文】第一跳。"),
            _record(sources[1], "畏光", subject_label="恶心", text="【纯合成引文】第二跳。"),
            _record(sources[2], "眩晕", subject_label="畏光", text="【纯合成引文】第三跳。"),
        ],
    )
    arguments = ["citation-list", "偏头痛", "--input", graph, "--format", "markdown"]
    if depth is not None:
        arguments.extend(("--depth", depth))

    result = _run_cli(*arguments)

    assert result.returncode == 0, result.stderr
    expected_depth = depth if depth is not None else 1
    assert f"关系展开层数：{expected_depth}" in result.stdout
    for distance, source_id in enumerate(sources, start=1):
        assert (source_id in result.stdout) == (distance <= expected_depth)


@pytest.mark.parametrize("output_format", ("terminal", "markdown"))
def test_citation_list_reports_no_match_without_leaking_unrelated_citations(tmp_path, output_format):
    quote = "【纯合成引文】这条已有记录不属于未匹配查询。"
    graph = _write_records(
        tmp_path / "unrelated-evidence.jsonl",
        [_record("unrelated-source", "恶心", locator="unrelated-source.md", text=quote)],
    )

    result = _run_cli(
        "citation-list",
        "从未收录的合成概念",
        "--input",
        graph,
        "--format",
        output_format,
    )

    assert result.returncode == 0, result.stderr
    assert "未找到匹配实体：从未收录的合成概念" in result.stderr
    assert "当前范围内没有可列出的关系引文。" in result.stdout
    assert "unrelated-source" not in result.stdout
    assert "来源 ID：" not in result.stdout
    assert quote not in result.stdout


def test_citation_list_preserves_exact_selected_span_and_markdown_fences(tmp_path):
    prefix = "【不应展示的合成前文】"
    quote = "【纯合成引文】首行保留。\n```不可执行的标记```\n末行保留。"
    suffix = "【不应展示的合成后文】"
    record = _record("selected-span-source", "恶心", text=prefix + quote + suffix)
    start = len(prefix)
    end = start + len(quote)
    record.update(start=start, end=end)
    graph = _write_records(tmp_path / "selected-span.jsonl", [record])

    result = _run_cli("citation-list", "偏头痛", "--input", graph, "--format", "markdown")

    assert result.returncode == 0, result.stderr
    assert f"字符范围：[{start}, {end})" in result.stdout
    assert f"````text\n{quote}\n````" in result.stdout
    assert prefix not in result.stdout
    assert suffix not in result.stdout


def test_citation_list_retains_distinct_versions_of_the_same_source(tmp_path):
    records = [
        _record(
            "versioned-source",
            "恶心",
            source_version="revision-one",
            locator="versioned-source-v1.md#first",
            text="【纯合成引文】第一版本。",
        ),
        _record(
            "versioned-source",
            "恶心",
            source_version="revision-two",
            locator="versioned-source-v2.md#second",
            text="【纯合成引文】第二版本。",
        ),
    ]
    graph = _write_records(tmp_path / "versioned-evidence.jsonl", records)

    result = _run_cli("citation-list", "偏头痛", "--input", graph, "--format", "markdown")

    assert result.returncode == 0, result.stderr
    assert result.stdout.count("- 来源 ID：`versioned-source`") == 2
    assert result.stdout.count("#### 引文 ") == 2
    for record in records:
        for field in ("source_version", "locator", "text"):
            assert record[field] in result.stdout


def test_citation_list_writes_markdown_without_modifying_input(tmp_path):
    quote = "【纯合成引文】写入 Markdown 文件。"
    graph = _write_records(
        tmp_path / "input.jsonl",
        [_record("file-output-source", "恶心", text=quote)],
    )
    original = graph.read_bytes()
    output = tmp_path / "citations.md"

    result = _run_cli(
        "citation-list", "偏头痛", "--input", graph, "--format", "markdown", "--output", output
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    markdown = output.read_text(encoding="utf-8")
    assert markdown.startswith("# 引文列表：")
    assert "file-output-source" in markdown
    assert quote in markdown
    assert graph.read_bytes() == original


def test_citation_list_rejects_overwriting_its_input(tmp_path):
    graph = _write_records(tmp_path / "input.jsonl", [_record("protected-source", "恶心")])
    original = graph.read_bytes()

    result = _run_cli("citation-list", "偏头痛", "--input", graph, "--output", graph)

    assert result.returncode == 2
    assert "输出路径不能与输入 JSONL 文件相同" in result.stderr
    assert graph.read_bytes() == original
