"""全新安装后验证按来源检索关系及概念路径回归。

medgraph/evidence-graph source-relations QUERY --input JSONL --format json|markdown。
JSON 使用 status、sources、nodes、edges；歧义时 candidates 提供来源对象或来源 ID，
不返回关系。来源标题来自 JSONL 的 metadata.title；所有查询均调用安装后的正式 CLI。
JSONL 不能表示无出处关系，因此额外验证缺少来源的关系被正式导入器拒绝而非归到任意来源。
"""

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

SOURCE_COMMAND = "source-relations"
TITLE_QUERY = "合成医学关系研究"
SOURCES = (
    {
        "id": "SMOKE:source-a",
        "version": "synthetic-v1",
        "locator": "合成文献甲.md#结果",
        "metadata": {"title": f"{TITLE_QUERY}：甲组观察"},
    },
    {
        "id": "SMOKE:source-b",
        "version": "synthetic-v2",
        "locator": "https://example.invalid/source-b#results",
        "metadata": {"title": f"{TITLE_QUERY}：乙组观察"},
    },
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def save_result(
    artifacts: Path,
    name: str,
    command: list[str],
    stdout: str,
    stderr: str,
    exit_code: int | str,
) -> None:
    (artifacts / f"{name}.command.txt").write_text(shlex.join(command) + "\n", encoding="utf-8")
    (artifacts / f"{name}.stdout.txt").write_text(stdout, encoding="utf-8")
    (artifacts / f"{name}.stderr.txt").write_text(stderr, encoding="utf-8")
    (artifacts / f"{name}.exit-code.txt").write_text(str(exit_code) + "\n", encoding="utf-8")


def run(
    artifacts: Path,
    name: str,
    command: list[str],
    environment: dict[str, str],
    *,
    timeout: int = 90,
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command,
            cwd=artifacts,
            env=environment,
            capture_output=True,
            check=False,
            encoding="utf-8",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        stdout = error.stdout or b""
        stderr = error.stderr or b""
        save_result(
            artifacts,
            name,
            command,
            stdout.decode("utf-8", errors="replace") if isinstance(stdout, bytes) else stdout,
            stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else stderr,
            "timeout",
        )
        raise RuntimeError(f"命令 {name} 超过 {timeout} 秒；输出已保留") from error
    except OSError as error:
        save_result(artifacts, name, command, "", str(error), "not-started")
        raise
    save_result(artifacts, name, command, result.stdout, result.stderr, result.returncode)
    return result


def read_success(result: subprocess.CompletedProcess[str], name: str) -> dict[str, Any]:
    require(result.returncode == 0, f"{name} 失败（退出码 {result.returncode}）：\n{result.stderr}")
    require(not result.stderr, f"{name} 出现意外诊断：\n{result.stderr}")
    value = json.loads(result.stdout)
    require(isinstance(value, dict), f"{name} 应返回 JSON 对象")
    require(value.get("status") == "ok", f"{name} 状态不是 ok：{value.get('status')}")
    require("仅用于知识整理" in value.get("disclaimer", ""), f"{name} 缺少用途声明")
    return value


def make_records() -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for index, source in enumerate(SOURCES):
        shared_text = f"合成文献{'甲' if index == 0 else '乙'}的共同关系原文片段。"
        unique_text = f"合成文献{'甲' if index == 0 else '乙'}独有的路径关系原文片段。"
        for subject, predicate, object_label, text, polarity, confidence in (
            ("合成共同起点", "共同关联", "合成共同终点", shared_text, "supports", 0.8),
            (
                "合成路径起点" if index == 0 else "合成路径中点",
                "甲篇独有关联" if index == 0 else "乙篇独有关联",
                "合成路径中点" if index == 0 else "合成路径终点",
                unique_text,
                "supports" if index == 0 else "uncertain",
                0.7 if index == 0 else 0.6,
            ),
        ):
            prefix = "定位前缀："
            records.append(
                {
                    "source_id": source["id"],
                    "source_version": source["version"],
                    "locator": source["locator"],
                    "metadata": source["metadata"],
                    "subject": subject,
                    "predicate": predicate,
                    "object": object_label,
                    "polarity": polarity,
                    "confidence": confidence,
                    "text": prefix + text + "定位后缀。",
                    "start": len(prefix),
                    "end": len(prefix) + len(text),
                }
            )
    return records


def quote(record: dict[str, Any]) -> str:
    return record["text"][record["start"] : record["end"]]


def verify_edge(edge: dict[str, Any], record: dict[str, Any], entity_ids: dict[str, str]) -> None:
    expected = {
        "subject_id": entity_ids[record["subject"]],
        "predicate": record["predicate"],
        "object_id": entity_ids[record["object"]],
        "polarity": record["polarity"],
        "confidence": record["confidence"],
    }
    require({field: edge[field] for field in expected} == expected, f"关系字段或方向不符：{expected}")
    require(len(edge["provenance"]) == 1, f"关系 {edge['id']} 出处数量不符")
    citation = edge["provenance"][0]
    expected_citation = {
        field: record[field]
        for field in ("source_id", "source_version", "locator", "metadata", "start", "end")
    }
    expected_citation.update(text=quote(record), resolution="resolved")
    require(
        {field: citation[field] for field in expected_citation} == expected_citation,
        f"关系 {edge['id']} 的来源、定位或原文片段不符",
    )


def verify_source(
    result: dict[str, Any],
    source: dict[str, Any],
    records: list[dict[str, Any]],
    graph: dict[str, Any],
) -> None:
    require(result["sources"] == [source], f"检索混入其他来源：{result['sources']}")
    expected_records = [record for record in records if record["source_id"] == source["id"]]
    entity_ids = {entity["label"]: entity["id"] for entity in graph["entities"]}
    graph_claims = {claim["id"]: claim for claim in graph["claims"]}
    expected_claim_ids = {
        claim["id"]
        for claim in graph["claims"]
        if any(span["source_id"] == source["id"] for span in claim["provenance"])
    }
    edges = result["edges"]
    require(len(edges) == len(expected_records) == 2, f"来源 {source['id']} 应有两条关系")
    require({edge["id"] for edge in edges} == expected_claim_ids, f"来源 {source['id']} 的关系集合不符")
    for record in expected_records:
        matching = [
            edge
            for edge in edges
            if edge["subject_id"] == entity_ids[record["subject"]]
            and edge["predicate"] == record["predicate"]
            and edge["object_id"] == entity_ids[record["object"]]
        ]
        require(len(matching) == 1, f"来源 {source['id']} 缺少或重复了 {record['predicate']}")
        edge = matching[0]
        verify_edge(edge, record, entity_ids)
        require(
            edge["provenance"][0]["text"] == graph_claims[edge["id"]]["provenance"][0]["text"],
            f"来源 {source['id']} 的出处与完整图谱不一致",
        )
    expected_nodes = {edge[field] for edge in edges for field in ("subject_id", "object_id")}
    require({node["id"] for node in result["nodes"]} == expected_nodes, "来源关系节点混入其他文献的实体")
    verify_isolation(json.dumps(result, ensure_ascii=False), source, records)


def verify_isolation(serialized: str, source: dict[str, Any], records: list[dict[str, Any]]) -> None:
    for other in SOURCES:
        if other["id"] != source["id"]:
            require(other["id"] not in serialized, "来源查询泄漏了另一来源的标识")
            require(other["metadata"]["title"] not in serialized, "来源查询泄漏了另一来源的标题")
    for record in records:
        if record["source_id"] != source["id"]:
            require(quote(record) not in serialized, "来源查询泄漏了另一来源的原文")


def verify_source_markdown(markdown: str, source: dict[str, Any], records: list[dict[str, Any]]) -> None:
    for field in (source["id"], source["version"], source["metadata"]["title"], source["locator"]):
        require(field in markdown, f"来源 Markdown 缺少来源信息：{field}")
    require("仅用于知识整理" in markdown, "来源 Markdown 缺少用途声明")
    for record in records:
        if record["source_id"] == source["id"]:
            for field in ("subject", "predicate", "object"):
                require(record[field] in markdown, f"来源 Markdown 缺少关系字段：{record[field]}")
            require(quote(record) in markdown, "来源 Markdown 缺少对应关系的原文")
            require(
                f"[{record['start']}, {record['end']})" in markdown,
                "来源 Markdown 缺少对应原文的字符范围",
            )
    require(
        "定位前缀：" not in markdown and "定位后缀。" not in markdown, "来源 Markdown 未按出处范围截取原文"
    )
    if source["locator"].startswith("https://"):
        require(f"](<{source['locator']}>)" in markdown, "HTTP 来源定位未渲染为可点击链接")
    verify_isolation(markdown, source, records)


def verify_path(result: dict[str, Any], graph: dict[str, Any], records: list[dict[str, Any]]) -> None:
    paths = result["paths"]
    require(len(paths) == 1, "概念路径回归应返回唯一的两跳路径")
    path = paths[0]
    entity_ids = {entity["label"]: entity["id"] for entity in graph["entities"]}
    labels = ["合成路径起点", "合成路径中点", "合成路径终点"]
    require(
        [(node["label"], node["id"]) for node in path["nodes"]]
        == [(label, entity_ids[label]) for label in labels],
        "概念路径节点或顺序不符",
    )
    require(path["hops"] == len(path["edges"]) == 2, "概念路径跳数不符")
    for edge, record in zip(path["edges"], (records[1], records[3]), strict=True):
        verify_edge(edge, record, entity_ids)


def verify(artifacts: Path, temporary: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    staged_source = temporary / "source"
    staged_source.mkdir()
    for filename in ("pyproject.toml", "README.md"):
        shutil.copy2(repository / filename, staged_source / filename)
    for package in ("medgraph_agent", "src"):
        shutil.copytree(
            repository / package, staged_source / package, ignore=shutil.ignore_patterns("__pycache__")
        )

    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment.update(
        TMPDIR=str(temporary),
        PIP_CACHE_DIR=str(temporary / "pip-cache"),
        PYTHONPYCACHEPREFIX=str(temporary / "pycache"),
        PYTHONIOENCODING="utf-8",
        PYTHONNOUSERSITE="1",
    )
    virtual_environment = temporary / "venv"
    setup = run(
        artifacts, "create-venv", [sys.executable, "-m", "venv", str(virtual_environment)], environment
    )
    require(setup.returncode == 0, f"创建临时虚拟环境失败：\n{setup.stderr}")
    python = virtual_environment / "bin" / "python"
    install = run(
        artifacts,
        "install",
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-cache-dir",
            str(staged_source),
        ],
        environment,
        timeout=600,
    )
    require(install.returncode == 0, f"安装分发包失败：\n{install.stdout}\n{install.stderr}")
    layout = run(
        artifacts,
        "installed-layout",
        [
            str(python),
            "-I",
            "-c",
            (
                "import evidence_graph, json, medgraph_agent, sys; "
                "print(json.dumps({'prefix': sys.prefix, 'packages': "
                "[evidence_graph.__file__, medgraph_agent.__file__]}))"
            ),
        ],
        environment,
    )
    require(layout.returncode == 0 and not layout.stderr, f"安装位置验证失败：{layout.stderr}")
    installed = json.loads(layout.stdout)
    require(Path(installed["prefix"]) == virtual_environment, "安装位置验证未使用新虚拟环境")
    for package_path in installed["packages"]:
        require(Path(package_path).is_relative_to(virtual_environment), "查询包来自工作区而非安装分发包")

    executables = {name: str(virtual_environment / "bin" / name) for name in ("medgraph", "evidence-graph")}
    for name, executable in executables.items():
        require(Path(executable).is_file(), f"安装后缺少正式命令：{name}")

    records = make_records()
    input_path = artifacts / "synthetic-source-relations.jsonl"
    original = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records).encode("utf-8")
    input_path.write_bytes(original)
    original_hash = hashlib.sha256(original).hexdigest()
    (artifacts / "input-sha256-before.txt").write_text(original_hash + "\n", encoding="utf-8")

    def invoke(
        name: str, *arguments: str, executable: str = "medgraph"
    ) -> subprocess.CompletedProcess[str]:
        return run(
            artifacts, name, [executables[executable], *arguments, "--input", str(input_path)], environment
        )

    def source_query(
        name: str, query: str, *, executable: str = "medgraph"
    ) -> subprocess.CompletedProcess[str]:
        return invoke(name, SOURCE_COMMAND, query, "--format", "json", executable=executable)

    try:
        graph_before = invoke("graph-before", "evidence-graph", "--format", "json")
        require(
            graph_before.returncode == 0 and not graph_before.stderr,
            f"完整图谱导出失败：{graph_before.stderr}",
        )
        graph = json.loads(graph_before.stdout)
        require(graph["diagnostics"] == [], f"合成输入存在诊断：{graph['diagnostics']}")
        require(
            graph["sources"] == list(SOURCES) and len(graph["claims"]) == 4,
            "合成图谱未保留两篇来源和四条关系",
        )

        direct = read_success(
            invoke(
                "concept-path-direct", "concept-path", "合成路径起点", "合成路径终点", "--max-hops", "2"
            ),
            "既有 concept-path",
        )
        verify_path(direct, graph, records)
        path_report = invoke(
            "concept-path-markdown",
            "concept-path",
            "合成路径起点",
            "合成路径终点",
            "--max-hops",
            "2",
            "--format",
            "markdown",
        )
        require(path_report.returncode == 0 and not path_report.stderr, "概念路径 Markdown 回归失败")
        for record in (records[1], records[3]):
            require(quote(record) in path_report.stdout, "概念路径 Markdown 缺少对应关系的原文")
            require(record["source_id"] in path_report.stdout, "概念路径 Markdown 缺少对应来源标识")
            require(record["locator"] in path_report.stdout, "概念路径 Markdown 缺少对应定位")

        for index, source in enumerate(SOURCES):
            by_id = read_success(
                source_query(f"source-{index}-id", source["id"]), f"按来源 ID 检索 {source['id']}"
            )
            verify_source(by_id, source, records, graph)
            by_title = read_success(
                source_query(f"source-{index}-title", source["metadata"]["title"]),
                f"按中文标题检索 {source['id']}",
            )
            verify_source(by_title, source, records, graph)
            require(by_id["edges"] == by_title["edges"], "来源 ID 与中文标题检索的关系不同")
            standalone = read_success(
                source_query(f"source-{index}-standalone", source["id"], executable="evidence-graph"),
                f"独立 evidence-graph 检索 {source['id']}",
            )
            require(standalone == by_id, "两个正式入口的来源检索结果不同")
            standalone_title = read_success(
                source_query(
                    f"source-{index}-title-standalone",
                    source["metadata"]["title"],
                    executable="evidence-graph",
                ),
                f"独立 evidence-graph 按中文标题检索 {source['id']}",
            )
            require(standalone_title == by_title, "两个正式入口按中文标题检索的结果不同")
            markdown_path = artifacts / f"source-{index}.md"
            markdown_result = invoke(
                f"source-{index}-markdown",
                SOURCE_COMMAND,
                source["id"],
                "--format",
                "markdown",
                "--output",
                str(markdown_path),
            )
            require(
                markdown_result.returncode == 0
                and not markdown_result.stderr
                and not markdown_result.stdout,
                "来源 Markdown 文件导出失败或混入终端输出",
            )
            verify_source_markdown(markdown_path.read_text(encoding="utf-8"), source, records)

        ambiguous = source_query("ambiguous-title", TITLE_QUERY)
        ambiguity = json.loads(ambiguous.stdout)
        require(ambiguity.get("status") == "ambiguous", "模糊标题查询应明确返回 ambiguous 状态")
        require(not ambiguity.get("edges"), "歧义查询不应混合候选来源的关系")
        candidates = ambiguity["candidates"]
        candidate_ids = [
            candidate["id"] if isinstance(candidate, dict) else candidate for candidate in candidates
        ]
        require(
            len(candidate_ids) == 2 and set(candidate_ids) == {source["id"] for source in SOURCES},
            "歧义候选来源不符",
        )
        require(bool(ambiguous.stderr.strip()) or ambiguous.returncode != 0, "歧义查询缺少清晰诊断")
        for index, candidate_id in enumerate(candidate_ids):
            source = next(source for source in SOURCES if source["id"] == candidate_id)
            retried = read_success(
                source_query(f"candidate-{index}-retry", candidate_id), "使用返回候选 ID 重试"
            )
            verify_source(retried, source, records, graph)

        for name, query in (
            ("missing-source-id", "SMOKE:missing-source"),
            ("missing-source-title", "从未收录的合成文献标题"),
        ):
            missing = source_query(name, query)
            payload = json.loads(missing.stdout) if missing.stdout.strip() else {}
            require(
                missing.returncode != 0
                or bool(missing.stderr.strip())
                or payload.get("status") == "no_match",
                "无匹配来源不能静默成功",
            )
            require(payload.get("status") != "ok" and not payload.get("edges"), "无匹配查询返回了关系")

        unattributed_path = artifacts / "synthetic-unattributed-relation.jsonl"
        unattributed_record = {
            "subject": "合成路径起点",
            "predicate": "未附出处专属关系",
            "object": "合成路径终点",
            "text": "未附出处关系不得被挂到任意文献。",
            "polarity": "supports",
            "confidence": 0.5,
        }
        unattributed_bytes = original + (json.dumps(unattributed_record, ensure_ascii=False) + "\n").encode(
            "utf-8"
        )
        unattributed_path.write_bytes(unattributed_bytes)
        for index, source in enumerate(SOURCES):
            rejected = run(
                artifacts,
                f"unattributed-source-{index}",
                [executables["medgraph"], SOURCE_COMMAND, source["id"], "--input", str(unattributed_path)],
                environment,
            )
            require(rejected.returncode != 0, "未附出处关系未触发正式导入诊断")
            rejection = json.loads(rejected.stdout)
            verify_source(rejection, source, records, graph)
            require(
                unattributed_record["predicate"] not in rejected.stdout, "未附出处关系被归入文献关系结果"
            )
        require(unattributed_path.read_bytes() == unattributed_bytes, "正式 CLI 修改了未附出处关系测试输入")

        graph_after = invoke("graph-after", "evidence-graph", "--format", "json")
        require(graph_after.returncode == 0 and not graph_after.stderr, "查询后的完整图谱导出失败")
        require(graph_after.stdout == graph_before.stdout, "来源检索改变了完整图谱导出")
    finally:
        current = input_path.read_bytes()
        (artifacts / "input-sha256-after.txt").write_text(
            hashlib.sha256(current).hexdigest() + "\n", encoding="utf-8"
        )
        require(current == original, "正式 CLI 修改了合成 JSONL 输入")


def main() -> int:
    temporary_parent = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    temporary_parent.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="medgraph-source-relations-artifacts.", dir=temporary_parent))
    print(f"真实安装、命令、输出、退出码及输入哈希保留目录：{artifacts}", flush=True)
    print(f"正式来源查询：{SOURCE_COMMAND} QUERY --input JSONL --format json|markdown。", flush=True)
    try:
        with tempfile.TemporaryDirectory(
            prefix="medgraph-source-relations-smoke.", dir=temporary_parent
        ) as directory:
            verify(artifacts, Path(directory))
    except (AssertionError, KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        print(f"来源关系冒烟验证失败：{error}", file=sys.stderr)
        print(f"实际命令和诊断已保留：{artifacts}", file=sys.stderr)
        return 1
    print(
        "来源关系冒烟验证通过：ID / 中文标题、关系隔离、出处与链接、候选选择、无匹配、未附出处拒绝及路径回归。"
    )
    print(f"两个安装后的正式 CLI 均已验证；输入字节和完整图谱不变。证据目录：{artifacts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
