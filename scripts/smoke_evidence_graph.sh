#!/usr/bin/env bash
set -euo pipefail

repository="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
smoke_directory="$(mktemp -d "${TMPDIR:-/tmp}/medgraph-evidence-smoke.XXXXXX")"
trap 'rm -rf -- "$smoke_directory"' EXIT

mkdir -p "$smoke_directory/source"
cp "$repository/pyproject.toml" "$repository/README.md" "$smoke_directory/source/"
cp -R "$repository/medgraph_agent" "$repository/src" "$smoke_directory/source/"
unset PYTHONPATH PYTHONHOME
"${PYTHON:-python3}" -m venv "$smoke_directory/venv"
if ! "$smoke_directory/venv/bin/python" -m pip install --disable-pip-version-check \
    "$smoke_directory/source" >"$smoke_directory/install.log" 2>&1; then
    cat "$smoke_directory/install.log" >&2
    exit 1
fi

"$smoke_directory/venv/bin/python" - "$repository" "$smoke_directory" <<'PY'
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path


repository = Path(sys.argv[1])
temporary = Path(sys.argv[2])
deliverables = Path(os.environ.get("TMPDIR", "/tmp")) / "evidence-graph-validation"
deliverables.mkdir(parents=True, exist_ok=True)
input_path = repository / "examples/evidence-graph/records.jsonl"
input_text = input_path.read_text(encoding="utf-8")
records = [json.loads(line) for line in input_text.splitlines() if line.strip()]
evidence_cli = temporary / "venv/bin/evidence-graph"
medgraph_cli = temporary / "venv/bin/medgraph"
entity = "补水提醒计划"


def run(*arguments: object, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [str(argument) for argument in arguments],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=temporary,
        timeout=45,
        check=False,
    )
    assert result.returncode == 0, f"命令失败 {arguments}\n{result.stderr}"
    return result


def query(name: str, depth: int, filename: str) -> dict:
    output = temporary / filename
    run(evidence_cli, input_path, "--entity", name, "--depth", depth,
        "--format", "json", "--output", output)
    return json.loads(output.read_text(encoding="utf-8"))


def record_signature(record: dict) -> tuple:
    return (
        record["subject"], record["predicate"], record["object"],
        record["polarity"], record["confidence"], record["source_id"],
    )


def verify_graph(payload: dict, selected: list[dict]) -> None:
    labels = {node["id"]: node["label"] for node in payload["nodes"]}
    by_signature = {record_signature(record): record for record in selected}
    actual = set()
    assert payload["status"] == "ok"
    assert len(payload["edges"]) == len(selected)
    assert not [item for item in payload["diagnostics"] if item["severity"] == "error"]
    for edge in payload["edges"]:
        assert len(edge["provenance"]) == 1
        span = edge["provenance"][0]
        signature = (
            labels[edge["subject_id"]], edge["predicate"], labels[edge["object_id"]],
            edge["polarity"], edge["confidence"], span["source_id"],
        )
        actual.add(signature)
        original = by_signature[signature]
        assert span["resolution"] == "resolved"
        assert span["source_version"] == original["source_version"]
        assert span["locator"] == original["locator"]
        assert span["metadata"] == original["metadata"]
        assert span["start"] == original.get("start", 0)
        assert span["end"] == original.get("end", len(original["text"]))
        assert span["text"] == original["text"][span["start"]:span["end"]]
        document = repository / span["locator"]
        assert document.is_file(), span["locator"]
        assert span["text"] in document.read_text(encoding="utf-8")
    assert actual == set(by_signature)
    assert {(source["id"], source["version"]) for source in payload["sources"]} == {
        (record["source_id"], record["source_version"]) for record in selected
    }


one = query(entity, 1, "一跳.json")
two = query(entity, 2, "两跳.json")
json_deliverable = deliverables / "evidence-graph.json"
json_deliverable.write_text(json.dumps(two, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
verify_graph(one, [records[index] for index in (0, 3, 4, 5)])
verify_graph(two, [records[index] for index in (0, 1, 3, 4, 5)])
assert {node["label"]: node["depth"] for node in one["nodes"]} == {
    entity: 0, "头痛天数减少": 1, "饮水更加规律": 1, "反复轻度头痛": 1,
}
assert {node["label"]: node["depth"] for node in two["nodes"]} == {
    entity: 0, "头痛天数减少": 1, "饮水更加规律": 1,
    "反复轻度头痛": 1, "日常活动改善": 2,
}
assert any(item["code"] == "conflicting_claims" for item in two["diagnostics"])
centers = {node["id"] for node in two["nodes"] if node["is_center"]}
assert centers == set(two["matched_entity_ids"])
assert len(centers) == 1
by_id = query(next(iter(centers)), 2, "按ID.json")
partial = query("补水提醒", 2, "部分名称.json")
for result in (by_id, partial):
    for key in ("nodes", "edges", "sources", "matched_entity_ids"):
        assert result[key] == two[key]

reverse = query("日常活动改善", 1, "反向检索.json")
verify_graph(reverse, [records[1]])
assert {node["label"]: node["depth"] for node in reverse["nodes"]} == {
    "日常活动改善": 0, "头痛天数减少": 1,
}

forwarded = run(medgraph_cli, "evidence-graph", "--input", input_path,
                "--entity", entity, "--depth", 2, "--format", "json")
assert json.loads(forwarded.stdout) == two
ingested = json.loads(run(evidence_cli, "-", stdin=input_text).stdout)
assert len(ingested["claims"]) == len(records)
assert len(ingested["sources"]) == 3

missing = run(evidence_cli, input_path, "--entity", "不存在的虚构实体", "--format", "json")
missing_payload = json.loads(missing.stdout)
assert missing_payload["status"] == "no_match"
assert missing_payload["nodes"] == missing_payload["edges"] == []
assert missing_payload["matched_entity_ids"] == []
assert missing.stderr.strip()


class ExportHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.graph_data = []
        self.node_ids = set()
        self.edge_ids = set()
        self.element_ids = set()
        self.local_links = set()
        self.external_assets = []
        self.visible_text = []
        self.in_data = False
        self.hidden_tag = None

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        self.element_ids.add(attrs.get("id"))
        if tag == "button" and "data-node-id" in attrs:
            self.node_ids.add(attrs["data-node-id"])
        if tag == "button" and "data-edge-id" in attrs:
            self.edge_ids.add(attrs["data-edge-id"])
        if tag == "a" and attrs.get("href", "").startswith("#"):
            self.local_links.add(attrs["href"][1:])
        if tag in ("script", "link", "img", "iframe"):
            for attribute in ("src", "href"):
                if attrs.get(attribute):
                    self.external_assets.append(attrs[attribute])
        if tag in ("script", "style"):
            self.hidden_tag = tag
            self.in_data = tag == "script" and attrs.get("id") == "graph-data"

    def handle_endtag(self, tag):
        if tag == self.hidden_tag:
            self.hidden_tag = None
            self.in_data = False

    def handle_data(self, data):
        if self.in_data:
            self.graph_data.append(data)
        elif self.hidden_tag is None:
            self.visible_text.append(data)


html_path = deliverables / "evidence-graph.html"
run(evidence_cli, input_path, "--entity", entity, "--depth", 2,
    "--format", "html", "--output", html_path)
html_export = ExportHTML()
html_export.feed(html_path.read_text(encoding="utf-8"))
assert json.loads("".join(html_export.graph_data)) == two
assert html_export.node_ids == {node["id"] for node in two["nodes"]}
assert html_export.edge_ids == {edge["id"] for edge in two["edges"]}
assert "detail-panel" in html_export.element_ids
assert {f"source_{index}" for index in range(1, len(two["sources"]) + 1)} <= html_export.element_ids
assert all(f"#source_{index}" in html_path.read_text(encoding="utf-8")
           for index in range(1, len(two["sources"]) + 1))
assert not html_export.external_assets
assert html_export.local_links <= html_export.element_ids
visible_text = "".join(html_export.visible_text)
for edge in two["edges"]:
    for span in edge["provenance"]:
        assert span["text"] in visible_text
        assert span["locator"] in visible_text
        assert span["source_id"] in visible_text

mermaid_path = deliverables / "evidence-graph.mmd"
run(evidence_cli, "-i", input_path, "--entity", entity, "--depth", 2,
    "--format", "mermaid", "-o", mermaid_path)
mermaid = mermaid_path.read_text(encoding="utf-8")
assert mermaid.startswith("flowchart LR\n")
mermaid_ids = {}
for node in two["nodes"]:
    match = re.search(
        r'^\s*(entity_\d+)\["' + re.escape(node["label"]) + r'<br/>'
        + re.escape(node["id"]) + r'"\]$', mermaid, re.MULTILINE,
    )
    assert match, node["id"]
    mermaid_ids[node["id"]] = match.group(1)
for index, edge in enumerate(two["edges"], start=1):
    claim = f"claim_{index}"
    assert f"{mermaid_ids[edge['subject_id']]} --> {claim}\n" in mermaid
    assert f"{claim} --> {mermaid_ids[edge['object_id']]}\n" in mermaid
    assert f"{edge['predicate']} · {edge['polarity']} · {edge['confidence']:g}" in mermaid
    for span in edge["provenance"]:
        assert f"{span['source_id']} @{span['source_version']}" in mermaid
        assert span["locator"] in mermaid
        assert span["text"] in mermaid

print("evidence-graph smoke 通过，已验证安装后的双 CLI、一跳/两跳关系、原方向、冲突、来源和三种导出。")
print(f"检查文件保存在 {deliverables}")
for path in (json_deliverable, html_path, mermaid_path):
    print(path)
PY
