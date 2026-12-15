"""Pydantic v2 data contracts for the five-stage MedGraph-Agent pipeline."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

MEDICAL_DISCLAIMER = (
    "免责声明：本框架为医疗 AI 工程架构与算法研究演示系统，内置公开教科书级合成表型知识图谱样例，"
    "所有推理分数、追问建议与质控提示仅供科研与软件工程参考，不构成真实临床诊断或处方建议。"
)

PhenotypePolarity = Literal["present", "excluded"]
Laterality = Literal["right", "left", "bilateral", "unspecified"]
OnsetModifier = Literal["hyperacute", "acute", "subacute", "chronic", "unspecified"]
SexType = Literal["male", "female", "unknown"]


class PatientProfile(BaseModel):
    """Structured demographic and clinical history profile."""

    age: int | None = Field(default=None, ge=0, le=130)
    sex: SexType = "unknown"
    pregnant: bool = False
    allergies: list[str] = Field(default_factory=list)
    past_history: list[str] = Field(default_factory=list)
    current_medications: list[str] = Field(default_factory=list)


class FollowUpAnswer(BaseModel):
    """Structured clinician/patient response to a targeted differential question."""

    phenotype_id: str
    status: Literal["present", "excluded", "unknown"]
    note: str = ""


class LLMConfig(BaseModel):
    """Optional OpenAI-compatible LLM enhancement configuration."""

    enabled: bool = False
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "gpt-4o-mini"
    timeout_seconds: float = Field(default=15.0, gt=0.5, le=120.0)


class ExtractedPhenotype(BaseModel):
    """Standardized clinical phenotype node produced by Stage 1."""

    id: str
    name_zh: str
    name_en: str
    category: str
    polarity: PhenotypePolarity
    laterality: Laterality = "unspecified"
    onset: OnsetModifier = "unspecified"
    duration_text: str = ""
    matched_span: str = ""
    match_method: Literal[
        "exact", "synonym", "numeric_rule", "implied_negation", "profile_history", "followup_answer", "llm_augmented"
    ] = "exact"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    is_red_flag_signal: bool = False


class Stage1ExtractionResult(BaseModel):
    """Output of Stage 1 Clinical Phenotype Standardizer."""

    dominant_laterality: Laterality = "unspecified"
    dominant_onset: OnsetModifier = "unspecified"
    duration_summary: str = ""
    present_phenotypes: list[ExtractedPhenotype] = Field(default_factory=list)
    excluded_phenotypes: list[ExtractedPhenotype] = Field(default_factory=list)
    unknown_phenotype_ids: list[str] = Field(default_factory=list)


class ScoreContribution(BaseModel):
    """Explainable factor contribution for a candidate disease."""

    phenotype_id: str
    phenotype_name: str
    polarity: PhenotypePolarity
    ic_weight: float
    edge_weight: float
    delta_score: float
    explanation: str


class DiseaseCandidate(BaseModel):
    """Ranked candidate disease with transparent IC & Bayesian score breakdown."""

    rank: int
    disease_id: str
    name_zh: str
    name_en: str
    icd10: str
    specialty: str
    urgency_level: Literal["emergency", "urgent", "routine"]
    is_red_flag: bool
    red_flag_reason: str = ""
    prior_score: float
    positive_score: float
    coverage_bonus: float
    exclusion_penalty: float
    total_score: float
    posterior_probability: float
    matched_present_ids: list[str] = Field(default_factory=list)
    matched_excluded_ids: list[str] = Field(default_factory=list)
    missing_core_ids: list[str] = Field(default_factory=list)
    contributions: list[ScoreContribution] = Field(default_factory=list)
    recommended_workup: list[str] = Field(default_factory=list)
    contraindicated_drug_classes: list[str] = Field(default_factory=list)


class RedFlagAlert(BaseModel):
    """Critical clinical red-flag alert triggered during graph reasoning."""

    alert_id: str
    severity: Literal["critical", "high"]
    disease_id: str
    disease_name: str
    posterior_probability: float
    trigger_phenotypes: list[str] = Field(default_factory=list)
    reason: str
    immediate_actions: list[str] = Field(default_factory=list)


class Stage2ReasoningResult(BaseModel):
    """Output of Stage 2 Knowledge-Graph Specificity & Bayesian Reasoner."""

    candidates: list[DiseaseCandidate] = Field(default_factory=list)
    red_flag_alerts: list[RedFlagAlert] = Field(default_factory=list)
    unmodeled_other_probability: float = 0.0


class QuestionOption(BaseModel):
    """Interactive choice option for a follow-up question."""

    label: str
    status: Literal["present", "excluded", "unknown"]
    impact_hint: str


class DifferentialQuestion(BaseModel):
    """Targeted differential follow-up question ranked by Shannon Information Gain."""

    question_id: str
    phenotype_id: str
    phenotype_name: str
    question_text: str
    information_gain_bits: float
    test_cost: float = 1.0
    cost_weighted_information_gain: float = 0.0
    two_step_cost_weighted_information_gain: float = 0.0
    discriminative_power: float
    expected_posterior_entropy_bits: float
    positive_likelihood_leader: str
    negative_likelihood_leader: str
    target_diseases: list[str] = Field(default_factory=list)
    rationale: str
    options: list[QuestionOption] = Field(default_factory=list)


class Stage3QuestionResult(BaseModel):
    """Output of Stage 3 Maximum Information-Gain Question Planner."""

    prior_entropy_bits: float
    cost_weighted_ig: bool = True
    can_improve_differential: bool
    competing_diseases: list[str] = Field(default_factory=list)
    questions: list[DifferentialQuestion] = Field(default_factory=list)


class EvidenceCard(BaseModel):
    """Retrieved clinical practice guideline card with evidence grading."""

    guideline_id: str
    title: str
    source: str
    year: int
    authors: list[str] = Field(default_factory=list)
    journal: str | None = None
    doi: str | None = None
    source_url: str | None = None
    evidence_level: Literal["Level I", "Level II", "Level III", "Level IV"]
    grade: str
    bm25_score: float
    entity_boost: float
    total_score: float
    matched_diseases: list[str] = Field(default_factory=list)
    matched_phenotypes: list[str] = Field(default_factory=list)
    key_points: str
    differential_pearls: str
    study_type: str = "未提供"


class Stage4EvidenceResult(BaseModel):
    """Output of Stage 4 Evidence-Based Guideline Retriever."""

    evidence_cards: list[EvidenceCard] = Field(default_factory=list)
    evidence_summary: dict[str, int] = Field(default_factory=dict)


class QualityIssue(BaseModel):
    """Deterministic clinical or logical conflict detected in Stage 5."""

    rule_id: str
    severity: Literal["blocker", "warning", "info"]
    category: Literal[
        "laterality_conflict",
        "allergy_cross_reactivity",
        "disease_drug_contraindication",
        "comorbidity_contraindication",
        "demographic_contraindication",
        "red_flag_omission",
        "ddi",
    ]
    title: str
    detail: str
    recommendation: str


class StructuredEMR(BaseModel):
    """Standardized outpatient electronic medical record draft."""

    chief_complaint: str
    present_illness: str
    past_and_allergy_history: str
    positive_phenotypes_summary: str
    negative_phenotypes_summary: str
    preliminary_diagnosis: list[str] = Field(default_factory=list)
    differential_diagnosis: list[str] = Field(default_factory=list)
    recommended_workup: list[str] = Field(default_factory=list)
    treatment_and_disposition: list[str] = Field(default_factory=list)


class Stage5GuardResult(BaseModel):
    """Output of Stage 5 Self-Reflection & Structured EMR Conflict Guard."""

    passed: bool
    quality_score: int = Field(ge=0, le=100)
    blocker_count: int = 0
    warning_count: int = 0
    issues: list[QualityIssue] = Field(default_factory=list)
    reflection_notes: list[str] = Field(default_factory=list)
    structured_emr: StructuredEMR


class ConsultationRequest(BaseModel):
    """End-to-end input payload for MedGraph-Agent consultation reasoning."""

    clinical_text: str = Field(..., min_length=1, description="Chief complaint, history, and exam findings")
    patient_profile: PatientProfile = Field(default_factory=PatientProfile)
    followup_answers: list[FollowUpAnswer] = Field(default_factory=list)
    proposed_plan: list[str] = Field(default_factory=list)
    top_k_diseases: int = Field(default=6, ge=2, le=15)
    max_questions: int = Field(default=3, ge=1, le=5)
    year_from: int | None = None
    year_to: int | None = None
    study_types: list[str] = Field(default_factory=list)
    llm_config: LLMConfig | None = None

    @field_validator("study_types")
    @classmethod
    def normalize_study_types(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for value in values:
            cleaned = value.strip()
            if not cleaned:
                raise ValueError("study_types 不得包含空字符串")
            key = cleaned.casefold()
            if key not in seen:
                normalized.append(cleaned)
                seen.add(key)
        return normalized

    @model_validator(mode="after")
    def validate_year_range(self) -> ConsultationRequest:
        if self.year_from is not None and self.year_to is not None and self.year_from > self.year_to:
            raise ValueError("year_from 不能大于 year_to")
        return self


class ConsultationResponse(BaseModel):
    """Complete five-stage transparent consultation reasoning output."""

    engine_mode: Literal["deterministic", "llm_augmented"] = "deterministic"
    disclaimer: str = MEDICAL_DISCLAIMER
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)
    llm_clinical_brief: str | None = None
    comorbidity_hypotheses: list[dict] = Field(default_factory=list)
    stage1_extraction: Stage1ExtractionResult
    stage2_reasoning: Stage2ReasoningResult
    stage3_questions: Stage3QuestionResult
    stage4_evidence: Stage4EvidenceResult
    stage5_emr_guard: Stage5GuardResult
