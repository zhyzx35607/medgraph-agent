"""Behavioral tests for bounded, provenance-preserving FHIR bulk ingestion."""

from __future__ import annotations

import io
import json

from medgraph_agent.cli import main as cli_main
from medgraph_agent.fhir_bulk import FHIRIngestionLimits, ingest_ndjson

FHIR_EXPORT = b"\n".join(
    [
        json.dumps(
            {
                "resourceType": "Patient",
                "id": "patient-1",
                "meta": {"versionId": "1", "lastUpdated": "2025-01-02T03:04:05Z"},
                "gender": "male",
                "birthDate": "1980-03-04",
                "name": [{"family": "Example", "given": ["Ada"]}],
            }
        ).encode(),
        json.dumps(
            {
                "resourceType": "Patient",
                "id": "patient-1",
                "meta": {"versionId": "2", "lastUpdated": "2025-01-03T03:04:05Z"},
                "gender": "female",
                "birthDate": "1980-03-04",
                "name": [{"family": "Example", "given": ["Ada"]}],
            }
        ).encode(),
        json.dumps(
            {
                "resourceType": "Encounter",
                "id": "encounter-1",
                "meta": {"lastUpdated": "2025-01-04T03:04:05Z"},
                "status": "finished",
                "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "AMB"},
                "subject": {"reference": "Patient/patient-1"},
                "period": {"start": "2025-01-04T03:00:00Z", "end": "2025-01-04T03:30:00Z"},
            }
        ).encode(),
        json.dumps(
            {
                "resourceType": "Condition",
                "id": "condition-1",
                "meta": {"lastUpdated": "2025-01-05T03:04:05Z"},
                "subject": {"reference": "Patient/patient-1"},
                "code": {"coding": [{"system": "http://snomed.info/sct", "code": "44054006"}]},
                "onsetDateTime": "2025-01-05T02:00:00Z",
                "recordedDate": "2025-01-05",
            }
        ).encode(),
        json.dumps(
            {
                "resourceType": "Observation",
                "id": "observation-1",
                "meta": {"lastUpdated": "2025-01-06T03:04:05Z"},
                "status": "final",
                "subject": {"reference": "Patient/patient-1"},
                "code": {"text": "Body weight"},
                "effectiveDateTime": "2025-01-06T02:00:00Z",
                "valueQuantity": {"value": 72.5, "unit": "kg", "code": "kg"},
            }
        ).encode(),
    ]
) + b"\n"


def _conflicts(result) -> list[dict]:
    return result.summary()["conflicts"]


def test_supported_resources_normalize_with_field_level_provenance() -> None:
    result = ingest_ndjson(io.BytesIO(FHIR_EXPORT))

    assert len(result.entities) == 4
    assert result.summary()["resource_counts"] == {
        "Condition": 1,
        "Encounter": 1,
        "Observation": 1,
        "Patient": 1,
    }
    entities = {entity.attributes["source"]["resource_type"]: entity for entity in result.entities}
    assert set(entities) == {"Patient", "Encounter", "Condition", "Observation"}

    patient = entities["Patient"].attributes
    assert patient["source"]["resource_id"] == "patient-1"
    assert patient["source"]["version_id"] == "2"
    assert patient["source"]["last_updated"] == "2025-01-03T03:04:05Z"
    assert patient["fields"]["gender"] == "female"
    assert patient["fields"]["birth_date"] == "1980-03-04"
    assert set(patient["field_provenance"]) == set(patient["fields"])
    assert patient["field_provenance"]["gender"]["source_path"] == "/gender"
    assert patient["field_provenance"]["gender"]["source_resource"] == "Patient/patient-1"
    assert all(
        item["source_timestamp"] == patient["source"]["last_updated"]
        for item in patient["field_provenance"].values()
    )

    assert entities["Encounter"].attributes["fields"]["status"] == "finished"
    assert entities["Condition"].attributes["fields"]["recorded_date"] == "2025-01-05"
    assert entities["Observation"].attributes["fields"]["value_quantity"]["value"] == 72.5
    assert all(entity.entity_id.startswith("fhir:") for entity in result.entities)


def test_replay_and_conflicting_versions_are_deterministic(tmp_path, capsys) -> None:
    first = ingest_ndjson(io.BytesIO(FHIR_EXPORT))
    repeated = ingest_ndjson(io.BytesIO(FHIR_EXPORT))
    merged = ingest_ndjson(io.BytesIO(FHIR_EXPORT), existing_resources=first.resources)

    assert len(first.entities) == len(repeated.entities) == len(merged.entities) == 4
    assert _conflicts(first) == _conflicts(repeated) == _conflicts(merged)
    assert len(_conflicts(first)) == 1
    conflict = _conflicts(first)[0]
    assert conflict["resource_type"] == "Patient"
    assert conflict["resource_id"] == "patient-1"
    assert conflict["differing_fields"] == ["gender"]
    assert conflict["winner_version_id"] == "2"

    source = tmp_path / "export.ndjson"
    source.write_bytes(FHIR_EXPORT)
    state = tmp_path / "normalized.json"
    assert cli_main(["ingest-fhir", str(source), "--store", str(state)]) == 0
    first_summary = json.loads(capsys.readouterr().out)
    assert cli_main(["ingest-fhir", str(source), "--store", str(state)]) == 0
    second_summary = json.loads(capsys.readouterr().out)
    assert first_summary["resource_counts"] == second_summary["resource_counts"]
    assert first_summary["conflicts"] == second_summary["conflicts"]
    assert state.exists()


def test_multiple_versions_report_stably_across_record_order() -> None:
    resources = [
        {"resourceType": "Patient", "id": "p1", "meta": {"versionId": "1", "lastUpdated": "2025-01-01T00:00:00Z"}, "gender": "male"},
        {"resourceType": "Patient", "id": "p1", "meta": {"versionId": "2", "lastUpdated": "2025-01-02T00:00:00Z"}, "gender": "female"},
        {"resourceType": "Patient", "id": "p1", "meta": {"versionId": "3", "lastUpdated": "2025-01-03T00:00:00Z"}, "gender": "unknown"},
    ]
    forward = b"\n".join(json.dumps(item).encode() for item in resources)
    reverse = b"\n".join(json.dumps(item).encode() for item in reversed(resources))

    first = ingest_ndjson(io.BytesIO(forward))
    reordered = ingest_ndjson(io.BytesIO(reverse))
    repeated = ingest_ndjson(io.BytesIO(forward), existing_resources=first.resources)

    assert first.conflicts == reordered.conflicts == repeated.conflicts
    assert first.conflicts[0].differing_fields == ("gender",)
    assert [item.version_id for item in first.conflicts[0].versions] == ["1", "2", "3"]
    assert first.conflicts[0].winner_version_id == "3"
    assert first.resources["Patient/p1"].source.version_id == "3"


def test_invalid_records_have_stable_rejection_diagnostics() -> None:
    ndjson = b"\n".join(
        [
            b"{bad json}",
            b'{"resourceType":"Medication","id":"m1"}',
            b'{"resourceType":"Observation","id":"o1","valueBoolean":"yes"}',
        ]
    )
    result = ingest_ndjson(io.BytesIO(ndjson))

    assert result.rejected_records == 3
    assert [item.code for item in result.diagnostics] == [
        "malformed_json",
        "unsupported_resource_type",
        "invalid_field",
    ]
    assert [item.line_number for item in result.diagnostics] == [1, 2, 3]


def test_resource_identifier_whitespace_is_rejected_without_collapsing_identity() -> None:
    ndjson = b'{"resourceType":"Patient","id":" p1 ","gender":"male"}'

    result = ingest_ndjson(io.BytesIO(ndjson))

    assert not result.entities
    assert result.diagnostics[0].code == "invalid_resource_id"


def test_record_byte_and_record_count_limits_emit_diagnostics() -> None:
    one_record = json.dumps({"resourceType": "Patient", "id": "p1", "gender": "unknown"}).encode() + b"\n"
    second_record = json.dumps({"resourceType": "Patient", "id": "p2", "gender": "unknown"}).encode() + b"\n"
    two_records = one_record + second_record

    record_limited = ingest_ndjson(
        io.BytesIO(two_records), limits=FHIRIngestionLimits(max_records=1)
    )
    assert len(record_limited.entities) == 1
    assert any(item.code == "record_limit" for item in record_limited.diagnostics)

    byte_limited = ingest_ndjson(
        io.BytesIO(two_records), limits=FHIRIngestionLimits(max_bytes=len(one_record))
    )
    assert len(byte_limited.entities) == 1
    assert any(item.code == "byte_limit" for item in byte_limited.diagnostics)

    record_too_large = ingest_ndjson(
        io.BytesIO(one_record), limits=FHIRIngestionLimits(max_record_bytes=len(one_record) - 2)
    )
    assert not record_too_large.entities
    assert any(item.code == "record_too_large" for item in record_too_large.diagnostics)


def test_oversized_blank_lines_do_not_consume_record_limits() -> None:
    patient = json.dumps({"resourceType": "Patient", "id": "p1"}).encode()
    ndjson = b" " * 129 + b"\n" + patient + b"\n"

    result = ingest_ndjson(
        io.BytesIO(ndjson),
        limits=FHIRIngestionLimits(max_records=1, max_record_bytes=128),
    )

    assert result.records_read == 1
    assert result.rejected_records == 0
    assert [entity.attributes["source"]["resource_id"] for entity in result.entities] == ["p1"]
    assert not result.diagnostics
