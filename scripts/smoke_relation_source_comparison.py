"""通过全新安装的正式 CLI 验证关系来源对照与 Markdown 导出。"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def entity_id(identity: str) -> str:
    digest = hashlib.sha256(f"concept\x1f{identity}".encode()).hexdigest()[:20]
    return f"entity:{digest}"


def run(command: list[str], *, environment: dict[str, str], timeout: int = 90) -> subprocess.CompletedProcess[str]:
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


def save_command_result(
    directory: Path, name: str, command: list[str], result: subprocess.CompletedProcess[str]
) -> None:
    (directory / f"{name}.command.txt").write_text(shlex.join(command) + "\n", encoding="utf-8")
    (directory / f"{name}.stdout.txt").write_text(result.stdout, encoding="utf-8")
    (directory / f"{name}.stderr.txt").write_text(result.stderr, encoding="utf-8")
    (directory / f"{name}.exit-code.txt").write_text(str(result.returncode) + "\n", encoding="utf-8")


def verify_markdown(markdown: str, records: list[dict[str, Any]]) -> None:
    subject = entity_id("subject-a")
    object_id = entity_id("object-a")
    other_subject = entity_id("subject-b")
    assert f"`同名实体` (`{subject}`) → `关联` → `目标对象` (`{object_id}`)" in markdown
    assert "### 来源 `来源甲` @ `版本一`" in markdown
    assert "### 来源 `来源乙` @ `版本二`" in markdown
    assert markdown.count("#### 关系 ") == 2, markdown
    assert "正向原文片段甲。" in markdown
    assert "原文片段：未收录。" in markdown
    assert "未匹配到来源记录" not in markdown
    assert "反向原文片段" not in markdown
    assert "其他谓词原文片段" not in markdown
    assert "同名实体干扰原文片段" not in markdown
    assert f"`同名实体` (`{other_subject}`)" not in markdown
    assert "仅用于知识整理" in markdown

    source_a = markdown.split("### 来源 `来源甲` @ `版本一`", 1)[1].split("\n### 来源 ", 1)[0]
    source_b = markdown.split("### 来源 `来源乙` @ `版本二`", 1)[1].split("\n### 来源 ", 1)[0]
    assert "正向原文片段甲。" in source_a
    assert "原文片段：未收录。" not in source_a
    assert "原文片段：未收录。" in source_b
    assert "正向原文片段甲。" not in source_b
    assert f"- 字符范围：[0, {len(records[0]['text'])})" in source_a
    assert "- 字符范围：[0, 0)" in source_b
    assert "- 定位：`合成文献甲.md#结果`" in source_a
    assert "- 定位：未收录" in source_b
    assert "合成文献甲.md#结果" not in source_b


def main() -> int:
    repository = Path(__file__).resolve().parents[1]
    temporary_parent = Path(os.environ.get("TMPDIR", "/tmp")).resolve()
    temporary_parent.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="relation-source-comparison.", dir=temporary_parent))
    print(f"真实 CLI 命令、输出和报告保留目录：{artifacts}", flush=True)

    with tempfile.TemporaryDirectory(prefix="medgraph-relation-source-smoke.", dir=temporary_parent) as directory:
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
        assert setup.returncode == 0, f"创建临时安装环境失败：\n{setup.stderr}"

        python = virtual_environment / "bin" / "python"
        install_command = [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-cache-dir",
            str(staged_source),
        ]
        try:
            install = run(install_command, environment=environment, timeout=600)
        except subprocess.TimeoutExpired as error:
            output = (error.stdout or b"") + (error.stderr or b"")
            install_log = artifacts / "install.log"
            install_log.write_text(output.decode("utf-8", errors="replace"), encoding="utf-8")
            raise AssertionError(f"临时安装超过 600 秒，日志保留在：{install_log}") from error
        save_command_result(artifacts, "install", install_command, install)
        assert install.returncode == 0, f"安装失败，详见 {artifacts / 'install.stdout.txt'}"

        records: list[dict[str, Any]] = [
            {
                "source_id": "来源甲",
                "source_version": "版本一",
                "locator": "合成文献甲.md#结果",
                "text": "正向原文片段甲。",
                "start": 0,
                "end": 10,
                "subject": "同名实体",
                "subject_identity": "subject-a",
                "predicate": "关联",
                "object": "目标对象",
                "object_identity": "object-a",
                "polarity": "supports",
                "confidence": 0.8,
            },
            {
                "source_id": "来源乙",
                "source_version": "版本二",
                "text": "",
                "start": 0,
                "end": 0,
                "subject": "同名实体",
                "subject_identity": "subject-a",
                "predicate": "关联",
                "object": "目标对象",
                "object_identity": "object-a",
                "polarity": "uncertain",
                "confidence": 0.5,
            },
            {
                "source_id": "来源乙",
                "source_version": "版本二",
                "text": "反向原文片段：方向不符。",
                "start": 0,
                "end": 12,
                "subject": "目标对象",
                "subject_identity": "object-a",
                "predicate": "关联",
                "object": "同名实体",
                "object_identity": "subject-a",
                "polarity": "supports",
                "confidence": 0.7,
            },
            {
                "source_id": "来源乙",
                "source_version": "版本二",
                "text": "其他谓词原文片段：类型不符。",
                "start": 0,
                "end": 15,
                "subject": "同名实体",
                "subject_identity": "subject-a",
                "predicate": "导致",
                "object": "目标对象",
                "object_identity": "object-a",
                "polarity": "supports",
                "confidence": 0.7,
            },
            {
                "source_id": "来源乙",
                "source_version": "版本二",
                "text": "同名实体干扰原文片段：ID 不同。",
                "start": 0,
                "end": 17,
                "subject": "同名实体",
                "subject_identity": "subject-b",
                "predicate": "关联",
                "object": "目标对象",
                "object_identity": "object-a",
                "polarity": "supports",
                "confidence": 0.7,
            },
        ]
        for record in records:
            if record["text"]:
                record["end"] = len(record["text"])
        input_path = artifacts / "synthetic-records.jsonl"
        input_path.write_text(
            "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records), encoding="utf-8"
        )
        input_hash_before = hashlib.sha256(input_path.read_bytes()).hexdigest()
        (artifacts / "input-sha256-before.txt").write_text(input_hash_before + "\n", encoding="utf-8")

        cli = str(virtual_environment / "bin" / "medgraph")
        assert Path(cli).is_file(), f"安装后缺少正式 CLI：{cli}"
        standalone_cli = str(virtual_environment / "bin" / "evidence-graph")
        assert Path(standalone_cli).is_file(), f"安装后缺少正式 CLI：{standalone_cli}"
        base_command = [
            cli,
            "compare-relation-sources",
            entity_id("subject-a"),
            "关联",
            entity_id("object-a"),
            str(input_path),
        ]

        terminal_command = base_command
        terminal = run(terminal_command, environment=environment)
        save_command_result(artifacts, "terminal-query", terminal_command, terminal)
        assert terminal.returncode == 0, f"终端查询失败：\n{terminal.stderr}"
        assert not terminal.stderr, terminal.stderr
        verify_markdown(terminal.stdout, records)

        standalone_command = [standalone_cli, *base_command[1:]]
        standalone = run(standalone_command, environment=environment)
        save_command_result(artifacts, "standalone-cli-query", standalone_command, standalone)
        assert standalone.returncode == 0, f"独立 CLI 查询失败：\n{standalone.stderr}"
        assert not standalone.stderr, standalone.stderr
        assert standalone.stdout == terminal.stdout, "两个正式 CLI 的 Markdown 输出不一致"
        verify_markdown(standalone.stdout, records)

        report_path = artifacts / "relation-sources.md"
        export_command = [*base_command, "--output", str(report_path)]
        exported = run(export_command, environment=environment)
        save_command_result(artifacts, "file-export", export_command, exported)
        assert exported.returncode == 0, f"Markdown 导出失败：\n{exported.stderr}"
        assert not exported.stdout and not exported.stderr, (exported.stdout, exported.stderr)
        assert report_path.is_file(), f"CLI 未创建报告：{report_path}"
        exported_markdown = report_path.read_text(encoding="utf-8")
        assert exported_markdown == terminal.stdout, "终端显示与导出的 Markdown 内容不一致"
        verify_markdown(exported_markdown, records)

        label_command = [cli, "compare-relation-sources", "同名实体", "关联", entity_id("object-a"),
                         str(input_path)]
        rejected = run(label_command, environment=environment)
        save_command_result(artifacts, "ambiguous-label", label_command, rejected)
        assert rejected.returncode == 2 and not rejected.stdout, rejected
        assert "明确实体 ID" in rejected.stderr and "查看“匹配实体”及 ID" in rejected.stderr

        for name, subject, predicate, object_identity, record_index in (
            ("reverse-direction", "object-a", "关联", "subject-a", 2),
            ("other-predicate", "subject-a", "导致", "object-a", 3),
            ("same-label-other-id", "subject-b", "关联", "object-a", 4),
        ):
            command = [cli, "compare-relation-sources", entity_id(subject), predicate,
                       entity_id(object_identity), str(input_path)]
            result = run(command, environment=environment)
            save_command_result(artifacts, name, command, result)
            assert result.returncode == 0 and not result.stderr, result
            assert result.stdout.count("#### 关系 ") == 1, result.stdout
            assert records[record_index]["text"] in result.stdout, result.stdout
            for index, record in enumerate(records):
                if index != record_index and record["text"]:
                    assert record["text"] not in result.stdout, result.stdout

        empty_command = [cli, "compare-relation-sources", entity_id("subject-a"), "无匹配谓词",
                         entity_id("object-a"), str(input_path)]
        empty = run(empty_command, environment=environment)
        save_command_result(artifacts, "no-match", empty_command, empty)
        assert empty.returncode == 0 and not empty.stderr, empty
        assert "没有找到匹配的关系记录" in empty.stdout and "#### 关系 " not in empty.stdout

        input_hash_after = hashlib.sha256(input_path.read_bytes()).hexdigest()
        (artifacts / "input-sha256-after.txt").write_text(input_hash_after + "\n", encoding="utf-8")
        assert input_hash_after == input_hash_before, "正式 CLI 改动了合成输入资料"

    print("关系来源对照 smoke 通过：已用安装后的两个正式 CLI 查询，并用 medgraph 导出 Markdown。")
    print("已核对：两个来源、拒绝同名标签、不同 ID 隔离、方向/谓词过滤、空结果及缺失定位/原文提示。")
    print("终端输出与导出文件完全一致，且合成 JSONL 前后 SHA-256 未变。")
    print(f"实际命令、输出、导出文件和哈希记录：{artifacts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
