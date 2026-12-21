"""Verify the installed medgraph CLI can query a sanitized JSONL fixture."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUT_PATH = ROOT / "examples/evidence-graph/records.jsonl"
ENTITY_LABEL = "补水提醒计划"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _display(value: str, directory: Path) -> str:
    return value.replace(str(directory), "$TMPDIR/<isolated-directory>").replace(str(ROOT), "<repository>")


def _run(
    command: list[str], *, directory: Path, environment: dict[str, str], timeout: int
) -> subprocess.CompletedProcess[str]:
    printable_command = [_display(argument, directory) for argument in command]
    print(f"\n$ {shlex.join(printable_command)}", flush=True)
    result = subprocess.run(
        command,
        cwd=directory,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    print(f"[exit code {result.returncode}]", flush=True)
    if result.stderr:
        print(f"[stderr]\n{_display(result.stderr.rstrip(), directory)}", flush=True)
    _require(
        result.returncode == 0,
        f"Command failed: {result.stderr.strip() or result.stdout.strip()}",
    )
    return result


def _installed_cli(directory: Path, environment: dict[str, str]) -> Path:
    virtual_environment = directory / "venv"
    _run(
        [sys.executable, "-m", "venv", str(virtual_environment)],
        directory=directory,
        environment=environment,
        timeout=120,
    )
    executable_directory = virtual_environment / ("Scripts" if os.name == "nt" else "bin")
    python = executable_directory / ("python.exe" if os.name == "nt" else "python")
    wheel_directory = directory / "dist"
    _run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-cache-dir",
            "--no-deps",
            "--wheel-dir",
            str(wheel_directory),
            str(ROOT),
        ],
        directory=directory,
        environment=environment,
        timeout=600,
    )
    wheels = sorted(wheel_directory.glob("medgraph_agent-*.whl"))
    _require(len(wheels) == 1, f"Expected one medgraph-agent wheel, found {wheels!r}")
    _run(
        [str(python), "-m", "pip", "install", "--no-cache-dir", str(wheels[0])],
        directory=directory,
        environment=environment,
        timeout=600,
    )
    _run(
        [str(python), "-m", "pip", "check"],
        directory=directory,
        environment=environment,
        timeout=120,
    )
    imports = _run(
        [str(python), "-I", "-c", """\
import sys
from pathlib import Path

import evidence_graph
import medgraph_agent

for module in (medgraph_agent, evidence_graph):
    location = Path(module.__file__).resolve()
    if not location.is_relative_to(Path(sys.prefix).resolve()):
        raise RuntimeError(f"{module.__name__} was imported outside the virtual environment: {location}")
    print(f"{module.__name__}: {location}")
"""],
        directory=directory,
        environment=environment,
        timeout=120,
    )
    print(_display(imports.stdout.rstrip(), directory), flush=True)
    cli = executable_directory / ("medgraph.exe" if os.name == "nt" else "medgraph")
    _require(cli.is_file(), "Wheel installation did not create the medgraph command")
    return cli


def _validate_query(output: str) -> dict[str, object]:
    try:
        graph = json.loads(output)
    except json.JSONDecodeError as error:
        raise AssertionError(f"Installed CLI did not return valid JSON: {error}") from error

    _require(isinstance(graph, dict), "Evidence graph JSON must be an object")
    _require(graph.get("status") == "ok", f"Expected status 'ok', got {graph.get('status')!r}")
    nodes = graph.get("nodes")
    _require(isinstance(nodes, list) and nodes, "Fixture query returned no relationship nodes")
    labels_by_id = {
        node.get("id"): node.get("label") for node in nodes if isinstance(node, dict)
    }
    _require(
        any(
            node.get("label") == ENTITY_LABEL and node.get("is_center") is True
            for node in nodes
            if isinstance(node, dict)
        ),
        f"Query result has no center node for {ENTITY_LABEL}",
    )
    edges = graph.get("edges")
    _require(isinstance(edges, list) and edges, "Fixture query returned no relationships")
    resolved_provenance = [
        provenance
        for edge in edges
        if isinstance(edge, dict)
        for provenance in edge.get("provenance", [])
        if isinstance(provenance, dict)
        if provenance.get("resolution") == "resolved"
    ]
    _require(resolved_provenance, "Fixture relationships have no resolved provenance")

    expected_relationship = (
        ENTITY_LABEL,
        "关联",
        "头痛天数减少",
        "synthetic-hydration-pilot",
    )
    actual_relationships = {
        (
            labels_by_id.get(edge.get("subject_id")),
            edge.get("predicate"),
            labels_by_id.get(edge.get("object_id")),
            provenance.get("source_id"),
        )
        for edge in edges
        if isinstance(edge, dict)
        for provenance in edge.get("provenance", [])
        if isinstance(provenance, dict) and provenance.get("resolution") == "resolved"
    }
    _require(
        expected_relationship in actual_relationships,
        f"Expected resolved fixture relationship {expected_relationship!r}; "
        f"found {actual_relationships!r}",
    )
    return graph


def main() -> int:
    try:
        temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
        temp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="medgraph-clean-install-query-", dir=temp_root) as temporary:
            directory = Path(temporary)
            _require(not directory.is_relative_to(ROOT), "Query working directory must be outside the repository")
            environment = os.environ.copy()
            environment.pop("PYTHONPATH", None)
            environment.pop("PYTHONHOME", None)
            environment["PYTHONNOUSERSITE"] = "1"
            environment["TMPDIR"] = str(directory)
            environment["TMP"] = str(directory)
            environment["TEMP"] = str(directory)
            environment["PIP_NO_CACHE_DIR"] = "1"
            environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
            environment["PIP_NO_INPUT"] = "1"

            cli = _installed_cli(directory, environment)
            result = _run(
                [
                    str(cli),
                    "evidence-graph",
                    "--input",
                    str(INPUT_PATH),
                    "--entity",
                    ENTITY_LABEL,
                    "--depth",
                    "2",
                    "--format",
                    "json",
                ],
                directory=directory,
                environment=environment,
                timeout=120,
            )
            graph = _validate_query(result.stdout)
            provenance_count = sum(len(edge["provenance"]) for edge in graph["edges"])
            print(
                "Verified installed medgraph fixture relation: "
                f"{ENTITY_LABEL} --关联--> 头痛天数减少 "
                "[source=synthetic-hydration-pilot, resolution=resolved]; "
                f"{len(graph['nodes'])} nodes, {len(graph['edges'])} edges, "
                f"{provenance_count} provenance references.",
                flush=True,
            )
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError, ValueError) as error:
        print(f"Clean-install evidence graph smoke test failed: {error}", file=sys.stderr)
        return 1

    print("Clean-install evidence graph smoke test passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
