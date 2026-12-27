"""Exercise bounded relationship expansion and portable graph exports."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from evidence_graph.ingest import ingest_records
from evidence_graph.models import Claim, Entity, EvidenceGraph, EvidenceSource, ProvenanceSpan
from evidence_graph.relationships import (
    compare_entities,
    compare_relation_sources,
    expand_relationships,
    render_comparison_markdown,
    render_graphml,
    render_html,
    render_json,
    render_markdown,
    render_mermaid,
    render_relation_source_comparison_markdown,
)

REPOSITORY = Path(__file__).resolve().parents[1]


class _GraphHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.graph_json = []
        self.scripts = []
        self.node_ids = set()
        self.edge_ids = set()
        self.element_ids = set()
        self.tags = []
        self.external_scripts = []
        self.visible_text = []
        self._script = None
        self._is_graph_data = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.tags.append(tag)
        self.element_ids.add(attributes.get("id"))
        if tag == "button" and "data-node-id" in attributes:
            self.node_ids.add(attributes["data-node-id"])
        if tag == "button" and "data-edge-id" in attributes:
            self.edge_ids.add(attributes["data-edge-id"])
        if tag == "script":
            self._script = []
            self._is_graph_data = attributes.get("id") == "graph-data"
            if self._is_graph_data:
                assert attributes.get("type") == "application/json"
            if attributes.get("src"):
                self.external_scripts.append(attributes["src"])

    def handle_data(self, data):
        if self._script is None:
            self.visible_text.append(data)
        else:
            self._script.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._script is not None:
            content = "".join(self._script)
            if self._is_graph_data:
                self.graph_json.append(content)
            else:
                self.scripts.append(content)
            self._script = None


def _record(source_id, version, subject, obj, quote, *, polarity="supports", confidence=0.7):
    prefix = "背景文字。"
    return {
        "source_id": source_id,
        "source_version": version,
        "locator": f"documents/{source_id}-{version}.md#results",
        "metadata": {"title": f"合成研究 {source_id} {version}"},
        "text": prefix + quote + "附录略。",
        "start": len(prefix),
        "end": len(prefix) + len(quote),
        "subject": subject,
        "predicate": "关联",
        "object": obj,
        "polarity": polarity,
        "confidence": confidence,
    }


@pytest.fixture
def evidence_records():
    return [
        _record("paper-a", "v1", "药物甲", "症状乙", "药物甲与症状乙的关联得到支持。", confidence=0.75),
        _record("paper-a", "v2", "药物甲", "症状乙", "药物甲与症状乙的关联未得到支持。",
                polarity="refutes", confidence=0.9),
        _record("paper-b", "v1", "暴露丙", "药物甲", "暴露丙与药物甲有关联。"),
        _record("paper-c", "v1", "症状乙", "结局丁", "症状乙与结局丁的关联尚不确定。", polarity="uncertain"),
        _record("paper-d", "v1", "结局丁", "远端戊", "结局丁与远端戊有关联。"),
        _record("paper-e", "v1", "独立己", "独立庚", "独立己与独立庚有关联。"),
    ]


@pytest.fixture
def graph(evidence_records):
    return ingest_records(evidence_records)


def _run_cli(*arguments, input_text="", module="evidence_graph.cli"):
    environment = os.environ.copy()
    import_paths = [str(REPOSITORY / "src"), str(REPOSITORY)]
    if environment.get("PYTHONPATH"):
        import_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(import_paths)
    return subprocess.run(
        [sys.executable, "-m", module, *map(str, arguments)],
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=REPOSITORY,
        env=environment,
        timeout=30,
        check=False,
    )


def _jsonl(records):
    return "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n"


def test_expansion_traverses_both_directions_and_preserves_directed_claims(graph):
    before = graph.stable_json()
    one = expand_relationships(graph, "  药物甲  ", depth=1)
    two = expand_relationships(graph, "药物甲", depth=2)

    assert one.status == "ok"
    assert {node.label: node.depth for node in one.nodes} == {"药物甲": 0, "症状乙": 1, "暴露丙": 1}
    assert {node.id for node in one.nodes if node.is_center} == set(one.matched_entity_ids)
    labels = {node.id: node.label for node in one.nodes}
    assert {
        (labels[edge.subject_id], labels[edge.object_id], edge.polarity)
        for edge in one.edges
    } == {
        ("药物甲", "症状乙", "supports"),
        ("药物甲", "症状乙", "refutes"),
        ("暴露丙", "药物甲", "supports"),
    }
    assert {node.label: node.depth for node in two.nodes} == {
        "药物甲": 0, "症状乙": 1, "暴露丙": 1, "结局丁": 2,
    }
    assert len(two.edges) == 4
    by_id = expand_relationships(graph, one.matched_entity_ids[0], 1)
    assert by_id.nodes == one.nodes
    assert by_id.edges == one.edges
    assert by_id.matched_entity_ids == one.matched_entity_ids
    assert graph.stable_json() == before


def test_json_export_resolves_each_source_version_locator_and_exact_quote(graph, evidence_records):
    view = expand_relationships(graph, "药物甲", 2)
    exported = json.loads(render_json(view))
    assert exported["query"] == "药物甲"
    assert exported["depth"] == 2
    assert exported["status"] == "ok"
    assert len(exported["nodes"]) == 4

    spans = [
        (edge, span)
        for edge in exported["edges"]
        for span in edge["provenance"]
        if span["source_id"] == "paper-a"
    ]
    assert {span["source_version"] for _, span in spans} == {"v1", "v2"}
    records = {record["source_version"]: record for record in evidence_records if record["source_id"] == "paper-a"}
    for edge, span in spans:
        original = records[span["source_version"]]
        assert span["resolution"] == "resolved"
        assert span["locator"] == original["locator"]
        assert span["metadata"] == original["metadata"]
        assert (span["start"], span["end"]) == (original["start"], original["end"])
        assert span["text"] == original["text"][span["start"]:span["end"]]
        assert edge["confidence"] == original["confidence"]
        assert edge["polarity"] == original["polarity"]
    assert render_json(view) == render_json(expand_relationships(graph, "药物甲", 2))


def test_graphml_export_maps_invalid_ids_and_retains_original_ids():
    provenance = (ProvenanceSpan(source_id="source", start=0, end=0, text=""),)
    graph = EvidenceGraph(
        entities=(
            Entity(id="space id", kind="concept", label="左侧", normalized_label="左侧"),
            Entity(id="患者", kind="concept", label="右侧", normalized_label="右侧"),
            Entity(
                id="id-7370616365206964",
                kind="concept",
                label="保留字面 ID",
                normalized_label="保留字面 id",
            ),
            Entity(id="G", kind="concept", label="与图 ID 相同", normalized_label="与图 id 相同"),
            Entity(id="label", kind="concept", label="与 key ID 相同", normalized_label="与 key id 相同"),
        ),
        claims=(
            Claim(
                id="space id",
                subject_id="space id",
                predicate="关联",
                object_id="患者",
                polarity="supports",
                confidence=0.8,
                provenance=provenance,
            ),
        ),
    )

    xml = render_graphml(graph)
    root = ET.fromstring(xml)
    namespace = "{http://graphml.graphdrawing.org/xmlns}"
    keys = {
        item.attrib["id"]: item.attrib["attr.name"]
        for item in root.findall(f"{namespace}key")
    }

    def values(element):
        return {
            keys[item.attrib["key"]]: item.text or ""
            for item in element.findall(f"{namespace}data")
        }

    graph_element = root.find(f"{namespace}graph")
    assert graph_element is not None
    nodes = list(graph_element.findall(f"{namespace}node"))
    edges = list(graph_element.findall(f"{namespace}edge"))
    node_by_original_id = {values(node)["entity_id"]: node for node in nodes}
    assert node_by_original_id["患者"].attrib["id"] == "患者"
    assert node_by_original_id["id-7370616365206964"].attrib["id"] == "id-7370616365206964"
    assert node_by_original_id["space id"].attrib["id"] != "space id"
    assert node_by_original_id["space id"].attrib["id"] != "id-7370616365206964"
    assert node_by_original_id["G"].attrib["id"] != "G"
    assert node_by_original_id["label"].attrib["id"] != "label"

    assert len(edges) == 1
    edge = edges[0]
    edge_values = values(edge)
    assert edge_values["claim_id"] == "space id"
    assert edge.attrib["id"] != "space id"
    assert edge.attrib["id"] != node_by_original_id["space id"].attrib["id"]
    assert edge.attrib["source"] == node_by_original_id["space id"].attrib["id"]
    assert edge.attrib["target"] == node_by_original_id["患者"].attrib["id"]
    assert all(
        not any(character.isspace() for character in item.attrib["id"])
        for item in (*nodes, *edges)
    )


def test_graphml_export_rejects_values_xml_10_cannot_represent():
    record = _record("source", "v1", "左侧", "右侧", "左侧与右侧有关联。")
    record["predicate"] = "has\x00nul"
    graph = ingest_records([record])

    with pytest.raises(ValueError, match="XML"):
        render_graphml(graph)


def test_graphml_export_preserves_carriage_returns_in_scalar_data():
    record = _record("source", "v1", "左侧", "右侧", "左侧与右侧有关联。")
    record["predicate"] = "关联\r\n支持"
    graph = ingest_records([record])

    root = ET.fromstring(render_graphml(graph))
    namespace = "{http://graphml.graphdrawing.org/xmlns}"
    keys = {
        item.attrib["id"]: item.attrib["attr.name"]
        for item in root.findall(f"{namespace}key")
    }
    edge = root.find(f"{namespace}graph/{namespace}edge")
    assert edge is not None
    values = {
        keys[item.attrib["key"]]: item.text
        for item in edge.findall(f"{namespace}data")
    }
    assert values["predicate"] == "关联\r\n支持"


def test_graphml_export_keeps_xml_forbidden_characters_in_provenance_json():
    quote = "raw\uffffnoncharacter\r\n"
    record = _record("source", "v1", "左侧", "右侧", quote)
    graph = ingest_records([record])

    root = ET.fromstring(render_graphml(graph))
    namespace = "{http://graphml.graphdrawing.org/xmlns}"
    keys = {
        item.attrib["id"]: item.attrib["attr.name"]
        for item in root.findall(f"{namespace}key")
    }
    edge = root.find(f"{namespace}graph/{namespace}edge")
    assert edge is not None
    values = {
        keys[item.attrib["key"]]: item.text
        for item in edge.findall(f"{namespace}data")
    }
    provenance = json.loads(values["provenance"])
    assert provenance[0]["text"] == quote


def test_graphml_export_rejects_duplicate_node_ids():
    graph = EvidenceGraph(
        entities=(
            Entity(id="duplicate", kind="concept", label="节点甲", normalized_label="节点甲"),
            Entity(id="duplicate", kind="concept", label="节点乙", normalized_label="节点乙"),
        )
    )

    with pytest.raises(ValueError, match="节点 ID 必须唯一"):
        render_graphml(graph)


def test_graphml_export_rejects_duplicate_edge_ids():
    provenance = (ProvenanceSpan(source_id="source", start=0, end=0, text=""),)
    graph = EvidenceGraph(
        entities=(
            Entity(id="left", kind="concept", label="左侧", normalized_label="左侧"),
            Entity(id="right", kind="concept", label="右侧", normalized_label="右侧"),
        ),
        claims=(
            Claim(
                id="duplicate",
                subject_id="left",
                predicate="关联",
                object_id="right",
                polarity="supports",
                confidence=0.8,
                provenance=provenance,
            ),
            Claim(
                id="duplicate",
                subject_id="right",
                predicate="关联",
                object_id="left",
                polarity="supports",
                confidence=0.8,
                provenance=provenance,
            ),
        ),
    )

    with pytest.raises(ValueError, match="关系 ID 必须唯一"):
        render_graphml(graph)


def test_graphml_export_rejects_dangling_edge_endpoints():
    graph = EvidenceGraph(
        entities=(
            Entity(id="left", kind="concept", label="左侧", normalized_label="左侧"),
        ),
        claims=(
            Claim(
                id="dangling",
                subject_id="left",
                predicate="关联",
                object_id="missing",
                polarity="supports",
                confidence=0.8,
                provenance=(ProvenanceSpan(source_id="source", start=0, end=0, text=""),),
            ),
        ),
    )

    with pytest.raises(ValueError, match="关系端点必须引用已定义节点"):
        render_graphml(graph)


def test_markdown_export_includes_entity_ids_claim_direction_and_full_provenance(graph, evidence_records):
    view = expand_relationships(graph, "药物甲", 2)
    exported = render_markdown(view)

    assert "# 实体证据报告" in exported
    assert view.matched_entity_ids[0] in exported
    assert "## 实体" in exported
    assert "药物甲" in exported
    assert "supports" in exported
    assert "0.75" in exported
    for record in evidence_records[:2]:
        assert record["source_id"] in exported
        assert record["source_version"] in exported
        assert record["locator"] in exported
        assert record["text"][record["start"]:record["end"]] in exported
        assert f'[{record["start"]}, {record["end"]})' in exported
    assert "合成研究 paper-a" in exported


def test_markdown_export_keeps_duplicate_label_centres_distinct_by_id():
    quote = "同名实体分别关联不同目标。"
    provenance = (ProvenanceSpan(source_id="source", source_version="v1", start=0, end=len(quote), text=quote),)
    graph = EvidenceGraph(
        entities=(
            Entity(id="center-a", kind="concept", label="同名实体", normalized_label="同名实体"),
            Entity(id="center-b", kind="concept", label="同名实体", normalized_label="同名实体"),
            Entity(id="target-a", kind="concept", label="目标甲", normalized_label="目标甲"),
            Entity(id="target-b", kind="concept", label="目标乙", normalized_label="目标乙"),
        ),
        claims=(
            Claim(id="claim-a", subject_id="center-a", predicate="关联", object_id="target-a",
                  polarity="supports", confidence=0.8, provenance=provenance),
            Claim(id="claim-b", subject_id="center-b", predicate="关联", object_id="target-b",
                  polarity="supports", confidence=0.8, provenance=provenance),
        ),
    )

    view = expand_relationships(graph, "同名实体")
    exported = render_markdown(view)

    assert view.matched_entity_ids == ("center-a", "center-b")
    assert "`center-a` — `同名实体`" in exported
    assert "`center-b` — `同名实体`" in exported
    assert "`center-a`)" in exported
    assert "`center-b`)" in exported


def test_markdown_export_links_http_sources_and_labels_unresolved_or_missing_evidence():
    graph = EvidenceGraph(
        sources=(EvidenceSource(id="paper", version="v1", locator="https://example.org/paper?id=1&query=a b"),),
        entities=(
            Entity(id="center", kind="concept", label="查询实体", normalized_label="查询实体"),
            Entity(id="linked", kind="concept", label="关联实体", normalized_label="关联实体"),
            Entity(id="other", kind="concept", label="另一实体", normalized_label="另一实体"),
        ),
        claims=(
            Claim(
                id="claim-with-source", subject_id="center", predicate="关联", object_id="linked",
                polarity="supports", confidence=0.7,
                provenance=(ProvenanceSpan(
                    source_id="paper", source_version="v1", start=0, end=4, text="已收录片段",
                ),),
            ),
            Claim(
                id="claim-without-source", subject_id="center", predicate="关联", object_id="other",
                polarity="uncertain", confidence=0.4,
                provenance=(ProvenanceSpan(
                    source_id="unlisted", source_version="v9", start=0, end=1, text="",
                ),),
            ),
        ),
    )

    exported = render_markdown(expand_relationships(graph, "center"))

    assert "状态：已找到关系" in exported
    assert "[HTTP(S) 来源](<https://example.org/paper?id=1&query=a%20b>)" in exported
    assert "原文片段：" in exported
    assert "已收录片段" in exported
    assert "未匹配到来源记录" in exported
    assert "定位：未收录" in exported
    assert "原文片段：未收录。" in exported


def test_markdown_export_preserves_local_locator_whitespace(graph):
    locator = "documents/source  v1\tcopy.md#results"
    source = graph.sources[0].model_copy(update={"locator": locator})
    graph = graph.model_copy(update={"sources": (source, *graph.sources[1:])})

    exported = render_markdown(graph)

    assert f"- 定位：`{locator}`" in exported


def test_legacy_provenance_resolves_unique_source_and_retains_version_ambiguity(graph):
    legacy_data = graph.model_dump()
    for claim in legacy_data["claims"]:
        for span in claim["provenance"]:
            span.pop("source_version")
    legacy = EvidenceGraph.model_validate(legacy_data)
    view = expand_relationships(legacy, "药物甲")
    references = [span for edge in view.edges for span in edge.provenance]

    ambiguous = [span for span in references if span.source_id == "paper-a"]
    assert len(ambiguous) == 2
    assert all(span.resolution == "ambiguous" for span in ambiguous)
    assert all(span.source_version is None and span.locator == "" and span.metadata == {} for span in ambiguous)
    assert {span.text for span in ambiguous} == {
        span.text for claim in graph.claims for span in claim.provenance if span.source_id == "paper-a"
    }
    unique = next(span for span in references if span.source_id == "paper-b")
    original = next(source for source in graph.sources if source.id == "paper-b")
    assert unique.resolution == "resolved"
    assert unique.source_version == original.version
    assert unique.locator == original.locator
    assert unique.metadata == original.metadata
    assert {(source.id, source.version) for source in view.sources} == {
        ("paper-a", "v1"), ("paper-a", "v2"), ("paper-b", "v1"),
    }


def test_explicit_missing_source_version_preserves_quote_and_reports_missing(graph):
    incomplete = graph.model_copy(update={
        "sources": tuple(source for source in graph.sources if (source.id, source.version) != ("paper-a", "v2")),
    })
    view = expand_relationships(incomplete, "药物甲")
    reference = next(
        span for edge in view.edges for span in edge.provenance
        if span.source_id == "paper-a" and span.source_version == "v2"
    )
    assert reference.resolution == "missing"
    assert reference.locator == ""
    assert reference.metadata == {}
    assert reference.text == "药物甲与症状乙的关联未得到支持。"


def test_no_match_and_isolated_entity_have_distinct_empty_states(graph):
    missing = expand_relationships(graph, "没有这个实体", 2)
    assert missing.status == "no_match"
    assert not missing.matched_entity_ids
    assert not missing.nodes
    assert not missing.edges
    assert "状态：未找到匹配实体" in render_markdown(missing)

    isolated = EvidenceGraph(entities=(Entity(
        id="isolated", kind="concept", label="孤立实体", normalized_label="孤立实体",
    ),))
    result = expand_relationships(isolated, "isolated")
    assert result.status == "no_relationships"
    assert [node.id for node in result.nodes] == ["isolated"]
    assert not result.edges
    assert "状态：已找到实体但没有关系" in render_markdown(result)
    assert "状态：已找到实体但没有关系" in render_markdown(isolated)
    assert "当前范围内没有关系。" in render_markdown(result)


def test_comparison_intersects_neighbor_ids_preserves_claim_direction_and_resolves_sources():
    graph = EvidenceGraph(
        sources=(
            EvidenceSource(id="left-paper", version="v1", locator="left.md"),
            EvidenceSource(id="right-paper", version="v2", locator="right.md"),
        ),
        entities=(
            Entity(id="left-a", kind="concept", label="左侧同名", normalized_label="左侧同名"),
            Entity(id="left-b", kind="concept", label="左侧同名", normalized_label="左侧同名"),
            Entity(id="right-a", kind="concept", label="右侧同名", normalized_label="右侧同名"),
            Entity(id="right-b", kind="concept", label="右侧同名", normalized_label="右侧同名"),
            Entity(id="shared", kind="concept", label="共同邻居", normalized_label="共同邻居"),
            Entity(id="left-only", kind="concept", label="左侧独有", normalized_label="左侧独有"),
            Entity(id="right-only", kind="concept", label="右侧独有", normalized_label="右侧独有"),
        ),
        claims=(
            Claim(
                id="left-a-claim", subject_id="shared", predicate="连接", object_id="left-a",
                polarity="supports", confidence=0.8,
                provenance=(ProvenanceSpan(
                    source_id="left-paper", source_version="v1", start=0, end=7, text="左侧证据。",
                ),),
            ),
            Claim(
                id="left-b-claim", subject_id="left-b", predicate="关联", object_id="shared",
                polarity="refutes", confidence=0.6,
                provenance=(ProvenanceSpan(
                    source_id="left-paper", source_version="v1", start=0, end=7, text="另一证据。",
                ),),
            ),
            Claim(
                id="left-only-claim", subject_id="left-a", predicate="关联", object_id="left-only",
                polarity="supports", confidence=0.7,
                provenance=(ProvenanceSpan(
                    source_id="left-paper", source_version="v1", start=0, end=7, text="独有证据。",
                ),),
            ),
            Claim(
                id="right-a-claim", subject_id="right-a", predicate="连接", object_id="shared",
                polarity="uncertain", confidence=0.5,
                provenance=(ProvenanceSpan(
                    source_id="right-paper", source_version="v2", start=0, end=7, text="右侧证据。",
                ),),
            ),
            Claim(
                id="right-b-claim", subject_id="shared", predicate="关联", object_id="right-b",
                polarity="supports", confidence=0.9,
                provenance=(ProvenanceSpan(
                    source_id="right-paper", source_version="v2", start=0, end=7, text="右侧另一证据。",
                ),),
            ),
            Claim(
                id="right-only-claim", subject_id="right-a", predicate="关联", object_id="right-only",
                polarity="supports", confidence=0.7,
                provenance=(ProvenanceSpan(
                    source_id="right-paper", source_version="v2", start=0, end=7, text="独有证据。",
                ),),
            ),
        ),
    )

    result = compare_entities(graph, "左侧同名", "右侧同名")

    assert result.status == "ok"
    assert result.left_matched_entity_ids == ("left-a", "left-b")
    assert result.right_matched_entity_ids == ("right-a", "right-b")
    assert [group.entity.id for group in result.shared_neighbors] == ["shared"]
    group = result.shared_neighbors[0]
    assert [(edge.id, edge.subject_id, edge.object_id) for edge in group.left_claims] == [
        ("left-a-claim", "shared", "left-a"),
        ("left-b-claim", "left-b", "shared"),
    ]
    assert [(edge.id, edge.subject_id, edge.object_id) for edge in group.right_claims] == [
        ("right-a-claim", "right-a", "shared"),
        ("right-b-claim", "shared", "right-b"),
    ]
    assert {span.source_id for edge in group.left_claims for span in edge.provenance} == {"left-paper"}
    assert {span.source_version for edge in group.left_claims for span in edge.provenance} == {"v1"}
    assert {span.source_id for edge in group.right_claims for span in edge.provenance} == {"right-paper"}
    assert {span.source_version for edge in group.right_claims for span in edge.provenance} == {"v2"}
    markdown = render_comparison_markdown(result)
    assert "#### 左侧证据" in markdown and "#### 右侧证据" in markdown
    assert "共同邻居" in markdown
    assert "左侧证据。" in markdown and "右侧证据。" in markdown
    assert "仅用于知识整理" in markdown


def test_comparison_markdown_distinguishes_predicate_and_direction_for_shared_neighbors():
    graph = EvidenceGraph(
        sources=(
            EvidenceSource(id="left-paper", version="v1", locator="left.md"),
            EvidenceSource(id="right-paper", version="v1", locator="right.md"),
        ),
        entities=(
            Entity(id="left", kind="concept", label="左实体", normalized_label="左实体"),
            Entity(id="right", kind="concept", label="右实体", normalized_label="右实体"),
            Entity(id="same", kind="concept", label="谓词同向同", normalized_label="谓词同向同"),
            Entity(id="different-predicate", kind="concept", label="谓词异向同", normalized_label="谓词异向同"),
            Entity(id="different-direction", kind="concept", label="谓词同向异", normalized_label="谓词同向异"),
            Entity(id="different-both", kind="concept", label="谓词方向皆异", normalized_label="谓词方向皆异"),
        ),
        claims=(
            Claim(
                id="same-left", subject_id="left", predicate="共享谓词", object_id="same",
                polarity="supports", confidence=0.8,
                provenance=(ProvenanceSpan(
                    source_id="left-paper", source_version="v1", start=0,
                    end=len("左侧同向原文。"), text="左侧同向原文。",
                ),),
            ),
            Claim(
                id="same-right", subject_id="right", predicate="共享谓词", object_id="same",
                polarity="supports", confidence=0.8,
                provenance=(ProvenanceSpan(
                    source_id="right-paper", source_version="v1", start=0,
                    end=len("右侧同向原文。"), text="右侧同向原文。",
                ),),
            ),
            Claim(
                id="different-predicate-left", subject_id="left", predicate="左侧谓词", object_id="different-predicate",
                polarity="supports", confidence=0.8,
                provenance=(ProvenanceSpan(
                    source_id="left-paper", source_version="v1", start=0,
                    end=len("左侧异谓词。"), text="左侧异谓词。",
                ),),
            ),
            Claim(
                id="different-predicate-right", subject_id="right", predicate="右侧谓词", object_id="different-predicate",
                polarity="supports", confidence=0.8,
                provenance=(ProvenanceSpan(
                    source_id="right-paper", source_version="v1", start=0,
                    end=len("右侧异谓词。"), text="右侧异谓词。",
                ),),
            ),
            Claim(
                id="different-direction-left", subject_id="left", predicate="共享谓词", object_id="different-direction",
                polarity="supports", confidence=0.8,
                provenance=(ProvenanceSpan(
                    source_id="left-paper", source_version="v1", start=0,
                    end=len("左侧同谓词。"), text="左侧同谓词。",
                ),),
            ),
            Claim(
                id="different-direction-right", subject_id="different-direction", predicate="共享谓词", object_id="right",
                polarity="supports", confidence=0.8,
                provenance=(ProvenanceSpan(
                    source_id="right-paper", source_version="v1", start=0,
                    end=len("右侧反向原文。"), text="右侧反向原文。",
                ),),
            ),
            Claim(
                id="different-both-left", subject_id="left", predicate="左侧谓词", object_id="different-both",
                polarity="supports", confidence=0.8,
                provenance=(ProvenanceSpan(
                    source_id="left-paper", source_version="v1", start=0,
                    end=len("左侧皆异原文。"), text="左侧皆异原文。",
                ),),
            ),
            Claim(
                id="different-both-right", subject_id="different-both", predicate="右侧谓词", object_id="right",
                polarity="supports", confidence=0.8,
                provenance=(ProvenanceSpan(
                    source_id="right-paper", source_version="v1", start=0,
                    end=len("右侧皆异原文。"), text="右侧皆异原文。",
                ),),
            ),
        ),
    )

    result = compare_entities(graph, "左实体", "右实体")
    markdown = render_comparison_markdown(result)
    comparison_rows = {
        label: next(line for line in markdown.splitlines() if f"| {label}" in line)
        for label in ("谓词同向同", "谓词异向同", "谓词同向异", "谓词方向皆异")
    }

    assert result.status == "ok"
    assert comparison_rows["谓词同向同"].endswith("| 相同 | 同向 |")
    assert comparison_rows["谓词异向同"].endswith("| 不同 | 同向 |")
    assert comparison_rows["谓词同向异"].endswith("| 相同 | 反向 |")
    assert comparison_rows["谓词方向皆异"].endswith("| 不同 | 反向 |")
    assert "`左实体` (`left`) → `共享谓词` → `谓词同向同`" in markdown
    assert "`右实体` (`right`) → `共享谓词` → `谓词同向同` (`same`)" in markdown
    assert "`谓词同向异` (`different-direction`) → `共享谓词` → `右实体` (`right`)" in markdown
    assert "left-paper" in markdown and "right-paper" in markdown
    for excerpt in ("左侧同向原文。", "右侧同向原文。", "左侧异谓词。", "右侧异谓词。"):
        assert excerpt in markdown


def test_comparison_excludes_matched_centres_and_reports_empty_states():
    graph = EvidenceGraph(
        entities=(
            Entity(id="left", kind="concept", label="左", normalized_label="左"),
            Entity(id="right", kind="concept", label="右", normalized_label="右"),
        ),
        claims=(Claim(
            id="between-centres", subject_id="left", predicate="连接", object_id="right",
            polarity="supports", confidence=0.7,
            provenance=(ProvenanceSpan(source_id="missing", start=0, end=1, text="关系"),),
        ),),
    )

    no_shared = compare_entities(graph, "left", "right")
    no_match = compare_entities(graph, "left", "absent")

    assert no_shared.status == "no_relationships"
    assert no_shared.shared_neighbors == ()
    assert "当前范围内没有共享邻居。" in render_comparison_markdown(no_shared)
    assert no_match.status == "no_match"
    assert no_match.shared_neighbors == ()
    assert "至少一侧未找到匹配实体" in render_comparison_markdown(no_match)
    assert "无法比较共享邻居" in render_comparison_markdown(no_match)


def test_comparison_markdown_labels_one_sides_missing_source_and_excerpt():
    graph = EvidenceGraph(
        sources=(EvidenceSource(id="present", version="v1", locator="right.md"),),
        entities=(
            Entity(id="left", kind="concept", label="左", normalized_label="左"),
            Entity(id="right", kind="concept", label="右", normalized_label="右"),
            Entity(id="shared", kind="concept", label="共同实体", normalized_label="共同实体"),
        ),
        claims=(
            Claim(
                id="left-claim", subject_id="left", predicate="指向", object_id="shared",
                polarity="supports", confidence=0.7,
                provenance=(ProvenanceSpan(
                    source_id="absent", source_version="v9", start=0, end=1, text="",
                ),),
            ),
            Claim(
                id="right-claim", subject_id="shared", predicate="指向", object_id="right",
                polarity="supports", confidence=0.7,
                provenance=(ProvenanceSpan(
                    source_id="present", source_version="v1", start=0, end=4, text="右侧原文",
                ),),
            ),
        ),
    )

    result = compare_entities(graph, "left", "right")
    markdown = render_comparison_markdown(result)
    left_block, right_block = markdown.split("#### 右侧证据", maxsplit=1)

    assert result.status == "ok"
    assert result.shared_neighbors[0].left_claims[0].provenance[0].resolution == "missing"
    assert result.shared_neighbors[0].left_claims[0].provenance[0].text == ""
    assert "未匹配到来源记录" in left_block
    assert "原文片段：未收录。" in left_block
    assert "已匹配来源" in right_block
    assert "右侧原文" in right_block


def test_relation_source_comparison_selects_exact_directed_triple_and_groups_sources():
    graph = EvidenceGraph(
        sources=(
            EvidenceSource(
                id="paper", version="v1", locator="documents/paper-v1.md#results",
                metadata={"title": "来源第一版"},
            ),
            EvidenceSource(
                id="paper", version="v2", locator="documents/paper-v2.md#results",
                metadata={"title": "来源第二版"},
            ),
            EvidenceSource(id="distractor", version="v1", locator="distractor.md"),
        ),
        entities=(
            Entity(id="subject-a", kind="concept", label="药物甲", normalized_label="药物甲"),
            Entity(id="object-a", kind="concept", label="症状乙", normalized_label="症状乙"),
            Entity(id="subject-b", kind="concept", label="药物甲", normalized_label="药物甲"),
            Entity(id="object-b", kind="concept", label="症状乙", normalized_label="症状乙"),
            Entity(id="other", kind="concept", label="其他实体", normalized_label="其他实体"),
        ),
        claims=(
            Claim(
                id="exact-v1-a", subject_id="subject-a", predicate="关联", object_id="object-a",
                polarity="supports", confidence=0.8,
                provenance=(ProvenanceSpan(
                    source_id="paper", source_version="v1", start=0, end=7, text="第一版证据甲。",
                ),),
            ),
            Claim(
                id="exact-v1-b", subject_id="subject-a", predicate="关联", object_id="object-a",
                polarity="refutes", confidence=0.6,
                provenance=(ProvenanceSpan(
                    source_id="paper", source_version="v1", start=0, end=7, text="第一版证据乙。",
                ),),
            ),
            Claim(
                id="exact-v2", subject_id="subject-a", predicate="关联", object_id="object-a",
                polarity="uncertain", confidence=0.5,
                provenance=(ProvenanceSpan(
                    source_id="paper", source_version="v2", start=0, end=7, text="第二版证据。",
                ),),
            ),
            Claim(
                id="reverse", subject_id="object-a", predicate="关联", object_id="subject-a",
                polarity="supports", confidence=0.7,
                provenance=(ProvenanceSpan(
                    source_id="distractor", source_version="v1", start=0, end=4, text="反向证据。",
                ),),
            ),
            Claim(
                id="alternate-predicate", subject_id="subject-a", predicate="导致", object_id="object-a",
                polarity="supports", confidence=0.7,
                provenance=(ProvenanceSpan(
                    source_id="distractor", source_version="v1", start=0, end=5, text="其他谓词证据。",
                ),),
            ),
            Claim(
                id="same-label-different-ids", subject_id="subject-b", predicate="关联", object_id="object-b",
                polarity="supports", confidence=0.7,
                provenance=(ProvenanceSpan(
                    source_id="distractor", source_version="v1", start=0, end=6, text="同名实体证据。",
                ),),
            ),
            Claim(
                id="unrelated-pair", subject_id="subject-a", predicate="关联", object_id="other",
                polarity="supports", confidence=0.7,
                provenance=(ProvenanceSpan(
                    source_id="distractor", source_version="v1", start=0, end=6, text="无关实体证据。",
                ),),
            ),
        ),
    )

    result = compare_relation_sources(graph, "subject-a", "关联", "object-a")

    assert result.status == "ok"
    assert result.subject_label == "药物甲"
    assert result.object_label == "症状乙"
    assert [edge.id for edge in result.edges] == ["exact-v1-a", "exact-v1-b", "exact-v2"]
    references = [reference for edge in result.edges for reference in edge.provenance]
    assert [(reference.source_id, reference.source_version) for reference in references] == [
        ("paper", "v1"), ("paper", "v1"), ("paper", "v2"),
    ]
    assert references[0].locator == "documents/paper-v1.md#results"
    assert references[0].metadata == {"title": "来源第一版"}

    markdown = render_relation_source_comparison_markdown(result)
    assert markdown.count("### 来源 `paper` @ `v1`") == 1
    assert markdown.count("### 来源 `paper` @ `v2`") == 1
    assert "documents/paper-v1.md#results" in markdown
    assert "来源第一版" in markdown and "来源第二版" in markdown
    assert "第一版证据甲。" in markdown and "第一版证据乙。" in markdown
    assert "第二版证据。" in markdown
    assert "反向证据。" not in markdown
    assert "其他谓词证据。" not in markdown
    assert "同名实体证据。" not in markdown
    assert "无关实体证据。" not in markdown
    assert "仅用于知识整理" in markdown


def test_relation_source_comparison_exports_missing_source_and_empty_excerpt():
    graph = EvidenceGraph(
        entities=(
            Entity(id="subject", kind="concept", label="药物甲", normalized_label="药物甲"),
            Entity(id="object", kind="concept", label="症状乙", normalized_label="症状乙"),
        ),
        claims=(Claim(
            id="missing-source-claim", subject_id="subject", predicate="关联", object_id="object",
            polarity="supports", confidence=0.7,
            provenance=(ProvenanceSpan(
                source_id="missing-paper", source_version="v9", start=0, end=1, text="",
            ),),
        ),),
    )

    result = compare_relation_sources(graph, "subject", "关联", "object")
    reference = result.edges[0].provenance[0]
    markdown = render_relation_source_comparison_markdown(result)

    assert reference.resolution == "missing"
    assert reference.text == ""
    assert "### 来源 `missing-paper` @ `v9`" in markdown
    assert "未匹配到来源记录" in markdown
    assert "原文片段：未收录。" in markdown


@pytest.mark.parametrize("module", ["evidence_graph.cli", "medgraph_agent.cli"])
@pytest.mark.parametrize(
    ("command", "description"),
    [
        ("evidence-graph", "展开关系并导出带出处的图谱"),
        ("compare-entities", "两侧关系类型、方向和已有来源依据"),
        ("concept-path", "两个概念之间的有向证据路径"),
        ("relation-paths", "一个起点可达的有向关系路径"),
    ],
)
def test_cli_help_preserves_direction_provenance_and_nonclinical_boundary(module, command, description):
    arguments = () if module == "evidence_graph.cli" and command == "evidence-graph" else (command,)

    result = _run_cli(*arguments, "--help", module=module)

    assert result.returncode == 0, result.stderr
    assert not result.stderr
    assert description in result.stdout
    for expected in (
        "关系方向",
        "来源定位",
        "原文片段",
        "仅用于知识整理",
        "不构成诊断、治疗或临床决策建议",
    ):
        assert expected in result.stdout


@pytest.mark.parametrize("depth", [0, 3])
def test_expansion_rejects_unsupported_depth(graph, depth):
    with pytest.raises(ValueError):
        expand_relationships(graph, "药物甲", depth)


def test_cli_jsonl_stdin_preserves_existing_ingestion_and_reports_invalid_records(evidence_records):
    valid = _run_cli("-", input_text=_jsonl(evidence_records))
    assert valid.returncode == 0, valid.stderr
    payload = json.loads(valid.stdout)
    assert len(payload["claims"]) == len(evidence_records)
    assert len(payload["entities"]) == 7
    assert len(payload["sources"]) == 6

    invalid = _run_cli("-", input_text=_jsonl(evidence_records[:1]) + "{broken json\n")
    assert invalid.returncode == 1
    payload = json.loads(invalid.stdout)
    assert len(payload["claims"]) == 1
    assert any(item["severity"] == "error" for item in payload["diagnostics"])


def test_cli_file_query_writes_json_and_mermaid_with_matching_direction(tmp_path, evidence_records):
    source = tmp_path / "证据.jsonl"
    source.write_text(_jsonl(evidence_records), encoding="utf-8")
    output = tmp_path / "关系图.json"
    result = _run_cli(source, "--entity", "药物甲", "--depth", "2", "--format", "json", "--output", output)
    assert result.returncode == 0, result.stderr
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert {node["label"] for node in payload["nodes"]} == {"药物甲", "症状乙", "暴露丙", "结局丁"}
    assert len(payload["edges"]) == 4
    expected = expand_relationships(ingest_records(evidence_records), "药物甲", 2)
    assert payload == json.loads(render_json(expected))

    mermaid = tmp_path / "关系图.mmd"
    result = _run_cli("--input", source, "--entity", "药物甲", "--depth", "2",
                      "--format", "mermaid", "--output", mermaid)
    assert result.returncode == 0, result.stderr
    assert mermaid.read_text(encoding="utf-8").strip() == render_mermaid(expected).strip()
    assert "-->" in mermaid.read_text(encoding="utf-8")

    markdown = tmp_path / "关系图.md"
    result = _run_cli(source, "--entity", "药物甲", "--depth", "2", "--format", "markdown", "--output", markdown)
    assert result.returncode == 0, result.stderr
    assert markdown.read_text(encoding="utf-8") == render_markdown(expected)


def test_cli_html_export_embeds_matching_graph_click_handlers_and_source_details(tmp_path, evidence_records):
    source = tmp_path / "evidence.jsonl"
    source.write_text(_jsonl(evidence_records), encoding="utf-8")
    output = tmp_path / "关系图.html"
    result = _run_cli("-i", source, "--entity", "药物甲", "--depth", "2", "--format", "html", "-o", output)
    assert result.returncode == 0, result.stderr
    parsed = _GraphHTML()
    parsed.feed(output.read_text(encoding="utf-8"))
    assert len(parsed.graph_json) == 1
    embedded = json.loads(parsed.graph_json[0])
    expected = json.loads(render_json(expand_relationships(ingest_records(evidence_records), "药物甲", 2)))
    assert embedded == expected
    assert parsed.node_ids == {node["id"] for node in embedded["nodes"]}
    assert parsed.edge_ids == {edge["id"] for edge in embedded["edges"]}
    assert "detail-panel" in parsed.element_ids
    assert not parsed.external_scripts
    script = "\n".join(parsed.scripts)
    assert "[data-node-id]" in script
    assert "[data-edge-id]" in script
    assert re.search(r"addEventListener\(\s*['\"]click['\"]", script)
    assert "detail-panel" in script
    assert "textContent" in script
    visible_text = "".join(parsed.visible_text)
    assert "图中关系不代表医学结论已获验证" in visible_text
    for original in evidence_records[:4]:
        assert original["source_id"] in visible_text
        assert original["locator"] in visible_text
        assert original["source_version"] in visible_text
        assert original["text"][original["start"]:original["end"]] in visible_text
        assert f'[{original["start"]}, {original["end"]})' in visible_text
        assert json.dumps(original["metadata"], ensure_ascii=False, sort_keys=True) in visible_text


def test_html_embeds_all_sources_without_conflating_direction_or_predicate():
    center = "虚构指标甲 <>&\"'"
    target = "虚构表型乙"
    records = [
        _record("source-a", "v1", center, target, "第一份合成片段。", confidence=0.75),
        _record("source-b", "v1", center, target, "第二份合成片段。", confidence=0.55),
        _record("source-a", "v2", center, target, "第三份合成片段。", polarity="refutes", confidence=0.9),
        _record("reverse", "v1", target, center, "反向关系的合成片段。"),
        {**_record("other-predicate", "v1", center, target, "不同关系的合成片段。"), "predicate": "不同关系"},
    ]
    view = expand_relationships(ingest_records(records), "虚构指标甲")
    parsed = _GraphHTML()
    parsed.feed(render_html(view))
    embedded = json.loads(parsed.graph_json[0])

    assert embedded == json.loads(render_json(view))
    assert len(embedded["edges"]) == len(records)
    labels = {node["id"]: node["label"] for node in embedded["nodes"]}
    relation_claims = [
        edge for edge in embedded["edges"]
        if (labels[edge["subject_id"]], edge["predicate"], labels[edge["object_id"]])
        == (center, "关联", target)
    ]
    assert len(relation_claims) == 3
    assert {
        (span["source_id"], span["source_version"])
        for edge in relation_claims for span in edge["provenance"]
    } == {("source-a", "v1"), ("source-b", "v1"), ("source-a", "v2")}
    references = {
        (span["source_id"], span["source_version"]): (edge, span)
        for edge in embedded["edges"] for span in edge["provenance"]
    }
    assert len(references) == len(records)
    visible_text = "".join(parsed.visible_text)
    for original in records:
        edge, span = references[(original["source_id"], original["source_version"])]
        assert (labels[edge["subject_id"]], edge["predicate"], labels[edge["object_id"]]) == (
            original["subject"], original["predicate"], original["object"],
        )
        assert (edge["polarity"], edge["confidence"]) == (original["polarity"], original["confidence"])
        assert span == {
            **{key: original[key] for key in ("source_id", "source_version", "locator", "metadata", "start", "end")},
            "text": original["text"][original["start"]:original["end"]],
            "resolution": "resolved",
        }
        assert original["source_id"] in visible_text
        assert original["locator"] in visible_text
        assert span["text"] in visible_text


def test_html_labels_missing_excerpt_and_locator_without_inventing_provenance():
    graph = EvidenceGraph(
        sources=(EvidenceSource(id="excerpt-not-collected", version="v1"),),
        entities=(
            Entity(id="center", kind="concept", label="虚构指标甲 <>&\"'", normalized_label="虚构指标甲"),
            Entity(id="target", kind="concept", label="虚构表型乙", normalized_label="虚构表型乙"),
        ),
        claims=(Claim(
            id="missing-evidence", subject_id="center", predicate="关联", object_id="target",
            polarity="uncertain", confidence=0.4,
            provenance=(
                ProvenanceSpan(source_id="excerpt-not-collected", source_version="v1", start=0, end=0, text=""),
                ProvenanceSpan(source_id="source-not-imported", source_version="v2", start=0, end=0, text=""),
            ),
        ),),
    )
    parsed = _GraphHTML()
    parsed.feed(render_html(expand_relationships(graph, "虚构指标甲")))
    embedded = json.loads(parsed.graph_json[0])
    references = embedded["edges"][0]["provenance"]

    assert len(references) == 2
    assert {
        (span["source_id"], span["source_version"], span["resolution"]) for span in references
    } == {("excerpt-not-collected", "v1", "resolved"), ("source-not-imported", "v2", "missing")}
    assert all(span["text"] == span["locator"] == "" for span in references)
    assert all((span["start"], span["end"]) == (0, 0) for span in references)
    assert embedded["sources"][0]["locator"] == ""
    visible_text = "".join(parsed.visible_text)
    assert visible_text.count("原文未收录") == 2
    assert "定位未提供" in visible_text
    assert "图中关系不代表医学结论已获验证" in visible_text
    assert all(span["source_id"] in visible_text for span in references)


def test_html_preserves_untrusted_labels_and_quotes_without_creating_elements():
    label = "虚构指标甲 <>&\"' </script><script>alert('entity')</script>"
    quote = "中文 <>&\"' </script><img src=x onerror=alert('quote')>"
    source_id = "来源甲 <>&\"'"
    version = "v<2>&\"'"
    locator = "documents/资料 <>&\"'.md#片段"
    metadata = {"title": "资料标题 <>&\"' </td><img src=x>"}
    record = {**_record(source_id, version, label, "目标", quote), "locator": locator, "metadata": metadata}
    graph = ingest_records([record])
    view = expand_relationships(graph, "虚构指标甲")
    parsed = _GraphHTML()
    parsed.feed(render_html(view))
    assert parsed.tags.count("script") == 2
    assert "img" not in parsed.tags
    embedded = json.loads(parsed.graph_json[0])
    assert label in {node["label"] for node in embedded["nodes"]}
    assert embedded["edges"][0]["provenance"][0]["text"] == quote
    reference = embedded["edges"][0]["provenance"][0]
    assert (reference["source_id"], reference["source_version"], reference["locator"], reference["metadata"]) == (
        source_id, version, locator, metadata,
    )
    assert embedded["sources"] == [{"id": source_id, "version": version, "locator": locator, "metadata": metadata}]
    visible_text = "".join(parsed.visible_text)
    for original in (label, quote, source_id, version, locator, json.dumps(metadata, ensure_ascii=False, sort_keys=True)):
        assert original in visible_text


def test_cli_no_result_keeps_json_machine_readable_and_errors_are_nonzero(tmp_path, evidence_records):
    source = tmp_path / "evidence.jsonl"
    source.write_text(_jsonl(evidence_records), encoding="utf-8")
    empty = _run_cli(source, "--entity", "没有这个实体", "--format", "json")
    assert empty.returncode == 0, empty.stderr
    payload = json.loads(empty.stdout)
    assert payload["status"] == "no_match"
    assert payload["nodes"] == payload["edges"] == []
    assert empty.stderr.strip()

    html_empty = _run_cli(source, "--entity", "没有这个实体", "--format", "html")
    assert html_empty.returncode == 0, html_empty.stderr
    assert "未找到匹配的实体" in html_empty.stdout

    invalid_depth = _run_cli(source, "--entity", "药物甲", "--depth", "3")
    assert invalid_depth.returncode == 2
    assert invalid_depth.stderr.strip()
    missing_file = _run_cli(tmp_path / "missing.jsonl")
    assert missing_file.returncode == 2
    assert missing_file.stderr.strip()


def test_medgraph_cli_queries_existing_medical_knowledge_without_jsonl_input():
    result = _run_cli("evidence-graph", "--entity", "HP:0007906", "--depth", "1", "--format", "json",
                      module="medgraph_agent.cli")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "ok"
    assert payload["matched_entity_ids"]
    assert payload["nodes"]
    assert payload["edges"]
    assert all(span["source_version"] and span["locator"] for edge in payload["edges"] for span in edge["provenance"])
