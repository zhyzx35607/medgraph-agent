"""Smoke-test the installed shared-neighbor entity comparison CLI."""

from __future__ import annotations

import hashlib
import json
import os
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


def claim(
    source_id: str,
    source_version: str,
    subject: str,
    subject_identity: str,
    predicate: str,
    obj: str,
    object_identity: str,
    text: str,
    *,
    locator: str | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "source_id": source_id,
        "source_version": source_version,
        "text": text,
        "start": 0,
        "end": len(text),
        "subject": subject,
        "subject_identity": subject_identity,
        "predicate": predicate,
        "object": obj,
        "object_identity": object_identity,
        "polarity": "supports",
        "confidence": 0.8,
    }
    if locator is not None:
        record["locator"] = locator
    return record


def save_process_result(
    result: subprocess.CompletedProcess[str], artifacts: Path, name: str
) -> None:
    (artifacts / f"{name}.stdout.txt").write_text(result.stdout, encoding="utf-8")
    (artifacts / f"{name}.stderr.txt").write_text(result.stderr, encoding="utf-8")


def compare(
    medgraph: Path,
    input_path: Path,
    artifacts: Path,
    environment: dict[str, str],
    name: str,
    left_id: str,
    right_id: str,
) -> str:
    output_path = artifacts / f"{name}.md"
    result = run(
        [
            str(medgraph),
            "compare-entities",
            left_id,
            right_id,
            str(input_path),
            "--output",
            str(output_path),
        ],
        environment=environment,
    )
    save_process_result(result, artifacts, name)
    assert result.returncode == 0, (
        f"比较命令失败（{name}，退出码 {result.returncode}）：\n{result.stderr}"
    )
    assert not result.stdout, f"使用 --output 时 stdout 应为空（{name}）：{result.stdout}"
    assert not result.stderr, f"比较命令产生 stderr（{name}）：{result.stderr}"
    assert output_path.is_file(), f"CLI 未创建报告：{output_path}"
    return output_path.read_text(encoding="utf-8")


def main() -> int:
    repository = Path(__file__).resolve().parents[1]
    temporary_parent = Path(os.environ.get("TMPDIR", "/tmp"))
    temporary_parent.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="shared-entity-evidence.", dir=temporary_parent))
    print(f"真实 CLI 产物保留目录：{artifacts}", flush=True)

    with tempfile.TemporaryDirectory(prefix="medgraph-shared-entity-smoke.", dir=temporary_parent) as directory:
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
        (artifacts / "venv-setup.log").write_text(setup.stdout + setup.stderr, encoding="utf-8")
        assert setup.returncode == 0, f"创建测试环境失败：\n{setup.stderr}"

        python = virtual_environment / "bin" / "python"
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
            stdout = error.stdout or ""
            stderr = error.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", errors="replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", errors="replace")
            (artifacts / "install.log").write_text(stdout + stderr, encoding="utf-8")
            raise AssertionError(f"安装超过 600 秒，日志保留在：{artifacts / 'install.log'}") from error
        (artifacts / "install.log").write_text(install.stdout + install.stderr, encoding="utf-8")
        assert install.returncode == 0, (
            f"安装 smoke-test 包失败：\n{(artifacts / 'install.log').read_text(encoding='utf-8')}"
        )

        input_path = artifacts / "synthetic-claims.jsonl"
        common_id = entity_id("common-neighbor")
        left_id = entity_id("left-center")
        right_id = entity_id("right-center")
        second_homonym_id = entity_id("left-center-homonym")
        records = [
            claim(
                "left-shared-source",
                "v1",
                "同名中心",
                "left-center",
                "关联到",
                "共同邻居",
                "common-neighbor",
                "合成左侧证据：同名中心关联到共同邻居。",
            ),
            claim(
                "right-shared-source",
                "v2",
                "共同邻居",
                "common-neighbor",
                "关联到",
                "右侧中心",
                "right-center",
                "合成右侧证据：共同邻居关联到右侧中心。",
                locator="https://example.invalid/right-evidence",
            ),
            claim(
                "homonym-source",
                "v1",
                "同名中心",
                "left-center-homonym",
                "关联到",
                "共同邻居",
                "common-neighbor",
                "合成同名实体证据：另一个同名中心关联到共同邻居。",
                locator="https://example.invalid/homonym-evidence",
            ),
            claim(
                "left-only-source",
                "v1",
                "同名中心",
                "left-center",
                "关联到",
                "左侧独有邻居",
                "left-only-neighbor",
                "合成左侧证据：左侧中心关联到独有邻居。",
                locator="https://example.invalid/left-only",
            ),
            claim(
                "right-only-source",
                "v1",
                "右侧中心",
                "right-center",
                "关联到",
                "右侧独有邻居",
                "right-only-neighbor",
                "合成右侧证据：右侧中心关联到独有邻居。",
                locator="https://example.invalid/right-only",
            ),
            claim(
                "isolated-left-source",
                "v1",
                "孤立左实体",
                "isolated-left",
                "关联到",
                "左侧孤立邻居",
                "isolated-left-neighbor",
                "合成证据：孤立左实体关联到左侧孤立邻居。",
                locator="https://example.invalid/isolated-left",
            ),
            claim(
                "isolated-right-source",
                "v1",
                "孤立右实体",
                "isolated-right",
                "关联到",
                "右侧孤立邻居",
                "isolated-right-neighbor",
                "合成证据：孤立右实体关联到右侧孤立邻居。",
                locator="https://example.invalid/isolated-right",
            ),
        ]
        input_path.write_text(
            "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
            encoding="utf-8",
        )
        input_before = input_path.read_bytes()
        input_before_hash = hashlib.sha256(input_before).hexdigest()
        input_check_path = artifacts / "input-unchanged.json"
        input_check_path.write_text(
            json.dumps(
                {
                    "path": str(input_path),
                    "sha256_before": input_before_hash,
                    "checked": False,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        try:
            medgraph = virtual_environment / "bin" / "medgraph"
            assert medgraph.is_file(), f"安装后缺少正式 CLI 入口：{medgraph}"
            shared = compare(
                medgraph,
                input_path,
                artifacts,
                environment,
                "shared-neighbor",
                left_id,
                right_id,
            )
            assert "- 状态：已找到共享邻居" in shared, shared
            assert f"### `共同邻居` (`{common_id}`)" in shared, shared
            assert (
                f"`{left_id}` (`{left_id}`) → `关联到` → `共同邻居` (`{common_id}`)" in shared
            ), shared
            assert (
                f"`共同邻居` (`{common_id}`) → `关联到` → `{right_id}` (`{right_id}`)" in shared
            ), shared
            assert second_homonym_id not in shared, "同名但 ID 不同的实体混入了按 ID 查询的结果"
            assert "左侧独有邻居" not in shared and "右侧独有邻居" not in shared, (
                "报告混入了不属于共同邻居的单方邻居"
            )

            left_evidence, right_evidence = shared.split("#### 右侧证据", maxsplit=1)
            assert "left-shared-source" in left_evidence
            assert "- 定位：未收录" in left_evidence, "左侧缺少 locator 时应明确显示未收录"
            assert "right-shared-source" in right_evidence
            assert "[HTTP(S) 来源](<https://example.invalid/right-evidence>)" in right_evidence
            assert "合成左侧证据：同名中心关联到共同邻居。" in left_evidence
            assert "合成右侧证据：共同邻居关联到右侧中心。" in right_evidence

            candidate_result = run(
                [
                    str(medgraph),
                    "evidence-graph",
                    "--input",
                    str(input_path),
                    "--entity",
                    "同名中心",
                    "--format",
                    "markdown",
                ],
                environment=environment,
            )
            save_process_result(candidate_result, artifacts, "homonym-candidates")
            assert candidate_result.returncode == 0, candidate_result.stderr
            assert left_id in candidate_result.stdout, candidate_result.stdout
            assert second_homonym_id in candidate_result.stdout, candidate_result.stdout

            ambiguous_output = artifacts / "homonym-rejected.md"
            ambiguous_result = run(
                [
                    str(medgraph),
                    "compare-entities",
                    "同名中心",
                    right_id,
                    str(input_path),
                    "--output",
                    str(ambiguous_output),
                ],
                environment=environment,
            )
            save_process_result(ambiguous_result, artifacts, "homonym-rejected")
            assert ambiguous_result.returncode == 2, ambiguous_result
            assert "存在歧义" in ambiguous_result.stderr
            assert left_id in ambiguous_result.stderr, ambiguous_result.stderr
            assert second_homonym_id in ambiguous_result.stderr, ambiguous_result.stderr
            assert not ambiguous_output.exists(), "名称输入被自动比较，未要求用户选择明确 ID"

            no_shared = compare(
                medgraph,
                input_path,
                artifacts,
                environment,
                "no-shared-neighbor",
                entity_id("isolated-left"),
                entity_id("isolated-right"),
            )
            assert "- 状态：已找到实体但没有共享邻居" in no_shared, no_shared
            assert "当前范围内没有共享邻居。" in no_shared, no_shared
            assert "左侧孤立邻居" not in no_shared and "右侧孤立邻居" not in no_shared
        finally:
            input_after_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()
            input_check_path.write_text(
                json.dumps(
                    {
                        "path": str(input_path),
                        "sha256_before": input_before_hash,
                        "sha256_after": input_after_hash,
                        "unchanged": input_before_hash == input_after_hash,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            assert input_before_hash == input_after_hash, "CLI 执行后合成输入文件内容发生变化"

    print("shared entity evidence smoke 通过：正式安装后的 medgraph CLI 比较共享邻居和两侧证据。")
    print(
        "已覆盖：反向关系方向、同名候选及名称拒绝、按 ID 隔离、无共同邻居、"
        "单侧缺少定位、过滤单方邻居。"
    )
    print(f"合成 JSONL、Markdown 输出、进程 stdout/stderr 和输入哈希核验已保留：{artifacts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
