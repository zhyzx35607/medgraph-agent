"""FastAPI application providing REST, SSE streaming, and the interactive Web Workbench."""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from medgraph_agent.benchmark import cached_offline_report
from medgraph_agent.evidence_table import extract_papers
from medgraph_agent.kg_validator import validate_or_raise
from medgraph_agent.patient_summary import build_patient_brief, render_html, render_text
from medgraph_agent.pipeline import MedGraphPipeline
from medgraph_agent.safety import medication_conflicts, safety_rules
from medgraph_agent.schemas import (
    MEDICAL_DISCLAIMER,
    ConsultationRequest,
    ConsultationResponse,
    PatientProfile,
)
from medgraph_agent.temporal_graph.cli import _read_records
from medgraph_agent.temporal_graph.cohort import evaluate_cohort, parse_cohort_criteria
from medgraph_agent.temporal_graph.core import TemporalGraph
from medgraph_agent.treatment_timeline import extract_timeline, render_csv, render_markdown

STATIC_DIR = Path(__file__).resolve().parent / "static"


class MedicationMatrixRequest(BaseModel):
    medications: list[str] = Field(min_length=2, max_length=24)


class CohortQueryRequest(BaseModel):
    graph_jsonl: str = Field(min_length=1, max_length=5_000_000)
    as_of: str
    known_at: str
    complete_through: str | None = None
    criteria: dict


class TreatmentTimelineRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1_000_000)
    source: str = Field(default="", max_length=500)


class EvidencePaperRequest(BaseModel):
    filename: str
    text: str


class EvidenceTableRequest(BaseModel):
    papers: list[EvidencePaperRequest] = Field(min_length=1, max_length=100)


class PatientBriefRequest(BaseModel):
    timeline_text: str = Field(min_length=1, max_length=1_000_000)
    timeline_source: str = Field(default="", max_length=500)
    event_indexes: list[int] = Field(default_factory=list, max_length=200)
    guideline_ids: list[str] = Field(default_factory=list, max_length=20)
    questions: list[str] = Field(default_factory=list, max_length=30)
    current_medications: list[str] = Field(default_factory=list, max_length=24)
    sections: dict[str, str] = Field(default_factory=dict)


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

    @application.post("/api/treatment-timeline")
    def treatment_timeline(request: TreatmentTimelineRequest) -> dict:
        events = extract_timeline(request.text, source=request.source.strip() or "Pasted text")
        return {
            "events": events,
            "csv": render_csv(events),
            "markdown": render_markdown(events),
        }

    @application.get("/api/treatment-timeline/sample")
    def sample_treatment_timeline() -> dict:
        sample_file = Path(__file__).resolve().parents[1] / "data" / "sample_patient_brief_note.txt"
        return {"text": sample_file.read_text(encoding="utf-8"), "source": "Bundled de-identified sample"}

    @application.post("/api/patient-brief")
    def patient_brief(request: PatientBriefRequest) -> dict:
        """Build a patient-facing brief only from server-verified source excerpts."""
        source = request.timeline_source.strip() or "Pasted text"
        all_events = extract_timeline(request.timeline_text, source=source)
        if any(index < 0 or index >= len(all_events) for index in request.event_indexes):
            raise HTTPException(
                status_code=422,
                detail="Selected timeline event is no longer available; extract the timeline again.",
            )
        selected_events = [all_events[index] for index in dict.fromkeys(request.event_indexes)]
        known_guidelines = {guideline.id: guideline for guideline in pipeline.retriever.guidelines}
        if any(guideline_id not in known_guidelines for guideline_id in request.guideline_ids):
            raise HTTPException(status_code=422, detail="Selected guideline evidence is not in the bundled catalog.")
        selected_guidelines = [known_guidelines[guideline_id] for guideline_id in dict.fromkeys(request.guideline_ids)]
        evidence_cards = [
            {
                "guideline_id": item.id,
                "title": item.title,
                "source": item.source,
                "year": item.year,
                "evidence_level": item.evidence_level,
                "grade": item.grade,
                "key_points": item.key_points,
                "differential_pearls": item.differential_pearls,
            }
            for item in selected_guidelines
        ]
        brief = build_patient_brief(
            selected_events,
            evidence_cards,
            questions=request.questions,
            current_medications=request.current_medications,
            sections=request.sections,
        )
        return {
            "brief": jsonable_encoder(brief),
            "html": render_html(brief),
            "text": render_text(brief),
        }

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

    @application.post("/api/cohort/query")
    def query_cohort(request: CohortQueryRequest) -> dict:
        graph = _read_records(StringIO(request.graph_jsonl), "<request>", TemporalGraph())
        criteria = parse_cohort_criteria(request.criteria)
        matches = evaluate_cohort(graph, criteria, request.as_of, request.known_at, request.complete_through)
        return {"as_of": request.as_of, "patients": [
            {"patient_id": result.patient_id, "status": result.status,
             "evidence_complete": result.evidence_complete,
             "evidence": [item.__dict__ if hasattr(item, "__dict__") else {
                 "assertion_id": item.assertion_id, "kind": item.kind, "code": item.code,
                 "event_date": item.event_date, "source_id": item.source_id,
                 "source_type": item.source_type} for item in result.evidence],
             "unmet_criteria": result.unmet_criteria, "reason": result.reason}
            for result in matches]}

    @application.post("/api/evidence-table/compare")
    def compare_evidence_papers(request: EvidenceTableRequest) -> dict:
        """Extract traceable study claims from papers supplied by the researcher."""
        papers = [paper.model_dump() for paper in request.papers]
        return {"studies": extract_papers(papers)}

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
