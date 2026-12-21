"""使用合成 JSONL 和正式 CLI 核对方向、来源与原文。"""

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


def run(
    command: list[str],
    environment: dict[str, str],
    repository: Path,
    timeout: int = 90,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        check=False,
        cwd=repository,
        encoding="utf-8",
        env=environment,
        text=True,
        timeout=timeout,
    )


def verify(payload: dict[str, Any]) -> None:
    labels = {node["id"]: node["label"] for node in payload["nodes"]}
    expected = {
        ("合成实体甲", "关联", "合成实体乙", "supports"): ("合成来源甲", "合成原文甲：实体甲指向实体乙。"),
        ("合成实体甲", "关联", "合成实体乙", "refutes"): ("合成来源乙", "合成原文乙：另一记录指向实体乙。"),
        ("合成实体乙", "关联", "合成实体甲", "supports"): ("合成来源乙", "合成反向原文：实体乙指向实体甲。"),
    }
    actual: dict[tuple[str, str, str, str], tuple[str, str]] = {}
    for edge in payload["edges"]:
        signature = (
            labels[edge["subject_id"]],
            edge["predicate"],
            labels[edge["object_id"]],
            edge["polarity"],
        )
        assert signature not in actual, f"关系重复：{signature}"
        assert len(edge["provenance"]) == 1, f"来源记录串用或合并异常：{signature}"
        span = edge["provenance"][0]
        actual[signature] = (span["source_id"], span["text"])
    assert payload["status"] == "ok", payload["status"]
    assert actual == expected, f"关系方向、来源或原文不符：{actual!r}"
    assert {(source["id"], source["version"]) for source in payload["sources"]} == {
        ("合成来源甲", "合成版本一"),
        ("合成来源乙", "合成版本二"),
    }


def main() -> int:
    repository = Path(__file__).resolve().parents[1]
    executable = shutil.which("medgraph")
    if executable is None:
        print("未找到已安装的 medgraph 命令；请先运行 python -m pip install -e .", file=sys.stderr)
        return 1

    temporary_parent = Path(os.environ.get("TMPDIR", "/tmp")).resolve()
    temporary_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="medgraph-evidence-ci-recovery.", dir=temporary_parent) as directory:
        temporary = Path(directory)
        environment = os.environ.copy()
        environment["TMPDIR"] = str(temporary)
        environment["PYTHONPYCACHEPREFIX"] = str(temporary / "pycache")

        records = [
            {
                "source_id": "合成来源甲",
                "source_version": "合成版本一",
                "text": "合成原文甲：实体甲指向实体乙。",
                "subject": "合成实体甲",
                "subject_identity": "synthetic-a",
                "predicate": "关联",
                "object": "合成实体乙",
                "object_identity": "synthetic-b",
                "polarity": "supports",
                "confidence": 0.8,
            },
            {
                "source_id": "合成来源乙",
                "source_version": "合成版本二",
                "text": "合成原文乙：另一记录指向实体乙。",
                "subject": "合成实体甲",
                "subject_identity": "synthetic-a",
                "predicate": "关联",
                "object": "合成实体乙",
                "object_identity": "synthetic-b",
                "polarity": "refutes",
                "confidence": 0.6,
            },
            {
                "source_id": "合成来源乙",
                "source_version": "合成版本二",
                "text": "合成反向原文：实体乙指向实体甲。",
                "subject": "合成实体乙",
                "subject_identity": "synthetic-b",
                "predicate": "关联",
                "object": "合成实体甲",
                "object_identity": "synthetic-a",
                "polarity": "supports",
                "confidence": 0.7,
            },
        ]
        input_path = temporary / "synthetic-evidence.jsonl"
        input_path.write_text("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records), encoding="utf-8")
        before = hashlib.sha256(input_path.read_bytes()).hexdigest()
        command = [
            executable,
            "evidence-graph",
            "--input",
            str(input_path),
            "--entity",
            "合成实体甲",
            "--depth",
            "1",
            "--format",
            "json",
        ]
        result = run(command, environment, repository)
        print("命令：" + shlex.join(command))
        print("CLI 标准输出：")
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
        print("CLI 标准错误：")
        print(result.stderr, end="" if result.stderr.endswith("\n") else "\n")
        assert result.returncode == 0, f"正式 CLI 查询失败：\n{result.stdout}\n{result.stderr}"
        verify(json.loads(result.stdout))
        after = hashlib.sha256(input_path.read_bytes()).hexdigest()
        assert before == after, "CLI 查询修改了输入资料"

        print(f"查询通过：3 条关系方向正确，两个来源各自保留原文，输入 SHA-256 未变化（{after}）。")
        print("预期对照：甲→乙/supports/来源甲；甲→乙/refutes/来源乙；乙→甲/supports/来源乙。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
