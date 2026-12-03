# FHIR bulk NDJSON ingestion

`medgraph ingest-fhir` streams one FHIR bulk-export NDJSON file and normalizes a documented subset of Patient, Encounter, Condition, and Observation into MedGraph temporal graph entities. Each entity is keyed by `ResourceType/id` and retains the source resource type, ID, `meta.versionId`, `meta.lastUpdated`, and a JSON Pointer plus source timestamp for each normalized field.

## Command

```text
medgraph ingest-fhir INPUT [--store JSON] [--max-records N] [--max-bytes N] [--max-record-bytes N]
```

Defaults bound one input to 10,000 nonblank records, 64 MiB, and 1 MiB per JSON record. The per-record limit excludes the line ending. Empty and whitespace-only lines are ignored and do not consume record or per-record byte limits. All configured limits must be positive integers. Malformed, unsupported, or invalid records produce diagnostics with a code and physical line number. The command emits one JSON summary to standard output, including the normalized resource counts, insert/update/unchanged counts, rejected-record count, conflicts, and diagnostics. An input-limit diagnostic indicates that processing stopped at that bound.

With `--store`, the command loads a previously written normalized JSON store, upserts the incoming resources, and atomically replaces the store file. Replaying an export preserves one entity per `ResourceType/id`. The summary counts the resulting store, so resource counts remain stable across replays while insert/update/unchanged counts describe the current input.

## Supported fields

Fields absent from a resource are omitted from its normalized field map. When present, invalid values in the supported subset reject that record. Other FHIR elements are ignored.

| Resource | Normalized fields |
| --- | --- |
| Patient | `gender`, `birth_date`, `names`, `identifiers`, `deceased`, `deceased_at` |
| Encounter | `status`, `class_code`, `types`, `subject`, `period`, `reason_codes` |
| Condition | `clinical_status`, `verification_status`, `category`, `code`, `subject`, `encounter`, `onset`, `recorded_date`, `body_sites` |
| Observation | `status`, `category`, `code`, `subject`, `encounter`, `effective`, `issued`, `value_quantity`, `value_codeable_concept`, `value_string`, `value_boolean`, `value_integer`, `interpretation` |

Codeable concepts retain their text and coding system, code, and display values. References retain reference and display. Observation supports one of the listed `value[x]` forms per resource. Patient gender also populates the existing `PatientProfile` sex projection. Birth date is retained as a date and is not converted to age.

`meta.lastUpdated` must be a timezone-qualified instant. Clinical dates accept an ISO calendar date or a timezone-qualified instant where applicable. Each normalized field records the source resource key, its source JSON path, and `meta.lastUpdated` when present.

## Repeated resource identifiers

Identical normalized content is deduplicated. If a repeated `ResourceType/id` has different normalized fields, the summary includes a conflict with the differing field names and version metadata. The winner is selected by greatest `meta.lastUpdated`, then lexicographically greatest `meta.versionId`, then lexicographically greatest normalized-content fingerprint. This tie-break makes selection independent of record order. The normalized store retains the winner, while the summary reports the conflicting versions encountered during that run.
