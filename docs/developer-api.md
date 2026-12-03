# Developer API

## Knowledge catalog

- `GET /api/health` returns readiness, catalog counts, and the bilingual research disclaimer.
- `GET /api/catalog` returns synthetic demo cases, phenotype nodes with information content, disease nodes, and disease–phenotype edges.
- `GET /api/safety-rules` returns the data-driven interaction, allergy, contraindication, comorbidity, and demographic rule set.
- `GET /api/benchmark/clinical_300` runs and caches the deterministic synthetic offline benchmark report.

## Consultation

- `POST /api/consult` accepts `ConsultationRequest` and returns the complete five-stage reasoning response.
- `POST /api/consult/stream` accepts the same request and emits SSE events named `stage1_extraction`, `stage2_reasoning`, `stage3_questions`, `stage4_evidence`, `stage5_emr_guard`, and `complete`.

The request contains clinical text, a structured demographic/history profile, optional follow-up answers, and a proposed plan. The response retains the bilingual research disclaimer. Graph scores and safety alerts are synthetic research outputs and must not be treated as clinical diagnosis or prescribing advice.

## CLI and benchmark

- `medgraph validate-kg` validates JSON Schema, graph references, terminology collisions, safety-rule consistency, information-content monotonicity, and disease feature coverage.
- `medgraph benchmark --suite clinical_300` evaluates the bundled 300 synthetic cases offline.
- `medgraph benchmark --suite clinical_300 --live-llm` optionally compares an OpenAI-compatible model. Set `MEDGRAPH_BENCH_BASE_URL`, `MEDGRAPH_BENCH_MODEL`, and optionally `MEDGRAPH_BENCH_API_KEY` in the environment.
- `medgraph-temporal cohort graph.jsonl cohort.json` evaluates a typed cohort query against time-indexed graph assertions and emits JSON with per-patient status, explanations, source assertion IDs, event dates, and provenance. `medgraph-temporal query` remains available for bitemporal snapshots.

The cohort JSON uses `as_of`, timezone-qualified `known_at`, inclusive `lookback_days`, `criteria` (diagnosis, medication, and procedure codes), and optional `temporal_relationships`. Relationship operators are `before`, `after`, and `within_days`; event dates come from each assertion's valid-time start (date precision). Traversal defaults to depth 2 and 1,000 facts and can be narrowed with `max_depth` and `max_facts`. Patient entities declare `attributes.evidence_coverage` as half-open date intervals, for example `[ {"start":"2025-01-01", "end":"2025-04-01"} ]`. Intervals must cover the full requested window, including `as_of`, before absence can be reported as a negative match; missing or gapped coverage produces an insufficient-evidence status.

To regenerate the offline metrics table from a local run:

```sh
medgraph benchmark --suite clinical_300 --markdown docs/benchmark-300.md
```

The opt-in comparison has a provider-stub smoke test. It covers all 294 labeled
cases, checks requests from both arms, and verifies that both sets of metrics
appear in the CLI JSON without contacting an external provider.
