from types import SimpleNamespace

import pytest

from medgraph_agent.calibration import apply_temperature
from medgraph_agent.phenotype_extractor import ClinicalPhenotypeExtractor
from medgraph_agent.question_planner import InformationGainQuestionPlanner
from medgraph_agent.schemas import Stage1ExtractionResult


@pytest.mark.parametrize(
    ("text", "expected_present", "expected_excluded"),
    [
        ("眼红不伴有畏光", "眼红", "畏光"),
        ("眼红不伴随畏光", "眼红", "畏光"),
        ("Denies eye pain. Photophobia.", "Photophobia", "eye pain"),
    ],
)
def test_negation_scope_stays_within_its_clause(text, expected_present, expected_excluded):
    result = ClinicalPhenotypeExtractor().extract(text)
    assert expected_present in {finding.matched_span for finding in result.present_phenotypes}
    assert expected_excluded in {finding.matched_span for finding in result.excluded_phenotypes}


def test_multidigit_duration_does_not_trigger_single_digit_onset():
    assert ClinicalPhenotypeExtractor.detect_onset("眼痛14小时") == ("unspecified", "14小时")


def test_distinct_questions_with_equal_likelihood_can_both_contribute():
    entries = {
        pid: SimpleNamespace(category="symptom", name_zh=pid, is_red_flag_signal=False, question_prompt="")
        for pid in ("first", "second")
    }
    diseases = {
        "high": SimpleNamespace(phenotypes={pid: SimpleNamespace(weight=0.9) for pid in entries}),
        "low": SimpleNamespace(phenotypes={pid: SimpleNamespace(weight=0.1) for pid in entries}),
    }
    planner = InformationGainQuestionPlanner(SimpleNamespace(
        extractor=SimpleNamespace(entries=entries), diseases=diseases,
    ))
    candidates = [
        SimpleNamespace(disease_id=did, name_zh=did, posterior_probability=0.5, is_red_flag=False)
        for did in diseases
    ]
    result = planner.plan(Stage1ExtractionResult(), SimpleNamespace(candidates=candidates), max_questions=2)
    assert len(result.questions) == 2
    assert all(
        question.two_step_cost_weighted_information_gain > question.cost_weighted_information_gain
        for question in result.questions
    )


def test_temperature_scaling_remains_stable_at_tiny_positive_temperatures():
    assert apply_temperature([[0.4, 0.6]], 1e-320) == [[0.0, 1.0]]
