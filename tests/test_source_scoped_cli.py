"""CLI integration tests for repeatable evidence-source scoping."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]


def _record(source_id: str, subject: str, predicate: str, obj: str) -> dict[str, object]:
    text = f"{subject} {predicate} {obj}."
    return {
        "source_id": source_id,
        "source_version": "v1",
        "locator": f"https://example.test/{source_id}",
        "metadata": {"title": f"Source {source_id}"},
        "text": text,
        "start": 0,
        "end": len(text),
        "subject": subject,
        "predicate": predicate,
        "object": obj,
        "polarity": "supports",
        "confidence": 0.8,
    }


def _write_graph(path: Path) -> Path:
    records = (
        _record("source-a", "起点", "关联", "中间点"),
        _record("source-b", "起点", "关联", "干扰点"),
        _record("source-c", "中间点", "关联", "终点"),
    )
    path.write_text("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records), encoding="utf-8")
    return path


def _run_cli(*arguments: object) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    import_paths = [str(REPOSITORY / "src"), str(REPOSITORY)]
    if environment.get("PYTHONPATH"):
        import_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(import_paths)
    return subprocess.run(
        [sys.executable, "-m", "evidence_graph.cli", *map(str, arguments)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=REPOSITORY,
        env=environment,
        timeout=30,
        check=False,
    )


def test_regular_entity_query_filters_claims_and_each_claim_provenance(tmp_path):
    graph = _write_graph(tmp_path / "evidence.jsonl")

    result = _run_cli(
        "--input",
        graph,
        "--entity",
        "起点",
        "--depth",
        "2",
        "--source",
        "source-a",
        "--source",
        "source-c",
        "--format",
        "json",
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    labels_by_id = {node["id"]: node["label"] for node in payload["nodes"]}
    assert {
        (labels_by_id[edge["subject_id"]], labels_by_id[edge["object_id"]])
        for edge in payload["edges"]
    } == {("起点", "中间点"), ("中间点", "终点")}
    assert {source["id"] for source in payload["sources"]} == {"source-a", "source-c"}
    assert {
        span["source_id"]
        for edge in payload["edges"]
        for span in edge["provenance"]
    } == {"source-a", "source-c"}


def test_concept_path_query_unions_repeated_source_ids(tmp_path):
    graph = _write_graph(tmp_path / "evidence.jsonl")

    result = _run_cli(
        "concept-path",
        "起点",
        "终点",
        graph,
        "--max-hops",
        "2",
        "--source",
        "source-a",
        "--source",
        "source-c",
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ok"
    assert payload["source_ids"] == ["source-a", "source-c"]
    assert len(payload["paths"]) == 1
    assert [node["label"] for node in payload["paths"][0]["nodes"]] == ["起点", "中间点", "终点"]

    missing_link = _run_cli(
        "concept-path",
        "起点",
        "终点",
        graph,
        "--max-hops",
        "2",
        "--source",
        "source-a",
    )
    assert json.loads(missing_link.stdout)["status"] == "no_path"


def test_source_scoped_cli_reports_unknown_and_blank_source_ids(tmp_path):
    graph = _write_graph(tmp_path / "evidence.jsonl")

    unknown = _run_cli("--input", graph, "--entity", "起点", "--source", "missing-source")
    assert unknown.returncode == 2
    assert "未找到指定来源 ID：missing-source" in unknown.stderr

    blank = _run_cli("concept-path", "起点", "终点", graph, "--source", "  ")
    assert blank.returncode == 2
    assert "来源 ID 不能为空" in blank.stderr


def test_source_scoped_options_are_documented_in_chinese_help():
    regular = _run_cli("--help")
    concept_path = _run_cli("concept-path", "--help")

    assert regular.returncode == 0
    assert concept_path.returncode == 0
    for help_text in (regular.stdout, concept_path.stdout):
        assert "--source 来源ID" in help_text
        assert "可重复指定" in help_text
        assert "不指定时不限制来源" in help_text
