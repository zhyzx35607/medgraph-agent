"""Deterministic regression coverage for offline evidence search filters."""

import asyncio
import json
from collections import Counter
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from pydantic import ValidationError

from medgraph_agent import cli
from medgraph_agent.evidence_brief import render_evidence_brief
from medgraph_agent.evidence_retriever import (
    DEFAULT_GUIDELINES_PATH,
    EVIDENCE_LEVEL_MULTIPLIER,
    EvidenceGuidelineRetriever,
    tokenize_clinical_text,
)
from medgraph_agent.knowledge import DIRECTORY, SPECIALTIES
from medgraph_agent.pipeline import MedGraphPipeline
from medgraph_agent.schemas import (
    ConsultationRequest,
    ConsultationResponse,
    LLMConfig,
    Stage1ExtractionResult,
    Stage2ReasoningResult,
    Stage4EvidenceResult,
)

QUERY = "catalog search"
CLINICAL_TEXT = "右眼突发剧痛，虹视，角膜水肿，瞳孔散大固定，眼压52mmHg"
ZERO_SUMMARY = {"Level I": 0, "Level II": 0, "Level III": 0, "Level IV": 0}


def _catalog_row(guideline_id: str, year: int, evidence_level: str, **metadata: object) -> dict:
    return {
        "id": guideline_id,
        "title": QUERY,
        "source": "Synthetic catalog fixture",
        "year": year,
        "evidence_level": evidence_level,
        "grade": "Test grade",
        "disease_ids": ["DIS:OPH_001"],
        "key_points": "Synthetic catalog search key points",
        "differential_pearls": "Synthetic catalog search comparison",
        **metadata,
    }


def _catalog_retriever(tmp_path: Path, rows: list[dict]) -> EvidenceGuidelineRetriever:
    catalog_path = tmp_path / "guidelines.json"
    catalog_path.write_text(json.dumps({"guidelines": rows}), encoding="utf-8")
    return EvidenceGuidelineRetriever(guidelines_path=catalog_path)


@pytest.fixture
def catalog_retriever(tmp_path: Path) -> EvidenceGuidelineRetriever:
    return _catalog_retriever(
        tmp_path,
        [
            _catalog_row("GL-A", 2019, "Level I", study_type="guideline"),
            _catalog_row("GL-B", 2020, "Level II", study_type="RCT"),
            _catalog_row("GL-C", 2022, "Level III", study_type="systematic review"),
            _catalog_row("GL-D", 2023, "Level IV", study_type="randomized controlled trial"),
            _catalog_row("GL-E", 2024, "Level II", study_type="systematic review"),
            _catalog_row("GL-F", 2025, "Level I", study_type="guideline"),
            _catalog_row("GL-G", 2024, "Level III", study_type="Cohort"),
            _catalog_row("GL-H", 2021, "Level III"),
        ],
    )


def _retrieve(retriever: EvidenceGuidelineRetriever, **filters: object) -> Stage4EvidenceResult:
    return retriever.retrieve(
        QUERY,
        Stage1ExtractionResult(),
        Stage2ReasoningResult(),
        **{"top_n": 50, **filters},
    )


def _run_pipeline(
    pipeline: MedGraphPipeline, request: ConsultationRequest, pipeline_mode: str
) -> ConsultationResponse:
    if pipeline_mode == "sync":
        return pipeline.run_sync(request)
    if pipeline_mode == "async":
        return asyncio.run(pipeline.run_async(request))

    llm_requests: list[httpx.Request] = []

    def handler(http_request: httpx.Request) -> httpx.Response:
        llm_requests.append(http_request)
        content = json.dumps({"phenotypes": []}) if len(llm_requests) == 1 else "Synthetic brief"
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    llm_request = request.model_copy(
        update={
            "llm_config": LLMConfig(
                enabled=True,
                base_url="https://mock.llm.local/v1",
                model="test-model",
            )
        }
    )
    response = asyncio.run(pipeline.run_async(llm_request, llm_transport=httpx.MockTransport(handler)))
    assert len(llm_requests) == 2
    assert response.engine_mode == "llm_augmented"
    return response


def test_unfiltered_ranking_and_scores_remain_unchanged(catalog_retriever):
    result = _retrieve(catalog_retriever)
    explicit_defaults = _retrieve(catalog_retriever, year_from=None, year_to=None, study_types=[])

    assert result == explicit_defaults
    assert [card.guideline_id for card in result.evidence_cards] == [
        "GL-A",
        "GL-F",
        "GL-B",
        "GL-E",
        "GL-C",
        "GL-G",
        "GL-H",
        "GL-D",
    ]
    for card in result.evidence_cards:
        entry_index = next(
            index
            for index, entry in enumerate(catalog_retriever.guidelines)
            if entry.id == card.guideline_id
        )
        bm25_score = catalog_retriever._bm25(list(tokenize_clinical_text(QUERY)), entry_index)
        assert card.bm25_score == round(bm25_score, 4)
        assert card.entity_boost == 0
        assert card.total_score == round(bm25_score * EVIDENCE_LEVEL_MULTIPLIER[card.evidence_level], 4)


@pytest.mark.parametrize(
    ("year_from", "year_to", "expected_ids"),
    [
        (2020, 2024, {"GL-B", "GL-C", "GL-D", "GL-E", "GL-G", "GL-H"}),
        (2024, 2024, {"GL-E", "GL-G"}),
        (2023, None, {"GL-D", "GL-E", "GL-F", "GL-G"}),
        (None, 2022, {"GL-A", "GL-B", "GL-C", "GL-H"}),
    ],
)
def test_year_filters_are_inclusive_and_support_one_sided_ranges(
    catalog_retriever, year_from, year_to, expected_ids
):
    result = _retrieve(catalog_retriever, year_from=year_from, year_to=year_to)

    assert {card.guideline_id for card in result.evidence_cards} == expected_ids


@pytest.mark.parametrize(
    ("study_type", "expected_ids"),
    [
        (" rCt ", {"GL-B", "GL-D"}),
        ("randomised controlled trial", {"GL-B", "GL-D"}),
        ("randomized_controlled_trial", {"GL-B", "GL-D"}),
        ("随机对照研究", {"GL-B", "GL-D"}),
        ("SYSTEMATIC-REVIEW", {"GL-C", "GL-E"}),
        ("系统综述", {"GL-C", "GL-E"}),
        ("cohort", {"GL-G"}),
        ("临床实践指南", {"GL-A", "GL-F"}),
    ],
)
def test_study_type_matching_uses_catalog_values_and_aliases(catalog_retriever, study_type, expected_ids):
    result = _retrieve(catalog_retriever, study_types=[study_type])

    assert {card.guideline_id for card in result.evidence_cards} == expected_ids


def test_multiple_study_types_are_or_and_year_and_type_filters_are_and(catalog_retriever):
    types_only = _retrieve(catalog_retriever, study_types=["RCT", "systematic review"])
    combined = _retrieve(
        catalog_retriever, year_from=2023, year_to=2024, study_types=["RCT", "systematic review"]
    )

    assert [card.guideline_id for card in types_only.evidence_cards] == ["GL-B", "GL-E", "GL-C", "GL-D"]
    assert [card.guideline_id for card in combined.evidence_cards] == ["GL-E", "GL-D"]
    assert combined.evidence_summary == {"Level I": 0, "Level II": 1, "Level III": 0, "Level IV": 1}


def test_filters_are_applied_before_top_n_without_changing_remaining_scores(catalog_retriever):
    unfiltered = _retrieve(catalog_retriever)
    filtered = _retrieve(
        catalog_retriever,
        top_n=2,
        year_from=2023,
        year_to=2024,
        study_types=["RCT", "systematic review"],
    )

    assert [card.guideline_id for card in unfiltered.evidence_cards[:2]] == ["GL-A", "GL-F"]
    expected_cards = [card for card in unfiltered.evidence_cards if card.guideline_id in {"GL-D", "GL-E"}]
    assert filtered.evidence_cards == expected_cards
    counts = Counter(card.evidence_level for card in filtered.evidence_cards)
    assert filtered.evidence_summary == {level: counts[level] for level in ZERO_SUMMARY}


@pytest.mark.parametrize(
    "filters",
    [
        {"year_from": 1800, "year_to": 1900},
        {"year_from": 9999},
        {"year_to": 1900},
        {"study_types": ["nonexistent study type"]},
        {"year_from": 2024, "year_to": 2024, "study_types": ["RCT"]},
    ],
)
def test_valid_nonmatching_filters_return_empty_cards_and_zero_counts(catalog_retriever, filters):
    result = _retrieve(catalog_retriever, **filters)

    assert result.evidence_cards == []
    assert result.evidence_summary == ZERO_SUMMARY


def test_retriever_rejects_an_inverted_year_range(catalog_retriever):
    with pytest.raises(ValueError, match="year_from.*year_to"):
        _retrieve(catalog_retriever, year_from=2025, year_to=2024)


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"study_type": None},
        {"study_type": " "},
        {"study_type": 123},
        {"study_type": []},
        {"study_type": ["guideline"]},
    ],
)
def test_missing_or_invalid_catalog_type_is_not_inferred_to_be_guideline(tmp_path, metadata):
    retriever = _catalog_retriever(tmp_path, [_catalog_row("GL-MISSING", 2024, "Level I", **metadata)])

    result = _retrieve(retriever)

    assert len(result.evidence_cards) == 1
    assert result.evidence_cards[0].study_type == "未提供"
    assert _retrieve(retriever, study_types=["guideline"]).evidence_cards == []
    assert _retrieve(retriever, study_types=["未提供"]).evidence_cards == []
    assert "- 研究类型：未提供" in render_evidence_brief(result)


@pytest.mark.parametrize(
    "catalog_path",
    [DEFAULT_GUIDELINES_PATH, *(DIRECTORY / f"{specialty}.json" for specialty in SPECIALTIES)],
    ids=lambda catalog_path: catalog_path.stem,
)
def test_all_bundled_catalogs_preserve_declared_or_missing_study_types(catalog_path):
    rows = json.loads(catalog_path.read_text(encoding="utf-8"))["guidelines"]
    missing_rows = [row for row in rows if not row.get("study_type")]
    missing_ids = {row["id"] for row in missing_rows}
    expected_types = {row["id"]: row.get("study_type") or "未提供" for row in rows}
    retriever = EvidenceGuidelineRetriever(guidelines_path=catalog_path)
    query = " ".join(row["title"] for row in rows)

    unfiltered = retriever.retrieve(
        query, Stage1ExtractionResult(), Stage2ReasoningResult(), top_n=len(rows)
    )
    filtered = retriever.retrieve(
        query, Stage1ExtractionResult(), Stage2ReasoningResult(), top_n=len(rows), study_types=["guideline"]
    )

    assert {card.guideline_id: card.study_type for card in unfiltered.evidence_cards} == expected_types
    assert missing_ids.isdisjoint(card.guideline_id for card in filtered.evidence_cards)


def test_request_filter_defaults_and_type_normalization():
    default_request = ConsultationRequest(clinical_text=CLINICAL_TEXT)
    normalized = ConsultationRequest(
        clinical_text=CLINICAL_TEXT, year_from=2024, year_to=2024, study_types=[" RCT ", "rct", " Cohort "]
    )

    assert default_request.year_from is None
    assert default_request.year_to is None
    assert default_request.study_types == []
    assert normalized.study_types == ["RCT", "Cohort"]


@pytest.mark.parametrize(
    "filters",
    [
        {"year_from": 2025, "year_to": 2024},
        {"study_types": [""]},
        {"study_types": ["RCT", "   "]},
        {"study_types": [123]},
    ],
)
def test_request_rejects_invalid_filters(filters):
    with pytest.raises(ValidationError):
        ConsultationRequest(clinical_text=CLINICAL_TEXT, **filters)


@pytest.mark.parametrize("pipeline_mode", ["sync", "async", "llm_async"])
def test_pipeline_forwards_filters_on_all_execution_paths(catalog_retriever, monkeypatch, pipeline_mode):
    retrieve_spy = Mock(wraps=catalog_retriever.retrieve)
    monkeypatch.setattr(catalog_retriever, "retrieve", retrieve_spy)
    pipeline = MedGraphPipeline(retriever=catalog_retriever)
    request = ConsultationRequest(
        clinical_text=CLINICAL_TEXT,
        year_from=2023,
        year_to=2024,
        study_types=["RCT", "systematic review"],
    )

    response = _run_pipeline(pipeline, request, pipeline_mode)

    assert retrieve_spy.call_count == 1
    assert retrieve_spy.call_args.kwargs == {
        "year_from": 2023,
        "year_to": 2024,
        "study_types": ["RCT", "systematic review"],
    }
    assert [card.guideline_id for card in response.stage4_evidence.evidence_cards] == ["GL-E", "GL-D"]


@pytest.mark.parametrize("pipeline_mode", ["sync", "async", "llm_async"])
def test_unfiltered_pipeline_preserves_legacy_retriever_signature(pipeline_mode):
    def legacy_retrieve(clinical_text, extraction, reasoning):
        return Stage4EvidenceResult(evidence_summary=ZERO_SUMMARY)

    retriever = Mock(spec=["retrieve"])
    retriever.retrieve.side_effect = legacy_retrieve
    pipeline = MedGraphPipeline(retriever=retriever)

    response = _run_pipeline(pipeline, ConsultationRequest(clinical_text=CLINICAL_TEXT), pipeline_mode)

    retriever.retrieve.assert_called_once()
    assert len(retriever.retrieve.call_args.args) == 3
    assert retriever.retrieve.call_args.kwargs == {}
    assert response.stage4_evidence == Stage4EvidenceResult(evidence_summary=ZERO_SUMMARY)


@pytest.mark.parametrize(
    ("year_from", "year_to", "expected_label"),
    [
        (2023, 2024, "2023–2024（含起止年份）"),
        (2023, None, "2023 年及以后"),
        (None, 2024, "2024 年及以前"),
    ],
)
def test_brief_records_filter_bounds_even_for_empty_results(year_from, year_to, expected_label):
    rendered = render_evidence_brief(
        Stage4EvidenceResult(),
        year_from=year_from,
        year_to=year_to,
        study_types=["RCT", "systematic review"],
    )

    assert "## 筛选条件" in rendered
    assert f"- 发表年份：{expected_label}" in rendered
    assert "- 研究类型：RCT、systematic review" in rendered
    assert "未检索到可核对的指南证据（Stage 4 返回 0 条证据卡）" in rendered


def test_cli_repeatable_study_types_export_only_matching_traceable_cards(
    catalog_retriever, monkeypatch, tmp_path
):
    pipeline = MedGraphPipeline(retriever=catalog_retriever)
    monkeypatch.setattr(cli, "MedGraphPipeline", lambda: pipeline)
    output = tmp_path / "filtered-evidence.md"

    exit_code = cli.main(
        [
            "evidence-brief",
            "--query",
            CLINICAL_TEXT,
            "--year-from",
            "2023",
            "--year-to",
            "2024",
            "--study-type",
            "RCT",
            "--study-type",
            "systematic review",
            "--output",
            str(output),
        ]
    )

    assert exit_code == 0
    rendered = output.read_text(encoding="utf-8")
    assert CLINICAL_TEXT in rendered
    assert "- 发表年份：2023–2024（含起止年份）" in rendered
    assert "- 研究类型：RCT、systematic review" in rendered
    assert "证据标识：GL-E" in rendered
    assert "证据标识：GL-D" in rendered
    for excluded_id in ["GL-A", "GL-B", "GL-C", "GL-F", "GL-G", "GL-H"]:
        assert f"证据标识：{excluded_id}" not in rendered
    for field in [
        "- 来源：Synthetic catalog fixture",
        "- 年份：2023",
        "- 年份：2024",
        "- 研究类型：randomized controlled trial",
        "- 研究类型：systematic review",
        "- 证据级别：Level II",
        "- 证据级别：Level IV",
        "- Grade：Test grade",
    ]:
        assert field in rendered


def test_cli_nonmatching_filter_prints_explicit_empty_state(capsys):
    exit_code = cli.main(
        ["evidence-brief", "--query", CLINICAL_TEXT, "--study-type", "nonexistent study type"]
    )

    assert exit_code == 0
    rendered = capsys.readouterr().out
    assert "- 研究类型：nonexistent study type" in rendered
    assert "未检索到可核对的指南证据（Stage 4 返回 0 条证据卡）" in rendered
    assert "### [" not in rendered


@pytest.mark.parametrize(
    "arguments",
    [["--year-from", "2025", "--year-to", "2024"], ["--study-type", " "]],
)
def test_cli_invalid_filters_fail_without_creating_export(tmp_path, capsys, arguments):
    output = tmp_path / "invalid-evidence.md"

    exit_code = cli.main(["evidence-brief", "--query", CLINICAL_TEXT, "--output", str(output), *arguments])

    assert exit_code == 2
    assert "medgraph evidence-brief:" in capsys.readouterr().err
    assert not output.exists()
