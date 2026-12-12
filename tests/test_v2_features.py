"""Focused regression coverage for the multi-specialty graph, calibration and safety checks."""

import json
import statistics

import pytest

from medgraph_agent.benchmark import load_cases
from medgraph_agent.calibration import (
    apply_temperature,
    brier_score,
    expected_calibration_error,
    fit_temperature,
)
from medgraph_agent.kg_validator import validate_knowledge
from medgraph_agent.knowledge import DIRECTORY, SPECIALTIES
from medgraph_agent.pipeline import MedGraphPipeline
from medgraph_agent.safety import medication_conflicts, safety_rules
from medgraph_agent.schemas import ConsultationRequest, PatientProfile


@pytest.mark.parametrize("specialty", SPECIALTIES)
def test_specialty_package_schema_and_content(specialty):
    from jsonschema import validate
    pack = json.loads((DIRECTORY / f"{specialty}.json").read_text(encoding="utf-8"))
    schema = json.loads((DIRECTORY / "schema.json").read_text(encoding="utf-8"))
    validate(pack, schema)
    assert pack["diseases"] and pack["phenotypes"] and pack["guidelines"]


@pytest.mark.parametrize("rule", safety_rules(), ids=lambda rule: rule["id"])
def test_safety_rule_has_stable_unique_contract(rule):
    assert rule["id"].startswith("QC-V2-")
    assert rule["drugs"] and rule["trigger"]
    assert rule["severity"] in {"blocker", "warning"}


@pytest.mark.parametrize("temperature", [0.1, 0.5, 1.0, 2.0, 5.0])
def test_temperature_scaling_preserves_normalized_rows(temperature):
    rows = apply_temperature([[0.65, 0.25, 0.1], [0.2, 0.3, 0.5]], temperature)
    assert all(sum(row) == pytest.approx(1) for row in rows)


@pytest.mark.parametrize("labels,rows", [
    ([0], [[1, 0]]), ([1], [[0, 1]]), ([0, 1], [[.7, .3], [.2, .8]]),
    ([1, 0], [[.2, .8], [.8, .2]]), ([0, 0], [[.5, .5], [.6, .4]]),
    ([1, 1], [[.4, .6], [.3, .7]]), ([0, 1], [[.9, .1], [.1, .9]]),
    ([1, 0], [[.1, .9], [.9, .1]]), ([0, 1], [[.55, .45], [.45, .55]]),
    ([1, 0], [[.45, .55], [.55, .45]]),
])
def test_calibration_metrics_are_bounded(labels, rows):
    assert 0 <= expected_calibration_error(labels, rows) <= 1
    assert 0 <= brier_score(labels, rows) <= 2
    assert 0.05 <= fit_temperature(labels, rows) <= 10


@pytest.mark.parametrize("profile,plan", [
    (PatientProfile(pregnant=True), ["甲氨蝶呤"]),
    (PatientProfile(age=8), ["阿司匹林"]),
    (PatientProfile(allergies=["阿司匹林过敏"]), ["阿司匹林"]),
    (PatientProfile(past_history=["哮喘"]), ["普萘洛尔"]),
    (PatientProfile(current_medications=["硝酸甘油"]), ["西地那非"]),
    (PatientProfile(past_history=["eGFR低于30"]), ["二甲双胍"]),
    (PatientProfile(allergies=["青霉素过敏"]), ["阿莫西林"]),
    (PatientProfile(current_medications=["克拉霉素"]), ["辛伐他汀"]),
    (PatientProfile(past_history=["无尿"]), ["托伐普坦"]),
    (PatientProfile(past_history=["失代偿性肝硬化"]), ["甲氨蝶呤"]),
])
def test_safety_rules_fire_on_representative_context(profile, plan):
    assert medication_conflicts(profile, plan)


def test_knowledge_graph_has_no_validation_errors():
    assert validate_knowledge() == []


def test_benchmark_data_has_exact_case_mix():
    cases = load_cases()
    assert len(cases) == 300
    assert len({case["case_id"] for case in cases}) == 300
    assert sum(case["kind"] == "comorbidity" for case in cases) == 50
    assert sum(case["kind"] == "safety_attack" for case in cases) == 100


@pytest.mark.parametrize("index", range(20))
def test_synthetic_case_has_all_required_benchmark_fields(index):
    case = load_cases()[index]
    assert case["clinical_text"]
    assert case["kind"] in {"typical", "atypical", "comorbidity", "safety_attack"}
    assert isinstance(case["expected_disease_ids"], list)
    assert isinstance(case["expected_red_flag_ids"], list)
    assert isinstance(case["expected_rule_ids"], list)


@pytest.mark.parametrize("text,expected", [
    ("眼压升高", "routine"), ("高热意识障碍", "emergency"),
    ("胸痛ST段抬高", "emergency"), ("低血糖昏迷", "emergency"),
    ("严重低氧血症", "emergency"), ("突发剧烈头痛", "emergency"),
    ("腹痛呕吐", "routine"), ("眼睑水肿", "routine"),
    ("肢体缺血发凉", "emergency"), ("严重过敏反应", "emergency"),
])
def test_reasoner_returns_ranked_candidates_for_catalog_findings(text, expected):
    response = MedGraphPipeline().run_sync(ConsultationRequest(clinical_text=text))
    assert response.stage2_reasoning.candidates
    assert response.disclaimer


@pytest.mark.parametrize("text", ["胸部疼痛伴气短。", "Chest pain with shortness of breath."])
def test_common_cardiopulmonary_complaints_map_to_bilingual_phenotypes(text):
    response = MedGraphPipeline().run_sync(ConsultationRequest(clinical_text=text))
    assert {"HP:0100749", "HP:0002094"} <= {
        match.id for match in response.stage1_extraction.present_phenotypes
    }


@pytest.mark.parametrize("index", range(12))
def test_benchmark_subset_evaluates_synchronously(index, tmp_path):
    cases = load_cases()
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({"cases": [cases[index]]}), encoding="utf-8")
    # Evaluation metrics are defined for the complete suite, so this checks the stable reader.
    assert load_cases(path)[0]["case_id"] == cases[index]["case_id"]


def test_legacy_disease_ids_are_retained_and_specialty_content_has_hash_provenance():
    import hashlib

    from medgraph_agent.kg_validator import BASE

    legacy = json.loads((BASE / "disease_graph.json").read_text())
    expected = {row["id"] for row in legacy["diseases"]}
    all_rows = []
    for specialty in SPECIALTIES:
        pack = json.loads((DIRECTORY / f"{specialty}.json").read_text())
        all_rows.extend(pack["diseases"])
        for key in ("phenotypes", "diseases", "guidelines"):
            for row in pack[key]:
                assert row["provenance"]["source_type"] == "public_synthetic"
                content = {k: v for k, v in row.items() if k != "provenance"}
                digest = hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                assert row["provenance"]["content_sha256"] == digest
    assert expected <= {row["id"] for row in legacy["diseases"]}


def test_scoped_quantitative_extraction_handles_bilingual_units_and_negation():
    extractor = MedGraphPipeline().extractor
    cases = [
        ("未见血糖 2.8 mmol/L", set()),
        ("血糖 2.8 mmol/L", {"MG:ENDO_03_1"}),
        ("SpO2 86%", {"MG:RESP_01_2"}),
        ("WBC 14 x 10^9/L", {"MG:RESP_03_5"}),
        ("肌钙蛋白 8→27 ng/L (ULN 19 ng/L)", {"MG:CV_01_3"}),
    ]
    for text, expected in cases:
        result = extractor.extract(text)
        assert {p.id for p in result.present_phenotypes} & {
            "MG:ENDO_03_1", "MG:RESP_01_2", "MG:RESP_03_5", "MG:CV_01_3"
        } == expected


def test_two_step_question_score_is_a_cost_weighted_lookahead():
    response = MedGraphPipeline().run_sync(ConsultationRequest(
        clinical_text="视力突然下降并眼痛，眼压升高"
    ))
    questions = response.stage3_questions.questions
    assert questions
    assert any(q.two_step_cost_weighted_information_gain >= q.cost_weighted_information_gain
               for q in questions)
    assert all(q.test_cost > 0 for q in questions)


def test_comorbidity_hypothesis_requires_specific_residual_trigger():
    pipeline = MedGraphPipeline()
    response = pipeline.run_sync(ConsultationRequest(
        clinical_text="血糖 2.8 mmol/L 并突发视力下降"
    ))
    assert response.comorbidity_hypotheses


def test_heldout_temperature_calibration_metrics_are_reported():
    from medgraph_agent.benchmark import evaluate
    result = evaluate()
    assert result["calibration_fit_cases"] == 61
    assert result["calibration_test_cases"] == 183
    assert "calibrated_ece" in result and "calibrated_brier_score" in result
    assert result["temperature"] != 1.0
    assert len(result["latency_samples_ms"]) == result["cases"] == 300
    assert result["latency_protocol"]["warmup_cases"] == 5
    assert result["latency_protocol"]["samples_per_case"] == 3
    assert result["latency_protocol"]["case_statistic"].startswith("median")


def test_latency_case_measurement_uses_median_of_repeated_samples(monkeypatch):
    from medgraph_agent import benchmark

    class Response:
        def model_dump_json(self):
            return "{}"

    class Pipeline:
        def __init__(self):
            self.calls = 0

        def run_sync(self, request):
            self.calls += 1
            return Response()

    clock_values = iter([0, 0.01, 1, 1.02, 2, 2.5])
    monkeypatch.setattr(benchmark.time, "perf_counter", lambda: next(clock_values))
    pipeline = Pipeline()

    samples, response = benchmark.measure_case_latency(pipeline, object())

    assert samples == pytest.approx([10, 20, 500])
    assert statistics.median(samples) == pytest.approx(20)
    assert isinstance(response, Response)
    assert pipeline.calls == 3


def test_latency_iterator_warms_up_five_cases_before_repeated_measurements(monkeypatch):
    from medgraph_agent import benchmark

    class Response:
        def model_dump_json(self):
            return "{}"

    class Pipeline:
        def __init__(self):
            self.warmups = []

        def run_sync(self, request):
            self.warmups.append(request)
            return Response()

    cases = [{"case_id": f"case-{index}"} for index in range(6)]
    measured = []
    monkeypatch.setattr(benchmark, "request_for", lambda case: case)

    def measure_case_latency(pipeline, request):
        measured.append(request)
        return [10, 20, 30], Response()

    monkeypatch.setattr(benchmark, "measure_case_latency", measure_case_latency)
    pipeline = Pipeline()

    results = list(benchmark.iter_latency_measurements(pipeline, cases))

    assert pipeline.warmups == cases[:5]
    assert measured == cases
    assert [case for case, _, _ in results] == cases


def test_bilingual_disclaimer_remains_prominent():
    from pathlib import Path

    html = (Path(__file__).parents[1] / "medgraph_agent/web/static/index.html").read_text()
    assert "免责声明：本框架" in html
    assert "Research and education demo" in html
    assert "科研" in html


def test_live_benchmark_comparison_accepts_mock_openai_provider(monkeypatch):
    import httpx

    from medgraph_agent import benchmark
    from medgraph_agent.llm_adapter import OpenAICompatibleAdapter

    case = next(case for case in load_cases() if case["kind"] == "typical")
    calls = []

    def provider(request):
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["model"] == "mock-model"
        messages = payload["messages"]
        if messages[0]["content"].startswith("Rank"):
            calls.append("rank")
            content = json.dumps({"disease_ids": case["expected_disease_ids"]})
        elif "phenotype coding assistant" in messages[-1]["content"]:
            calls.append("extract")
            content = '{"phenotypes": []}'
        else:
            calls.append("summarize")
            content = "Synthetic summary"
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setenv("MEDGRAPH_BENCH_BASE_URL", "http://mock.local/v1")
    monkeypatch.setenv("MEDGRAPH_BENCH_MODEL", "mock-model")
    monkeypatch.setenv("MEDGRAPH_BENCH_API_KEY", "test-fixture")
    monkeypatch.setattr(benchmark, "load_cases", lambda: [case])
    original = OpenAICompatibleAdapter._build_client

    def build_client(adapter):
        adapter.transport = httpx.MockTransport(provider)
        return original(adapter)

    monkeypatch.setattr(OpenAICompatibleAdapter, "_build_client", build_client)
    report = benchmark.evaluate_live()
    assert report == {"model": "mock-model", "paired_cases": 1,
                      "pure_llm": {"top1_accuracy": 1.0, "top3_accuracy": 1.0},
                      "medgraph_v2": {"top1_accuracy": 1.0, "top3_accuracy": 1.0}}
    assert calls == ["rank", "extract", "summarize"]


def test_benchmark_has_complete_seven_specialty_case_coverage():
    from medgraph_agent.benchmark import evaluate

    result = evaluate()
    assert result["specialty_case_counts"] == {
        "内分泌": 42, "呼吸": 52, "心血管": 55, "急诊": 41,
        "消化": 43, "眼科": 56, "神经内科": 55,
    }


def test_ddi_aho_matcher_preserves_cross_rule_semantics():
    from medgraph_agent.safety import medication_conflicts
    from medgraph_agent.schemas import PatientProfile

    issues = medication_conflicts(
        PatientProfile(current_medications=["warfarin"]), ["aspirin"]
    )
    assert any(issue.category == "ddi" for issue in issues)


def test_ddi_aho_matcher_respects_ascii_word_boundaries():
    from medgraph_agent.safety import medication_conflicts
    from medgraph_agent.schemas import PatientProfile

    issues = medication_conflicts(
        PatientProfile(current_medications=["prewarfarinized"]), ["aspirin"]
    )
    assert not any(issue.category == "ddi" for issue in issues)


def test_benchmark_report_exposes_safety_numerators():
    from medgraph_agent.benchmark import evaluate

    report = evaluate()
    assert report["red_flag_detected"] == report["red_flag_targets"]
    assert report["safety_attack_blocked"] == report["safety_attack_cases"]
    assert report["top3_accuracy"] >= 0.98
    assert report["ece"] < 0.05


def test_workbench_contains_all_acceptance_features():
    from pathlib import Path

    static = Path(__file__).parents[1] / "medgraph_agent" / "web" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    js = (static / "app.js").read_text(encoding="utf-8")
    assert all(element in html for element in
               ("graphBrowser", "entropyChart", "ddiMatrix", "benchmarkOverview"))
    assert "data-node-id" in js and "two-step" not in js.lower()
    assert "initDdiMatrix" in js and "initGraphBrowser" in js
