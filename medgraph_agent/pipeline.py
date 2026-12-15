"""Five-stage transparent MedGraph-Agent orchestration pipeline."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncGenerator
from functools import lru_cache
from pathlib import Path

import httpx

from medgraph_agent.comorbidity import ComorbidityReasoner
from medgraph_agent.emr_guard import EMRQualityGuard
from medgraph_agent.evidence_retriever import EvidenceGuidelineRetriever
from medgraph_agent.kg_reasoner import KnowledgeGraphReasoner
from medgraph_agent.llm_adapter import OpenAICompatibleAdapter
from medgraph_agent.phenotype_extractor import ClinicalPhenotypeExtractor
from medgraph_agent.question_planner import InformationGainQuestionPlanner
from medgraph_agent.schemas import (
    MEDICAL_DISCLAIMER,
    ConsultationRequest,
    ConsultationResponse,
    LLMConfig,
)

DEFAULT_DEMO_CASES_PATH = Path(__file__).resolve().parent / "data" / "demo_cases.json"


@lru_cache(maxsize=1)
def shared_knowledge():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    planner = InformationGainQuestionPlanner(reasoner=reasoner)
    retriever = EvidenceGuidelineRetriever(reasoner=reasoner)
    return extractor, reasoner, planner, retriever


class MedGraphPipeline:
    """Orchestrates Stages 1–5 with deterministic offline mode and optional LLM augmentation."""

    def __init__(
        self,
        extractor: ClinicalPhenotypeExtractor | None = None,
        reasoner: KnowledgeGraphReasoner | None = None,
        planner: InformationGainQuestionPlanner | None = None,
        retriever: EvidenceGuidelineRetriever | None = None,
        guard: EMRQualityGuard | None = None,
    ) -> None:
        self.extractor = extractor or shared_knowledge()[0]
        self.reasoner = reasoner or shared_knowledge()[1]
        self.planner = planner or shared_knowledge()[2]
        self.retriever = retriever or shared_knowledge()[3]
        self.guard = guard or EMRQualityGuard()
        self.comorbidity_reasoner = ComorbidityReasoner(self.reasoner)

    @staticmethod
    def load_demo_cases(path: Path | None = None) -> list[dict]:
        p = path or DEFAULT_DEMO_CASES_PATH
        data = json.loads(p.read_text(encoding="utf-8"))
        return list(data.get("cases", []))

    def run_sync(self, request: ConsultationRequest) -> ConsultationResponse:
        """Runs the zero-dependency deterministic five-stage pipeline synchronously."""
        timings: dict[str, float] = {}

        t0 = time.perf_counter()
        s1 = self.extractor.extract(
            clinical_text=request.clinical_text,
            patient_profile=request.patient_profile,
            followup_answers=request.followup_answers,
        )
        timings["stage1_extraction_ms"] = round((time.perf_counter() - t0) * 1000, 3)

        t0 = time.perf_counter()
        s2 = self.reasoner.reason(s1, top_k=request.top_k_diseases)
        timings["stage2_reasoning_ms"] = round((time.perf_counter() - t0) * 1000, 3)

        t0 = time.perf_counter()
        s3 = self.planner.plan(s1, s2, max_questions=request.max_questions)
        timings["stage3_questions_ms"] = round((time.perf_counter() - t0) * 1000, 3)

        t0 = time.perf_counter()
        if request.year_from is None and request.year_to is None and not request.study_types:
            s4 = self.retriever.retrieve(request.clinical_text, s1, s2)
        else:
            s4 = self.retriever.retrieve(
                request.clinical_text,
                s1,
                s2,
                year_from=request.year_from,
                year_to=request.year_to,
                study_types=request.study_types,
            )
        timings["stage4_evidence_ms"] = round((time.perf_counter() - t0) * 1000, 3)

        t0 = time.perf_counter()
        s5 = self.guard.evaluate(
            clinical_text=request.clinical_text,
            patient_profile=request.patient_profile,
            extraction=s1,
            reasoning=s2,
            questions=s3,
            evidence=s4,
            proposed_plan=request.proposed_plan,
        )
        timings["stage5_emr_guard_ms"] = round((time.perf_counter() - t0) * 1000, 3)
        timings["total_ms"] = round(sum(timings.values()), 3)

        return ConsultationResponse(
            engine_mode="deterministic",
            disclaimer=MEDICAL_DISCLAIMER,
            stage_timings_ms=timings,
            llm_clinical_brief=None,
            stage1_extraction=s1,
            stage2_reasoning=s2,
            stage3_questions=s3,
            stage4_evidence=s4,
            stage5_emr_guard=s5,
            comorbidity_hypotheses=[
                hypothesis.__dict__ for hypothesis in self.comorbidity_reasoner.reason(s1, s2)
            ],
        )

    async def run_async(
        self,
        request: ConsultationRequest,
        llm_transport: httpx.AsyncBaseTransport | None = None,
    ) -> ConsultationResponse:
        """Runs the five-stage pipeline asynchronously with optional OpenAI-compatible LLM augmentation."""
        llm_cfg: LLMConfig | None = request.llm_config
        use_llm = bool(llm_cfg and llm_cfg.enabled and (llm_cfg.api_key or llm_transport is not None))

        if not use_llm:
            return self.run_sync(request)

        assert llm_cfg is not None
        adapter = OpenAICompatibleAdapter(llm_cfg, transport=llm_transport)
        timings: dict[str, float] = {}
        engine_mode = "llm_augmented"

        t0 = time.perf_counter()
        extra_phenotypes = []
        try:
            extra_phenotypes = await adapter.extract_supplemental_phenotypes(
                request.clinical_text, self.extractor
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            engine_mode = "deterministic"

        s1 = self.extractor.extract(
            clinical_text=request.clinical_text,
            patient_profile=request.patient_profile,
            followup_answers=request.followup_answers,
            llm_extra_phenotypes=extra_phenotypes,
        )
        timings["stage1_extraction_ms"] = round((time.perf_counter() - t0) * 1000, 3)

        t0 = time.perf_counter()
        s2 = self.reasoner.reason(s1, top_k=request.top_k_diseases)
        timings["stage2_reasoning_ms"] = round((time.perf_counter() - t0) * 1000, 3)

        t0 = time.perf_counter()
        s3 = self.planner.plan(s1, s2, max_questions=request.max_questions)
        timings["stage3_questions_ms"] = round((time.perf_counter() - t0) * 1000, 3)

        t0 = time.perf_counter()
        if request.year_from is None and request.year_to is None and not request.study_types:
            s4 = self.retriever.retrieve(request.clinical_text, s1, s2)
        else:
            s4 = self.retriever.retrieve(
                request.clinical_text,
                s1,
                s2,
                year_from=request.year_from,
                year_to=request.year_to,
                study_types=request.study_types,
            )
        timings["stage4_evidence_ms"] = round((time.perf_counter() - t0) * 1000, 3)

        t0 = time.perf_counter()
        s5 = self.guard.evaluate(
            clinical_text=request.clinical_text,
            patient_profile=request.patient_profile,
            extraction=s1,
            reasoning=s2,
            questions=s3,
            evidence=s4,
            proposed_plan=request.proposed_plan,
        )
        timings["stage5_emr_guard_ms"] = round((time.perf_counter() - t0) * 1000, 3)

        brief: str | None = None
        if engine_mode == "llm_augmented":
            try:
                brief = await adapter.synthesize_clinical_brief(request.clinical_text, s2, s4, s5)
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                brief = None

        timings["total_ms"] = round(sum(timings.values()), 3)

        return ConsultationResponse(
            engine_mode=engine_mode,  # type: ignore[arg-type]
            disclaimer=MEDICAL_DISCLAIMER,
            stage_timings_ms=timings,
            llm_clinical_brief=brief,
            stage1_extraction=s1,
            stage2_reasoning=s2,
            stage3_questions=s3,
            stage4_evidence=s4,
            stage5_emr_guard=s5,
            comorbidity_hypotheses=[
                hypothesis.__dict__ for hypothesis in self.comorbidity_reasoner.reason(s1, s2)
            ],
        )

    async def stream_stages(
        self,
        request: ConsultationRequest,
        llm_transport: httpx.AsyncBaseTransport | None = None,
    ) -> AsyncGenerator[tuple[str, dict], None]:
        """Yields `(event_name, payload)` pairs sequentially for Server-Sent Events (SSE) transparency."""
        result = await self.run_async(request, llm_transport=llm_transport)

        yield (
            "stage1_extraction",
            {
                "stage": 1,
                "label": "临床表型标准化映射",
                "timing_ms": result.stage_timings_ms.get("stage1_extraction_ms", 0.0),
                "data": result.stage1_extraction.model_dump(),
            },
        )
        yield (
            "stage2_reasoning",
            {
                "stage": 2,
                "label": "图谱特异性评分与贝叶斯排序",
                "timing_ms": result.stage_timings_ms.get("stage2_reasoning_ms", 0.0),
                "data": result.stage2_reasoning.model_dump(),
            },
        )
        yield (
            "stage3_questions",
            {
                "stage": 3,
                "label": "最大信息增益靶向追问生成",
                "timing_ms": result.stage_timings_ms.get("stage3_questions_ms", 0.0),
                "data": result.stage3_questions.model_dump(),
            },
        )
        yield (
            "stage4_evidence",
            {
                "stage": 4,
                "label": "循证指南检索与证据分级",
                "timing_ms": result.stage_timings_ms.get("stage4_evidence_ms", 0.0),
                "data": result.stage4_evidence.model_dump(),
            },
        )
        yield (
            "stage5_emr_guard",
            {
                "stage": 5,
                "label": "反思核验与结构化病历质控",
                "timing_ms": result.stage_timings_ms.get("stage5_emr_guard_ms", 0.0),
                "data": result.stage5_emr_guard.model_dump(),
            },
        )
        yield (
            "complete",
            {
                "engine_mode": result.engine_mode,
                "disclaimer": result.disclaimer,
                "stage_timings_ms": result.stage_timings_ms,
                "llm_clinical_brief": result.llm_clinical_brief,
                "comorbidity_hypotheses": result.comorbidity_hypotheses,
                "result": result.model_dump(),
            },
        )
