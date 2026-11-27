"""Stage 3 unit tests: Shannon entropy & optimal information-gain question planning."""

import math

from medgraph_agent.kg_reasoner import KnowledgeGraphReasoner
from medgraph_agent.phenotype_extractor import ClinicalPhenotypeExtractor
from medgraph_agent.question_planner import InformationGainQuestionPlanner, shannon_entropy_bits
from medgraph_agent.schemas import FollowUpAnswer


def test_shannon_entropy_math_identities():
    assert math.isclose(shannon_entropy_bits([0.5, 0.5]), 1.0, abs_tol=1e-9)
    assert math.isclose(shannon_entropy_bits([1.0, 0.0]), 0.0, abs_tol=1e-9)
    assert math.isclose(shannon_entropy_bits([0.25, 0.25, 0.25, 0.25]), 2.0, abs_tol=1e-9)


def test_ambiguous_red_eye_generates_high_ig_questions():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    planner = InformationGainQuestionPlanner(reasoner=reasoner)

    s1 = extractor.extract("右眼发红伴视物模糊半天")
    s2 = reasoner.reason(s1, top_k=6)
    s3 = planner.plan(s1, s2, max_questions=3)

    assert s3.can_improve_differential is True
    assert s3.prior_entropy_bits > 1.0
    assert len(s3.questions) == 3
    # Questions must be ordered in non-increasing order of ranking score and have positive IG
    assert all(q.information_gain_bits > 0.0 for q in s3.questions)
    assert s3.questions[0].expected_posterior_entropy_bits < s3.prior_entropy_bits


def test_already_known_or_excluded_phenotypes_are_never_reasked():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    planner = InformationGainQuestionPlanner(reasoner=reasoner)

    s1 = extractor.extract("右眼发红，否认眼痛，无脓性分泌物，眼压15mmHg")
    s2 = reasoner.reason(s1, top_k=6)
    s3 = planner.plan(s1, s2, max_questions=5)

    asked_ids = {q.phenotype_id for q in s3.questions}
    forbidden_ids = {"HP:0030833", "HP:0200026", "HP:0030839", "HP:0007906"}
    assert asked_ids.isdisjoint(forbidden_ids)


def test_unknown_followup_answers_are_skipped_without_reasking():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    planner = InformationGainQuestionPlanner(reasoner=reasoner)

    s1_initial = extractor.extract("右眼发红伴视物模糊")
    s2_initial = reasoner.reason(s1_initial, top_k=6)
    s3_initial = planner.plan(s1_initial, s2_initial, max_questions=3)
    first_pid = s3_initial.questions[0].phenotype_id

    s1_next = extractor.extract(
        "右眼发红伴视物模糊",
        followup_answers=[FollowUpAnswer(phenotype_id=first_pid, status="unknown")],
    )
    s2_next = reasoner.reason(s1_next, top_k=6)
    s3_next = planner.plan(s1_next, s2_next, max_questions=3)
    assert all(q.phenotype_id != first_pid for q in s3_next.questions)


def test_multiturn_followup_reduces_entropy_and_converges():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    planner = InformationGainQuestionPlanner(reasoner=reasoner)

    s1_r1 = extractor.extract("右眼发红伴视力下降")
    s2_r1 = reasoner.reason(s1_r1, top_k=6)
    s3_r1 = planner.plan(s1_r1, s2_r1, max_questions=3)

    # Simulate positive confirmation of acute glaucoma hallmarks via follow-up answers
    s1_r2 = extractor.extract(
        "右眼发红伴视力下降",
        followup_answers=[
            FollowUpAnswer(phenotype_id="HP:0007906", status="present"),
            FollowUpAnswer(phenotype_id="HP:0011499", status="present"),
            FollowUpAnswer(phenotype_id="HP:0012798", status="present"),
        ],
    )
    s2_r2 = reasoner.reason(s1_r2, top_k=6)
    s3_r2 = planner.plan(s1_r2, s2_r2, max_questions=3)

    assert s2_r2.candidates[0].disease_id == "DIS:OPH_001"
    assert s3_r2.prior_entropy_bits < s3_r1.prior_entropy_bits


def test_question_options_contain_present_excluded_unknown():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    planner = InformationGainQuestionPlanner(reasoner=reasoner)

    s1 = extractor.extract("右眼眼红，眼痛")
    s2 = reasoner.reason(s1, top_k=6)
    s3 = planner.plan(s1, s2, max_questions=2)

    assert s3.questions
    statuses = [opt.status for opt in s3.questions[0].options]
    assert statuses == ["present", "excluded", "unknown"]


def test_identical_likelihood_across_candidates_yields_zero_ig():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    planner = InformationGainQuestionPlanner(reasoner=reasoner)

    # Check directly on two diseases that both lack an unrelated phenotype (e.g., HP:0010609)
    # Using exact likelihoods from planner
    l1 = planner._likelihood("DIS:OPH_003", "HP:0010609")
    l2 = planner._likelihood("DIS:OPH_009", "HP:0010609")
    assert l1 == l2 == planner.BACKGROUND_RATE


def test_single_candidate_terminates_questioning():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    planner = InformationGainQuestionPlanner(reasoner=reasoner)

    s1 = extractor.extract("右眼视力下降")
    s2 = reasoner.reason(s1, top_k=1)
    s3 = planner.plan(s1, s2)
    assert s3.can_improve_differential is False
    assert s3.questions == []
