"""用已安装的 medgraph 命令验证带出处的有向概念路径。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples" / "concept_path" / "demo.jsonl"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _assert_path(result: dict, graph: dict, *records: dict) -> None:
    _require(result["status"] == "ok", f"查询应找到路径，实际状态为 {result['status']}")
    _require(len(result["paths"]) == 1, "查询应返回一条路径")
    path = result["paths"][0]
    entity_ids = {entity["label"]: entity["id"] for entity in graph["entities"]}
    labels = [records[0]["subject"], *(record["object"] for record in records)]
    nodes = [(node["label"], node["id"]) for node in path["nodes"]]
    _require(nodes == [(label, entity_ids[label]) for label in labels], f"路径节点或顺序不符：{labels}")
    _require(path["hops"] == len(records) == len(path["edges"]), f"路径跳数或关系数不符：{labels}")

    claim_ids = {
        (claim["subject_id"], claim["predicate"], claim["object_id"]): claim["id"]
        for claim in graph["claims"]
    }
    for edge, record in zip(path["edges"], records, strict=True):
        subject_id = entity_ids[record["subject"]]
        object_id = entity_ids[record["object"]]
        predicate = record["predicate"]
        expected_edge = {
            "id": claim_ids[subject_id, predicate, object_id],
            "subject_id": subject_id,
            "object_id": object_id,
            "predicate": predicate,
            "polarity": record["polarity"],
            "confidence": record["confidence"],
        }
        _require(
            {field: edge[field] for field in expected_edge} == expected_edge,
            f"关系字段不符：{record['subject']} → {record['object']}",
        )
        expected_citation = {
            field: record[field] for field in ("source_id", "source_version", "locator", "start", "end", "text")
        }
        expected_citation["resolution"] = "resolved"
        _require(len(edge["provenance"]) == 1, f"关系 {edge['id']} 应包含一条出处")
        citation = edge["provenance"][0]
        _require(
            {field: citation[field] for field in expected_citation} == expected_citation,
            f"关系 {edge['id']} 的出处字段不符",
        )


def _verify(executable: Path, directory: Path) -> None:
    original = INPUT.read_bytes()
    fixture = directory / INPUT.name
    fixture.write_bytes(original)
    first, second, unquoted = (json.loads(line) for line in original.splitlines() if line.strip())
    start, middle, end = first["subject"], first["object"], second["object"]
    _require(bool(first["text"] and second["text"]) and unquoted["text"] == "", "合成样例原文状态不符")

    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONIOENCODING"] = "utf-8"

    def run_cli(*arguments: str) -> str:
        result = subprocess.run(
            [str(executable), *arguments, "--input", str(fixture)],
            cwd=directory,
            env=environment,
            capture_output=True,
            check=False,
            encoding="utf-8",
            timeout=60,
        )
        if result.returncode != 0:
            diagnostic = result.stderr.strip() or result.stdout.strip() or "无诊断信息"
            raise AssertionError(f"medgraph {arguments[0]} 退出码为 {result.returncode}：{diagnostic}")
        return result.stdout

    graph_before = run_cli("evidence-graph", "--format", "json")
    graph = json.loads(graph_before)
    entity_ids = {entity["label"]: entity["id"] for entity in graph["entities"]}

    direct = json.loads(run_cli("concept-path", start, entity_ids[middle], "--max-hops", "1"))
    _assert_path(direct, graph, first)

    multi_hop = json.loads(run_cli("concept-path", start, end, "--max-hops", "2"))
    _assert_path(multi_hop, graph, first, second)

    report = directory / "concept-path.md"
    run_cli("concept-path", start, end, "--max-hops", "2", "--format", "markdown", "--output", str(report))
    markdown = report.read_text(encoding="utf-8")
    ordered_nodes = " → ".join(f"`{label}` (`{entity_ids[label]}`)" for label in (start, middle, end))
    _require(ordered_nodes in markdown, "Markdown 路径节点或顺序不符")
    for record in (first, second):
        _require(record["text"] in markdown, f"Markdown 缺少「{record['predicate']}」关系的原文片段")

    reverse = json.loads(run_cli("concept-path", end, start))
    _require(reverse["status"] == "no_path" and reverse["paths"] == [], "反向查询应返回无路径状态")

    bounded = json.loads(run_cli("concept-path", start, end, "--max-hops", "1"))
    _require(bounded["status"] == "no_path" and bounded["paths"] == [], "一跳限制内应找不到两跳路径")

    unknown = json.loads(run_cli("concept-path", start, "未收录的合成概念"))
    _require(unknown["status"] == "no_match" and unknown["paths"] == [], "未收录的终点应返回无匹配状态")

    missing = json.loads(run_cli("concept-path", start, unquoted["object"]))
    _assert_path(missing, graph, unquoted)
    missing_report = run_cli("concept-path", start, unquoted["object"], "--format", "markdown")
    _require("原文片段：未提供出处" in missing_report, "Markdown 缺少未提供原文片段的说明")

    _require(fixture.read_bytes() == original, "概念路径查询修改了 JSONL 输入")
    _require(
        run_cli("evidence-graph", "--format", "json") == graph_before,
        "概念路径查询改变了完整图谱导出的内容",
    )


def main() -> int:
    executable = shutil.which("medgraph")
    if executable is None:
        print("找不到 medgraph 命令，请先按 README 安装项目。", file=sys.stderr)
        return 1

    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-concept-path-") as temporary:
            _verify(Path(executable).resolve(), Path(temporary))
    except (AssertionError, KeyError, OSError, subprocess.SubprocessError, ValueError) as error:
        print(f"概念路径冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("概念路径冒烟验证通过：直接路径、两跳路径、不可达、无匹配、缺少原文与图谱导出一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
