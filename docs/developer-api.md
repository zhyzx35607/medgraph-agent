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

To regenerate the offline metrics table from a local run:

```sh
medgraph benchmark --suite clinical_300 --markdown docs/benchmark-300.md
```

The opt-in comparison has a provider-stub smoke test. It covers all 294 labeled
cases, checks requests from both arms, and verifies that both sets of metrics
appear in the CLI JSON without contacting an external provider.
