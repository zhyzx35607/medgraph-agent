import io
import json

from medgraph_agent.cli import main
from medgraph_agent.fhir_bulk import IngestionLimits, ingest_ndjson


def _line(record):
    return json.dumps(record, separators=(",", ":")).encode() + b"\n"


def test_fhir_bulk_replay_provenance_conflicts_and_rejections_are_deterministic():
    patient = {"resourceType": "Patient", "id": "p1", "gender": "female",
               "meta": {"lastUpdated": "2024-01-02T03:04:05Z"}}
    observation = {"resourceType": "Observation", "id": "o1", "status": "final",
                   "code": {"coding": [{"system": "urn:test", "code": "hr", "display": "Heart rate"}]},
                   "subject": {"reference": "Patient/p1"}, "valueQuantity": {"value": 72}}
    changed = {**patient, "gender": "unknown"}
    fixture = _line(patient) + _line(observation) + _line(patient) + _line(changed) + b"{bad}\n"

    first = ingest_ndjson(io.BytesIO(fixture))
    second = ingest_ndjson(io.BytesIO(fixture))
    assert first.summary() == second.summary()
    assert first.summary()["entity_count"] == 2
    assert first.resources[("Observation", "o1")].fields["value"] == {"value": 72}
    assert {item.json_pointer for item in first.resources[("Observation", "o1")].provenance} >= {
        "/code", "/subject/reference", "/valueQuantity"
    }
    assert first.resources[("Patient", "p1")].provenance[0].json_pointer == "/gender" or any(
        item.json_pointer == "/gender" for item in first.resources[("Patient", "p1")].provenance
    )
    assert first.summary()["conflict_count"] == 1
    assert first.summary()["rejected"][0]["code"] == "malformed_json"


def test_fhir_bulk_enforces_record_and_byte_bounds():
    data = _line({"resourceType": "Patient", "id": "p"}) + _line({"resourceType": "Patient", "id": "q"})
    report = ingest_ndjson(io.BytesIO(data), IngestionLimits(max_records=1, max_record_bytes=100,
                                                              max_total_bytes=1000))
    assert report.summary()["entity_count"] == 1
    assert report.summary()["rejected"][0]["code"] == "record_limit"
    oversized = ingest_ndjson(io.BytesIO(_line({"resourceType": "Patient", "id": "p", "name": "x" * 80})),
                              IngestionLimits(max_records=10, max_record_bytes=40, max_total_bytes=1000))
    assert oversized.summary()["rejected"][0]["code"] == "record_too_large"


def test_ingest_fhir_cli_emits_machine_readable_conflict_summary(tmp_path, capsys):
    path = tmp_path / "export.ndjson"
    path.write_bytes(_line({"resourceType": "Patient", "id": "p", "gender": "female"}) +
                     _line({"resourceType": "Patient", "id": "p", "gender": "male"}))
    assert main(["ingest-fhir", str(path)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["entity_count"] == 1
    assert output["conflict_count"] == 1
    assert len(output["resources"][0]["provenance"]) == 1
