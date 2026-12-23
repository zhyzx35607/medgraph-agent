"""Smoke-test the installed CLI against the committed synthetic comparison graph."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def entity_id(identity: str) -> str:
    digest = hashlib.sha256(f"concept\x1f{identity}".encode()).hexdigest()[:20]
    return f"entity:{digest}"


def run(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout: int = 90,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        check=False,
        cwd=cwd,
        encoding="utf-8",
        env=environment,
        timeout=timeout,
    )


def save_process_result(result: subprocess.CompletedProcess[str], artifacts: Path, name: str) -> None:
    (artifacts / f"{name}.stdout.txt").write_text(result.stdout, encoding="utf-8")
    (artifacts / f"{name}.stderr.txt").write_text(result.stderr, encoding="utf-8")
    (artifacts / f"{name}.exit-code.txt").write_text(f"{result.returncode}\n", encoding="utf-8")


def compare_command(
    medgraph: Path,
    input_path: Path,
    left_query: str,
    right_query: str,
    output_path: Path | None = None,
) -> list[str]:
    command = [str(medgraph), "compare-entities", left_query, right_query, str(input_path)]
    if output_path is not None:
        command.extend(("--output", str(output_path)))
    return command


def run_report(
    medgraph: Path,
    input_path: Path,
    artifacts: Path,
    environment: dict[str, str],
    name: str,
    left_query: str,
    right_query: str,
) -> str:
    output_path = artifacts / f"{name}.md"
    result = run(
        compare_command(medgraph, input_path, left_query, right_query, output_path),
        cwd=artifacts,
        environment=environment,
    )
    save_process_result(result, artifacts, name)
    require(result.returncode == 0, f"{name} 失败（退出码 {result.returncode}）：{result.stderr}")
    require(not result.stdout, f"{name} 使用 --output 时 stdout 应为空：{result.stdout}")
    require(not result.stderr, f"{name} 不应产生 stderr：{result.stderr}")
    require(output_path.is_file(), f"CLI 未生成 Markdown：{output_path}")
    return output_path.read_text(encoding="utf-8")


def install_cli(repository: Path, artifacts: Path, environment: dict[str, str]) -> Path:
    staged_source = artifacts / "staged-source"
    staged_source.mkdir()
    shutil.copy2(repository / "pyproject.toml", staged_source / "pyproject.toml")
    shutil.copy2(repository / "README.md", staged_source / "README.md")
    shutil.copytree(repository / "medgraph_agent", staged_source / "medgraph_agent")
    shutil.copytree(repository / "src", staged_source / "src")

    virtual_environment = artifacts / "venv"
    setup = run(
        [sys.executable, "-m", "venv", str(virtual_environment)],
        cwd=artifacts,
        environment=environment,
    )
    (artifacts / "venv-setup.log").write_text(setup.stdout + setup.stderr, encoding="utf-8")
    require(setup.returncode == 0, f"创建独立安装环境失败：{setup.stderr}")

    python = virtual_environment / "bin" / "python"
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
        cwd=artifacts,
        environment=environment,
        timeout=600,
    )
    (artifacts / "install.log").write_text(install.stdout + install.stderr, encoding="utf-8")
    require(install.returncode == 0, f"安装 staged MedGraph 失败：{install.stderr}")

    medgraph = virtual_environment / "bin" / "medgraph"
    require(medgraph.is_file(), f"安装后缺少正式 CLI 入口：{medgraph}")
    return medgraph


def main() -> int:
    repository = Path(__file__).resolve().parents[1]
    temporary_parent = Path(os.environ.get("TMPDIR", "/tmp"))
    temporary_parent.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="medgraph-shared-neighbors.", dir=temporary_parent))
    print(f"真实 CLI 产物保留目录：{artifacts}", flush=True)

    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["TMPDIR"] = str(artifacts)
    environment["PIP_CACHE_DIR"] = str(artifacts / "pip-cache")
    environment["PYTHONPYCACHEPREFIX"] = str(artifacts / "pycache")

    committed_fixture = repository / "examples" / "shared_neighbors" / "records.jsonl"
    input_path = artifacts / "records.jsonl"
    shutil.copy2(committed_fixture, input_path)
    input_before = input_path.read_bytes()

    left_id = entity_id("shared-neighbors:center-left")
    right_id = entity_id("shared-neighbors:center-right")
    neighbor_id = entity_id("shared-neighbors:common-neighbor")
    ambiguous_id_a = entity_id("shared-neighbors:ambiguous-center-a")
    ambiguous_id_b = entity_id("shared-neighbors:ambiguous-center-b")

    try:
        medgraph = install_cli(repository, artifacts, environment)

        help_result = run(
            [str(medgraph), "compare-entities", "--help"], cwd=artifacts, environment=environment
        )
        save_process_result(help_result, artifacts, "compare-help")
        require(help_result.returncode == 0, f"比较命令帮助失败：{help_result.stderr}")
        require("左侧实体查询" in help_result.stdout, "CLI 帮助未说明实体查询参数")
        require("将 Markdown 内容写入文件" in help_result.stdout, "CLI 帮助未说明 Markdown 输出选项")

        shared = run_report(
            medgraph, input_path, artifacts, environment, "shared-neighbors", "中心甲", "中心乙"
        )
        terminal = run(
            compare_command(medgraph, input_path, "中心甲", "中心乙"),
            cwd=artifacts,
            environment=environment,
        )
        save_process_result(terminal, artifacts, "shared-neighbors-terminal")
        require(terminal.returncode == 0, f"终端比较失败：{terminal.stderr}")
        require(not terminal.stderr, f"终端比较产生 stderr：{terminal.stderr}")
        require(terminal.stdout == shared, "终端结果与保存的 Markdown 内容不一致")

        require("- 状态：已找到共享邻居" in shared, shared)
        require(f"### `共同节点` (`{neighbor_id}`)" in shared, shared)
        require(
            f"`中心甲` (`{left_id}`) → `连接` → `共同节点` (`{neighbor_id}`)" in shared,
            "左侧第一条证据的关系方向或实体 ID 不符",
        )
        require(
            f"`共同节点` (`{neighbor_id}`) → `指向` → `中心乙` (`{right_id}`)" in shared,
            "右侧指向关系的方向或实体 ID 不符",
        )
        require(
            f"`中心乙` (`{right_id}`) → `连接` → `共同节点` (`{neighbor_id}`)" in shared,
            "右侧反向关系的方向或实体 ID 不符",
        )
        require("左侧方向 | 右侧关系类型" in shared, "Markdown 缺少两侧方向比较列")
        require("中心 → 共同关联" in shared and "共同关联 → 中心" in shared, "方向对照遗漏")
        require(
            "谓词对照 | 方向对照" in shared and "不同 | 部分相同" in shared,
            "比较结果未区分谓词差异与部分相同的方向",
        )
        require(ambiguous_id_a not in shared and ambiguous_id_b not in shared, "歧义中心混入比较结果")

        left_block, right_block = shared.split("#### 右侧证据", maxsplit=1)
        for expected in (
            "synthetic-shared-neighbors-a",
            "synthetic-shared-neighbors-b",
            "examples/shared_neighbors/source-a.md",
            "examples/shared_neighbors/source-b.md",
            "合成来源甲记录：中心甲通过一条有向记录连接到共同节点。",
            "合成来源乙记录：中心甲别名与共同节点之间也记有一条不同来源的连接。",
        ):
            require(expected in left_block, f"左侧报告缺少来源或原文细节：{expected}")
        for expected in (
            "synthetic-shared-neighbors-b",
            "synthetic-shared-neighbors-c",
            "examples/shared_neighbors/source-b.md",
            "examples/shared_neighbors/source-c.md",
            "合成来源乙记录：共同节点指向中心乙，方向与上一侧的记录相反。",
            "合成来源丙记录：中心乙也以相反方向连接到共同节点。",
        ):
            require(expected in right_block, f"右侧报告缺少来源或原文细节：{expected}")

        alias = run_report(
            medgraph,
            input_path,
            artifacts,
            environment,
            "unique-alias",
            "中心甲别名",
            "中心乙",
        )
        require("- 左侧查询：`中心甲别名`" in alias, "唯一别名未解析到左侧实体")
        require(f"### `共同节点` (`{neighbor_id}`)" in alias, alias)
        require("左侧专属节点" not in alias, "别名比较错误纳入非共享邻居")

        ambiguous_output = artifacts / "ambiguous-name.md"
        ambiguous = run(
            compare_command(medgraph, input_path, "同名中心", "中心乙", ambiguous_output),
            cwd=artifacts,
            environment=environment,
        )
        save_process_result(ambiguous, artifacts, "ambiguous-name")
        require(ambiguous.returncode == 2, f"歧义名称应被拒绝：{ambiguous.stderr}")
        require("存在歧义" in ambiguous.stderr, f"歧义提示不明确：{ambiguous.stderr}")
        require(ambiguous_id_a in ambiguous.stderr, f"歧义错误缺少第一个候选 ID：{ambiguous.stderr}")
        require(ambiguous_id_b in ambiguous.stderr, f"歧义错误缺少第二个候选 ID：{ambiguous.stderr}")
        require(not ambiguous_output.exists(), "歧义名称未拒绝并意外生成了报告")

        no_common = run_report(
            medgraph,
            input_path,
            artifacts,
            environment,
            "no-common-neighbors",
            "无共同左侧",
            "无共同右侧",
        )
        require("- 状态：已找到实体但没有共享邻居" in no_common, no_common)
        require("当前范围内没有共享邻居。" in no_common, no_common)
        require(
            "左侧专属节点" not in no_common and "右侧专属节点" not in no_common,
            "无共享邻居的报告错误纳入单方邻居",
        )
    finally:
        input_after = input_path.read_bytes()
        unchanged = input_after == input_before
        (artifacts / "input-unchanged.json").write_text(
            json.dumps(
                {
                    "committed_fixture": str(committed_fixture),
                    "input_path": str(input_path),
                    "sha256": hashlib.sha256(input_before).hexdigest(),
                    "unchanged": unchanged,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        require(unchanged, "CLI 执行后合成输入文件字节发生变化")

    print("shared-neighbors smoke passed: installed medgraph CLI read the committed synthetic graph.")
    print("Covered: terminal/Markdown parity, directions, sources, aliases, ambiguity, and no-common result.")
    print(f"Synthetic fixture, reports, process output, and input checksum: {artifacts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
