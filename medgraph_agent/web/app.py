"""FastAPI application providing REST, SSE streaming, and the interactive Web Workbench."""

from __future__ import annotations

import csv
import json
import os
import threading
import uuid
from dataclasses import replace
from datetime import date, datetime, timezone
from html import escape
from io import StringIO
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from medgraph_agent.benchmark import cached_offline_report
from medgraph_agent.evidence_table import extract_papers
from medgraph_agent.family_history import FamilyHistoryStore, default_store_path
from medgraph_agent.family_history import render_html as render_family_history_html
from medgraph_agent.family_history import render_markdown as render_family_history_markdown
from medgraph_agent.kg_validator import validate_or_raise
from medgraph_agent.lab_result_trends import export_csv as export_lab_results_csv
from medgraph_agent.lab_result_trends import load_sample_dataset, select_results
from medgraph_agent.medication_lists import (
    MedicationListStore,
)
from medgraph_agent.medication_lists import (
    render_csv as render_medication_list_csv,
)
from medgraph_agent.medication_lists import (
    render_print_html as render_medication_list_html,
)
from medgraph_agent.medication_timeline import (
    MedicationTimelineStore,
    parse_medication_records,
    record_to_dict,
)
from medgraph_agent.medication_timeline import (
    render_csv as render_medication_csv,
)
from medgraph_agent.medication_timeline import (
    render_markdown as render_medication_markdown,
)
from medgraph_agent.patient_summary import build_patient_brief, render_html, render_text
from medgraph_agent.pipeline import MedGraphPipeline
from medgraph_agent.report_glossary import read_report
from medgraph_agent.safety import medication_conflicts, safety_rules
from medgraph_agent.schemas import (
    MEDICAL_DISCLAIMER,
    ConsultationRequest,
    ConsultationResponse,
    PatientProfile,
)
from medgraph_agent.symptom_diary import SymptomDiary, build_visit_summary, render_visit_summary
from medgraph_agent.temporal_graph.cli import _read_records
from medgraph_agent.temporal_graph.cohort import evaluate_cohort, parse_cohort_criteria
from medgraph_agent.temporal_graph.core import TemporalGraph
from medgraph_agent.treatment_timeline import extract_timeline, render_csv, render_markdown
from medgraph_agent.visit_summary import assemble_visit_summary, discover_records
from medgraph_agent.visit_summary import render_html as render_visit_summary_html
from medgraph_agent.visit_summary import render_markdown as render_visit_summary_markdown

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


class MedicationNoteRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    record_id: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2_000)


class MedicationListCreateRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    medication_name: str = Field(min_length=1, max_length=200)
    single_dose: str = Field(min_length=1, max_length=200)
    frequency: str = Field(min_length=1, max_length=200)
    start_date: str = Field(default="", max_length=100)
    notes: str = Field(default="", max_length=2_000)


class MedicationListUpdateRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    medication_name: str | None = Field(default=None, min_length=1, max_length=200)
    single_dose: str | None = Field(default=None, min_length=1, max_length=200)
    frequency: str | None = Field(default=None, min_length=1, max_length=200)
    start_date: str | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=2_000)


class MedicationListPatientRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)


class SymptomEntryRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    symptom: str = Field(min_length=1, max_length=120)
    occurred_at: datetime
    severity: int | None = Field(default=None, ge=0, le=10)
    duration_minutes: int | None = Field(default=None, ge=0)
    notes: str = Field(default="", max_length=2_000)


class SymptomEntryUpdateRequest(BaseModel):
    symptom: str | None = Field(default=None, min_length=1, max_length=120)
    occurred_at: datetime | None = None
    severity: int | None = Field(default=None, ge=0, le=10)
    duration_minutes: int | None = Field(default=None, ge=0)
    notes: str | None = Field(default=None, max_length=2_000)


class SymptomVisitSummaryRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    start_date: date
    end_date: date
    selected_entry_ids: list[str] = Field(default_factory=list, max_length=500)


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


class VisitSummaryRequest(BaseModel):
    records: list[dict] = Field(min_length=1, max_length=100)
    start_date: date
    end_date: date
    edits: dict[str, str] = Field(default_factory=dict)


class ReportReadRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1_000_000)
    source: str = Field(default="Uploaded report", max_length=500)


class ReportGlossarySaveRequest(BaseModel):
    document_id: str = Field(min_length=1, max_length=100)
    selected_term_ids: list[str] = Field(min_length=1, max_length=200)


class FamilyRelativeRequest(BaseModel):
    relationship: str = Field(min_length=1, max_length=120)
    side: str = "unknown"


class FamilyConditionRequest(BaseModel):
    relative_id: str = Field(min_length=1)
    condition: str = Field(min_length=1, max_length=240)
    age_at_diagnosis: int | None = Field(default=None, ge=0)
    source_note: str | None = Field(default=None, max_length=2000)


class FamilyRelativeEditRequest(BaseModel):
    relationship: str | None = Field(default=None, min_length=1, max_length=120)
    side: str | None = None


class FamilyConditionEditRequest(BaseModel):
    condition: str | None = Field(default=None, min_length=1, max_length=240)
    age_at_diagnosis: int | None = Field(default=None, ge=0)
    source_note: str | None = Field(default=None, max_length=2000)


def _load_report_glossaries(storage_path: Path) -> list[dict]:
    if not storage_path.exists():
        return []
    os.chmod(storage_path, 0o600)
    return json.loads(storage_path.read_text(encoding="utf-8"))


def _write_report_glossaries(storage_path: Path, glossaries: list[dict]) -> None:
    storage_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary_path = storage_path.with_suffix(storage_path.suffix + ".tmp")
    file_descriptor = os.open(temporary_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(file_descriptor, "w", encoding="utf-8") as storage_file:
        json.dump(glossaries, storage_file, ensure_ascii=False, indent=2)
    os.replace(temporary_path, storage_path)
    os.chmod(storage_path, 0o600)


def create_app(
    llm_transport: httpx.AsyncBaseTransport | None = None,
    report_glossary_path: Path | None = None,
    medication_notes_path: Path | None = None,
    medication_lists_path: Path | None = None,
) -> FastAPI:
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
    application.state.report_documents = {}
    application.state.report_glossary_path = report_glossary_path or Path(
        os.environ.get(
            "MEDGRAPH_REPORT_GLOSSARY_PATH",
            Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
            / "medgraph-agent"
            / "report_glossaries.json",
        )
    )
    application.state.report_glossary_lock = threading.Lock()
    diary_path = Path(
        os.environ.get(
            "MEDGRAPH_SYMPTOM_DIARY_DB",
            str(Path.home() / ".local" / "share" / "medgraph-agent" / "symptom-diary.sqlite3"),
        )
    )
    application.state.symptom_diary = SymptomDiary(diary_path)
    medication_demo = json.loads(
        (Path(__file__).resolve().parents[1] / "medication_timeline" / "demo.json").read_text(
            encoding="utf-8"
        )
    )
    application.state.medication_patients = medication_demo["patients"]
    application.state.medication_timeline = MedicationTimelineStore(
        parse_medication_records(medication_demo["records"]),
        notes_path=medication_notes_path
        or os.environ.get(
            "MEDGRAPH_MEDICATION_TIMELINE_NOTES",
            Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
            / "medgraph-agent"
            / "medication-timeline-notes.json",
        ),
    )
    application.state.lab_trend_dataset = load_sample_dataset()
    application.state.medication_lists = MedicationListStore(
        medication_lists_path
        or os.environ.get(
            "MEDGRAPH_MEDICATION_LISTS_DB",
            Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
            / "medgraph-agent"
            / "medication-lists.sqlite3",
        )
    )

    def family_history_store() -> FamilyHistoryStore:
        return FamilyHistoryStore(default_store_path())

    if STATIC_DIR.exists():
        application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @application.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def serve_workbench() -> HTMLResponse:
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            return HTMLResponse(
                "<h1>MedGraph-Agent Workbench static assets not found</h1>", status_code=404
            )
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

    @application.get("/api/lab-result-trends/patients")
    def lab_result_trend_patients() -> dict:
        return {"patients": [application.state.lab_trend_dataset["patient"]]}

    def lab_trend_records(
        patient_id: str,
        start_date: date | None,
        end_date: date | None,
        analyte: str,
    ) -> list[dict]:
        patient = application.state.lab_trend_dataset["patient"]
        if patient_id != patient["patient_id"]:
            raise HTTPException(status_code=404, detail="未找到所选患者")
        try:
            return select_results(
                application.state.lab_trend_dataset["records"],
                analyte=analyte,
                start_date=start_date.isoformat() if start_date else None,
                end_date=end_date.isoformat() if end_date else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.get("/api/lab-result-trends")
    def lab_result_trends(
        request: Request,
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        analyte: str = "",
    ) -> dict:
        records = [
            {
                **record,
                "source_url": str(
                    request.url_for("lab_result_trend_source", source_row=record["source_row"])
                ),
            }
            for record in lab_trend_records(patient_id, start_date, end_date, analyte)
        ]
        return {
            "patient": application.state.lab_trend_dataset["patient"],
            "analytes": sorted(
                {record["analyte"] for record in application.state.lab_trend_dataset["records"]}
            ),
            "records": records,
        }

    @application.get(
        "/api/lab-result-trends/sources/{source_row}",
        response_class=PlainTextResponse,
        name="lab_result_trend_source",
    )
    def lab_result_trend_source(source_row: str) -> PlainTextResponse:
        dataset = application.state.lab_trend_dataset
        record = next(
            (item for item in dataset["records"] if item["source_row"] == source_row), None
        )
        if record is None:
            raise HTTPException(status_code=404, detail="未找到原始检验记录")
        report = next(
            item for item in dataset["reports"] if item["report_id"] == record["report_id"]
        )
        return PlainTextResponse(
            f"{report['title']}\n采样日期：{report['date']}\n患者：{dataset['patient']['name']}\n\n"
            f"{report['text']}\n\n当前记录：{record['source_row']}\n{record['source_quote']}"
        )

    @application.get("/api/lab-result-trends/export")
    def export_lab_result_trends(
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        analyte: str = "",
    ) -> Response:
        records = lab_trend_records(patient_id, start_date, end_date, analyte)
        csv_text = export_lab_results_csv(records)
        return Response(
            content=csv_text.encode("utf-8-sig"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="lab-results.csv"'},
        )

    @application.get("/api/visit-summary/sample")
    def visit_summary_sample() -> dict:
        fixture_path = Path(__file__).resolve().parents[1] / "visit_summary" / "fixtures" / "riley"
        try:
            return {"records": discover_records(fixture_path)}
        except (OSError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=500, detail="无法读取虚构就诊摘要示例") from exc

    @application.post("/api/visit-summary")
    def create_visit_summary(request: VisitSummaryRequest) -> dict:
        try:
            packet = assemble_visit_summary(
                request.records,
                request.start_date,
                request.end_date,
                edits=request.edits,
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "packet": packet,
            "markdown": render_visit_summary_markdown(packet),
            "html": render_visit_summary_html(packet),
        }

    def symptom_patient(patient_id: str) -> dict:
        if patient_id == "unassigned":
            return {"patient_id": "unassigned", "name": "历史日记（未关联患者）"}
        patient = next(
            (item for item in application.state.medication_patients if item["patient_id"] == patient_id),
            None,
        )
        if patient is None:
            raise HTTPException(status_code=404, detail="未找到所选虚构患者")
        return patient

    @application.get("/api/symptom-diary/patients")
    def symptom_diary_patients() -> dict:
        patients = list(application.state.medication_patients)
        if application.state.symptom_diary.list_entries(patient_id="unassigned"):
            patients.append({"patient_id": "unassigned", "name": "历史日记（未关联患者）"})
        return {"patients": patients}

    def symptom_print_html(patient: dict, entries: list, start_date: date, end_date: date, symptom: str | None) -> str:
        title = f"{patient['name']} 症状日记原始记录（用户自述）"
        filter_text = f" · 症状：{escape(symptom)}" if symptom else ""
        rows = []
        for entry in entries:
            severity = "未记录" if entry.severity is None else f"{entry.severity}/10（用户自述）"
            duration = "未记录" if entry.duration_minutes is None else f"{entry.duration_minutes} 分钟"
            rows.append(
                "<tr>"
                f"<td>{escape(entry.occurred_at)}</td><td>{escape(entry.symptom)}</td>"
                f"<td>{escape(duration)}</td><td>{escape(severity)}</td>"
                f"<td>{escape(entry.notes) or '—'}</td></tr>"
            )
        empty = '<tr><td colspan="5">此范围内没有记录。</td></tr>' if not rows else "".join(rows)
        return (
            '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            f"<title>{escape(title)}</title><style>body{{font:16px sans-serif;margin:2rem;color:#162235}}"
            "button{padding:.5rem 1rem}table{border-collapse:collapse;width:100%;margin-top:1rem}"
            "th,td{border:1px solid #9aa7b8;padding:.5rem;text-align:left;vertical-align:top}"
            "@media print{body{margin:0}button{display:none}tr{break-inside:avoid}}</style>"
            f"<h1>{escape(title)}</h1><p>日期范围：{start_date.isoformat()} 至 {end_date.isoformat()}"
            f"{filter_text} · 共 {len(entries)} 条</p>"
            "<p>以下内容为患者本人记录，不是已核对的医疗结论。</p>"
            '<button type="button" onclick="window.print()">打印</button>'
            "<table><thead><tr><th>记录时间</th><th>症状</th><th>持续时间</th>"
            "<th>主观影响程度</th><th>补充说明</th></tr></thead>"
            f"<tbody>{empty}</tbody></table></html>"
        )

    @application.post("/api/symptom-diary/entries")
    def create_symptom_entry(request: SymptomEntryRequest) -> dict:
        try:
            entry = application.state.symptom_diary.create(**request.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"entry": jsonable_encoder(entry)}

    @application.get("/api/symptom-diary/entries")
    def list_symptom_entries(
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        symptom: str | None = None,
    ) -> dict:
        try:
            symptom_patient(patient_id)
            diary = application.state.symptom_diary
            all_entries = diary.list_entries(
                start_date=start_date, end_date=end_date, patient_id=patient_id
            )
            entries = [entry for entry in all_entries if symptom is None or entry.symptom == symptom]
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        symptoms = sorted({entry.symptom for entry in all_entries}, key=str.casefold)
        filtered_symptoms = sorted({entry.symptom for entry in entries}, key=str.casefold)
        trends = [
            {
                "symptom": symptom,
                "points": [
                    {
                        "entry_id": point["id"],
                        "occurred_at": point["occurred_at"],
                        "severity": point["severity"],
                    }
                    for point in diary.trend_points(
                        symptom, start_date, end_date, patient_id=patient_id
                    )
                ],
            }
            for symptom in filtered_symptoms
        ]
        return {"entries": jsonable_encoder(entries), "symptoms": symptoms, "trends": trends}

    @application.patch("/api/symptom-diary/entries/{entry_id}")
    def update_symptom_entry(
        entry_id: str, request: SymptomEntryUpdateRequest, patient_id: str
    ) -> dict:
        symptom_patient(patient_id)
        changes = request.model_dump(exclude_unset=True)
        if any(changes.get(field) is None for field in ("symptom", "occurred_at") if field in changes):
            raise HTTPException(status_code=422, detail="symptom and occurred_at cannot be cleared")
        try:
            entry = application.state.symptom_diary.update(entry_id, patient_id=patient_id, **changes)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if entry is None:
            raise HTTPException(status_code=404, detail="Symptom entry not found")
        return {"entry": jsonable_encoder(entry)}

    @application.delete("/api/symptom-diary/entries/{entry_id}")
    def delete_symptom_entry(entry_id: str, patient_id: str) -> dict:
        symptom_patient(patient_id)
        if not application.state.symptom_diary.delete(entry_id, patient_id=patient_id):
            raise HTTPException(status_code=404, detail="Symptom entry not found")
        return {"deleted": True}

    @application.post("/api/symptom-diary/summary")
    def symptom_visit_summary(request: SymptomVisitSummaryRequest) -> dict:
        try:
            symptom_patient(request.patient_id)
            diary = application.state.symptom_diary
            entries = diary.list_entries(
                start_date=request.start_date, end_date=request.end_date, patient_id=request.patient_id
            )
            summary = build_visit_summary(
                entries,
                request.start_date,
                request.end_date,
                selected_entry_ids=request.selected_entry_ids,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "summary": jsonable_encoder(summary),
            "markdown": render_visit_summary(summary),
        }

    @application.get("/api/symptom-diary/export")
    def export_symptom_diary(
        patient_id: str,
        start_date: date,
        end_date: date,
        format: str = "csv",
        symptom: str | None = None,
    ) -> Response:
        patient = symptom_patient(patient_id)
        if start_date > end_date:
            raise HTTPException(status_code=422, detail="开始日期必须早于或等于结束日期")
        if format not in {"csv", "html"}:
            raise HTTPException(status_code=422, detail="格式仅支持 csv 或 html")
        try:
            entries = application.state.symptom_diary.list_entries(
                start_date=start_date,
                end_date=end_date,
                symptom=symptom,
                patient_id=patient_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if format == "html":
            return HTMLResponse(
                symptom_print_html(patient, entries, start_date, end_date, symptom),
                headers={"Content-Disposition": 'inline; filename="symptom-diary-print.html"'},
            )
        buffer = StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(("患者", "症状", "记录时间", "持续时间（分钟）", "主观影响程度（用户自述，0–10）", "补充说明"))
        for entry in entries:
            writer.writerow((
                patient["name"], entry.symptom, entry.occurred_at,
                "" if entry.duration_minutes is None else entry.duration_minutes,
                "" if entry.severity is None else entry.severity,
                entry.notes,
            ))
        filename = f"symptom-diary-{start_date.isoformat()}-to-{end_date.isoformat()}.csv"
        return Response(
            content="\ufeff" + buffer.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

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
                {
                    "id": g.id,
                    "title": g.title,
                    "grade": g.grade,
                    "disease_ids": g.disease_ids,
                    "phenotype_ids": g.phenotype_ids,
                }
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

    @application.post("/api/report-glossary/read")
    def read_medical_report(
        request: ReportReadRequest,
        owner_id: str = Header(min_length=32, max_length=128, alias="X-Report-Glossary-Owner"),
    ) -> dict:
        report = read_report(request.text, source=request.source.strip() or "Uploaded report")
        document_id = uuid.uuid4().hex
        application.state.report_documents[document_id] = {
            "owner_id": owner_id,
            "report": {key: value for key, value in report.items() if key != "text"},
        }
        return {"document_id": document_id, **report}

    @application.post("/api/report-glossary/glossaries")
    def save_report_glossary(
        request: ReportGlossarySaveRequest,
        owner_id: str = Header(min_length=32, max_length=128, alias="X-Report-Glossary-Owner"),
    ) -> dict:
        document = application.state.report_documents.get(request.document_id)
        if document is None or document["owner_id"] != owner_id:
            raise HTTPException(
                status_code=404, detail="Report session expired. Reopen the report to save terms."
            )
        report = document["report"]

        terms_by_id = {term["id"]: term for term in report["terms"]}
        selected_ids = list(dict.fromkeys(request.selected_term_ids))
        if any(term_id not in terms_by_id for term_id in selected_ids):
            raise HTTPException(status_code=422, detail="A selected term is not in the opened report.")

        occurrences_by_id = {item["id"]: item for item in report["occurrences"]}
        saved_terms = []
        for term_id in selected_ids:
            term = terms_by_id[term_id]
            excerpts = [
                {"occurrence_id": occurrence_id, "excerpt": occurrences_by_id[occurrence_id]["excerpt"]}
                for occurrence_id in term.get("occurrence_ids", [])
                if occurrence_id in occurrences_by_id
            ]
            saved_terms.append(
                {**term, "term": term.get("label", term.get("term", "")), "excerpts": excerpts}
            )

        title = report["source"] or "Medical report glossary"
        glossary = {
            "id": uuid.uuid4().hex,
            "title": f"Glossary for {title}",
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "terms": saved_terms,
        }
        storage_path = application.state.report_glossary_path
        with application.state.report_glossary_lock:
            glossaries = _load_report_glossaries(storage_path)
            glossaries.append({**glossary, "owner_id": owner_id})
            _write_report_glossaries(storage_path, glossaries)
        return glossary

    @application.get("/api/report-glossary/glossaries")
    def list_report_glossaries(
        owner_id: str = Header(min_length=32, max_length=128, alias="X-Report-Glossary-Owner"),
    ) -> list[dict]:
        storage_path = application.state.report_glossary_path
        with application.state.report_glossary_lock:
            glossaries = _load_report_glossaries(storage_path)
        return [
            {
                "id": item["id"],
                "title": item["title"],
                "created_at": item["created_at"],
                "term_count": len(item["terms"]),
            }
            for item in glossaries
            if item["owner_id"] == owner_id
        ]

    @application.get("/api/report-glossary/glossaries/{glossary_id}")
    def get_report_glossary(
        glossary_id: str,
        owner_id: str = Header(min_length=32, max_length=128, alias="X-Report-Glossary-Owner"),
    ) -> dict:
        storage_path = application.state.report_glossary_path
        with application.state.report_glossary_lock:
            glossaries = _load_report_glossaries(storage_path)
        glossary = next(
            (item for item in glossaries if item["id"] == glossary_id and item["owner_id"] == owner_id),
            None,
        )
        if glossary is None:
            raise HTTPException(status_code=404, detail="Saved glossary not found.")
        return glossary

    @application.get("/api/report-glossary/glossaries/{glossary_id}/export")
    def export_report_glossary(
        glossary_id: str,
        owner_id: str = Header(min_length=32, max_length=128, alias="X-Report-Glossary-Owner"),
    ) -> Response:
        storage_path = application.state.report_glossary_path
        with application.state.report_glossary_lock:
            glossaries = _load_report_glossaries(storage_path)
        glossary = next(
            (item for item in glossaries if item["id"] == glossary_id and item["owner_id"] == owner_id),
            None,
        )
        if glossary is None:
            raise HTTPException(status_code=404, detail="Saved glossary not found.")

        entries = []
        quoted_excerpts = []
        for term in glossary["terms"]:
            source_url = term.get("source_url") or ""
            source_name = term.get("source") or ""
            parsed_url = urlparse(source_url)
            source_link = (
                f'<a href="{escape(source_url, quote=True)}">{escape(source_name)}</a>'
                if parsed_url.scheme in {"http", "https"}
                else escape(source_name)
            )
            attribution = (
                f"<p>{source_link} · Retrieved {escape(term.get('retrieved_at') or '')}</p>"
                if source_name
                else ""
            )
            entries.append(
                f'<article id="term-{escape(term["id"], quote=True)}"><h3>{escape(term["term"])}</h3>'
                f"<p>{escape(term.get('explanation', ''))}</p>"
                f"{attribution}</article>"
            )
            for excerpt in term.get("excerpts", []):
                occurrence_id = escape(excerpt["occurrence_id"], quote=True)
                quoted_excerpts.append(
                    f'<blockquote id="{occurrence_id}">{escape(excerpt["excerpt"])} '
                    f'<a href="#term-{escape(term["id"], quote=True)}">{escape(term["term"])}</a></blockquote>'
                )
        html = (
            '<!doctype html><html lang="en"><meta charset="utf-8">'
            f"<title>{escape(glossary['title'])}</title><h1>{escape(glossary['title'])}</h1>"
            f"<p>Saved {escape(glossary['created_at'])}</p>"
            "<section><h2>Plain-language term definitions</h2><p>Definitions describe terminology in general terms.</p>"
            f"{''.join(entries)}</section><section><h2>Quoted excerpts from the original report</h2>"
            f"{''.join(quoted_excerpts)}</section>"
            "<p>These explanations do not interpret this report for an individual or provide a diagnosis.</p></html>"
        )
        return Response(
            content=html,
            media_type="text/html; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="medical-report-glossary.html"'},
        )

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

    @application.get("/api/visit-summary/sample")
    def sample_visit_summary() -> dict:
        workspace = Path(__file__).resolve().parents[1] / "visit_summary" / "fixtures" / "riley"
        try:
            records = discover_records(workspace)
        except (OSError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=404, detail=f"Fixture records are unavailable: {exc}") from exc
        return {"records": records}

    @application.post("/api/visit-summary")
    def visit_summary(request: VisitSummaryRequest) -> dict:
        try:
            packet = assemble_visit_summary(
                request.records,
                start_date=request.start_date,
                end_date=request.end_date,
                edits=request.edits,
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "packet": jsonable_encoder(packet),
            "markdown": render_visit_summary_markdown(packet),
            "html": render_visit_summary_html(packet),
            "records": request.records,
        }

    def medication_record_payload(record, request: Request | None = None) -> dict:
        value = record_to_dict(record)
        value["recorded_date"] = getattr(record, "recorded_date", record.date)
        value["verification_note"] = application.state.medication_timeline.notes.get_text(record.id)
        if request is not None:
            value["source_url"] = str(request.url_for("medication_timeline_source", record_id=record.id))
        return value

    @application.get("/api/medication-timeline/patients")
    def medication_timeline_patients() -> dict:
        return {"patients": application.state.medication_patients}

    @application.get("/api/medication-timeline")
    def medication_timeline(
        request: Request,
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        medication_name: str | None = None,
    ) -> dict:
        patients = {patient["patient_id"]: patient for patient in application.state.medication_patients}
        patient = patients.get(patient_id)
        if patient is None:
            raise HTTPException(status_code=404, detail="未找到所选患者")
        try:
            records = application.state.medication_timeline.records(
                patient_id=patient_id,
                start_date=start_date,
                end_date=end_date,
                medication_name=medication_name,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "patient": patient,
            "records": [medication_record_payload(item, request) for item in records],
        }

    @application.get("/api/medication-timeline/sources/{record_id}", response_class=PlainTextResponse)
    def medication_timeline_source(record_id: str) -> PlainTextResponse:
        record = next(
            (item for item in application.state.medication_timeline.records() if item.id == record_id),
            None,
        )
        if record is None:
            raise HTTPException(status_code=404, detail="未找到原始记录")
        return PlainTextResponse(
            f"来源：{record.source_reference}\n\n{record.source_quote}",
            headers={"Content-Disposition": 'inline; filename="medication-source.txt"'},
        )

    @application.post("/api/medication-timeline/notes")
    def save_medication_note(note_request: MedicationNoteRequest, request: Request) -> dict:
        record = next(
            (
                item
                for item in application.state.medication_timeline.records(patient_id=note_request.patient_id)
                if item.id == note_request.record_id
            ),
            None,
        )
        if record is None:
            raise HTTPException(status_code=404, detail="未找到该患者的用药记录")
        try:
            application.state.medication_timeline.notes.save(record.id, note_request.note)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"record": medication_record_payload(record, request)}

    @application.get("/api/medication-timeline/export")
    def export_medication_timeline(
        request: Request,
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        medication_name: str | None = None,
        format: str = "markdown",
    ) -> PlainTextResponse:
        patients = {patient["patient_id"]: patient for patient in application.state.medication_patients}
        patient = patients.get(patient_id)
        if patient is None:
            raise HTTPException(status_code=404, detail="未找到所选患者")
        if format not in {"markdown", "csv"}:
            raise HTTPException(status_code=422, detail="format 仅支持 markdown 或 csv")
        try:
            records = application.state.medication_timeline.records(
                patient_id=patient_id,
                start_date=start_date,
                end_date=end_date,
                medication_name=medication_name,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        notes = {
            record.id: application.state.medication_timeline.notes.get_text(record.id) for record in records
        }
        source_linked_records = [
            replace(
                record,
                source_url=str(request.url_for("medication_timeline_source", record_id=record.id)),
            )
            for record in records
        ]
        if format == "csv":
            content = render_medication_csv(source_linked_records, notes)
            media_type = "text/csv; charset=utf-8"
        else:
            content = f"# {patient['name']}用药清单\n\n" + render_medication_markdown(source_linked_records, notes)
            media_type = "text/markdown; charset=utf-8"
        return PlainTextResponse(content, media_type=media_type)

    def medication_list_patient(patient_id: str) -> dict:
        patients = {patient["patient_id"]: patient for patient in application.state.medication_patients}
        patient = patients.get(patient_id)
        if patient is None:
            raise HTTPException(status_code=404, detail="未找到所选患者")
        return patient

    @application.get("/api/medication-lists")
    def list_medication_list(patient_id: str) -> dict:
        patient = medication_list_patient(patient_id)
        records = application.state.medication_lists.list_for_patient(patient_id)
        return {"patient": patient, "records": jsonable_encoder(records)}

    @application.post("/api/medication-lists")
    def create_medication_list_entry(request: MedicationListCreateRequest) -> dict:
        medication_list_patient(request.patient_id)
        try:
            record = application.state.medication_lists.create(**request.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"record": jsonable_encoder(record)}

    @application.patch("/api/medication-lists/{record_id}")
    def update_medication_list_entry(record_id: str, request: MedicationListUpdateRequest) -> dict:
        medication_list_patient(request.patient_id)
        changes = request.model_dump(exclude_unset=True, exclude={"patient_id"})
        try:
            record = application.state.medication_lists.update_for_patient(
                request.patient_id, record_id, **changes
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if record is None:
            raise HTTPException(status_code=404, detail="未找到该患者的用药记录")
        return {"record": jsonable_encoder(record)}

    @application.post("/api/medication-lists/{record_id}/discontinue")
    def discontinue_medication_list_entry(
        record_id: str, request: MedicationListPatientRequest
    ) -> dict:
        medication_list_patient(request.patient_id)
        record = application.state.medication_lists.discontinue_for_patient(request.patient_id, record_id)
        if record is None:
            raise HTTPException(status_code=404, detail="未找到该患者的用药记录")
        return {"record": jsonable_encoder(record)}

    @application.get("/api/medication-lists/export.csv")
    def export_medication_list_csv(patient_id: str) -> Response:
        medication_list_patient(patient_id)
        records = application.state.medication_lists.list_for_patient(patient_id)
        content = render_medication_list_csv(records)
        return Response(
            content=content.encode("utf-8-sig"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="current-medication-list.csv"'},
        )

    @application.get("/api/medication-lists/print", response_class=HTMLResponse)
    def print_medication_list(patient_id: str) -> HTMLResponse:
        patient = medication_list_patient(patient_id)
        records = application.state.medication_lists.list_for_patient(patient_id)
        last_updated = max((record.updated_at for record in records), default="未记录")
        return HTMLResponse(
            render_medication_list_html(patient["name"], records, last_updated)
        )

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
            raise HTTPException(
                status_code=422, detail="Selected guideline evidence is not in the bundled catalog."
            )
        selected_guidelines = [
            known_guidelines[guideline_id] for guideline_id in dict.fromkeys(request.guideline_ids)
        ]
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

    @application.get("/api/family-history")
    def get_family_history(side: str = "all") -> dict:
        try:
            store = family_history_store()
            relatives = []
            for rows in store.grouped(None if side == "all" else side).values():
                for relative, conditions in rows:
                    relatives.append(
                        {
                            "id": relative.id,
                            "relationship": relative.relationship,
                            "side": relative.side,
                            "conditions": [jsonable_encoder(condition) for condition in conditions],
                        }
                    )
            return {"relatives": relatives}
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.post("/api/family-history/relatives")
    def add_family_relative(request: FamilyRelativeRequest) -> dict:
        try:
            relative = family_history_store().add_relative(request.relationship, request.side)
            return jsonable_encoder(relative)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.patch("/api/family-history/relatives/{relative_id}")
    def edit_family_relative(relative_id: str, request: FamilyRelativeEditRequest) -> dict:
        try:
            relative = family_history_store().edit_relative(
                relative_id, **request.model_dump(exclude_unset=True)
            )
            return jsonable_encoder(relative)
        except (KeyError, ValueError) as exc:
            raise HTTPException(
                status_code=404 if isinstance(exc, KeyError) else 422, detail=str(exc)
            ) from exc

    @application.delete("/api/family-history/relatives/{relative_id}")
    def delete_family_relative(relative_id: str) -> dict:
        try:
            family_history_store().delete_relative(relative_id)
            return {"deleted": True}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.post("/api/family-history/conditions")
    def add_family_condition(request: FamilyConditionRequest) -> dict:
        try:
            condition = family_history_store().add_condition(**request.model_dump())
            return jsonable_encoder(condition)
        except (KeyError, ValueError) as exc:
            raise HTTPException(
                status_code=404 if isinstance(exc, KeyError) else 422, detail=str(exc)
            ) from exc

    @application.patch("/api/family-history/conditions/{condition_id}")
    def edit_family_condition(condition_id: str, request: FamilyConditionEditRequest) -> dict:
        try:
            condition = family_history_store().edit_condition(
                condition_id, **request.model_dump(exclude_unset=True)
            )
            return jsonable_encoder(condition)
        except (KeyError, ValueError) as exc:
            raise HTTPException(
                status_code=404 if isinstance(exc, KeyError) else 422, detail=str(exc)
            ) from exc

    @application.delete("/api/family-history/conditions/{condition_id}")
    def delete_family_condition(condition_id: str) -> dict:
        try:
            family_history_store().delete_condition(condition_id)
            return {"deleted": True}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/family-history/export")
    def export_family_history(format: str = "html", side: str = "all"):
        store = family_history_store()
        selected_side = None if side == "all" else side
        try:
            if format == "html":
                return HTMLResponse(render_family_history_html(store, side=selected_side))
            if format == "markdown":
                return PlainTextResponse(
                    render_family_history_markdown(store, side=selected_side), media_type="text/markdown"
                )
            raise HTTPException(status_code=422, detail="format must be html or markdown")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.get("/api/safety-rules")
    async def get_safety_rules() -> list[dict]:
        return list(safety_rules())

    @application.post("/api/ddi-matrix")
    def check_medication_pairs(request: MedicationMatrixRequest) -> dict:
        medications = request.medications
        pairs = []
        for i, first in enumerate(medications):
            for j, second in enumerate(medications[i + 1 :], start=i + 1):
                issues = [
                    issue
                    for issue in medication_conflicts(PatientProfile(), [first, second])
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
        matches = evaluate_cohort(
            graph, criteria, request.as_of, request.known_at, request.complete_through
        )
        return {
            "as_of": request.as_of,
            "patients": [
                {
                    "patient_id": result.patient_id,
                    "status": result.status,
                    "evidence_complete": result.evidence_complete,
                    "evidence": [
                        item.__dict__
                        if hasattr(item, "__dict__")
                        else {
                            "assertion_id": item.assertion_id,
                            "kind": item.kind,
                            "code": item.code,
                            "event_date": item.event_date,
                            "source_id": item.source_id,
                            "source_type": item.source_type,
                        }
                        for item in result.evidence
                    ],
                    "unmet_criteria": result.unmet_criteria,
                    "reason": result.reason,
                }
                for result in matches
            ],
        }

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
