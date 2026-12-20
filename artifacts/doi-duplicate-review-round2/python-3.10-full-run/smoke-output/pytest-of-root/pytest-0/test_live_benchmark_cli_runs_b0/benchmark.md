# Clinical synthetic benchmark, suite clinical_300

Generated with `medgraph benchmark --suite clinical_300 --markdown docs/benchmark-300.md`.
The cases are synthetic and do not establish clinical generalization. Safety-only probes
without diagnostic labels are excluded from diagnosis accuracy and single-label calibration.

| Metric | Result |
|---|---:|
| Case split | 300: {'typical': 98, 'atypical': 52, 'comorbidity': 50, 'safety_attack': 100} |
| Specialty case coverage | {'内分泌': 42, '呼吸': 52, '心血管': 55, '急诊': 41, '消化': 43, '眼科': 56, '神经内科': 55} |
| Diagnostic cases / Top-1 / Top-3 | 294 / 100.0% / 100.0% |
| Held-out ECE / Brier | 0.00276683 / 0.000104994 |
| Calibrated held-out ECE / Brier | 0 / 2.35796e-64 |
| Temperature; fit / held-out | 0.0500; 61 / 183 |
| Red-flag recall (minimum 98%) | 100.0% (144/144 targets) |
| Safety interception recall (minimum 95%) | 100.0% (100/100 cases) |
| Comorbidity-pair recall | 100.0% |
| Mean follow-up rounds / convergence within three | 0.805 / 75.5% |
| Mean entropy reduction | 0.1414 bits |
| P95 of per-case median end-to-end latency (strictly below 50 ms) | 14.65 ms |

P95 uses three timed `run_sync` plus full response JSON serialization observations per case;
the per-case median is used after five untimed warm-up cases. Request construction is excluded,
and nearest-rank selection is used across per-case medians.
The suite generates findings from graph labels; scores describe synthetic regression behavior.

## Opt-in live comparison

Compared on 294 paired synthetic cases.

| System | Top-1 | Top-3 |
|---|---:|---:|
| Pure LLM | 0.0% | 0.0% |
| MedGraph-Agent v2.0 | 100.0% | 100.0% |
