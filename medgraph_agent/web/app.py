"""FastAPI application providing REST, SSE streaming, and the interactive Web Workbench."""

from __future__ import annotations

import csv
import json
import math
import os
import tempfile
import threading
import uuid
from dataclasses import asdict, replace
from datetime import date, datetime, timezone
from datetime import date as Date
from html import escape
from io import StringIO
from pathlib import Path
from typing import Annotated
from urllib.parse import quote, urlparse

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from medgraph_agent.appointment_prep import build_appointment_prep_summary
from medgraph_agent.appointment_prep import render_summary_html as render_appointment_prep_summary_html
from medgraph_agent.benchmark import cached_offline_report
from medgraph_agent.blood_pressure_diary import BloodPressureStore
from medgraph_agent.blood_pressure_diary import default_store_path as default_blood_pressure_store_path
from medgraph_agent.blood_pressure_diary.report import daily_summary as blood_pressure_daily_summary
from medgraph_agent.blood_pressure_diary.report import export_csv as export_blood_pressure_csv
from medgraph_agent.blood_pressure_diary.report import render_print_html as render_blood_pressure_print_html
from medgraph_agent.evidence_table import extract_papers
from medgraph_agent.family_history import FamilyHistoryStore, default_store_path
from medgraph_agent.family_history import render_html as render_family_history_html
from medgraph_agent.family_history import render_markdown as render_family_history_markdown
from medgraph_agent.health_metric_trends import HealthMetricStore
from medgraph_agent.health_metric_trends import (
    default_store_path as default_health_metric_store_path,
)
from medgraph_agent.kg_validator import validate_or_raise
from medgraph_agent.lab_result_trends import export_csv as export_lab_results_csv
from medgraph_agent.lab_result_trends import load_sample_dataset, select_results
from medgraph_agent.lab_trends.core import load_results
from medgraph_agent.medication_list import (
    MedicationListStore,
)
from medgraph_agent.medication_list import (
    default_store_path as default_medication_list_path,
)
from medgraph_agent.medication_list import render_html as render_medication_list_html
from medgraph_agent.medication_schedule import (
    MedicationScheduleStore,
    render_day_html,
    render_seven_day_html,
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
from medgraph_agent.visit_pack import build_visit_pack
from medgraph_agent.visit_pack.render import render_visit_pack_html
from medgraph_agent.visit_question_lists import VisitQuestionListStore
from medgraph_agent.visit_question_lists import render_html as render_visit_question_list_html
from medgraph_agent.visit_summary import assemble_visit_summary, discover_records
from medgraph_agent.visit_summary import render_html as render_visit_summary_html
from medgraph_agent.visit_summary import render_markdown as render_visit_summary_markdown
from medgraph_agent.visit_timeline.core import PersonalTimelineStore
from medgraph_agent.visit_timeline.core import default_store_path as default_visit_timeline_path
from medgraph_agent.visit_timeline.core import filter_records as filter_visit_timeline_records
from medgraph_agent.visit_timeline.core import render_html as render_visit_timeline_html
from medgraph_agent.visit_timeline.print import render_personal_history_html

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


class LabResultEntryRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    date: Date
    analyte: str = Field(min_length=1, max_length=240)
    value: str | float | None = None
    unit: str = Field(default="", max_length=80)
    institution: str = Field(default="", max_length=240)
    reference_low: float | None = None
    reference_high: float | None = None
    reference_text: str = Field(default="", max_length=240)


class HealthMetricEntryRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    metric_name: str = Field(min_length=1, max_length=120)
    value: float = Field(allow_inf_nan=False)
    unit: str = Field(min_length=1, max_length=40)
    recorded_at: Date
    notes: str = Field(default="", max_length=2_000)

    @field_validator("value", mode="before")
    @classmethod
    def reject_boolean_value(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("指标数值必须为有限数字")  # noqa: TRY004
        return value


class HealthMetricEntryEditRequest(BaseModel):
    metric_name: str | None = Field(default=None, min_length=1, max_length=120)
    value: float | None = Field(default=None, allow_inf_nan=False)
    unit: str | None = Field(default=None, min_length=1, max_length=40)
    recorded_at: Date | None = None
    notes: str | None = Field(default=None, max_length=2_000)

    @field_validator("value", mode="before")
    @classmethod
    def reject_boolean_value(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("指标数值必须为有限数字")  # noqa: TRY004
        return value


class BloodPressureEntryRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    systolic: float = Field(gt=0, allow_inf_nan=False)
    diastolic: float = Field(gt=0, allow_inf_nan=False)
    pulse: float = Field(gt=0, allow_inf_nan=False)
    recorded_at: datetime
    notes: str = Field(default="", max_length=2_000)

    @field_validator("systolic", "diastolic", "pulse", mode="before")
    @classmethod
    def reject_boolean_values(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("血压和脉搏数值必须为正数")  # noqa: TRY004
        return value


class BloodPressureEntryEditRequest(BaseModel):
    systolic: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    diastolic: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    pulse: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    recorded_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=2_000)

    @field_validator("systolic", "diastolic", "pulse", mode="before")
    @classmethod
    def reject_boolean_values(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("血压和脉搏数值必须为正数")  # noqa: TRY004
        return value


class LabResultEntryEditRequest(BaseModel):
    date: Date | None = None
    analyte: str | None = Field(default=None, min_length=1, max_length=240)
    value: str | float | None = None
    unit: str | None = Field(default=None, max_length=80)
    institution: str | None = Field(default=None, max_length=240)
    reference_low: float | None = None
    reference_high: float | None = None
    reference_text: str | None = Field(default=None, max_length=240)


class LabResultCsvPreviewRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    csv_text: str = Field(min_length=1, max_length=5_000_000)
    filename: str = Field(default="检验记录.csv", max_length=240)


class LabResultCsvSaveRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    preview_id: str = Field(min_length=1, max_length=120)


class LabResultSynonymRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    source_analyte: str = Field(min_length=1, max_length=240)
    target_analyte: str = Field(min_length=1, max_length=240)


class VisitQuestionListCreateRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    visit_date: Date | None = None
    topic: str = Field(default="", max_length=200)
    follow_up_question_ids: list[str] = Field(default_factory=list, max_length=100)


class PersonalTimelineEntryRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    date: Date
    kind: str = Field(pattern="^(visit|exam|treatment)$")
    title: str = Field(min_length=1, max_length=240)
    institution: str = Field(default="", max_length=240)
    department: str = Field(default="", max_length=160)
    summary: str = Field(default="", max_length=2_000)
    notes: str = Field(default="", max_length=5_000)
    medication_entry_ids: list[str] = Field(default_factory=list, max_length=100)
    visit_question_list_ids: list[str] = Field(default_factory=list, max_length=100)


class PersonalTimelineEntryEditRequest(BaseModel):
    date: Date | None = None
    kind: str | None = Field(default=None, pattern="^(visit|exam|treatment)$")
    title: str | None = Field(default=None, min_length=1, max_length=240)
    institution: str | None = Field(default=None, max_length=240)
    department: str | None = Field(default=None, max_length=160)
    summary: str | None = Field(default=None, max_length=2_000)
    notes: str | None = Field(default=None, max_length=5_000)
    medication_entry_ids: list[str] | None = Field(default=None, max_length=100)
    visit_question_list_ids: list[str] | None = Field(default=None, max_length=100)


class VisitPackPreviewRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    start_date: Date | None = None
    end_date: Date | None = None
    visit_ids: list[str] | None = Field(default=None, max_length=500)
    medication_ids: list[str] | None = Field(default=None, max_length=500)
    question_ids: list[str] | None = Field(default=None, max_length=500)


class VisitQuestionAddRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=1_000)
    topic: str = Field(default="", max_length=200)
    source_kind: str = Field(default="lab", pattern="^(lab|medication|blood_pressure|health_metric)$")
    source_record_id: str | None = Field(default=None, max_length=120)


class VisitQuestionEditRequest(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=1_000)
    topic: str | None = Field(default=None, max_length=200)
    answer: str | None = Field(default=None, max_length=2_000)
    important: bool | None = None
    communicated: bool | None = None
    carried: bool | None = None
    resolved: bool | None = None


class VisitQuestionOrderRequest(BaseModel):
    question_ids: list[str] = Field(max_length=500)


class MedicationNoteRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    record_id: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2_000)


class MedicationListEntryRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    medication_name: str = Field(min_length=1, max_length=240)
    dose: str = Field(min_length=1, max_length=500)
    frequency: str = Field(min_length=1, max_length=240)
    start_date: str = Field(default="", max_length=10)
    end_date: str = Field(default="", max_length=10)
    notes: str = Field(default="", max_length=2_000)
    active: bool = True


class MedicationListEntryEditRequest(BaseModel):
    medication_name: str | None = Field(default=None, min_length=1, max_length=240)
    dose: str | None = Field(default=None, min_length=1, max_length=500)
    frequency: str | None = Field(default=None, min_length=1, max_length=240)
    start_date: str | None = Field(default=None, max_length=10)
    end_date: str | None = Field(default=None, max_length=10)
    notes: str | None = Field(default=None, max_length=2_000)
    active: bool | None = None


class MedicationChecklistPlanRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    medication_name: str = Field(min_length=1, max_length=240)
    dose_text: str = Field(min_length=1, max_length=500)
    daily_times: list[str] = Field(min_length=1, max_length=24)
    start_date: Date
    end_date: Date
    source_id: str = Field(default="", max_length=240)


class MedicationChecklistPlanFromEntryRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    medication_entry_id: str = Field(min_length=1, max_length=120)
    daily_times: list[str] = Field(min_length=1, max_length=24)
    start_date: Date
    end_date: Date


class MedicationChecklistPlanEditRequest(BaseModel):
    medication_name: str | None = Field(default=None, min_length=1, max_length=240)
    dose_text: str | None = Field(default=None, min_length=1, max_length=500)
    daily_times: list[str] | None = Field(default=None, min_length=1, max_length=24)
    start_date: Date | None = None
    end_date: Date | None = None
    source_id: str | None = Field(default=None, max_length=240)


class MedicationChecklistRecordRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    plan_id: str = Field(min_length=1, max_length=120)
    scheduled_date: Date
    scheduled_time: str = Field(min_length=5, max_length=5)
    status: str = Field(pattern="^(taken|skipped|unrecorded)$")
    taken_at: datetime | None = None
    notes: str = Field(default="", max_length=2_000)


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


class PersonalVisitSummaryRequest(BaseModel):
    patient_id: str = Field(min_length=1, max_length=120)
    selected_record_ids: list[str] = Field(min_length=1, max_length=500)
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
    lab_trends_path: Path | None = None,
    medication_checklist_path: Path | None = None,
    visit_question_lists_path: Path | None = None,
    symptom_diary_path: Path | None = None,
    medication_list_path: Path | None = None,
    health_metric_trends_path: Path | None = None,
    visit_timeline_path: Path | None = None,
    blood_pressure_diary_path: Path | None = None,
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
    diary_path = symptom_diary_path or Path(
        os.environ.get(
            "MEDGRAPH_SYMPTOM_DIARY_DB",
            str(Path.home() / ".local" / "share" / "medgraph-agent" / "symptom-diary.sqlite3"),
        )
    )
    application.state.symptom_diary = SymptomDiary(diary_path)
    application.state.personal_visit_timeline = PersonalTimelineStore(
        visit_timeline_path or default_visit_timeline_path()
    )
    application.state.visit_question_lists = VisitQuestionListStore(
        visit_question_lists_path
        or Path(
            os.environ.get(
                "MEDGRAPH_VISIT_QUESTION_LISTS_PATH",
                Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
                / "medgraph-agent"
                / "visit-question-lists.json",
            )
        )
    )
    medication_demo = json.loads(
        (Path(__file__).resolve().parents[1] / "medication_timeline" / "demo.json").read_text(
            encoding="utf-8"
        )
    )
    application.state.medication_patients = medication_demo["patients"]
    application.state.health_metric_trends = HealthMetricStore(
        health_metric_trends_path or default_health_metric_store_path()
    )
    application.state.blood_pressure_diary = BloodPressureStore(
        blood_pressure_diary_path
        or os.environ.get("MEDGRAPH_BLOOD_PRESSURE_DB")
        or default_blood_pressure_store_path()
    )
    application.state.medication_list = MedicationListStore(
        medication_list_path or default_medication_list_path()
    )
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
    application.state.medication_checklist = MedicationScheduleStore(
        medication_checklist_path
        or os.environ.get(
            "MEDGRAPH_MEDICATION_CHECKLIST_DB",
            Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
            / "medgraph-agent"
            / "medication-checklist.sqlite3",
        )
    )
    application.state.lab_trend_dataset = load_sample_dataset()
    for record in application.state.lab_trend_dataset["records"]:
        record["patient_id"] = application.state.lab_trend_dataset["patient"]["patient_id"]
        record["record_id"] = f"fixture-{record['source_row']}"
        record["original_analyte"] = record["analyte"]
    application.state.lab_import_previews = {}
    application.state.lab_trend_lock = threading.Lock()
    application.state.lab_trend_path = lab_trends_path or Path(
        os.environ.get(
            "MEDGRAPH_LAB_RESULT_TRENDS_PATH",
            Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
            / "medgraph-agent"
            / "lab-result-trends.json",
        )
    )
    lab_storage_path = application.state.lab_trend_path
    if lab_storage_path.exists():
        os.chmod(lab_storage_path, 0o600)
        stored_lab_data = json.loads(lab_storage_path.read_text(encoding="utf-8"))
        if not isinstance(stored_lab_data, dict):
            raise ValueError(f"{lab_storage_path}: stored lab trends must be an object")
        custom_records = stored_lab_data.get("records", [])
        synonyms = stored_lab_data.get("synonyms", {})
        if not isinstance(custom_records, list) or any(
            not isinstance(record, dict) for record in custom_records
        ):
            raise ValueError(f"{lab_storage_path}: stored lab records must be an array")
        if not isinstance(synonyms, dict):
            raise ValueError(f"{lab_storage_path}: stored lab synonyms must be an object")
        if all(isinstance(key, str) and isinstance(value, str) for key, value in synonyms.items()):
            # Older trend stores used one global alias map when only the sample
            # patient was available. Keep those mappings with that patient.
            synonyms = {application.state.lab_trend_dataset["patient"]["patient_id"]: synonyms}
        elif any(
            not isinstance(patient_id, str)
            or not isinstance(patient_synonyms, dict)
            or any(
                not isinstance(alias, str) or not isinstance(target, str)
                for alias, target in patient_synonyms.items()
            )
            for patient_id, patient_synonyms in synonyms.items()
        ):
            raise ValueError(f"{lab_storage_path}: stored lab synonyms must map patients to string maps")
    else:
        custom_records = []
        synonyms = {}
    default_patient_id = application.state.lab_trend_dataset["patient"]["patient_id"]
    known_patient_ids = {
        patient["patient_id"] for patient in application.state.medication_patients
    }
    for record in custom_records:
        record.setdefault("patient_id", default_patient_id)
        if record.get("patient_id") not in known_patient_ids:
            raise ValueError(
                f"{lab_storage_path}: stored lab record references an unknown patient"
            )
    if any(patient_id not in known_patient_ids for patient_id in synonyms):
        raise ValueError(f"{lab_storage_path}: stored lab synonyms reference an unknown patient")
    application.state.lab_trend_custom_records = custom_records
    application.state.lab_trend_synonyms = synonyms

    def persist_lab_trends() -> None:
        path = application.state.lab_trend_path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary_path = path.with_suffix(path.suffix + ".tmp")
        file_descriptor = os.open(
            temporary_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
        )
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as storage_file:
            json.dump(
                {
                    "records": application.state.lab_trend_custom_records,
                    "synonyms": application.state.lab_trend_synonyms,
                },
                storage_file,
                ensure_ascii=False,
                indent=2,
            )
        os.replace(temporary_path, path)
        os.chmod(path, 0o600)

    def lab_patient(patient_id: str) -> dict:
        patient = next(
            (
                candidate
                for candidate in application.state.medication_patients
                if candidate["patient_id"] == patient_id
            ),
            None,
        )
        if patient is None:
            raise HTTPException(status_code=404, detail="未找到所选患者")
        return patient

    def all_lab_trend_records(patient_id: str | None = None) -> list[dict]:
        records = [
            *application.state.lab_trend_dataset["records"],
            *application.state.lab_trend_custom_records,
        ]
        if patient_id is not None:
            records = [record for record in records if record.get("patient_id") == patient_id]
        return records

    def effective_lab_analyte(patient_id: str, analyte: str) -> str:
        current = analyte
        visited = set()
        synonyms = application.state.lab_trend_synonyms.get(patient_id, {})
        while current in synonyms and current not in visited:
            visited.add(current)
            current = synonyms[current]
        return current

    def displayed_lab_records(patient_id: str | None = None) -> list[dict]:
        displayed = []
        for source_record in all_lab_trend_records(patient_id):
            record = dict(source_record)
            original = str(
                record.get("analyte_original")
                or record.get("original_analyte")
                or record["analyte"]
            )
            record["original_analyte"] = original
            record["analyte_original"] = original
            record["analyte"] = effective_lab_analyte(record["patient_id"], original)
            record["institution"] = str(record.get("institution") or "")
            displayed.append(record)
        return displayed

    def normalized_lab_record(
        *,
        record_id: str,
        patient_id: str,
        sample_date: str,
        analyte: str,
        value: str | float | None,
        unit: str,
        reference_low: float | None,
        reference_high: float | None,
        reference_text: str,
        institution: str = "",
        report_id: str,
        report_title: str,
        source_row: str,
        source_quote: str,
        source_kind: str,
        original_source_row: str = "",
    ) -> dict:
        original_analyte = analyte.strip()
        if not original_analyte:
            raise ValueError("analyte is required")
        normalized_value = None
        qualitative_value = ""
        if value is not None and str(value).strip().lower() not in {
            "",
            "na",
            "n/a",
            "null",
            "none",
            "--",
            "—",
            ".",
        }:
            try:
                normalized_value = float(value)
            except (TypeError, ValueError):
                qualitative_value = str(value).strip()
            else:
                if not math.isfinite(normalized_value):
                    raise ValueError("value must be finite")
        low = None if reference_low is None else float(reference_low)
        high = None if reference_high is None else float(reference_high)
        if (low is not None and not math.isfinite(low)) or (
            high is not None and not math.isfinite(high)
        ):
            raise ValueError("reference bounds must be finite")
        if low is not None and high is not None and low > high:
            raise ValueError("reference_low must not exceed reference_high")
        unit = unit.strip()
        if reference_text.strip():
            reference_display = reference_text.strip()
        elif low is not None and high is not None:
            reference_display = f"{low:g}–{high:g}{f' {unit}' if unit else ''}"
        else:
            reference_display = "—"
        if normalized_value is None or low is None or high is None:
            status = "unknown"
        elif normalized_value < low:
            status = "low"
        elif normalized_value > high:
            status = "high"
        else:
            status = "in_range"
        if normalized_value is None:
            numeric_text = "—"
        elif isinstance(value, str):
            numeric_text = value.strip()
        else:
            numeric_text = f"{normalized_value:g}"
        result_text = qualitative_value or numeric_text
        return {
            "record_id": record_id,
            "patient_id": patient_id,
            "date": sample_date,
            "analyte": original_analyte,
            "original_analyte": original_analyte,
            "analyte_original": original_analyte,
            "value": normalized_value,
            "qualitative_value": qualitative_value,
            "result_text": result_text,
            "result_kind": "numeric" if normalized_value is not None else (
                "qualitative" if qualitative_value else "missing"
            ),
            "unit": unit,
            "institution": institution.strip(),
            "reference_low": low,
            "reference_high": high,
            "reference_text": reference_text.strip(),
            "reference_display": reference_display,
            "status": status,
            "report_id": report_id,
            "report_title": report_title,
            "source_row": source_row,
            "original_source_row": original_source_row,
            "source_quote": source_quote,
            "source_kind": source_kind,
        }

    def health_metric_trend_groups(entries: list[dict]) -> list[dict]:
        grouped: dict[tuple[str, str], list[dict]] = {}
        for entry in entries:
            key = (str(entry["metric_name"]), str(entry.get("unit") or ""))
            grouped.setdefault(key, []).append(
                {
                    "id": entry["id"],
                    "recorded_at": entry["recorded_at"],
                    "value": entry["value"],
                    "unit": entry.get("unit") or "",
                }
            )
        return [
            {
                "metric_name": metric_name,
                "unit": unit,
                "points": sorted(points, key=lambda point: (point["recorded_at"], point["id"])),
            }
            for (metric_name, unit), points in sorted(
                grouped.items(), key=lambda item: (item[0][0].casefold(), item[0][1].casefold())
            )
        ]

    def health_metric_print_html(
        patient: dict,
        entries: list[dict],
        start_date: date | None,
        end_date: date | None,
        metric_name: str | None,
    ) -> str:
        charts = []
        for series in health_metric_trend_groups(entries):
            points = series["points"]
            width, height, padding = 720, 220, 28
            values = [float(point["value"]) for point in points]
            dates = [date.fromisoformat(point["recorded_at"]) for point in points]
            day_span = (dates[-1] - dates[0]).days
            low, high = min(values), max(values)
            spread = high - low or 1
            coordinates = []
            for recorded_at, value in zip(dates, values):
                x = (
                    padding + (recorded_at - dates[0]).days * (width - 2 * padding) / day_span
                    if day_span
                    else width / 2
                )
                y = height - padding - (value - low) * (height - 2 * padding) / spread
                coordinates.append((x, y))
            line_points = " ".join(f"{x:.1f},{y:.1f}" for x, y in coordinates)
            circles = "".join(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4"><title>'
                f"{escape(str(point['recorded_at']))}：{float(point['value']):g} {escape(series['unit'])}"
                "</title></circle>"
                for (x, y), point in zip(coordinates, points)
            )
            title = escape(series["metric_name"])
            unit_label = escape(series["unit"])
            charts.append(
                f"<section><h2>{title}（{unit_label}）</h2>"
                f'<svg class="trend" viewBox="0 0 {width} {height}" role="img" '
                f'aria-label="{title}趋势，单位{unit_label}">'
                f'<line x1="{padding}" y1="{height - padding}" x2="{width - padding}" '
                f'y2="{height - padding}"/><polyline points="{line_points}"/>{circles}</svg>'
                f'<p class="axis">{escape(str(points[0]["recorded_at"]))}　'
                f"最低 {low:g}　最高 {high:g}　{escape(str(points[-1]['recorded_at']))}</p></section>"
            )
        chart_html = "".join(charts) or "<p>此范围内没有可绘制的指标记录。</p>"
        rows = "".join(
            "<tr>"
            f"<td>{escape(str(entry['recorded_at']))}</td>"
            f"<td>{escape(str(entry['metric_name']))}</td>"
            f"<td>{float(entry['value']):g}</td>"
            f"<td>{escape(str(entry.get('unit') or ''))}</td>"
            f"<td>{escape(str(entry.get('notes') or '')) or '—'}</td></tr>"
            for entry in entries
        )
        if not rows:
            rows = '<tr><td colspan="5">此范围内没有记录。</td></tr>'
        range_label = (
            f"{start_date.isoformat() if start_date else '不限'} 至 "
            f"{end_date.isoformat() if end_date else '不限'}"
        )
        metric_label = f" · 指标：{escape(metric_name)}" if metric_name else ""
        return (
            '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            f"<title>{escape(patient['name'])}健康指标趋势</title>"
            "<style>body{font:15px sans-serif;color:#172235;max-width:980px;margin:2rem auto}"
            "button{padding:.55rem 1rem}section{break-inside:avoid;margin:1.5rem 0}"
            ".trend{width:100%;max-height:300px}.trend line{stroke:#9aa7b8}"
            ".trend polyline{fill:none;stroke:#176b87;stroke-width:3}.trend circle{fill:#176b87}"
            ".axis{display:flex;justify-content:space-between;color:#4c5a6c;font-size:.85rem}"
            "table{border-collapse:collapse;width:100%;margin-top:1rem}"
            "th,td{border:1px solid #9aa7b8;padding:.5rem;text-align:left;vertical-align:top}"
            "@media print{body{margin:0;max-width:none}button{display:none}tr{break-inside:avoid}}</style>"
            f"<h1>{escape(patient['name'])}个人健康指标趋势</h1>"
            f"<p>日期范围：{escape(range_label)}{metric_label} · 共 {len(entries)} 条</p>"
            "<p>数据由本人记录，供就诊时参考。</p>"
            '<button type="button" onclick="window.print()">打印</button>'
            f"{chart_html}<h2>记录明细</h2><table><thead><tr>"
            "<th>记录日期</th><th>指标</th><th>数值</th><th>单位</th><th>备注</th>"
            f"</tr></thead><tbody>{rows}</tbody></table></html>"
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

    @application.get("/api/health-metric-trends/patients")
    def health_metric_trend_patients() -> dict:
        return {"patients": application.state.medication_patients}

    @application.post("/api/health-metric-trends/entries")
    def create_health_metric_entry(request: HealthMetricEntryRequest) -> dict:
        lab_patient(request.patient_id)
        try:
            entry = application.state.health_metric_trends.create_entry(
                patient_id=request.patient_id,
                metric_name=request.metric_name,
                value=request.value,
                unit=request.unit,
                recorded_at=request.recorded_at,
                notes=request.notes,
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"entry": entry}

    @application.get("/api/health-metric-trends/entries/{entry_id}")
    def get_health_metric_entry(entry_id: str, patient_id: str) -> dict:
        lab_patient(patient_id)
        entry = next(
            (
                item
                for item in application.state.health_metric_trends.list_entries(patient_id)
                if item["id"] == entry_id
            ),
            None,
        )
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到此患者的健康指标记录")
        return {"entry": entry}

    @application.patch("/api/health-metric-trends/entries/{entry_id}")
    def update_health_metric_entry(
        entry_id: str,
        patient_id: str,
        request: HealthMetricEntryEditRequest,
    ) -> dict:
        lab_patient(patient_id)
        changes = request.model_dump(exclude_unset=True)
        if any(
            changes.get(field) is None
            for field in ("metric_name", "value", "unit", "recorded_at")
            if field in changes
        ):
            raise HTTPException(status_code=422, detail="指标、数值、单位和日期不能为空")
        try:
            entry = application.state.health_metric_trends.update_entry(entry_id, patient_id, **changes)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到此患者的健康指标记录")
        return {"entry": entry}

    @application.get("/api/health-metric-trends")
    def health_metric_trends(
        patient_id: str,
        metric_name: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> dict:
        patient = lab_patient(patient_id)
        if start_date and end_date and start_date > end_date:
            raise HTTPException(status_code=422, detail="开始日期必须早于或等于结束日期")
        try:
            entries = application.state.health_metric_trends.list_entries(
                patient_id,
                metric_name=metric_name,
                start_date=start_date,
                end_date=end_date,
            )
            metrics = application.state.health_metric_trends.list_metrics(patient_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        trends = health_metric_trend_groups(entries)
        trend = trends[0] if len(trends) == 1 else None
        return {
            "patient": patient,
            "metrics": metrics,
            "entries": entries,
            "trends": trends,
            "trend": trend,
        }

    @application.get("/api/health-metric-trends/print", response_class=HTMLResponse)
    def print_health_metric_trends(
        patient_id: str,
        metric_name: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> HTMLResponse:
        patient = lab_patient(patient_id)
        if start_date and end_date and start_date > end_date:
            raise HTTPException(status_code=422, detail="开始日期必须早于或等于结束日期")
        try:
            entries = application.state.health_metric_trends.list_entries(
                patient_id,
                metric_name=metric_name,
                start_date=start_date,
                end_date=end_date,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return HTMLResponse(
            health_metric_print_html(patient, entries, start_date, end_date, metric_name),
            headers={"Content-Disposition": 'inline; filename="health-metric-trends-print.html"'},
        )

    @application.get("/api/blood-pressure/patients")
    def blood_pressure_patients() -> dict:
        """Return the same synthetic patient list used by personal records."""
        return {"patients": application.state.medication_patients}

    @application.post("/api/blood-pressure/entries")
    def create_blood_pressure_entry(request: BloodPressureEntryRequest) -> dict:
        lab_patient(request.patient_id)
        try:
            entry = application.state.blood_pressure_diary.create_entry(
                patient_id=request.patient_id,
                systolic=request.systolic,
                diastolic=request.diastolic,
                pulse=request.pulse,
                recorded_at=request.recorded_at,
                notes=request.notes,
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"entry": entry}

    @application.get("/api/blood-pressure/entries")
    def list_blood_pressure_entries(
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        entry_id: str | None = None,
    ) -> dict:
        lab_patient(patient_id)
        try:
            if entry_id is not None:
                entry = application.state.blood_pressure_diary.get_entry(entry_id, patient_id)
                if entry is None:
                    raise HTTPException(status_code=404, detail="未找到此患者的血压记录")
                return {"entry": entry}
            entries = application.state.blood_pressure_diary.list_entries(
                patient_id, start_date=start_date, end_date=end_date
            )
        except HTTPException:
            raise
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"entries": entries}

    @application.get("/api/blood-pressure/entries/{entry_id}")
    def get_blood_pressure_entry(entry_id: str, patient_id: str) -> dict:
        lab_patient(patient_id)
        entry = application.state.blood_pressure_diary.get_entry(entry_id, patient_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到此患者的血压记录")
        return {"entry": entry}

    @application.patch("/api/blood-pressure/entries/{entry_id}")
    def update_blood_pressure_entry(
        entry_id: str,
        patient_id: str,
        request: BloodPressureEntryEditRequest,
    ) -> dict:
        lab_patient(patient_id)
        changes = request.model_dump(exclude_unset=True)
        if any(changes.get(field) is None for field in changes):
            raise HTTPException(status_code=422, detail="血压、脉搏和测量时间不能留空")
        try:
            entry = application.state.blood_pressure_diary.update_entry(
                entry_id, patient_id, **changes
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到此患者的血压记录")
        return {"entry": entry}

    @application.delete("/api/blood-pressure/entries/{entry_id}")
    def delete_blood_pressure_entry(entry_id: str, patient_id: str) -> Response:
        lab_patient(patient_id)
        try:
            deleted = application.state.blood_pressure_diary.delete_entry(entry_id, patient_id)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="未找到此患者的血压记录")
        return Response(status_code=204)

    def selected_blood_pressure_entries(
        patient_id: str, start_date: date | None, end_date: date | None
    ) -> list[dict]:
        lab_patient(patient_id)
        try:
            return application.state.blood_pressure_diary.list_entries(
                patient_id, start_date=start_date, end_date=end_date
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @application.get("/api/blood-pressure")
    def blood_pressure_trends(
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> dict:
        patient = lab_patient(patient_id)
        entries = selected_blood_pressure_entries(patient_id, start_date, end_date)
        try:
            summary = blood_pressure_daily_summary(entries, start_date, end_date)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"patient": patient, "entries": entries, "daily_summary": summary}

    @application.get("/api/blood-pressure/print", response_class=HTMLResponse)
    def print_blood_pressure(
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> HTMLResponse:
        patient = lab_patient(patient_id)
        entries = selected_blood_pressure_entries(patient_id, start_date, end_date)
        try:
            html = render_blood_pressure_print_html(
                entries,
                start_date=start_date,
                end_date=end_date,
                patient_name=patient.get("name", ""),
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return HTMLResponse(
            html,
            headers={"Content-Disposition": 'inline; filename="blood-pressure-print.html"'},
        )

    @application.get("/api/blood-pressure/export.csv")
    def export_blood_pressure(
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Response:
        entries = selected_blood_pressure_entries(patient_id, start_date, end_date)
        try:
            csv_text = export_blood_pressure_csv(entries, start_date, end_date)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return Response(
            content=csv_text,
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="blood-pressure.csv"'},
        )

    @application.get("/api/lab-result-trends/patients")
    def lab_result_trend_patients() -> dict:
        return {"patients": application.state.medication_patients}

    def lab_trend_records(
        patient_id: str,
        start_date: date | None,
        end_date: date | None,
        analyte: str,
    ) -> list[dict]:
        lab_patient(patient_id)
        try:
            records = select_results(
                displayed_lab_records(patient_id),
                start_date=start_date.isoformat() if start_date else None,
                end_date=end_date.isoformat() if end_date else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        selected = [
            record for record in records if not analyte or record["analyte"] == analyte
        ]
        selected.sort(key=lambda record: (record["date"], record["source_row"]))
        return selected

    def require_lab_patient(patient_id: str) -> None:
        lab_patient(patient_id)

    def lab_source_url(request: Request, record: dict) -> dict:
        return {
            **record,
            "source_url": str(
                request.url_for("lab_result_trend_source", source_row=record["source_row"])
            ) + f"?patient_id={quote(str(record.get('patient_id') or ''), safe='')}",
        }

    def lab_source_quote(record: dict) -> str:
        value = record["result_text"]
        unit = f" {record['unit']}" if record["unit"] else ""
        reference = record["reference_display"]
        institution = f"\n检验机构：{record['institution']}" if record.get("institution") else ""
        reference_note = f"；本次报告参考范围：{reference}" if reference != "—" else ""
        return (
            f"采样日期：{record['date']}{institution}\n{record['original_analyte']}：{value}{unit}"
            f"{reference_note}。"
        )

    @application.post("/api/lab-result-trends/entries")
    def create_lab_result_entry(
        request: Request, entry_request: LabResultEntryRequest
    ) -> dict:
        require_lab_patient(entry_request.patient_id)
        record_id = uuid.uuid4().hex
        try:
            record = normalized_lab_record(
                record_id=record_id,
                patient_id=entry_request.patient_id,
                sample_date=entry_request.date.isoformat(),
                analyte=entry_request.analyte,
                value=entry_request.value,
                unit=entry_request.unit,
                institution=entry_request.institution,
                reference_low=entry_request.reference_low,
                reference_high=entry_request.reference_high,
                reference_text=entry_request.reference_text,
                report_id=f"manual-{record_id}",
                report_title="手动录入",
                source_row=f"manual-{record_id}",
                source_quote="",
                source_kind="manual",
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        record["source_quote"] = lab_source_quote(record)
        with application.state.lab_trend_lock:
            application.state.lab_trend_custom_records.append(record)
            try:
                persist_lab_trends()
            except Exception:
                application.state.lab_trend_custom_records.pop()
                raise
        return {
            "record": lab_source_url(
                request,
                {
                    **record,
                    "analyte": effective_lab_analyte(
                        record["patient_id"], record["original_analyte"]
                    ),
                },
            )
        }

    @application.patch("/api/lab-result-trends/entries/{record_id}")
    def edit_lab_result_entry(
        request: Request, record_id: str, edit_request: LabResultEntryEditRequest
    ) -> dict:
        with application.state.lab_trend_lock:
            record = next(
                (
                    item
                    for item in application.state.lab_trend_custom_records
                    if item["record_id"] == record_id
                ),
                None,
            )
            if record is None:
                raise HTTPException(status_code=404, detail="未找到可编辑的手动或导入记录")
            changes = edit_request.model_dump(exclude_unset=True)
            current = dict(record)
            current.update(
                {
                    key: value.isoformat() if isinstance(value, date) else value
                    for key, value in changes.items()
                }
            )
            try:
                updated = normalized_lab_record(
                    record_id=record_id,
                    patient_id=str(current["patient_id"]),
                    sample_date=str(current["date"]),
                    analyte=str(
                        changes.get(
                            "analyte",
                            current.get("analyte_original")
                            or current.get("original_analyte")
                            or current["analyte"],
                        )
                    ),
                    value=(
                        changes["value"]
                        if "value" in changes
                        else current.get("qualitative_value") or current.get("value")
                    ),
                    unit=str(changes.get("unit", current.get("unit")) or ""),
                    institution=str(
                        changes.get("institution", current.get("institution")) or ""
                    ),
                    reference_low=changes.get("reference_low", current.get("reference_low")),
                    reference_high=changes.get("reference_high", current.get("reference_high")),
                    reference_text=str(
                        changes.get("reference_text", current.get("reference_text")) or ""
                    ),
                    report_id=str(current["report_id"]),
                    report_title=str(current["report_title"]),
                    source_row=str(current["source_row"]),
                    source_quote=str(current.get("source_quote") or ""),
                    source_kind=str(current.get("source_kind") or "import"),
                    original_source_row=str(current.get("original_source_row") or ""),
                )
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            if updated["source_kind"] == "manual":
                updated["source_quote"] = lab_source_quote(updated)
            previous = dict(record)
            record.clear()
            record.update(updated)
            try:
                persist_lab_trends()
            except Exception:
                record.clear()
                record.update(previous)
                raise
        return {
            "record": lab_source_url(
                request,
                {
                    **updated,
                    "analyte": effective_lab_analyte(
                        updated["patient_id"], updated["original_analyte"]
                    ),
                },
            )
        }

    @application.post("/api/lab-result-trends/import/preview")
    def preview_lab_result_csv(preview_request: LabResultCsvPreviewRequest) -> dict:
        require_lab_patient(preview_request.patient_id)
        filename = Path(preview_request.filename).name.strip() or "检验记录.csv"
        if not filename.lower().endswith(".csv"):
            raise HTTPException(status_code=422, detail="仅支持 CSV 文件预览")
        preview_id = uuid.uuid4().hex
        try:
            with tempfile.TemporaryDirectory(prefix="medgraph-lab-preview-") as temporary_dir:
                source_path = Path(temporary_dir) / "input.csv"
                source_path.write_text(preview_request.csv_text, encoding="utf-8")
                parsed_results = load_results(source_path)
            if not parsed_results:
                raise ValueError("CSV 中没有检验记录")
            preview_records = []
            for index, parsed in enumerate(parsed_results, start=1):
                raw = parsed.raw
                raw_value = raw.get("value")
                if isinstance(raw_value, str) and raw_value.strip():
                    value: str | float | None = raw_value
                else:
                    value = parsed.value if parsed.value is not None else raw_value
                source_row = str(raw.get("source_row") or raw.get("row_id") or parsed.source_row)
                record = normalized_lab_record(
                    record_id=f"preview-{preview_id}-{index}",
                    patient_id=preview_request.patient_id,
                    sample_date=parsed.date,
                    analyte=parsed.analyte,
                    value=value,
                    unit=parsed.unit,
                    institution=str(
                        raw.get("institution")
                        or raw.get("organization")
                        or raw.get("institution_name")
                        or raw.get("机构")
                        or raw.get("医疗机构")
                        or raw.get("医院")
                        or ""
                    ),
                    reference_low=parsed.reference_low,
                    reference_high=parsed.reference_high,
                    reference_text=str(raw.get("reference_text") or raw.get("reference_range") or ""),
                    report_id=f"preview-{preview_id}",
                    report_title=filename,
                    source_row=source_row,
                    source_quote=json.dumps(raw, ensure_ascii=False, sort_keys=True),
                    source_kind="import",
                    original_source_row=source_row,
                )
                record["analyte"] = effective_lab_analyte(
                    preview_request.patient_id, record["original_analyte"]
                )
                preview_records.append(record)
        except (OSError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        application.state.lab_import_previews[preview_id] = {
            "patient_id": preview_request.patient_id,
            "filename": filename,
            "records": preview_records,
        }
        return {"preview_id": preview_id, "records": preview_records}

    @application.post("/api/lab-result-trends/import/save")
    def save_lab_result_csv(
        request: Request, save_request: LabResultCsvSaveRequest
    ) -> dict:
        require_lab_patient(save_request.patient_id)
        with application.state.lab_trend_lock:
            preview = application.state.lab_import_previews.get(save_request.preview_id)
            if preview is None or preview["patient_id"] != save_request.patient_id:
                raise HTTPException(status_code=404, detail="CSV 预览已失效，请重新预览")
            saved_records = []
            for preview_record in preview["records"]:
                record_id = uuid.uuid4().hex
                record = dict(preview_record)
                record.update(
                    {
                        "record_id": record_id,
                        "report_id": f"import-{record_id}",
                        "source_row": f"import-{record_id}",
                        "analyte": record["original_analyte"],
                    }
                )
                saved_records.append(record)
            application.state.lab_trend_custom_records.extend(saved_records)
            try:
                persist_lab_trends()
            except Exception:
                del application.state.lab_trend_custom_records[-len(saved_records) :]
                raise
            del application.state.lab_import_previews[save_request.preview_id]
        return {
            "records": [
                lab_source_url(
                    request,
                    {
                        **record,
                        "analyte": effective_lab_analyte(
                            record["patient_id"], record["original_analyte"]
                        ),
                    },
                )
                for record in saved_records
            ]
        }

    @application.post("/api/lab-result-trends/synonyms")
    def merge_lab_result_synonyms(merge_request: LabResultSynonymRequest) -> dict:
        require_lab_patient(merge_request.patient_id)
        source = merge_request.source_analyte.strip()
        target = merge_request.target_analyte.strip()
        if not source or not target or source == target:
            raise HTTPException(status_code=422, detail="请选择两个不同的检验项目名称")
        known_names = {
            str(record.get("original_analyte") or record["analyte"])
            for record in all_lab_trend_records(merge_request.patient_id)
        }
        if source not in known_names or target not in known_names:
            raise HTTPException(status_code=422, detail="待合并名称必须对应已有检验项目")
        target_effective = effective_lab_analyte(merge_request.patient_id, target)
        if target_effective == source:
            raise HTTPException(status_code=422, detail="该合并会形成循环映射")
        with application.state.lab_trend_lock:
            synonyms = application.state.lab_trend_synonyms.setdefault(
                merge_request.patient_id, {}
            )
            previous = dict(synonyms)
            for alias, mapped_target in list(synonyms.items()):
                if effective_lab_analyte(merge_request.patient_id, mapped_target) == source:
                    synonyms[alias] = target_effective
            synonyms[source] = target_effective
            try:
                persist_lab_trends()
            except Exception:
                synonyms.clear()
                synonyms.update(previous)
                if not previous:
                    application.state.lab_trend_synonyms.pop(merge_request.patient_id, None)
                raise
        return {"mapping": {"source_analyte": source, "target_analyte": target_effective}}

    @application.get("/api/lab-result-trends")
    def lab_result_trends(
        request: Request,
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        analyte: str = "",
    ) -> dict:
        records = lab_trend_records(patient_id, start_date, end_date, analyte)
        patient = lab_patient(patient_id)
        return {
            "patient": patient,
            "analytes": sorted(
                {record["analyte"] for record in displayed_lab_records(patient_id)}
            ),
            "records": [lab_source_url(request, record) for record in records],
        }

    @application.get(
        "/api/lab-result-trends/sources/{source_row}",
        response_class=PlainTextResponse,
        name="lab_result_trend_source",
    )
    def lab_result_trend_source(
        source_row: str, patient_id: str | None = None
    ) -> PlainTextResponse:
        record = next((item for item in all_lab_trend_records() if item["source_row"] == source_row), None)
        if record is None or (patient_id is not None and record.get("patient_id") != patient_id):
            raise HTTPException(status_code=404, detail="未找到原始检验记录")
        patient = lab_patient(str(record.get("patient_id") or ""))
        report = next(
            (
                item
                for item in application.state.lab_trend_dataset["reports"]
                if item["report_id"] == record["report_id"]
            ),
            None,
        )
        report_title = report["title"] if report else record["report_title"]
        report_date = report["date"] if report else record["date"]
        report_text = report["text"] if report else record["source_quote"]
        institution = record.get("institution") or ""
        return PlainTextResponse(
            f"{report_title}\n采样日期：{report_date}\n患者：{patient['name']}\n"
            f"检验机构：{institution or '未记录'}\n\n"
            f"{report_text}\n\n当前记录：{record['source_row']}\n{record['source_quote']}"
        )

    def visit_question_list_or_404(patient_id: str, list_id: str) -> dict:
        require_lab_patient(patient_id)
        item = application.state.visit_question_lists.get(patient_id, list_id)
        if item is None:
            raise HTTPException(status_code=404, detail="未找到此患者的就诊提问单")
        return item

    @application.get("/api/visit-question-lists")
    def get_visit_question_lists(patient_id: str) -> dict:
        require_lab_patient(patient_id)
        return {"lists": application.state.visit_question_lists.list_for_patient(patient_id)}

    @application.get("/api/visit-question-lists/follow-up-candidates")
    def get_visit_question_follow_up_candidates(
        patient_id: str, before_date: Date | None = None
    ) -> dict:
        require_lab_patient(patient_id)
        return {
            "questions": application.state.visit_question_lists.follow_up_candidates(patient_id, before_date)
        }

    @application.post("/api/visit-question-lists")
    def create_visit_question_list(
        create_request: VisitQuestionListCreateRequest,
    ) -> dict:
        require_lab_patient(create_request.patient_id)
        try:
            item = application.state.visit_question_lists.create(
                create_request.patient_id,
                create_request.visit_date,
                create_request.topic,
                create_request.follow_up_question_ids,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"list": item}

    @application.get("/api/visit-question-lists/{list_id}")
    def get_visit_question_list(list_id: str, patient_id: str) -> dict:
        return {"list": visit_question_list_or_404(patient_id, list_id)}

    @application.post("/api/visit-question-lists/{list_id}/questions")
    def add_visit_question(
        request: Request,
        list_id: str,
        add_request: VisitQuestionAddRequest,
    ) -> dict:
        visit_question_list_or_404(add_request.patient_id, list_id)
        source = None
        if add_request.source_record_id:
            source_kind = add_request.source_kind
            record_id = add_request.source_record_id
            if source_kind == "lab":
                record = next(
                    (
                        item
                        for item in displayed_lab_records(add_request.patient_id)
                        if item["record_id"] == record_id
                    ),
                    None,
                )
                if record is None:
                    raise HTTPException(status_code=404, detail="未找到关联的原始检验记录")
                source = {
                    "record_id": record_id,
                    "label": f"{record['date']} · {record['analyte']}",
                    "summary": (
                        f"{lab_source_quote(record)}\n"
                        f"来源报告：{record['report_title']} · {record['source_row']}"
                    ),
                    "url": lab_source_url(request, record)["source_url"],
                }
            elif source_kind == "medication":
                record = application.state.medication_list.get_entry(record_id, add_request.patient_id)
                if record is None:
                    raise HTTPException(status_code=404, detail="未找到关联的用药记录")
                medication_status = "当前" if record["active"] else "已停用"
                details = [
                    f"药物：{record['medication_name']}",
                    f"用药状态：{medication_status}",
                ]
                if record.get("dose"):
                    details.append(f"剂量：{record['dose']}")
                if record.get("frequency"):
                    details.append(f"频次：{record['frequency']}")
                if record.get("start_date"):
                    details.append(f"开始日期：{record['start_date']}")
                if record.get("end_date"):
                    details.append(f"结束日期：{record['end_date']}")
                if record.get("notes"):
                    details.append(f"备注：{record['notes']}")
                source = {
                    "record_id": record_id,
                    "label": f"用药 · {record['medication_name']}",
                    "summary": "\n".join(details),
                    "url": str(
                        request.url_for("get_medication_list_entry", entry_id=record_id)
                        .include_query_params(patient_id=add_request.patient_id)
                    ),
                }
            elif source_kind == "blood_pressure":
                record = application.state.blood_pressure_diary.get_entry(record_id, add_request.patient_id)
                if record is None:
                    raise HTTPException(status_code=404, detail="未找到关联的血压记录")
                details = [
                    f"测量时间：{record['recorded_at']}",
                    f"血压：{record['systolic']}/{record['diastolic']} mmHg",
                ]
                if record.get("pulse") is not None:
                    details.append(f"脉搏：{record['pulse']} 次/分")
                if record.get("notes"):
                    details.append(f"备注：{record['notes']}")
                source = {
                    "record_id": record_id,
                    "label": f"家庭血压 · {record['recorded_at']}",
                    "summary": "\n".join(details),
                    "url": str(
                        request.url_for("get_blood_pressure_entry", entry_id=record_id)
                        .include_query_params(patient_id=add_request.patient_id)
                    ),
                }
            else:
                record = next(
                    (
                        item
                        for item in application.state.health_metric_trends.list_entries(add_request.patient_id)
                        if item["id"] == record_id
                    ),
                    None,
                )
                if record is None:
                    raise HTTPException(status_code=404, detail="未找到关联的健康指标记录")
                details = [
                    f"指标：{record['metric_name']}",
                    f"数值：{record['value']} {record['unit']}".rstrip(),
                    f"记录时间：{record['recorded_at']}",
                ]
                if record.get("notes"):
                    details.append(f"备注：{record['notes']}")
                source = {
                    "record_id": record_id,
                    "label": f"健康指标 · {record['metric_name']} · {record['recorded_at']}",
                    "summary": "\n".join(details),
                    "url": str(
                        request.url_for("get_health_metric_entry", entry_id=record_id)
                        .include_query_params(patient_id=add_request.patient_id)
                    ),
                }
        try:
            item = application.state.visit_question_lists.add_question(
                add_request.patient_id,
                list_id,
                add_request.text,
                source,
                add_request.topic,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if item is None:
            raise HTTPException(status_code=404, detail="未找到此患者的就诊提问单")
        return {"list": item}

    @application.patch("/api/visit-question-lists/{list_id}/questions/{question_id}")
    def edit_visit_question(
        list_id: str,
        question_id: str,
        patient_id: str,
        edit_request: VisitQuestionEditRequest,
    ) -> dict:
        visit_question_list_or_404(patient_id, list_id)
        changes = edit_request.model_dump(exclude_unset=True)
        try:
            item = application.state.visit_question_lists.update_question(
                patient_id,
                list_id,
                question_id,
                changes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if item is None:
            raise HTTPException(status_code=404, detail="未找到此提问单中的问题")
        return {"list": item}

    @application.delete("/api/visit-question-lists/{list_id}/questions/{question_id}")
    def delete_visit_question(list_id: str, question_id: str, patient_id: str) -> dict:
        visit_question_list_or_404(patient_id, list_id)
        item = application.state.visit_question_lists.delete_question(
            patient_id,
            list_id,
            question_id,
        )
        if item is None:
            raise HTTPException(status_code=404, detail="未找到此提问单中的问题")
        return {"list": item}

    @application.put("/api/visit-question-lists/{list_id}/order")
    def reorder_visit_questions(
        list_id: str,
        patient_id: str,
        order_request: VisitQuestionOrderRequest,
    ) -> dict:
        visit_question_list_or_404(patient_id, list_id)
        try:
            item = application.state.visit_question_lists.reorder(
                patient_id,
                list_id,
                order_request.question_ids,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"list": item}

    def render_visit_question_list(patient_id: str, list_id: str) -> str:
        item = visit_question_list_or_404(patient_id, list_id)
        patient = lab_patient(patient_id)
        return render_visit_question_list_html(item, patient["name"])

    def visit_question_summary(
        patient_id: str, list_id: str, include_resolved: bool
    ) -> tuple[dict, str]:
        item = visit_question_list_or_404(patient_id, list_id)
        patient = lab_patient(patient_id)
        summary = build_appointment_prep_summary(
            item, include_resolved=include_resolved
        )
        return summary, patient["name"]

    @application.get("/api/visit-question-lists/{list_id}/summary")
    def get_visit_question_summary(
        list_id: str,
        patient_id: str,
        include_resolved: bool = False,
    ) -> dict:
        summary, patient_name = visit_question_summary(
            patient_id, list_id, include_resolved
        )
        return {"summary": summary, "patient_name": patient_name}

    @application.get(
        "/api/visit-question-lists/{list_id}/summary/print",
        response_class=HTMLResponse,
    )
    def print_visit_question_summary(
        list_id: str,
        patient_id: str,
        include_resolved: bool = False,
    ) -> HTMLResponse:
        summary, patient_name = visit_question_summary(
            patient_id, list_id, include_resolved
        )
        return HTMLResponse(render_appointment_prep_summary_html(summary, patient_name))

    @application.get(
        "/api/visit-question-lists/{list_id}/summary/download",
        response_class=HTMLResponse,
    )
    def download_visit_question_summary(
        list_id: str,
        patient_id: str,
        include_resolved: bool = False,
    ) -> Response:
        summary, patient_name = visit_question_summary(
            patient_id, list_id, include_resolved
        )
        html = render_appointment_prep_summary_html(summary, patient_name)
        return Response(
            html,
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Disposition": (
                    'attachment; filename="appointment-summary.html"; '
                    f"filename*=UTF-8''{quote('就诊准备摘要.html', safe='')}"
                )
            },
        )

    @application.get(
        "/api/visit-question-lists/{list_id}/print",
        response_class=HTMLResponse,
    )
    def print_visit_question_list(list_id: str, patient_id: str) -> HTMLResponse:
        return HTMLResponse(render_visit_question_list(patient_id, list_id))

    @application.get(
        "/api/visit-question-lists/{list_id}/download",
        response_class=HTMLResponse,
    )
    def download_visit_question_list(list_id: str, patient_id: str) -> Response:
        html = render_visit_question_list(patient_id, list_id)
        return Response(
            html,
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Disposition": (
                    'attachment; filename="visit-questions.html"; '
                    f"filename*=UTF-8''{quote('就诊提问单.html', safe='')}"
                )
            },
        )

    @application.get("/api/lab-result-trends/export")
    def export_lab_result_trends(
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        analyte: str = "",
    ) -> Response:
        records = lab_trend_records(patient_id, start_date, end_date, analyte)
        patient = lab_patient(patient_id)
        csv_text = export_lab_results_csv(records)
        download_filename = quote(f"{patient['name']}-检验记录.csv", safe="")
        return Response(
            content=csv_text.encode("utf-8-sig"),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="lab-results-{patient_id}.csv"; '
                    f"filename*=UTF-8''{download_filename}"
                )
            },
        )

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

    def symptom_visit_pack_html(
        patient: dict, entries: list, start_date: date, end_date: date, symptom: str | None
    ) -> str:
        summary = build_visit_summary(entries, start_date, end_date)
        title = f"{patient['name']} 症状日记就诊携带页"
        filter_text = f" · 症状：{escape(symptom)}" if symptom else ""
        overview_rows = []
        for section in summary.symptoms:
            first = section.first.occurred_at.replace("T", " ")
            latest = section.latest.occurred_at.replace("T", " ")
            overview_rows.append(
                "<tr>"
                f"<th scope=\"row\">{escape(section.symptom)}</th>"
                f"<td>{section.entry_count}</td><td>{escape(first)}</td><td>{escape(latest)}</td>"
                "</tr>"
            )
        if not overview_rows:
            overview_rows.append('<tr><td colspan="4">此范围内没有记录。</td></tr>')

        timeline_rows = []
        for entry in entries:
            severity = "未记录" if entry.severity is None else f"{entry.severity}/10（用户自述）"
            duration = "未记录" if entry.duration_minutes is None else f"{entry.duration_minutes} 分钟"
            timeline_rows.append(
                "<tr>"
                f"<td>{escape(entry.occurred_at.replace('T', ' '))}</td>"
                f"<td>{escape(entry.symptom)}</td><td>{escape(severity)}</td>"
                f"<td>{escape(duration)}</td><td>{escape(entry.notes) or '—'}</td></tr>"
            )
        if not timeline_rows:
            timeline_rows.append('<tr><td colspan="5">此范围内没有记录。</td></tr>')

        return (
            '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            f"<title>{escape(title)}</title>"
            "<style>body{font:15px/1.5 sans-serif;margin:2rem;color:#162235}"
            "h1{font-size:1.6rem}h2{font-size:1.15rem;margin-top:1.6rem}"
            ".notice{padding:.7rem 1rem;background:#f1f5f9;border-left:4px solid #54708e}"
            "table{border-collapse:collapse;width:100%;margin-top:.7rem}"
            "th,td{border:1px solid #9aa7b8;padding:.45rem;text-align:left;vertical-align:top}"
            "thead{background:#edf2f7}button{padding:.5rem 1rem;margin-bottom:1rem}"
            "@page{margin:16mm}@media print{body{margin:0;font-size:11pt}button{display:none}"
            "h1,h2{break-after:avoid}tr{break-inside:avoid}table{font-size:10pt}}</style>"
            f"<h1>{escape(title)}</h1><p>日期范围：{start_date.isoformat()} 至 {end_date.isoformat()}"
            f"{filter_text} · 共 {summary.entry_count} 条日记记录</p>"
            '<p class="notice">以下内容按症状日记记录整理，仅用于向医护人员说明症状经过；未经医疗人员核对，不构成诊断结论或医疗建议。</p>'
            '<button type="button" onclick="window.print()">打印或另存为 PDF</button>'
            "<h2>按症状概览</h2><table><thead><tr><th>症状</th><th>记录次数</th>"
            f"<th>首次记录</th><th>最近记录</th></tr></thead><tbody>{''.join(overview_rows)}</tbody></table>"
            "<h2>症状变化时间线</h2><table><thead><tr><th>记录时间</th><th>症状</th>"
            "<th>主观影响程度</th><th>持续时间</th><th>简短备注</th></tr></thead>"
            f"<tbody>{''.join(timeline_rows)}</tbody></table></html>"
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
        if format not in {"csv", "html", "visit"}:
            raise HTTPException(status_code=422, detail="格式仅支持 csv、html 或 visit")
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
        if format == "visit":
            return HTMLResponse(
                symptom_visit_pack_html(patient, entries, start_date, end_date, symptom),
                headers={"Content-Disposition": 'inline; filename="symptom-diary-visit.html"'},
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

    @application.post("/api/visit-summary/personal")
    def personal_visit_summary(
        summary_request: PersonalVisitSummaryRequest,
        request: Request,
    ) -> dict:
        """Generate from server-side records belonging to the selected patient."""
        available_records = visit_timeline_records(summary_request.patient_id, request)
        available_by_id = {str(record["id"]): record for record in available_records}
        selected_ids = set(summary_request.selected_record_ids)
        unknown_ids = selected_ids - available_by_id.keys()
        if unknown_ids:
            raise HTTPException(
                status_code=422,
                detail="部分所选记录不存在或不属于该患者，请刷新记录后重试",
            )

        try:
            selected_records = filter_visit_timeline_records(
                available_records,
                selected_ids=summary_request.selected_record_ids,
                start_date=summary_request.start_date,
                end_date=summary_request.end_date,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if len(selected_records) != len(selected_ids):
            raise HTTPException(
                status_code=422,
                detail="部分所选记录不在日期范围内，请刷新记录后重新选择",
            )

        try:
            packet = assemble_visit_summary(
                selected_records,
                start_date=summary_request.start_date,
                end_date=summary_request.end_date,
                edits=summary_request.edits,
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "packet": jsonable_encoder(packet),
            "markdown": render_visit_summary_markdown(packet),
            "html": render_visit_summary_html(packet),
            "records": jsonable_encoder(selected_records),
        }

    def medication_record_payload(record, request: Request | None = None) -> dict:
        value = record_to_dict(record)
        value["recorded_date"] = getattr(record, "recorded_date", record.date)
        value["verification_note"] = application.state.medication_timeline.notes.get_text(record.id)
        if request is not None:
            value["source_url"] = str(request.url_for("medication_timeline_source", record_id=record.id))
        return value

    def checklist_patient(patient_id: str) -> dict:
        patient = next(
            (item for item in application.state.medication_patients if item["patient_id"] == patient_id),
            None,
        )
        if patient is None:
            raise HTTPException(status_code=404, detail="未找到所选虚构患者")
        return patient

    @application.get("/api/medication-list")
    def get_medication_list(patient_id: str, active_only: bool = False) -> dict:
        checklist_patient(patient_id)
        store = application.state.medication_list
        try:
            entries = store.list_entries(patient_id, active_only=active_only)
            updated_at = store.summary_updated_at(patient_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"entries": entries, "updated_at": updated_at}

    @application.get("/api/medication-list/entries/{entry_id}")
    def get_medication_list_entry(entry_id: str, patient_id: str) -> dict:
        checklist_patient(patient_id)
        entry = application.state.medication_list.get_entry(entry_id, patient_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到该患者的用药记录")
        return {"entry": entry}

    @application.post("/api/medication-list")
    def create_medication_list_entry(request: MedicationListEntryRequest) -> dict:
        checklist_patient(request.patient_id)
        try:
            entry = application.state.medication_list.create_entry(
                patient_id=request.patient_id,
                medication_name=request.medication_name,
                dose=request.dose,
                frequency=request.frequency,
                start_date=request.start_date,
                end_date=request.end_date,
                notes=request.notes,
                active=request.active,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"entry": entry}

    @application.patch("/api/medication-list/entries/{entry_id}")
    def update_medication_list_entry(
        entry_id: str, patient_id: str, request: MedicationListEntryEditRequest
    ) -> dict:
        checklist_patient(patient_id)
        changes = request.model_dump(exclude_unset=True)
        if any(value is None for value in changes.values()):
            raise HTTPException(status_code=422, detail="用药记录字段不能为空")
        try:
            entry = application.state.medication_list.update_entry(
                entry_id, patient_id, **changes
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到该患者的用药记录")
        return {"entry": entry}

    @application.post("/api/medication-list/entries/{entry_id}/deactivate")
    def deactivate_medication_list_entry(entry_id: str, patient_id: str) -> dict:
        checklist_patient(patient_id)
        entry = application.state.medication_list.deactivate_entry(entry_id, patient_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到该患者的用药记录")
        return {"entry": entry}

    @application.delete("/api/medication-list/entries/{entry_id}")
    def delete_medication_list_entry(entry_id: str, patient_id: str) -> dict:
        checklist_patient(patient_id)
        entry = application.state.medication_list.delete_entry(entry_id, patient_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到该患者的用药记录")
        return {"entry": entry}

    @application.get("/api/medication-list/print", response_class=HTMLResponse)
    def print_medication_list(patient_id: str) -> HTMLResponse:
        patient = checklist_patient(patient_id)
        store = application.state.medication_list
        entries = store.list_entries(patient_id)
        html = render_medication_list_html(
            entries,
            patient["name"],
            updated_at=store.summary_updated_at(patient_id),
        )
        return HTMLResponse(
            html,
            headers={"Content-Disposition": 'inline; filename="medication-list-print.html"'},
        )

    def checklist_source(patient_id: str, source_id: str) -> tuple[str, str]:
        if not source_id:
            return "", ""
        record = next(
            (item for item in application.state.medication_timeline.records(patient_id=patient_id) if item.id == source_id),
            None,
        )
        if record is None:
            raise HTTPException(status_code=422, detail="所选来源不属于该患者或已不存在")
        return record.id, record.source_reference or record.id

    @application.get("/api/medication-checklist/sources")
    def medication_checklist_sources(patient_id: str, request: Request) -> dict:
        checklist_patient(patient_id)
        records = application.state.medication_timeline.records(patient_id=patient_id)
        return {
            "sources": [
                {
                    "id": item.id,
                    "label": item.source_reference or item.id,
                    "medication_name": item.medication_name,
                    "url": str(request.url_for("medication_timeline_source", record_id=item.id)),
                }
                for item in records
            ]
        }

    @application.post("/api/medication-checklist/plans")
    def create_medication_checklist_plan(request: MedicationChecklistPlanRequest) -> dict:
        checklist_patient(request.patient_id)
        source_id, source_label = checklist_source(request.patient_id, request.source_id)
        try:
            plan = application.state.medication_checklist.create_plan(
                patient_id=request.patient_id,
                medication_name=request.medication_name,
                dose_text=request.dose_text,
                daily_times=request.daily_times,
                start_date=request.start_date,
                end_date=request.end_date,
                source_id=source_id,
                source_label=source_label,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"plan": plan}

    @application.post("/api/medication-checklist/plans/from-medication-entry")
    def create_medication_checklist_plan_from_entry(
        request: MedicationChecklistPlanFromEntryRequest,
    ) -> dict:
        checklist_patient(request.patient_id)
        entry = application.state.medication_list.get_entry(
            request.medication_entry_id, request.patient_id
        )
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到该患者的用药记录")
        if not entry["active"]:
            raise HTTPException(status_code=422, detail="已停用的用药记录不能建立服药计划")
        try:
            plan = application.state.medication_checklist.create_plan_from_medication_entry(
                entry,
                daily_times=request.daily_times,
                start_date=request.start_date,
                end_date=request.end_date,
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"plan": plan}

    @application.get("/api/medication-checklist/plans")
    def list_medication_checklist_plans(patient_id: str) -> dict:
        checklist_patient(patient_id)
        return {"plans": application.state.medication_checklist.list_plans(patient_id)}

    @application.post("/api/medication-checklist/plans/{plan_id}/deactivate")
    def deactivate_medication_checklist_plan(
        plan_id: str, patient_id: str, active_through: Date | None = None
    ) -> dict:
        checklist_patient(patient_id)
        try:
            plan = application.state.medication_checklist.deactivate_plan(
                plan_id, patient_id, active_through
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if plan is None:
            raise HTTPException(status_code=404, detail="未找到该患者的服药计划")
        return {"plan": plan}

    @application.post("/api/medication-checklist/plans/{plan_id}/reactivate")
    def reactivate_medication_checklist_plan(plan_id: str, patient_id: str) -> dict:
        checklist_patient(patient_id)
        plan = application.state.medication_checklist.reactivate_plan(plan_id, patient_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="未找到该患者的服药计划")
        return {"plan": plan}

    @application.patch("/api/medication-checklist/plans/{plan_id}")
    def update_medication_checklist_plan(
        plan_id: str, patient_id: str, request: MedicationChecklistPlanEditRequest
    ) -> dict:
        checklist_patient(patient_id)
        changes = request.model_dump(exclude_unset=True)
        if any(value is None for key, value in changes.items() if key != "source_id"):
            raise HTTPException(status_code=422, detail="计划字段不能设为空")
        if "source_id" in changes:
            changes["source_id"], changes["source_label"] = checklist_source(
                patient_id, changes.pop("source_id") or ""
            )
        try:
            plan = application.state.medication_checklist.update_plan(plan_id, patient_id, **changes)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if plan is None:
            raise HTTPException(status_code=404, detail="未找到该患者的服药计划")
        return {"plan": plan}

    @application.get("/api/medication-checklist")
    def get_medication_checklist(patient_id: str, on_date: Date | None = None) -> dict:
        checklist_patient(patient_id)
        return application.state.medication_checklist.get_day(patient_id, on_date)

    @application.post("/api/medication-checklist/records")
    def record_medication_checklist_status(request: MedicationChecklistRecordRequest) -> dict:
        checklist_patient(request.patient_id)
        try:
            item = application.state.medication_checklist.record_status(
                patient_id=request.patient_id,
                plan_id=request.plan_id,
                scheduled_date=request.scheduled_date,
                scheduled_time=request.scheduled_time,
                status=request.status,
                taken_at=request.taken_at,
                notes=request.notes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if item is None:
            raise HTTPException(status_code=404, detail="未找到该患者的服药计划")
        return {"item": item}

    @application.get("/api/medication-checklist/print", response_class=HTMLResponse)
    def print_medication_checklist(patient_id: str, end_date: Date | None = None) -> HTMLResponse:
        checklist_patient(patient_id)
        report = application.state.medication_checklist.seven_day_report(patient_id, end_date)
        return HTMLResponse(
            render_seven_day_html(report),
            headers={"Content-Disposition": 'inline; filename="medication-checklist-seven-days.html"'},
        )

    @application.get("/api/medication-checklist/print-day", response_class=HTMLResponse)
    def print_medication_checklist_day(
        patient_id: str, on_date: Date | None = None
    ) -> HTMLResponse:
        checklist_patient(patient_id)
        day = application.state.medication_checklist.get_day(patient_id, on_date)
        return HTMLResponse(
            render_day_html(day),
            headers={"Content-Disposition": 'inline; filename="medication-checklist-day.html"'},
        )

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

    def visit_timeline_records(patient_id: str, request: Request) -> list[dict]:
        lab_patient(patient_id)
        records: list[dict] = []

        for entry in application.state.personal_visit_timeline.list_for_patient(patient_id):
            source_url = str(request.url_for("get_personal_visit_timeline_entry", record_id=entry.id))
            source_url += f"?patient_id={quote(patient_id, safe='')}"
            records.append(
                {
                    "id": f"personal:{entry.id}",
                    "patient_id": patient_id,
                    "date": entry.date,
                    "kind": entry.kind,
                    "title": entry.title,
                    "summary": entry.summary or entry.notes or "未补充说明。",
                    "source": entry.institution or "个人记录",
                    "source_url": source_url,
                    "details": asdict(entry),
                }
            )

        for question_list in application.state.visit_question_lists.list_for_patient(patient_id):
            questions = [str(item.get("text") or "").strip() for item in question_list["questions"]]
            summary = "；".join(question for question in questions if question)
            topic = question_list.get("topic") or "就诊提问单"
            source_url = str(
                request.url_for("print_visit_question_list", list_id=question_list["id"])
            ) + f"?patient_id={quote(patient_id, safe='')}"
            records.append(
                {
                    "id": f"visit:{question_list['id']}",
                    "patient_id": patient_id,
                    "date": question_list.get("visit_date") or "",
                    "kind": "visit",
                    "title": topic,
                    "summary": summary or "尚未添加就诊问题。",
                    "source": "就诊提问单",
                    "source_url": source_url,
                }
            )

        for lab_record in displayed_lab_records(patient_id):
            source_record = lab_source_url(request, lab_record)
            unit = f" {lab_record['unit']}" if lab_record["unit"] else ""
            reference = lab_record["reference_display"]
            reference_text = f"；参考范围：{reference}" if reference != "—" else ""
            records.append(
                {
                    "id": f"lab:{lab_record['source_row']}",
                    "patient_id": patient_id,
                    "date": lab_record["date"],
                    "kind": "lab",
                    "title": lab_record["analyte"],
                    "summary": f"结果：{lab_record['result_text']}{unit}{reference_text}",
                    "source": f"{lab_record['report_title']} · {lab_record['source_row']}",
                    "source_url": source_record["source_url"],
                }
            )

        for medication in application.state.medication_timeline.records(patient_id=patient_id):
            medication_data = medication_record_payload(medication, request)
            details = [
                f"剂量：{medication.dose}",
                f"频次：{medication.frequency}",
            ]
            if medication.source_quote:
                details.append(f"原文：{medication.source_quote}")
            records.append(
                {
                    "id": f"medication:{medication.id}",
                    "patient_id": patient_id,
                    "date": medication.date,
                    "kind": "medication",
                    "title": medication.medication_name,
                    "summary": "；".join(details),
                    "source": medication.source_reference or medication.id,
                    "source_url": medication_data["source_url"],
                }
            )

        for entry in application.state.medication_list.list_entries(patient_id):
            recorded_date = entry["start_date"] or str(entry["created_at"] or "")[:10]
            details = [
                f"剂量：{entry['dose']}",
                f"频次：{entry['frequency']}",
                f"状态：{'当前使用' if entry['active'] else '已停用'}",
            ]
            if entry["end_date"]:
                details.append(f"结束日期：{entry['end_date']}")
            if entry["notes"]:
                details.append(f"本人备注：{entry['notes']}")
            source_url = str(
                request.url_for("get_medication_list_entry", entry_id=entry["id"])
            ) + f"?patient_id={quote(patient_id, safe='')}"
            records.append(
                {
                    "id": f"medication-list:{entry['id']}",
                    "patient_id": patient_id,
                    "date": recorded_date,
                    "kind": "medication_list",
                    "title": entry["medication_name"],
                    "summary": "；".join(details),
                    "source": "个人用药清单（本人记录）",
                    "source_url": source_url,
                }
            )

        for entry in application.state.symptom_diary.list_entries(patient_id=patient_id):
            details = []
            if entry.severity is not None:
                details.append(f"程度：{entry.severity}/10（本人自述）")
            if entry.duration_minutes is not None:
                details.append(f"持续：{entry.duration_minutes} 分钟")
            if entry.notes:
                details.append(entry.notes)
            source_url = str(
                request.url_for("visit_timeline_symptom_source", entry_id=entry.id)
            ) + f"?patient_id={quote(patient_id, safe='')}"
            records.append(
                {
                    "id": f"symptom:{entry.id}",
                    "patient_id": patient_id,
                    "date": entry.occurred_at,
                    "kind": "symptom",
                    "title": entry.symptom,
                    "summary": "；".join(details) or "未补充说明。",
                    "source": "症状日记（本人自述）",
                    "source_url": source_url,
                }
            )

        for metric in application.state.health_metric_trends.list_entries(patient_id):
            source_url = str(
                request.url_for("get_health_metric_entry", entry_id=metric["id"])
            ) + f"?patient_id={quote(patient_id, safe='')}"
            value = f"{metric['value']} {metric['unit']}".strip()
            summary = f"记录值：{value}"
            if metric.get("notes"):
                summary += f"；备注：{metric['notes']}"
            records.append(
                {
                    "id": f"metric:{metric['id']}",
                    "patient_id": patient_id,
                    "date": metric["recorded_at"],
                    "kind": "metric",
                    "title": metric["metric_name"],
                    "summary": summary,
                    "source": "个人健康指标",
                    "source_url": source_url,
                }
            )

        return records

    def validate_personal_timeline_relations(
        patient_id: str,
        *,
        medication_entry_ids: list[str] | None = None,
        visit_question_list_ids: list[str] | None = None,
    ) -> None:
        if medication_entry_ids is not None:
            available_ids = {
                item["id"] for item in application.state.medication_list.list_entries(patient_id)
            }
            if not set(medication_entry_ids).issubset(available_ids):
                raise HTTPException(status_code=422, detail="所选个人用药记录不存在或不属于该患者")
        if visit_question_list_ids is not None:
            available_ids = {
                item["id"]
                for item in application.state.visit_question_lists.list_for_patient(patient_id)
            }
            if not set(visit_question_list_ids).issubset(available_ids):
                raise HTTPException(status_code=422, detail="所选就诊问题清单不存在或不属于该患者")

    @application.post("/api/visit-timeline/entries")
    def create_personal_visit_timeline_entry(request: PersonalTimelineEntryRequest) -> dict:
        lab_patient(request.patient_id)
        validate_personal_timeline_relations(
            request.patient_id,
            medication_entry_ids=request.medication_entry_ids,
            visit_question_list_ids=request.visit_question_list_ids,
        )
        try:
            entry = application.state.personal_visit_timeline.create(
                **request.model_dump(exclude={"date"}),
                occurred_on=request.date,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"entry": asdict(entry)}

    @application.get("/api/visit-timeline/entries")
    def list_personal_visit_timeline_entries(
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        kind: Annotated[list[str] | None, Query()] = None,
    ) -> dict:
        lab_patient(patient_id)
        entries = application.state.personal_visit_timeline.list_for_patient(patient_id)
        try:
            selected = filter_visit_timeline_records(
                [asdict(entry) for entry in entries],
                start_date=start_date,
                end_date=end_date,
                record_types=kind,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"entries": selected}

    @application.get("/api/visit-timeline/entries/{record_id}")
    def get_personal_visit_timeline_entry(record_id: str, patient_id: str) -> dict:
        lab_patient(patient_id)
        entry = application.state.personal_visit_timeline.get(record_id, patient_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到该患者的时间线记录")
        return {"entry": asdict(entry)}

    @application.post("/api/visit-pack/print-preview", response_class=HTMLResponse)
    def preview_visit_pack(request: VisitPackPreviewRequest) -> HTMLResponse:
        patient = lab_patient(request.patient_id)
        patient_id = quote(request.patient_id, safe="")
        visits = []
        for entry in application.state.personal_visit_timeline.list_for_patient(
            request.patient_id
        ):
            visit = asdict(entry)
            visit["detail_url"] = (
                f"/api/visit-timeline/entries/{quote(entry.id, safe='')}?patient_id={patient_id}"
            )
            visits.append(visit)

        medications = []
        for entry in application.state.medication_list.list_entries(
            request.patient_id, active_only=True
        ):
            entry["detail_url"] = (
                f"/api/medication-list/entries/{quote(entry['id'], safe='')}?patient_id={patient_id}"
            )
            medications.append(entry)

        question_lists = []
        for question_list in application.state.visit_question_lists.list_for_patient(
            request.patient_id
        ):
            question_list["detail_url"] = (
                f"/api/visit-question-lists/{quote(question_list['id'], safe='')}?patient_id={patient_id}"
            )
            question_lists.append(question_list)

        try:
            pack = build_visit_pack(
                patient["name"],
                visits,
                medications,
                question_lists,
                start_date=request.start_date,
                end_date=request.end_date,
                visit_ids=request.visit_ids,
                medication_ids=request.medication_ids,
                question_ids=request.question_ids,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return HTMLResponse(
            render_visit_pack_html(pack),
            headers={"Content-Disposition": 'inline; filename="visit-pack-print.html"'},
        )

    @application.patch("/api/visit-timeline/entries/{record_id}")
    @application.put("/api/visit-timeline/entries/{record_id}")
    def edit_personal_visit_timeline_entry(
        record_id: str, patient_id: str, request: PersonalTimelineEntryEditRequest
    ) -> dict:
        lab_patient(patient_id)
        changes = request.model_dump(exclude_unset=True)
        validate_personal_timeline_relations(
            patient_id,
            medication_entry_ids=changes.get("medication_entry_ids"),
            visit_question_list_ids=changes.get("visit_question_list_ids"),
        )
        try:
            entry = application.state.personal_visit_timeline.update(
                record_id, patient_id, **changes
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到该患者的时间线记录")
        return {"entry": asdict(entry)}

    @application.delete("/api/visit-timeline/entries/{record_id}", status_code=204)
    def delete_personal_visit_timeline_entry(record_id: str, patient_id: str) -> Response:
        lab_patient(patient_id)
        if not application.state.personal_visit_timeline.delete(record_id, patient_id):
            raise HTTPException(status_code=404, detail="未找到该患者的时间线记录")
        return Response(status_code=204)

    @application.get("/api/visit-timeline/patients")
    def get_visit_timeline_patients() -> dict:
        return {"patients": application.state.medication_patients}

    @application.get("/api/visit-timeline")
    def get_visit_timeline(
        request: Request,
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        kind: Annotated[list[str] | None, Query()] = None,
    ) -> dict:
        records = visit_timeline_records(patient_id, request)
        try:
            selected = filter_visit_timeline_records(
                records,
                start_date=start_date,
                end_date=end_date,
                record_types=kind,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"patient": lab_patient(patient_id), "records": selected}

    @application.get("/api/visit-timeline/print", response_class=HTMLResponse)
    def print_visit_timeline(
        request: Request,
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        record_ids: Annotated[list[str] | None, Query()] = None,
        kind: Annotated[list[str] | None, Query()] = None,
    ) -> HTMLResponse:
        patient = lab_patient(patient_id)
        records = visit_timeline_records(patient_id, request)
        try:
            html = render_visit_timeline_html(
                patient["name"],
                records,
                selected_ids=record_ids,
                start_date=start_date,
                end_date=end_date,
                record_types=kind,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return HTMLResponse(
            html,
            headers={"Content-Disposition": 'inline; filename="visit-timeline-print.html"'},
        )

    @application.get("/api/visit-timeline/personal-history/print", response_class=HTMLResponse)
    def print_personal_visit_history(
        patient_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> HTMLResponse:
        patient = lab_patient(patient_id)
        entries = application.state.personal_visit_timeline.list_for_patient(patient_id)
        medication_ids = {
            entry_id for entry in entries for entry_id in entry.medication_entry_ids
        }
        medications = {
            item["id"]: item
            for item in application.state.medication_list.list_entries(patient_id)
            if item["id"] in medication_ids
        }
        question_list_ids = {
            list_id for entry in entries for list_id in entry.visit_question_list_ids
        }
        question_lists = {
            item["id"]: item
            for item in application.state.visit_question_lists.list_for_patient(patient_id)
            if item["id"] in question_list_ids
        }
        try:
            html = render_personal_history_html(
                patient["name"],
                entries,
                medications=medications,
                question_lists=question_lists,
                start_date=start_date,
                end_date=end_date,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return HTMLResponse(
            html,
            headers={"Content-Disposition": 'inline; filename="personal-visit-history.html"'},
        )

    @application.get(
        "/api/visit-timeline/symptoms/{entry_id}/source",
        response_class=PlainTextResponse,
    )
    def visit_timeline_symptom_source(entry_id: str, patient_id: str) -> PlainTextResponse:
        symptom_patient(patient_id)
        entry = application.state.symptom_diary.get(entry_id, patient_id=patient_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="未找到该患者的症状日记原始记录")
        severity = "未记录" if entry.severity is None else f"{entry.severity}/10（本人自述）"
        duration = "未记录" if entry.duration_minutes is None else f"{entry.duration_minutes} 分钟"
        return PlainTextResponse(
            f"症状日记原始记录（本人自述）\n记录时间：{entry.occurred_at}\n"
            f"症状：{entry.symptom}\n主观影响程度：{severity}\n持续时间：{duration}\n"
            f"补充说明：{entry.notes or '未记录'}",
            headers={"Content-Disposition": 'inline; filename="symptom-source.txt"'},
        )

    return application


app = create_app()
