"""Keep the installed-query smoke assertions fail-closed."""

from __future__ import annotations

import json
import runpy
from pathlib import Path

import pytest

VALIDATE_QUERY = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "scripts/smoke_medgraph_clean_install_query.py")
)["_validate_query"]


@pytest.fixture
def query():
    return {
        "status": "ok",
        "nodes": [
            {"id": "reminder", "label": "补水提醒计划", "is_center": True},
            {"id": "outcome", "label": "头痛天数减少", "is_center": False},
        ],
        "edges": [{
            "subject_id": "reminder",
            "predicate": "关联",
            "object_id": "outcome",
            "provenance": [{"source_id": "synthetic-hydration-pilot", "resolution": "resolved"}],
        }],
    }


def test_accepts_expected_entity_relation_and_resolved_source(query):
    assert VALIDATE_QUERY(json.dumps(query, ensure_ascii=False)) == query


@pytest.mark.parametrize("output", ["not JSON", "null", "[]", "{}"])
def test_rejects_invalid_query_output(output):
    with pytest.raises(AssertionError):
        VALIDATE_QUERY(output)


@pytest.mark.parametrize(("section", "field", "value", "message"), [
    ("graph", "status", "no_match", "Expected status"),
    ("graph", "nodes", [], "no relationship nodes"),
    ("graph", "edges", [], "no relationships"),
    ("node", "label", "其他实体", "no center node"),
    ("node", "is_center", False, "no center node"),
    ("edge", "subject_id", "outcome", "Expected resolved fixture relationship"),
    ("edge", "object_id", "reminder", "Expected resolved fixture relationship"),
    ("edge", "predicate", "导致", "Expected resolved fixture relationship"),
    ("edge", "provenance", [], "no resolved provenance"),
    ("provenance", "source_id", "other-source", "Expected resolved fixture relationship"),
    ("provenance", "resolution", "missing_source", "no resolved provenance"),
])
def test_rejects_missing_or_incorrect_fixture_assertions(query, section, field, value, message):
    targets = {
        "graph": query,
        "node": query["nodes"][0],
        "edge": query["edges"][0],
        "provenance": query["edges"][0]["provenance"][0],
    }
    targets[section][field] = value
    with pytest.raises(AssertionError, match=message):
        VALIDATE_QUERY(json.dumps(query, ensure_ascii=False))
