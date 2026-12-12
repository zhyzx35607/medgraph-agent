"""End-to-end tests: FastAPI REST/SSE, OpenAI MockTransport adapter, and CLI commands."""

import importlib
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from medgraph_agent.cli import main as cli_main
from medgraph_agent.pipeline import MedGraphPipeline
from medgraph_agent.schemas import ConsultationRequest, LLMConfig

web_app = importlib.import_module("medgraph_agent.web.app")
from medgraph_agent.web.app import create_app


def test_fastapi_health_catalog_and_workbench_html():
    app = create_app()
    client = TestClient(app)

    r_html = client.get("/")
    assert r_html.status_code == 200
    assert "MedGraph-Agent" in r_html.text

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    health = r_health.json()
    assert health["status"] == "ok"
    assert health["disease_count"] >= 120
    assert health["phenotype_count"] >= 450

    r_cat = client.get("/api/catalog")
    assert r_cat.status_code == 200
    catalog = r_cat.json()
    assert len(catalog["demo_cases"]) == 5
    assert len(catalog["guidelines"]) >= 80


def test_workbench_startup_rejects_invalid_knowledge(monkeypatch):
    # The app refuses to finish startup unless its graph validation guard succeeds.
    monkeypatch.setattr(
        web_app, "validate_or_raise",
        lambda: (_ for _ in ()).throw(ValueError("broken synthetic reference")),
    )
    with pytest.raises(ValueError, match="broken synthetic reference"):
        web_app.create_app()


def test_fastapi_consult_rest_endpoint():
    app = create_app()
    client = TestClient(app)

    payload = {
        "clinical_text": "右眼突发剧痛、虹视、眼压50mmHg、瞳孔散大固定、角膜水肿",
        "patient_profile": {"age": 65, "sex": "female", "allergies": ["磺胺类过敏"]},
        "proposed_plan": ["甘露醇降眼压", "毛果芸香碱右眼缩瞳"],
    }
    resp = client.post("/api/consult", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["engine_mode"] == "deterministic"
    assert data["stage2_reasoning"]["candidates"][0]["disease_id"] == "DIS:OPH_001"
    assert data["stage5_emr_guard"]["passed"] is True


def test_fastapi_consult_stream_sse_emits_all_five_stages():
    app = create_app()
    client = TestClient(app)

    payload = {
        "clinical_text": "左眼眼红伴视物模糊半天",
        "patient_profile": {"age": 50, "sex": "male"},
    }
    events = []
    with client.stream("POST", "/api/consult/stream", json=payload) as stream:
        assert stream.status_code == 200
        for line in stream.iter_lines():
            if line.startswith("event: "):
                events.append(line.removeprefix("event: ").strip())

    assert events == [
        "stage1_extraction",
        "stage2_reasoning",
        "stage3_questions",
        "stage4_evidence",
        "stage5_emr_guard",
        "complete",
    ]


@pytest.mark.anyio
async def test_openai_compatible_mock_transport_augments_and_validates_ids():
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        assert request.url.path.endswith("/chat/completions")
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "mock-med-llm"

        if call_count == 1:
            # Return one valid phenotype ID + one hallucinated ID that MUST be filtered out
            content = json.dumps(
                {
                    "phenotypes": [
                        {"id": "HP:0000551", "polarity": "present", "span": "看东西颜色发暗"},
                        {"id": "HP:9999999", "polarity": "present", "span": "幻觉编码"},
                    ]
                }
            )
        else:
            content = "基于图谱定量推理，优先考虑急性视神经炎（DIS:OPH_015），建议完善眼眶MRI与AQP4抗体。"

        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": content}}]},
        )

    transport = httpx.MockTransport(handler)
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="左眼亚急性视力下降，眼球转动痛，RAPD阳性，看东西颜色发暗",
        llm_config=LLMConfig(
            enabled=True,
            base_url="https://mock.llm.local/v1",
            api_key="test-key",
            model="mock-med-llm",
        ),
    )
    resp = await pipeline.run_async(req, llm_transport=transport)

    assert resp.engine_mode == "llm_augmented"
    pos_ids = {p.id for p in resp.stage1_extraction.present_phenotypes}
    assert "HP:0000551" in pos_ids
    assert "HP:9999999" not in pos_ids
    assert resp.stage2_reasoning.candidates[0].disease_id == "DIS:OPH_015"
    assert "急性视神经炎" in (resp.llm_clinical_brief or "")


@pytest.mark.anyio
async def test_openai_adapter_error_falls_back_gracefully_to_deterministic():
    def failing_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "upstream unavailable"})

    transport = httpx.MockTransport(failing_handler)
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="右眼干涩异物感，泪膜破裂时间缩短",
        llm_config=LLMConfig(
            enabled=True,
            base_url="https://mock.llm.local/v1",
            api_key="test-key",
            model="mock-med-llm",
        ),
    )
    resp = await pipeline.run_async(req, llm_transport=transport)
    assert resp.engine_mode == "deterministic"
    assert resp.stage2_reasoning.candidates[0].disease_id == "DIS:OPH_011"


def test_fastapi_app_accepts_injected_mock_llm_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps({"phenotypes": []})
                            if "Lexicon" in request.content.decode("utf-8")
                            else "图谱与循证指南对齐完成。"
                        }
                    }
                ]
            },
        )

    app = create_app(llm_transport=httpx.MockTransport(handler))
    client = TestClient(app)
    resp = client.post(
        "/api/consult",
        json={
            "clinical_text": "右眼突发眼痛，眼压49mmHg",
            "llm_config": {
                "enabled": True,
                "base_url": "https://mock.llm.local/v1",
                "api_key": "test-key",
                "model": "mock-med-llm",
            },
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["engine_mode"] == "llm_augmented"
    assert body["llm_clinical_brief"] == "图谱与循证指南对齐完成。"


def test_cli_demo_json_and_conflict_case(capsys):
    exit_code = cli_main(["demo", "--case", "qc_conflict_demo", "--json"])
    assert exit_code == 0
    captured = capsys.readouterr().out
    parsed = json.loads(captured)
    assert parsed["stage5_emr_guard"]["passed"] is False
    assert parsed["stage5_emr_guard"]["blocker_count"] >= 3


def test_cli_demo_unknown_case_returns_error_code():
    exit_code = cli_main(["demo", "--case", "nonexistent_case"])
    assert exit_code == 2


def test_cli_visit_summary_create_edit_and_export(tmp_path, capsys):
    workspace = Path(__file__).resolve().parents[1] / "medgraph_agent/visit_summary/fixtures/riley"
    draft = tmp_path / "就诊摘要.json"
    markdown = tmp_path / "就诊摘要.md"

    assert cli_main(["visit-summary", "list", "--workspace", str(workspace)]) == 0
    assert "emergency-note-2024-10-11" in capsys.readouterr().out

    assert cli_main(
        [
            "visit-summary",
            "create",
            "--workspace",
            str(workspace),
            "--start-date",
            "2024-10-10",
            "--end-date",
            "2024-10-13",
            "--select",
            "emergency-note-2024-10-11",
            "--output",
            str(draft),
        ]
    ) == 0
    assert "已创建就诊摘要草稿" in capsys.readouterr().out

    assert cli_main(
        [
            "visit-summary",
            "edit",
            str(draft),
            "--section",
            "reason_for_visit",
            "--text",
            "复核持续视物模糊。",
        ]
    ) == 0
    assert "已更新就诊摘要备注" in capsys.readouterr().out

    assert cli_main(
        ["visit-summary", "export", str(draft), "--format", "markdown", "--output", str(markdown)]
    ) == 0
    assert "已导出就诊摘要" in capsys.readouterr().out
    assert "复核持续视物模糊。" in markdown.read_text(encoding="utf-8")


def test_cli_visit_summary_list_reports_empty_workspace(tmp_path, capsys):
    assert cli_main(["visit-summary", "list", "--workspace", str(tmp_path)]) == 0
    assert "未找到可用的来源记录。" in capsys.readouterr().out
