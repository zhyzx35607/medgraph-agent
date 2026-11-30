"""Exercise the opt-in benchmark CLI with an OpenAI-compatible stub."""

import json
from collections import Counter

import httpx

from medgraph_agent import benchmark, cli
from medgraph_agent.llm_adapter import OpenAICompatibleAdapter


def test_live_benchmark_cli_runs_both_arms(monkeypatch, capsys, tmp_path):
    calls = Counter()

    def provider(request):
        assert request.url == "http://stub.test/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["model"] == "stub"
        temperature = payload["temperature"]
        calls[temperature] += 1
        responses = {
            0: '{"disease_ids":["unknown"]}',
            0.1: '{"phenotypes":[]}',
            0.2: "Synthetic stub summary.",
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": responses[temperature]}}]})

    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        OpenAICompatibleAdapter, "_build_client",
        lambda self: original_client(transport=httpx.MockTransport(provider),
            base_url=self.config.base_url,
        ),
    )
    original_evaluate = benchmark.evaluate
    monkeypatch.setattr(benchmark, "evaluate", lambda: original_evaluate())
    monkeypatch.setattr(cli, "evaluate", lambda: original_evaluate())
    monkeypatch.setenv("MEDGRAPH_BENCH_BASE_URL", "http://stub.test/v1")
    monkeypatch.setenv("MEDGRAPH_BENCH_MODEL", "stub")
    report_path = tmp_path / "benchmark.md"
    exit_code = cli.main(["benchmark", "--suite", "clinical_300", "--live-llm", "--markdown", str(report_path)])
    result = json.loads(capsys.readouterr().out)
    comparison = result["live_comparison"]
    assert comparison["paired_cases"] == result["diagnostic_cases"] == 294
    assert calls == {0: 294}
    assert comparison["pure_llm"] == {"top1_accuracy": 0, "top3_accuracy": 0}
    assert comparison["medgraph_v2"] == {"top1_accuracy": 1, "top3_accuracy": 1}
    report = report_path.read_text(encoding="utf-8")
    assert "| Pure LLM | 0.0% | 0.0% |" in report
    assert "| MedGraph-Agent v2.0 | 100.0% | 100.0% |" in report

    # Wall-clock timing has its own gate; it is independent of provider wiring.
    assert exit_code == int(not result["latency_gate_passed"])
