"""Raw per-case end-to-end latency acceptance check using the production benchmark path."""

from __future__ import annotations

import json
import statistics

from medgraph_agent.benchmark import (
    LATENCY_GATE_MS,
    LATENCY_SAMPLES_PER_CASE,
    LATENCY_WARMUP_CASES,
    iter_latency_measurements,
    load_cases,
    nearest_rank_p95,
)
from medgraph_agent.pipeline import MedGraphPipeline


def main() -> int:
    pipeline = MedGraphPipeline()
    cases = load_cases()
    samples = [statistics.median(latencies) for _, latencies, _ in iter_latency_measurements(pipeline, cases)]
    p95 = nearest_rank_p95(samples)
    print(json.dumps({
        "cases": len(samples),
        "warmup_cases": LATENCY_WARMUP_CASES,
        "samples_per_case": LATENCY_SAMPLES_PER_CASE,
        "case_statistic": "median",
        "boundary": "run_sync plus complete response JSON serialization",
        "p95_nearest_rank_ms": p95,
        "median_ms": statistics.median(samples),
        "gate_ms": LATENCY_GATE_MS,
        "passed": p95 < LATENCY_GATE_MS,
    }, indent=2))
    return int(p95 >= LATENCY_GATE_MS)


if __name__ == "__main__":
    raise SystemExit(main())
