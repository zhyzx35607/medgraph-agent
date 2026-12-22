"""通过正式 CLI 验证概念路径的来源范围过滤。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIRECTORY = ROOT / "examples" / "source_scoped_paths"
INPUT = SAMPLE_DIRECTORY / "records.jsonl"
SOURCE_A = "synthetic-path-source-a"
SOURCE_B = "synthetic-path-source-b"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _assert_path(result: dict[str, object], records: tuple[dict[str, object], ...]) -> None:
    _require(result.get("status") == "ok", f"预期找到路径，实际状态为 {result.get('status')!r}")
    paths = result.get("paths")
    _require(isinstance(paths, list) and len(paths) == 1, "预期恰有一条合成路径")
    path = paths[0]
    _require(isinstance(path, dict), "路径结果格式无效")
    _require(path.get("hops") == len(records), "路径跳数与合成记录数不符")
    nodes = path.get("nodes")
    edges = path.get("edges")
    _require(isinstance(nodes, list) and len(nodes) == len(records) + 1, "路径节点数不符")
    _require(isinstance(edges, list) and len(edges) == len(records), "路径关系数不符")
    expected_labels = [records[0]["subject"], *(record["object"] for record in records)]
    _require([node.get("label") for node in nodes] == expected_labels, "路径节点或顺序不符")

    for edge, record in zip(edges, records, strict=True):
        _require(edge.get("predicate") == record["predicate"], "路径关系谓词不符")
        provenance = edge.get("provenance")
        _require(isinstance(provenance, list) and len(provenance) == 1, "关系出处数不符")
        citation = provenance[0]
        expected_citation = {
            "source_id": record["source_id"],
            "source_version": record["source_version"],
            "locator": record["locator"],
            "start": record.get("start", 0),
            "end": record.get("end", len(record["text"])),
            "text": record["text"],
            "resolution": "resolved",
        }
        _require(
            {field: citation.get(field) for field in expected_citation} == expected_citation,
            f"关系 {record['subject']} → {record['object']} 的逐条出处不符",
        )


def _verify(executable: str, directory: Path) -> None:
    records = tuple(
        json.loads(line)
        for line in INPUT.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    _require(len(records) == 2, "合成样例应恰有两条关系")
    _require([record["source_id"] for record in records] == [SOURCE_A, SOURCE_B], "来源样例顺序或 ID 不符")
    _require(records[0]["object_identity"] == records[1]["subject_identity"], "两条合成关系未共享中继节点")

    fixture_directory = directory / "examples" / "source_scoped_paths"
    fixture_directory.mkdir(parents=True)
    for filename in ("records.jsonl", "source-a.md", "source-b.md"):
        shutil.copy2(SAMPLE_DIRECTORY / filename, fixture_directory / filename)
    fixture = fixture_directory / "records.jsonl"
    original = fixture.read_bytes()

    environment = os.environ.copy()
    environment.pop("PYTHONHOME", None)
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    environment["PYTHONIOENCODING"] = "utf-8"

    def run_cli(*arguments: str) -> dict[str, object]:
        completed = subprocess.run(
            [executable, "concept-path", *arguments, "--input", str(fixture)],
            cwd=directory,
            env=environment,
            capture_output=True,
            check=False,
            encoding="utf-8",
            timeout=60,
        )
        if completed.returncode != 0:
            diagnostic = completed.stderr.strip() or completed.stdout.strip() or "无诊断信息"
            raise AssertionError(f"evidence-graph concept-path 退出码为 {completed.returncode}：{diagnostic}")
        try:
            value = json.loads(completed.stdout)
        except json.JSONDecodeError as error:
            raise AssertionError(f"CLI 未输出有效 JSON：{completed.stdout!r}") from error
        _require(isinstance(value, dict), "概念路径 JSON 顶层必须为对象")
        return value

    start, middle, end = records[0]["subject"], records[0]["object"], records[1]["object"]

    source_b_segment = run_cli(middle, records[1]["object"], "--source", SOURCE_B)
    _assert_path(source_b_segment, (records[1],))
    _require(source_b_segment.get("source_ids") == [SOURCE_B], "单来源查询未保留所选来源范围")

    source_a_segment = run_cli(start, middle, "--source", SOURCE_A)
    _assert_path(source_a_segment, (records[0],))
    _require(source_a_segment.get("source_ids") == [SOURCE_A], "单来源查询未保留所选来源范围")

    for source_id in (SOURCE_A, SOURCE_B):
        scoped = run_cli(start, end, "--max-hops", "2", "--source", source_id)
        _require(scoped.get("status") == "no_path" and scoped.get("paths") == [], f"仅选 {source_id} 时不应出现跨来源路径")
        _require(scoped.get("source_ids") == [source_id], "单来源无路径结果范围不符")

    combined = run_cli(
        start, end, "--max-hops", "2", "--source", SOURCE_A, "--source", SOURCE_B
    )
    _require(combined.get("source_ids") == [SOURCE_A, SOURCE_B], "多来源范围应稳定且完整")
    _assert_path(combined, records)
    _require(
        {citation["source_id"] for edge in combined["paths"][0]["edges"] for citation in edge["provenance"]}
        == {SOURCE_A, SOURCE_B},
        "多来源路径未按逐跳来源返回出处",
    )

    full_graph = run_cli(start, end, "--max-hops", "2")
    _require(full_graph.get("source_ids") is None, "省略来源参数时不应伪造来源限制")
    _assert_path(full_graph, records)

    unknown_id = "synthetic-path-source-not-present"
    unknown = run_cli(start, end, "--max-hops", "2", "--source", unknown_id)
    _require(unknown.get("status") == "unknown_source", "未知来源必须返回 unknown_source")
    _require(unknown.get("unknown_source_ids") == [unknown_id], "未知来源 ID 未在结果中回显")
    _require(unknown.get("source_ids") == [unknown_id] and unknown.get("paths") == [], "未知来源不得静默回退至全库")

    _require(fixture.read_bytes() == original, "来源过滤查询修改了 JSONL 输入")


def main() -> int:
    executable = shutil.which("evidence-graph") or shutil.which("medgraph")
    if executable is None:
        print("找不到 evidence-graph 或 medgraph 命令，请先按 README 安装项目。", file=sys.stderr)
        return 1

    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-source-filter-") as temporary:
            _verify(executable, Path(temporary))
    except (AssertionError, KeyError, OSError, subprocess.SubprocessError, ValueError) as error:
        print(f"来源限定概念路径冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("来源限定概念路径冒烟验证通过：单来源、来源并集、默认全库、出处隔离与未知来源均符合预期。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
