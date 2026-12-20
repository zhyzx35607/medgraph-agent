#!/usr/bin/env python3
"""Smoke-test the installed entity-focused Markdown evidence export CLI."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def entity_id(identity: str) -> str:
    digest = hashlib.sha256(f"concept\x1f{identity}".encode()).hexdigest()[:20]
    return f"entity:{digest}"


def run(
    command: list[str], *, environment: dict[str, str], timeout: int = 90
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        check=False,
        cwd=Path(command[0]).parent,
        encoding="utf-8",
        env=environment,
        text=True,
        timeout=timeout,
    )


def verify_edges(markdown: str, records: list[dict[str, Any]]) -> None:
    blocks = re.findall(r"^### `claim:[^`]+`：.*?(?=^### `claim:|\Z)", markdown, re.MULTILINE | re.DOTALL)
    assert len(blocks) == len(records), f"关系数量不正确：预期 {len(records)}，实际 {len(blocks)}"
    for record in records:
        subject = entity_id(record["subject_identity"])
        obj = entity_id(record["object_identity"])
        direction = (
            f"`{record['subject']}` (`{subject}`) → `{record['predicate']}` → "
            f"`{record['object']}` (`{obj}`)"
        )
        matches = [block for block in blocks if block.splitlines()[0].endswith("：" + direction)]
        assert len(matches) == 1, f"原始关系方向或实体 ID 不正确：{direction}"
        block = matches[0]
        lines = block.splitlines()
        source = f"- 来源：`{record['source_id']}` @ `{record['source_version']}`"
        assert [line for line in lines if line.startswith("- 来源：")] == [source], block
        assert lines.count("#### 证据 1") == 1, block
        assert "- 来源状态：已匹配来源" in lines, block
        assert f"- 极性：{record['polarity']}" in lines, block
        assert f"- 置信度：{record['confidence']:g}" in lines, block
        assert f"- 字符范围：[{record['start']}, {record['end']})" in lines, block
        locator = record.get("locator", "")
        if locator.startswith("https://"):
            expected_locator = f"[HTTP(S) 来源](<{locator}>)"
        else:
            expected_locator = f"`{locator}`" if locator else "未收录"
        assert f"- 定位：{expected_locator}" in lines, block
        excerpt = record["text"][record["start"] : record["end"]]
        assert f"原文片段：\n\n```text\n{excerpt}\n```" in block, block
        assert record["text"] not in block, block
        for key, value in record.get("metadata", {}).items():
            assert f"  - `{key}`：`{value}`" in lines, block
        for other in records:
            if other["source_id"] != record["source_id"]:
                assert f"- 来源：`{other['source_id']}`" not in block, block
                other_excerpt = other["text"][other["start"] : other["end"]]
                assert other_excerpt not in block, block


def verify_centres(markdown: str, identities: tuple[str, ...]) -> None:
    section = markdown.split("## 匹配实体\n\n", 1)[1].split("\n## 实体", 1)[0]
    expected = {f"- `{entity_id(identity)}` — `同名实体`" for identity in identities}
    assert set(section.strip().splitlines()) == expected, section


def main() -> int:
    repository = Path(__file__).resolve().parents[1]
    temporary_parent = Path(os.environ.get("TMPDIR", "/tmp"))
    temporary_parent.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="entity-evidence-validation.", dir=temporary_parent))
    print(f"真实 CLI 产物保留目录：{artifacts}", flush=True)

    with tempfile.TemporaryDirectory(prefix="medgraph-entity-evidence-smoke.", dir=temporary_parent) as directory:
        temporary = Path(directory)
        staged_source = temporary / "source"
        staged_source.mkdir()
        shutil.copy2(repository / "pyproject.toml", staged_source / "pyproject.toml")
        shutil.copy2(repository / "README.md", staged_source / "README.md")
        shutil.copytree(repository / "medgraph_agent", staged_source / "medgraph_agent")
        shutil.copytree(repository / "src", staged_source / "src")

        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["TMPDIR"] = str(temporary)
        environment["PIP_CACHE_DIR"] = str(temporary / "pip-cache")
        environment["PYTHONPYCACHEPREFIX"] = str(temporary / "pycache")

        virtual_environment = temporary / "venv"
        setup = run([sys.executable, "-m", "venv", str(virtual_environment)], environment=environment)
        assert setup.returncode == 0, f"创建测试环境失败：\n{setup.stderr}"

        python = virtual_environment / "bin" / "python"
        install_log = artifacts / "install.log"
        try:
            install = run(
                [
                    str(python),
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "--no-cache-dir",
                    str(staged_source),
                ],
                environment=environment,
                timeout=600,
            )
        except subprocess.TimeoutExpired as error:
            output = (error.stdout or b"") + (error.stderr or b"")
            install_log.write_text(output.decode("utf-8", errors="replace"), encoding="utf-8")
            raise AssertionError(f"安装超过 600 秒，日志保留在：{install_log}") from error
        install_log.write_text(install.stdout + install.stderr, encoding="utf-8")
        assert install.returncode == 0, f"安装 smoke-test 包失败：\n{install_log.read_text(encoding='utf-8')}"

        input_path = artifacts / "synthetic-records.jsonl"
        absent_locator = artifacts / "not-created  source.txt"
        records = [
            {
                "source_id": "synthetic-a",
                "source_version": "v1",
                "locator": "https://example.invalid/evidence/a",
                "metadata": {"kind": "synthetic study"},
                "text": "合成研究甲：同名实体与靶点甲存在关联，仍需复核。",
                "start": 6,
                "end": 18,
                "subject": "同名实体",
                "subject_identity": "homonym-a",
                "predicate": "关联到",
                "object": "靶点甲",
                "object_identity": "target-a",
                "polarity": "supports",
                "confidence": 0.8,
            },
            {
                "source_id": "synthetic-b",
                "source_version": "v2",
                "text": "合成研究乙：同名实体与靶点乙相关，但证据有限。",
                "start": 6,
                "end": 16,
                "subject": "同名实体",
                "subject_identity": "homonym-b",
                "predicate": "关联到",
                "object": "靶点乙",
                "object_identity": "target-b",
                "polarity": "uncertain",
                "confidence": 0.45,
            },
            {
                "source_id": "synthetic-c",
                "source_version": "v1",
                "locator": str(absent_locator),
                "text": "合成研究丙：症状丙可能先于同名实体出现。",
                "start": 6,
                "end": 19,
                "subject": "症状丙",
                "subject_identity": "symptom-c",
                "predicate": "先于出现",
                "object": "同名实体",
                "object_identity": "homonym-a",
                "polarity": "supports",
                "confidence": 0.7,
            },
        ]
        input_path.write_text(
            "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records), encoding="utf-8"
        )

        def export(
            command: list[str], query: str, output_name: str
        ) -> tuple[str, subprocess.CompletedProcess[str]]:
            output_path = artifacts / output_name
            result = run(
                [
                    *command,
                    str(input_path),
                    "--entity",
                    query,
                    "--depth",
                    "1",
                    "--format",
                    "markdown",
                    "--output",
                    str(output_path),
                ],
                environment=environment,
            )
            assert result.returncode == 0, f"Markdown 导出失败（{query}）：\n{result.stderr}"
            assert output_path.is_file(), f"CLI 未创建导出文件：{output_path}"
            assert not result.stdout, f"使用 --output 时 stdout 应为空：{result.stdout}"
            return output_path.read_text(encoding="utf-8"), result

        id_a = entity_id("homonym-a")
        commands = (
            ("", [str(virtual_environment / "bin" / "evidence-graph")]),
            ("forwarded-", [str(virtual_environment / "bin" / "medgraph"), "evidence-graph"]),
        )
        standalone_outputs: dict[str, str] = {}
        for prefix, command in commands:
            assert Path(command[0]).is_file(), f"安装后缺少正式入口：{command[0]}"
            homonyms, homonyms_result = export(command, "同名实体", prefix + "homonyms.md")
            assert "- 状态：已找到关系" in homonyms
            assert not homonyms_result.stderr, homonyms_result.stderr
            verify_centres(homonyms, ("homonym-a", "homonym-b"))
            verify_edges(homonyms, records)

            selected, selected_result = export(command, id_a, prefix + "selected-by-id.md")
            assert "- 状态：已找到关系" in selected
            assert not selected_result.stderr, selected_result.stderr
            verify_centres(selected, ("homonym-a",))
            verify_edges(selected, [records[0], records[2]])
            assert "synthetic-b" not in selected

            missing, missing_result = export(command, "不存在的合成实体", prefix + "no-match.md")
            assert "- 状态：未找到匹配实体" in missing
            assert "- 状态：已找到实体但没有关系" not in missing
            assert "| — | 无实体 | — | — | — |" in missing
            assert "当前范围内没有关系。" in missing
            assert "未找到匹配实体" in missing_result.stderr
            verify_edges(missing, [])

            outputs = {"homonyms": homonyms, "selected-by-id": selected, "no-match": missing}
            if prefix:
                assert outputs == standalone_outputs, "两个安装后的正式入口导出结果不一致"
            else:
                standalone_outputs = outputs
        assert not absent_locator.exists()

    print("entity evidence Markdown smoke 通过：两个安装后的正式入口逐边保留 ID、方向、出处、字符范围与引用片段。")
    print("已覆盖：同名多实体、按 ID 选择、HTTPS 定位、缺少 locator、双空格本地路径、未知实体。")
    print("限制：有效 JSONL 会自动创建来源且不接受独立实体；本 smoke 未覆盖缺失来源记录或 no_relationships。")
    print(f"真实 Markdown、合成 JSONL 和安装日志已保留：{artifacts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
