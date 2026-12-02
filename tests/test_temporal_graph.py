"""High-signal replay test for temporal snapshots and provenance conflicts."""

import json

import pytest

from medgraph_agent.temporal_graph.cli import import_jsonl, main


def _record(kind, **values):
    return {"version": 1, "type": kind, **values}


def test_late_arrival_correction_retraction_replay(tmp_path, capsys):
    path = tmp_path / "evidence.jsonl"
    events = [
        _record("entity", id="patient:1", entity_type="patient"),
        _record("assertion", id="a1", relation={"id": "r1", "subject": "patient:1",
                 "predicate": "has_fever", "value": True},
                valid_time={"start": "2025-01-01", "end": None},
                transaction_time={"start": "2025-01-10T10:00:00Z", "end": None},
                provenance={"source_id": "clinic-A", "source_type": "ehr",
                            "recorded_at": "2025-01-10T10:00:00Z"}),
        _record("assertion", id="a2", relation={"id": "r2", "subject": "patient:1",
                 "predicate": "has_fever", "value": False},
                valid_time={"start": "2025-01-01", "end": None},
                transaction_time={"start": "2025-01-12T10:00:00Z", "end": None},
                provenance={"source_id": "lab-B", "source_type": "lab",
                            "recorded_at": "2025-01-12T10:00:00Z"}),
        _record("correct", assertion_id="a1", recorded_at="2025-01-15T10:00:00Z",
                replacement={"id": "a3", "relation": {"id": "r3", "subject": "patient:1",
                    "predicate": "has_fever", "value": False},
                    "valid_time": {"start": "2025-01-01", "end": None},
                    "transaction_time": {"start": "2025-01-15T10:00:00Z", "end": None},
                    "provenance": {"source_id": "clinic-A", "source_type": "corrected-ehr",
                                   "recorded_at": "2025-01-15T10:00:00Z"}}),
        _record("retract", assertion_id="a2", recorded_at="2025-01-20T10:00:00Z"),
    ]
    path.write_text("\n".join(json.dumps(item) for item in events) + "\n", encoding="utf-8")
    graph = import_jsonl(path)

    early = graph.snapshot("2025-01-05", "2025-01-11T00:00:00Z")
    assert [item.assertion_id for item in early.assertions] == ["a1"]
    conflict = graph.snapshot("2025-01-05", "2025-01-13T00:00:00Z").conflicts[0]
    assert [item.assertion_id for item in conflict.assertions] == ["a1", "a2"]
    assert [item.provenance.source_id for item in conflict.assertions] == ["clinic-A", "lab-B"]
    corrected = graph.snapshot("2025-01-05", "2025-01-16T00:00:00Z")
    assert [item.assertion_id for item in corrected.assertions] == ["a2", "a3"]
    assert not corrected.conflicts
    retracted = graph.snapshot("2025-01-05", "2025-01-21T00:00:00Z")
    assert [item.assertion_id for item in retracted.assertions] == ["a3"]

    exported = tmp_path / "roundtrip.jsonl"
    exported.write_text("\n".join(json.dumps(item) for item in graph.export_records()) + "\n",
                        encoding="utf-8")
    roundtrip = import_jsonl(exported)
    assert [item.assertion_id for item in roundtrip.snapshot(
        "2025-01-05", "2025-01-13T00:00:00Z").assertions] == ["a1", "a2"]
    assert [item.assertion_id for item in roundtrip.snapshot(
        "2025-01-05", "2025-01-21T00:00:00Z").assertions] == ["a3"]

    assert main(["query", str(path), "--valid-at", "2025-01-05", "--known-at",
                 "2025-01-13T00:00:00Z"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["conflicts"][0]["provenance"][1]["source_id"] == "lab-B"


def test_import_reports_line_and_rejects_lenient_date(tmp_path, capsys):
    path = tmp_path / "invalid.jsonl"
    path.write_text('{"version":1,"type":"entity","id":"p","entity_type":"patient"}\n'
                    '{"version":1,"type":"assertion","id":"a",', encoding="utf-8")
    assert main(["import", str(path)]) == 2
    assert f"{path}:2:" in capsys.readouterr().err

    path.write_text(json.dumps(_record("entity", id="p", entity_type="patient")) + "\n" +
                    json.dumps(_record("assertion", id="a", relation={"id": "r", "subject": "p",
                      "predicate": "x", "value": 1}, valid_time={"start": "2025-1-1", "end": None},
                      transaction_time={"start": "2025-01-01T00:00:00Z", "end": None},
                      provenance={"source_id": "s", "source_type": "ehr",
                                  "recorded_at": "2025-01-01T00:00:00Z"})), encoding="utf-8")
    with pytest.raises(ValueError, match="line 2|invalid ISO date"):
        import_jsonl(path)
