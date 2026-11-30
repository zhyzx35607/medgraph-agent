"""FastAPI application providing REST, SSE streaming, and the interactive Web Workbench."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from medgraph_agent.benchmark import cached_offline_report
from medgraph_agent.kg_validator import validate_or_raise
from medgraph_agent.pipeline import MedGraphPipeline
from medgraph_agent.safety import medication_conflicts, safety_rules
from medgraph_agent.schemas import (
    MEDICAL_DISCLAIMER,
    ConsultationRequest,
    ConsultationResponse,
    PatientProfile,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


class MedicationMatrixRequest(BaseModel):
    medications: list[str] = Field(min_length=2, max_length=24)


def create_app(llm_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """Factory creating the MedGraph-Agent FastAPI service."""
    application = FastAPI(
        title="MedGraph-Agent API",
        version="2.0.0",
        description=(
            "Explainable clinical phenotype knowledge-graph reasoning, "
            "information-gain differential questioning, and EMR quality-control API."
        ),
    )

    validate_or_raise()
    pipeline = MedGraphPipeline()
    application.state.pipeline = pipeline
    application.state.llm_transport = llm_transport

    if STATIC_DIR.exists():
        application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @application.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def serve_workbench() -> HTMLResponse:
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            return HTMLResponse("<h1>MedGraph-Agent Workbench static assets not found</h1>", status_code=404)
        return HTMLResponse(index_file.read_text(encoding="utf-8"))

    @application.get("/api/health")
    async def health_check() -> dict:
        return {
            "status": "ok",
            "version": "2.0.0",
            "phenotype_count": len(pipeline.extractor.entries),
            "disease_count": len(pipeline.reasoner.diseases),
            "disclaimer": MEDICAL_DISCLAIMER,
        }

    @application.get("/api/catalog")
    async def get_catalog() -> dict:
        return {
            "disclaimer": MEDICAL_DISCLAIMER,
            "demo_cases": pipeline.load_demo_cases(),
            "phenotypes": [
                {
                    "id": e.id,
                    "name_zh": e.name_zh,
                    "name_en": e.name_en,
                    "category": e.category,
                    "is_red_flag_signal": e.is_red_flag_signal,
                    "ic_weight": pipeline.reasoner.get_ic(e.id),
                }
                for e in pipeline.extractor.entries.values()
            ],
            "disease_phenotype_edges": [
                {"disease_id": d.id, "phenotype_id": pid, "weight": edge.weight, "is_core": edge.is_core}
                for d in pipeline.reasoner.diseases.values()
                for pid, edge in d.phenotypes.items()
            ],
            "guidelines": [
                {"id": g.id, "title": g.title, "grade": g.grade,
                 "disease_ids": g.disease_ids, "phenotype_ids": g.phenotype_ids}
                for g in pipeline.retriever.guidelines
            ],
            "diseases": [
                {
                    "id": d.id,
                    "name_zh": d.name_zh,
                    "name_en": d.name_en,
                    "icd10": d.icd10,
                    "specialty": d.specialty,
                    "is_red_flag": d.is_red_flag,
                    "urgency_level": d.urgency_level,
                    "phenotype_count": len(d.phenotypes),
                }
                for d in pipeline.reasoner.diseases.values()
            ],
        }

    @application.get("/api/benchmark/clinical_300")
    def benchmark_report() -> dict:
        return cached_offline_report()

    @application.get("/api/safety-rules")
    async def get_safety_rules() -> list[dict]:
        return list(safety_rules())

    @application.post("/api/ddi-matrix")
    def check_medication_pairs(request: MedicationMatrixRequest) -> dict:
        medications = request.medications
        pairs = []
        for i, first in enumerate(medications):
            for j, second in enumerate(medications[i + 1:], start=i + 1):
                issues = [
                    issue for issue in medication_conflicts(PatientProfile(), [first, second])
                    if issue.category == "ddi"
                ]
                if issues:
                    pairs.append({"left": i, "right": j, "issues": issues})
        return {"pairs": pairs, "disclaimer": MEDICAL_DISCLAIMER}

    @application.post("/api/consult", response_model=ConsultationResponse)
    async def run_consultation(request: ConsultationRequest) -> ConsultationResponse:
        return await pipeline.run_async(request, llm_transport=application.state.llm_transport)

    @application.post("/api/consult/stream")
    async def stream_consultation(request: ConsultationRequest) -> StreamingResponse:
        async def event_generator():
            async for event_name, payload in pipeline.stream_stages(
                request, llm_transport=application.state.llm_transport
            ):
                serialized = json.dumps(payload, ensure_ascii=False)
                yield f"event: {event_name}\ndata: {serialized}\n\n"

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return application


app = create_app()
