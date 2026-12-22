"""验证正式 medgraph CLI 的有向关系 JSON 查询及 GraphML 导出。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

GRAPHML_NAMESPACE = "http://graphml.graphdrawing.org/xmlns"


def graphml_tag(name: str) -> str:
    return f"{{{GRAPHML_NAMESPACE}}}{name}"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _records() -> list[dict[str, object]]:
    """Return a small directed graph that is independent of repository fixtures."""
    source = {
        "source_id": "synthetic-graphml-smoke-source",
        "source_version": "1",
        "locator": "synthetic-graphml-smoke.txt",
        "metadata": {"title": "GraphML 冒烟合成来源"},
    }
    return [
        {
            **source,
            "text": "合成冒烟资料记录：合成起点关联到合成中点。",
            "subject": "合成起点",
            "subject_identity": "synthetic-graphml-smoke:node-start",
            "predicate": "关联到",
            "object": "合成中点",
            "object_identity": "synthetic-graphml-smoke:node-middle",
            "polarity": "supports",
            "confidence": 0.91,
        },
        {
            **source,
            "text": "合成冒烟资料记录：合成中点导致合成终点。",
            "subject": "合成中点",
            "subject_identity": "synthetic-graphml-smoke:node-middle",
            "predicate": "导致",
            "object": "合成终点",
            "object_identity": "synthetic-graphml-smoke:node-end",
            "polarity": "uncertain",
            "confidence": 0.63,
        },
    ]


def _write_fixture(path: Path) -> bytes:
    content = "".join(
        json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n" for record in _records()
    ).encode("utf-8")
    path.write_bytes(content)
    return content


def _run_cli(executable: Path, directory: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        [str(executable), *arguments],
        cwd=directory,
        env=environment,
        capture_output=True,
        check=False,
        encoding="utf-8",
        timeout=60,
    )
    diagnostic = result.stderr.strip() or result.stdout.strip() or "无诊断信息"
    require(result.returncode == 0, f"medgraph 命令退出码为 {result.returncode}：{diagnostic}")
    return result


def _install_cli(repository: Path, temporary: Path) -> Path:
    source = temporary / "source"
    source.mkdir()
    for filename in ("pyproject.toml", "README.md"):
        shutil.copy2(repository / filename, source / filename)
    for directory in ("medgraph_agent", "src"):
        shutil.copytree(repository / directory, source / directory)

    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONIOENCODING"] = "utf-8"
    virtual_environment = temporary / "venv"
    virtual_environment_result = subprocess.run(
        [sys.executable, "-m", "venv", str(virtual_environment)],
        cwd=temporary,
        env=environment,
        capture_output=True,
        check=False,
        encoding="utf-8",
        timeout=60,
    )
    diagnostic = (
        virtual_environment_result.stderr.strip()
        or virtual_environment_result.stdout.strip()
        or "无诊断信息"
    )
    require(
        virtual_environment_result.returncode == 0,
        f"创建临时 Python 环境失败：{diagnostic}",
    )
    scripts_directory = virtual_environment / ("Scripts" if os.name == "nt" else "bin")
    python = scripts_directory / ("python.exe" if os.name == "nt" else "python")
    install = subprocess.run(
        [str(python), "-m", "pip", "install", "--disable-pip-version-check", str(source)],
        cwd=temporary,
        env=environment,
        capture_output=True,
        check=False,
        encoding="utf-8",
        timeout=180,
    )
    diagnostic = install.stderr.strip() or install.stdout.strip() or "无诊断信息"
    require(install.returncode == 0, f"临时安装 medgraph 失败：{diagnostic}")
    executable = scripts_directory / ("medgraph.exe" if os.name == "nt" else "medgraph")
    require(executable.is_file(), f"临时安装未生成 medgraph 命令：{executable}")
    return executable


def _data(element: ET.Element, keys: dict[str, str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for item in element.findall(graphml_tag("data")):
        key = keys.get(item.attrib.get("key", ""), item.attrib.get("key", ""))
        values[key] = item.text or ""
    return values


def _parse_graphml(path: Path) -> tuple[ET.Element, dict[str, str], ET.Element, list[ET.Element], list[ET.Element]]:
    require(path.is_file(), f"GraphML 文件未生成：{path}")
    require(path.stat().st_size > 0, "GraphML 文件为空")
    root = ET.parse(path).getroot()
    require(root.tag == graphml_tag("graphml"), "GraphML 根元素或命名空间不符")
    keys: dict[str, str] = {}
    for key in root.findall(graphml_tag("key")):
        key_id = key.attrib.get("id")
        attr_name = key.attrib.get("attr.name")
        require(bool(key_id and attr_name), "GraphML key 缺少 id 或 attr.name")
        keys[key_id] = attr_name
    graph = root.find(graphml_tag("graph"))
    require(graph is not None, "GraphML 缺少 graph 元素")
    require(graph.attrib.get("edgedefault") == "directed", "GraphML 图必须声明 directed")
    nodes = list(graph.findall(graphml_tag("node")))
    edges = list(graph.findall(graphml_tag("edge")))
    return root, keys, graph, nodes, edges


def verify(executable: Path, directory: Path) -> None:
    fixture = directory / "records.jsonl"
    original = _write_fixture(fixture)
    query = "合成起点"

    json_result = _run_cli(
        executable,
        directory,
        "evidence-graph",
        "--input",
        str(fixture),
        "--entity",
        query,
        "--depth",
        "2",
        "--format",
        "json",
    )
    graph = json.loads(json_result.stdout)
    require(graph.get("status") == "ok", f"JSON 查询状态不符：{graph.get('status')}")
    json_nodes = graph.get("nodes")
    json_edges = graph.get("edges")
    require(isinstance(json_nodes, list) and len(json_nodes) == 3, "JSON 查询应返回三个节点")
    require(isinstance(json_edges, list) and len(json_edges) == 2, "JSON 查询应返回两条关系")
    expected_labels = {"合成起点", "合成中点", "合成终点"}
    require({node.get("label") for node in json_nodes} == expected_labels, "JSON 节点集合不符")
    ids_by_label = {node["label"]: node["id"] for node in json_nodes}
    expected_relationships = {
        (ids_by_label["合成起点"], ids_by_label["合成中点"], "关联到", "supports", 0.91),
        (ids_by_label["合成中点"], ids_by_label["合成终点"], "导致", "uncertain", 0.63),
    }
    actual_relationships = {
        (edge["subject_id"], edge["object_id"], edge["predicate"], edge["polarity"], edge["confidence"])
        for edge in json_edges
    }
    require(actual_relationships == expected_relationships, "JSON 关系方向、谓词、极性或置信度不符")

    output = directory / "graph.graphml"
    graphml_result = _run_cli(
        executable,
        directory,
        "evidence-graph",
        "--input",
        str(fixture),
        "--entity",
        query,
        "--depth",
        "2",
        "--format",
        "graphml",
        "--output",
        str(output),
    )
    require(not graphml_result.stdout.strip(), "指定 --output 后 GraphML 不应写到标准输出")
    _, keys, graph_element, xml_nodes, xml_edges = _parse_graphml(output)
    require(len(xml_nodes) == len(json_nodes), "GraphML 节点数量与 JSON 不符")
    require(len(xml_edges) == len(json_edges), "GraphML 边数量与 JSON 不符")

    graph_values = _data(graph_element, keys)
    require(
        graph_values.get("schema_version") == graph.get("schema_version"),
        "GraphML schema_version 与 JSON 不符",
    )
    require(graph_values.get("disclaimer") == graph.get("disclaimer"), "GraphML disclaimer 与 JSON 不符")
    require(graph_values.get("query") == graph.get("query"), "GraphML query 与 JSON 不符")
    require(int(graph_values["depth"]) == graph.get("depth"), "GraphML depth 与 JSON 不符")
    require(graph_values.get("status") == graph.get("status"), "GraphML status 与 JSON 不符")
    require(
        json.loads(graph_values["matched_entity_ids"]) == graph.get("matched_entity_ids"),
        "GraphML matched_entity_ids 与 JSON 不符",
    )
    require(json.loads(graph_values["sources"]) == graph.get("sources"), "GraphML sources 与 JSON 不符")
    require(
        json.loads(graph_values["diagnostics"]) == graph.get("diagnostics"),
        "GraphML diagnostics 与 JSON 不符",
    )

    json_node_by_id = {node["id"]: node for node in json_nodes}
    xml_node_by_graphml_id = {node.attrib.get("id"): node for node in xml_nodes}
    require(len(xml_node_by_graphml_id) == len(xml_nodes), "GraphML 节点 ID 缺失或重复")
    xml_node_by_entity_id: dict[str, ET.Element] = {}
    entity_id_by_graphml_id: dict[str, str] = {}
    for graphml_id, node in xml_node_by_graphml_id.items():
        require(graphml_id is not None, "GraphML 节点缺少 ID")
        values = _data(node, keys)
        entity_id = values.get("entity_id")
        require(bool(entity_id), f"GraphML 节点 {graphml_id} 缺少 entity_id")
        require(entity_id not in xml_node_by_entity_id, f"GraphML entity_id 重复：{entity_id}")
        xml_node_by_entity_id[entity_id] = node
        entity_id_by_graphml_id[graphml_id] = entity_id
    require(set(xml_node_by_entity_id) == set(json_node_by_id), "GraphML 节点 ID 集合与 JSON 不符")
    for entity_id, node in xml_node_by_entity_id.items():
        expected = json_node_by_id[entity_id]
        values = _data(node, keys)
        require(values.get("label") == expected["label"], f"节点 {entity_id} 标签不符")
        require(values.get("kind") == expected["kind"], f"节点 {entity_id} kind 不符")
        require(
            values.get("normalized_label") == expected["normalized_label"],
            f"节点 {entity_id} normalized_label 不符",
        )
        require(json.loads(values["aliases"]) == expected["aliases"], f"节点 {entity_id} aliases 不符")
        require(int(values["depth"]) == expected["depth"], f"节点 {entity_id} depth 不符")
        require(
            values.get("is_center") == ("true" if expected["is_center"] else "false"),
            f"节点 {entity_id} is_center 不符",
        )

    json_edge_by_id = {edge["id"]: edge for edge in json_edges}
    require(len(json_edge_by_id) == len(json_edges), "JSON 关系 ID 重复")
    xml_edge_by_graphml_id = {edge.attrib.get("id"): edge for edge in xml_edges}
    require(len(xml_edge_by_graphml_id) == len(xml_edges), "GraphML 边 ID 缺失或重复")
    xml_edge_by_claim_id: dict[str, ET.Element] = {}
    for graphml_id, edge in xml_edge_by_graphml_id.items():
        require(graphml_id is not None, "GraphML 边缺少 ID")
        values = _data(edge, keys)
        claim_id = values.get("claim_id")
        require(bool(claim_id), f"GraphML 边 {graphml_id} 缺少 claim_id")
        require(claim_id not in xml_edge_by_claim_id, f"GraphML claim_id 重复：{claim_id}")
        xml_edge_by_claim_id[claim_id] = edge
    require(set(xml_edge_by_claim_id) == set(json_edge_by_id), "GraphML 边 ID 集合与 JSON 不符")
    for edge_id, edge in xml_edge_by_claim_id.items():
        expected = json_edge_by_id[edge_id]
        values = _data(edge, keys)
        source_id = entity_id_by_graphml_id.get(edge.attrib.get("source", ""))
        target_id = entity_id_by_graphml_id.get(edge.attrib.get("target", ""))
        require(source_id == expected["subject_id"], f"边 {edge_id} source 方向不符")
        require(target_id == expected["object_id"], f"边 {edge_id} target 方向不符")
        require(values.get("predicate") == expected["predicate"], f"边 {edge_id} 谓词不符")
        require(values.get("polarity") == expected["polarity"], f"边 {edge_id} 极性不符")
        require(float(values["confidence"]) == expected["confidence"], f"边 {edge_id} 置信度不符")
        require(
            values.get("interpretation") == expected["interpretation"],
            f"边 {edge_id} interpretation 不符",
        )
        require(
            json.loads(values["provenance"]) == expected["provenance"],
            f"边 {edge_id} 出处与 JSON 查询不符",
        )
        require(
            json.loads(values["source_ids"])
            == [reference["source_id"] for reference in expected["provenance"]],
            f"边 {edge_id} source_ids 与 JSON 不符",
        )
        require(
            json.loads(values["source_versions"])
            == [reference["source_version"] for reference in expected["provenance"]],
            f"边 {edge_id} source_versions 与 JSON 不符",
        )
        require(values.get("source_id") == "synthetic-graphml-smoke-source", f"边 {edge_id} 缺少来源 ID")
        require(values.get("source_version") == "1", f"边 {edge_id} 缺少来源版本")

    require(fixture.read_bytes() == original, "GraphML 查询修改了 JSONL 输入")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-graphml-export-") as temporary:
            temporary_path = Path(temporary)
            repository = Path(__file__).resolve().parent.parent
            executable = _install_cli(repository, temporary_path)
            verify(executable, temporary_path)
    except (
        AssertionError,
        KeyError,
        OSError,
        subprocess.SubprocessError,
        ValueError,
        ET.ParseError,
    ) as error:
        print(f"GraphML 导出冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("GraphML 导出冒烟验证通过：JSON 查询、节点和有向关系属性、GraphML 文件及输入只读性。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
