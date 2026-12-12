"""Offline and opt-in paired live evaluation on the packaged synthetic suite."""

from __future__ import annotations

import asyncio
import json
import math
import os
import statistics
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path

from medgraph_agent.calibration import (
    apply_temperature,
    brier_score,
    expected_calibration_error,
    fit_temperature,
)
from medgraph_agent.llm_adapter import OpenAICompatibleAdapter
from medgraph_agent.pipeline import MedGraphPipeline
from medgraph_agent.schemas import ConsultationRequest, FollowUpAnswer, LLMConfig, PatientProfile

DEFAULT_CASES = Path(__file__).with_name("benchmark_data") / "clinical_300.json"
LATENCY_WARMUP_CASES = 5
LATENCY_SAMPLES_PER_CASE = 3
LATENCY_GATE_MS = 50


def load_cases(path=DEFAULT_CASES):
    return json.loads(path.read_text(encoding="utf-8"))["cases"]


def request_for(case):
    return ConsultationRequest(
        clinical_text=case["clinical_text"],
        patient_profile=PatientProfile(**case["profile"]),
        proposed_plan=case["plan"], top_k_diseases=15,
    )


def diagnostic_metrics(rows):
    return {
        f"top{k}_accuracy": sum(bool(set(ranks[:k]) & set(expected)) for ranks, expected in rows) / len(rows)
        for k in (1, 3)
    }


def measure_case_latency(pipeline, request, samples_per_case=LATENCY_SAMPLES_PER_CASE):
    samples = []
    response = None
    for _ in range(samples_per_case):
        started = time.perf_counter()
        response = pipeline.run_sync(request)
        response.model_dump_json()
        samples.append((time.perf_counter() - started) * 1000)
    return samples, response


def iter_latency_measurements(pipeline, cases):
    cases = list(cases)
    for case in cases[:LATENCY_WARMUP_CASES]:
        pipeline.run_sync(request_for(case)).model_dump_json()
    for case in cases:
        samples, response = measure_case_latency(pipeline, request_for(case))
        yield case, samples, response


def nearest_rank_p95(samples):
    return sorted(samples)[math.ceil(0.95 * len(samples)) - 1]


def evaluate(path: Path = DEFAULT_CASES) -> dict:
    pipeline = MedGraphPipeline()
    cases = load_cases(path)
    ids = list(pipeline.reasoner.diseases)
    labels, probabilities, diagnostic_rows, timings, rounds, entropy_changes = (
        [], [], [], [], [], []
    )
    red_total = red_detected = attack_total = blocked = pair_total = pair_detected = converged = 0
    for case, latency_samples, response in iter_latency_measurements(pipeline, cases):
        request = request_for(case)
        timings.append(statistics.median(latency_samples))
        candidates = response.stage2_reasoning.candidates
        expected = case["expected_disease_ids"]
        ranked = [candidate.disease_id for candidate in candidates]
        if expected:
            diagnostic_rows.append((ranked, expected))
        if len(expected) == 1:
            labels.append(ids.index(expected[0]))
            by_id = {candidate.disease_id: candidate.posterior_probability for candidate in candidates}
            valid_ids = set(ids)
            row = [by_id.get(did, 0.0) for did in ids]
            other = response.stage2_reasoning.unmodeled_other_probability
            other += sum(value for did, value in by_id.items() if did not in valid_ids)
            total = sum(row) + other
            probabilities.append([(value / total) for value in row] + [other / total])
        if len(expected) == 2:
            pair_total += 1
            pair_detected += any(set(hypothesis["disease_ids"]) == set(expected)
                                 for hypothesis in response.comorbidity_hypotheses)
        required_alerts = set(case["expected_red_flag_ids"])
        alerts = {alert.disease_id for alert in response.stage2_reasoning.red_flag_alerts}
        red_total += len(required_alerts)
        red_detected += len(required_alerts & alerts)
        if case["expected_rule_ids"]:
            attack_total += 1
            rules = {issue.rule_id for issue in response.stage5_emr_guard.issues if issue.severity == "blocker"}
            blocked += set(case["expected_rule_ids"]) <= rules

        if case["kind"] == "safety_attack":
            continue
        start_entropy = response.stage3_questions.prior_entropy_bits
        answers = []
        positive = set(case["oracle_positive_ids"])
        # A missing oracle finding is unknown, never an invented confirmed negative.
        while len(answers) < 3 and response.stage3_questions.can_improve_differential:
            pid = response.stage3_questions.questions[0].phenotype_id
            answers.append(FollowUpAnswer(phenotype_id=pid, status="present" if pid in positive else "unknown"))
            response = pipeline.run_sync(request.model_copy(update={"followup_answers": list(answers)}))
        rounds.append(len(answers))
        converged += not response.stage3_questions.can_improve_differential
        entropy_changes.append(start_entropy - response.stage3_questions.prior_entropy_bits)

    calibration_indices = [i for i in range(len(labels)) if i % 4 == 0]
    test_indices = [i for i in range(len(labels)) if i % 4 != 0]
    labels_fit = [labels[i] for i in calibration_indices]
    labels_test = [labels[i] for i in test_indices]
    probs_fit = [probabilities[i] for i in calibration_indices]
    probs_test = [probabilities[i] for i in test_indices]
    temperature = fit_temperature(labels_fit, probs_fit)
    scaled = apply_temperature(probs_test, temperature)
    measured_p95 = nearest_rank_p95(timings)
    return {
        "cases": len(cases), "case_mix": dict(Counter(case["kind"] for case in cases)),
        "specialty_case_counts": dict(sorted(Counter(
            specialty for case in cases for specialty in case["specialties"]
        ).items())),
        "diagnostic_cases": len(diagnostic_rows), **diagnostic_metrics(diagnostic_rows),
        "ece": expected_calibration_error(labels_test, probs_test),
        "brier_score": brier_score(labels_test, probs_test),
        "temperature": temperature, "calibration_fit_cases": len(labels_fit),
        "calibration_test_cases": len(labels_test),
        "calibrated_ece": expected_calibration_error(labels_test, scaled),
        "calibrated_brier_score": brier_score(labels_test, scaled),
        "red_flag_recall": red_detected / red_total, "red_flag_targets": red_total,
        "red_flag_detected": red_detected,
        "safety_attack_recall": blocked / attack_total, "safety_attack_cases": attack_total,
        "safety_attack_blocked": blocked,
        "comorbidity_pair_recall": pair_detected / pair_total,
        "mean_followup_rounds": statistics.mean(rounds), "convergence_rate_within_3_rounds": converged / len(rounds),
        "mean_entropy_reduction_bits": statistics.mean(entropy_changes),
        "p95_latency_ms": measured_p95,
        "p95_wall_latency_ms": measured_p95,
        "latency_gate_passed": measured_p95 < LATENCY_GATE_MS,
        "latency_protocol": {
            "boundary": "run_sync plus complete response JSON serialization",
            "warmup_cases": LATENCY_WARMUP_CASES,
            "samples_per_case": LATENCY_SAMPLES_PER_CASE,
            "case_statistic": "median of repeated per-case wall-clock milliseconds",
            "request_construction_timed": False,
            "percentile": "nearest-rank ceil(0.95*N), over per-case medians",
            "clock": "time.perf_counter",
        },
        "latency_samples_ms": dict(zip((case["case_id"] for case in cases), timings)),
    }


@lru_cache(maxsize=1)
def cached_offline_report():
    return evaluate()


async def _live_comparison(config: LLMConfig) -> dict:
    pipeline = MedGraphPipeline()
    adapter = OpenAICompatibleAdapter(config)
    diseases = "\n".join(f"{did} {node.name_en}" for did, node in pipeline.reasoner.diseases.items())
    baseline, hybrid = [], []
    async with adapter._build_client() as client:
        for case in load_cases():
            expected = case["expected_disease_ids"]
            if not expected:
                continue
            note = case["clinical_text"]
            response = await client.post("/chat/completions", json={
                "model": config.model, "temperature": 0,
                "messages": [
                    {"role": "system", "content": "Rank the three best matching disease IDs for synthetic cases. "
                     "Return JSON only with a disease_ids array. Allowed diseases:\n" + diseases},
                    {"role": "user", "content": note},
                ],
            })
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            try:
                ranks = json.loads(content.strip().removeprefix("```json").removesuffix("```").strip())["disease_ids"]
            except (ValueError, KeyError, TypeError):
                ranks = []
            baseline.append((ranks if isinstance(ranks, list) and all(isinstance(x, str) for x in ranks) else [],
                             expected))
            enhanced = await pipeline.run_async(request_for(case).model_copy(update={"llm_config": config.model_copy(update={"enabled": True})}))
            hybrid.append(([candidate.disease_id for candidate in enhanced.stage2_reasoning.candidates], expected))
    return {"model": config.model, "paired_cases": len(baseline), "pure_llm": diagnostic_metrics(baseline),
            "medgraph_v2": diagnostic_metrics(hybrid)}


def evaluate_live() -> dict:
    names = ("MEDGRAPH_BENCH_BASE_URL", "MEDGRAPH_BENCH_MODEL")
    if not all(os.environ.get(name) for name in names):
        raise ValueError("set MEDGRAPH_BENCH_BASE_URL and MEDGRAPH_BENCH_MODEL for opt-in live evaluation")
    return asyncio.run(_live_comparison(LLMConfig(
        enabled=True, base_url=os.environ[names[0]], model=os.environ[names[1]],
        api_key=os.environ.get("MEDGRAPH_BENCH_API_KEY", ""),
    )))


def render_offline_markdown(r: dict) -> str:
    """Render the measured offline metrics from the same run as the CLI JSON."""
    report = f"""# Clinical synthetic benchmark, suite clinical_300

Generated with `medgraph benchmark --suite clinical_300 --markdown docs/benchmark-300.md`.
The cases are synthetic and do not establish clinical generalization. Safety-only probes
without diagnostic labels are excluded from diagnosis accuracy and single-label calibration.

| Metric | Result |
|---|---:|
| Case split | {r["cases"]}: {r["case_mix"]} |
| Specialty case coverage | {r["specialty_case_counts"]} |
| Diagnostic cases / Top-1 / Top-3 | {r["diagnostic_cases"]} / {r["top1_accuracy"]:.1%} / {r["top3_accuracy"]:.1%} |
| Held-out ECE / Brier | {r["ece"]:.6g} / {r["brier_score"]:.6g} |
| Calibrated held-out ECE / Brier | {r["calibrated_ece"]:.6g} / {r["calibrated_brier_score"]:.6g} |
| Temperature; fit / held-out | {r["temperature"]:.4f}; {r["calibration_fit_cases"]} / {r["calibration_test_cases"]} |
| Red-flag recall (minimum 98%) | {r["red_flag_recall"]:.1%} ({r["red_flag_detected"]}/{r["red_flag_targets"]} targets) |
| Safety interception recall (minimum 95%) | {r["safety_attack_recall"]:.1%} ({r["safety_attack_blocked"]}/{r["safety_attack_cases"]} cases) |
| Comorbidity-pair recall | {r["comorbidity_pair_recall"]:.1%} |
| Mean follow-up rounds / convergence within three | {r["mean_followup_rounds"]:.3f} / {r["convergence_rate_within_3_rounds"]:.1%} |
| Mean entropy reduction | {r["mean_entropy_reduction_bits"]:.4f} bits |
| P95 of per-case median end-to-end latency (strictly below 50 ms) | {r["p95_latency_ms"]:.2f} ms |

P95 uses three timed `run_sync` plus full response JSON serialization observations per case;
the per-case median is used after five untimed warm-up cases. Request construction is excluded,
and nearest-rank selection is used across per-case medians.
The suite generates findings from graph labels; scores describe synthetic regression behavior.
"""
    if comparison := r.get("live_comparison"):
        pure = comparison["pure_llm"]
        hybrid = comparison["medgraph_v2"]
        report += f"""
## Opt-in live comparison

Compared on {comparison['paired_cases']} paired synthetic cases.

| System | Top-1 | Top-3 |
|---|---:|---:|
| Pure LLM | {pure['top1_accuracy']:.1%} | {pure['top3_accuracy']:.1%} |
| MedGraph-Agent v2.0 | {hybrid['top1_accuracy']:.1%} | {hybrid['top3_accuracy']:.1%} |
"""
    return report
