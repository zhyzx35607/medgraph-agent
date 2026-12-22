"""CLI integration checks for start-only directed relation paths."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
RECORDS = REPOSITORY / "examples" / "relation_paths" / "records.jsonl"
START = "虚构模块甲"
BRANCHES = ("虚构模块乙", "虚构模块丁")


def _run_cli(*arguments: str | Path) -> subprocess.CompletedProcess[str]:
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


def _assert_relation_paths(output: str) -> None:
    lines = output.splitlines()
    for branch in BRANCHES:
        assert any(
            all(label in line for label in (START, branch, "虚构结果丙"))
            and line.index(START) < line.index(branch) < line.index("虚构结果丙")
            for line in lines
        ), f"missing ordered path through {branch}:\n{output}"

    for source_id, first_text, second_text, locator in (
        (
            "synthetic-relation-path-source-a",
            "完全虚构的演示资料甲记录：虚构模块甲指向虚构模块乙。",
            "完全虚构的演示资料甲还记录：虚构模块乙汇入虚构结果丙。",
            "examples/relation_paths/source-a.md",
        ),
        (
            "synthetic-relation-path-source-b",
            "完全虚构的演示资料乙记录：虚构模块甲绕行至虚构模块丁。",
            "完全虚构的演示资料乙还记录：虚构模块丁汇入虚构结果丙。",
            "examples/relation_paths/source-b.md",
        ),
    ):
        assert source_id in output
        assert locator in output
        assert first_text in output
        assert second_text in output
        assert output.index(first_text) < output.index(second_text)


def test_start_only_relation_paths_cli_shows_two_cited_branches_and_exports_markdown(tmp_path):
    queried = _run_cli(
        "relation-paths",
        START,
        "--input",
        RECORDS,
        "--max-hops",
        "2",
    )
    assert queried.returncode == 0, queried.stderr
    assert queried.stdout.strip()
    assert not queried.stdout.lstrip().startswith("{")
    _assert_relation_paths(queried.stdout)

    markdown_path = tmp_path / "relation-paths.md"
    exported = _run_cli(
        "relation-paths",
        START,
        "--input",
        RECORDS,
        "--max-hops",
        "2",
        "--format",
        "markdown",
        "--output",
        markdown_path,
    )
    assert exported.returncode == 0, exported.stderr
    assert not exported.stdout.strip()
    _assert_relation_paths(markdown_path.read_text(encoding="utf-8"))
