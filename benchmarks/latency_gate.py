"""Raw per-case end-to-end latency acceptance check using the production benchmark path."""

from __future__ import annotations

import json
import math
import statistics
import time

from medgraph_agent.benchmark import load_cases, request_for
from medgraph_agent.pipeline import MedGraphPipeline


def main() -> int:
    pipeline = MedGraphPipeline()
    samples = []
    for case in load_cases():
        request = request_for(case)
        started = time.perf_counter()
        response = pipeline.run_sync(request)
        response.model_dump_json()
        samples.append((time.perf_counter() - started) * 1000)

    p95 = sorted(samples)[math.ceil(0.95 * len(samples)) - 1]
    print(json.dumps({
        "cases": len(samples),
        "samples_per_case": 1,
        "boundary": "run_sync plus response JSON serialization",
        "p95_nearest_rank_ms": p95,
        "median_ms": statistics.median(samples),
        "gate_ms": 50,
        "passed": p95 < 50,
    }, indent=2))
    return int(p95 >= 50)


if __name__ == "__main__":
    raise SystemExit(main())
