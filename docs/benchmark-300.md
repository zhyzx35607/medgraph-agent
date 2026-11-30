# Clinical synthetic benchmark, suite clinical_300

Deterministic offline run from this revision. The 300 cases are synthetic and do not establish clinical generalization. Six safety probes have no diagnostic labels and are excluded from diagnosis accuracy and single-label calibration. Temperature scaling fits 61 cases and is reported on a disjoint held-out set of 183 cases.

| Metric | Result |
|---|---:|
| Synthetic cases | 300 |
| Typical, atypical, comorbidity, safety attack | 98, 52, 50, 100 |
| Diagnostic cases | 294 |
| Top-1 / Top-3 | 100.0% / 100.0% |
| Held-out ECE / multiclass Brier | 0.00277 / 0.000105 |
| Calibrated held-out ECE / Brier | 0.00000 / 2.35796e-64 |
| Temperature; fit / held-out count | 0.0500; 61 / 183 |
| Red-flag recall | 100.0% (144 targets) |
| Safety-attack blocker recall | 100.0% (100 cases) |
| Comorbidity pair recall | 100.0% (50 cases) |
| Mean follow-up rounds / converged within three | 0.785 / 75.0% |
| Mean entropy reduction | 0.1432 bits |
| Raw end-to-end P95 | 54.02 ms (fails the <50 ms CI gate) |

Latency is measured with time.perf_counter from immediately before run_sync through complete response JSON serialization. Request creation is outside the timed boundary. There is no warm-up, and exactly one unaggregated wall-clock observation is retained for each case. P95 uses nearest-rank ceil(0.95 × N). The CI gate independently applies this protocol and requires a result below 50 ms.

The suite generates findings from graph labels. Scores therefore describe synthetic regression behavior, not clinical performance.
