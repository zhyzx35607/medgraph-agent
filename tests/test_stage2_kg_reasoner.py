"""Stage 2 unit tests: IC-weighted specificity, Bayesian ranking, rule-out penalty & red flags."""

import math

from medgraph_agent.kg_reasoner import KnowledgeGraphReasoner
from medgraph_agent.phenotype_extractor import ClinicalPhenotypeExtractor
from medgraph_agent.schemas import PatientProfile


def test_builtin_knowledge_graph_coverage():
    reasoner = KnowledgeGraphReasoner()
    assert len(reasoner.diseases) >= 120
    ophthalmic = [d for d in reasoner.diseases.values() if d.specialty.startswith("眼科")]
    systemic = [d for d in reasoner.diseases.values() if d.specialty.startswith("内科")]
    assert len(ophthalmic) >= 32
    assert len(systemic) >= 6
    assert len(reasoner.extractor.entries) >= 45


def test_ic_specificity_monotonicity():
    reasoner = KnowledgeGraphReasoner()
    # Cherry red spot (HP:0012795) is unique to CRAO, whereas Reduced visual acuity (HP:0007663) spans many diseases
    ic_cherry = reasoner.get_ic("HP:0012795")
    ic_vision = reasoner.get_ic("HP:0007663")
    assert ic_cherry > ic_vision
    assert ic_vision > 0.0


def test_adding_positive_phenotype_monotonically_increases_disease_score():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)

    s1_a = extractor.extract("右眼眼痛，视力下降")
    s1_b = extractor.extract("右眼眼痛，视力下降，虹视，瞳孔散大固定，眼压50mmHg")

    aacg = reasoner.diseases["DIS:OPH_001"]
    score_a = reasoner.score_disease(
        aacg, {p.id for p in s1_a.present_phenotypes}, {p.id for p in s1_a.excluded_phenotypes}
    )[4]
    score_b = reasoner.score_disease(
        aacg, {p.id for p in s1_b.present_phenotypes}, {p.id for p in s1_b.excluded_phenotypes}
    )[4]
    assert score_b > score_a


def test_rule_out_penalty_reduces_glaucoma_when_normal_iop_and_no_pain():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)

    s1_pos = extractor.extract("右眼眼红，视力下降，高眼压")
    s1_excl = extractor.extract("右眼眼红，视力下降，否认眼痛，眼压14mmHg")

    aacg = reasoner.diseases["DIS:OPH_001"]
    res_pos = reasoner.score_disease(
        aacg, {p.id for p in s1_pos.present_phenotypes}, {p.id for p in s1_pos.excluded_phenotypes}
    )
    res_excl = reasoner.score_disease(
        aacg, {p.id for p in s1_excl.present_phenotypes}, {p.id for p in s1_excl.excluded_phenotypes}
    )
    # Exclusion penalty should be > 0 when core features are explicitly excluded
    assert res_excl[3] > 0.0
    assert res_excl[4] < res_pos[4]


def test_acute_angle_closure_glaucoma_ranking_and_red_flag():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    s1 = extractor.extract(
        "右眼突发剧烈眼痛3小时，虹视，视力下降，同侧头痛伴恶心呕吐，角膜水肿，瞳孔散大固定，眼压52mmHg"
    )
    s2 = reasoner.reason(s1)

    assert s2.candidates[0].disease_id == "DIS:OPH_001"
    assert s2.candidates[0].posterior_probability > 0.50
    assert any(rf.disease_id == "DIS:OPH_001" and rf.severity == "critical" for rf in s2.red_flag_alerts)


def test_crao_stroke_ranking_and_red_flag():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    profile = PatientProfile(age=72, sex="male", past_history=["心房颤动", "高血压"])
    s1 = extractor.extract(
        "左眼突发无痛性视力丧失1小时，RAPD阳性，眼底黄斑樱桃红斑，否认眼痛",
        patient_profile=profile,
    )
    s2 = reasoner.reason(s1)

    assert s2.candidates[0].disease_id == "DIS:OPH_003"
    assert any(rf.disease_id == "DIS:OPH_003" and rf.severity == "critical" for rf in s2.red_flag_alerts)


def test_anterior_uveitis_disambiguated_from_acute_glaucoma():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    profile = PatientProfile(age=29, sex="male", past_history=["强直性脊柱炎"])
    s1 = extractor.extract(
        "左眼眼痛、畏光、流泪，睫状充血，前房房水闪辉，瞳孔缩小，眼压14mmHg，否认虹视",
        patient_profile=profile,
    )
    s2 = reasoner.reason(s1)

    assert s2.candidates[0].disease_id == "DIS:OPH_006"
    # AACG should be penalized below anterior uveitis
    aacg_cands = [c for c in s2.candidates if c.disease_id == "DIS:OPH_001"]
    if aacg_cands:
        assert aacg_cands[0].posterior_probability < s2.candidates[0].posterior_probability


def test_retinal_detachment_vs_simple_pvd():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)

    s1_rrd = extractor.extract("右眼高度近视，眼前黑影飘动伴闪光感，今晨出现幕样视野遮挡，视网膜裂孔")
    s2_rrd = reasoner.reason(s1_rrd)
    assert s2_rrd.candidates[0].disease_id == "DIS:OPH_005"

    s1_pvd = extractor.extract("右眼眼前黑影飘动，偶发闪光感，否认幕样视野遮挡")
    s2_pvd = reasoner.reason(s1_pvd)
    assert s2_pvd.candidates[0].disease_id == "DIS:OPH_018"


def test_calibrated_probabilities_sum_bounded():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    s1 = extractor.extract("右眼眼红，视物模糊")
    s2 = reasoner.reason(s1, top_k=24)

    total_prob = sum(c.posterior_probability for c in s2.candidates) + s2.unmodeled_other_probability
    assert math.isclose(total_prob, 1.0, abs_tol=0.02)
    assert 0.0 < s2.unmodeled_other_probability < 1.0


def test_empty_input_gracefully_returns_priors_without_crash():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    s1 = extractor.extract("无明显异常")
    s2 = reasoner.reason(s1, top_k=5)
    assert len(s2.candidates) == 5
    assert s2.red_flag_alerts == []


def test_score_contributions_are_internally_consistent():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    s1 = extractor.extract("眼痒，结膜充血，过敏性鼻炎，否认脓性分泌物")
    s2 = reasoner.reason(s1, top_k=3)
    top = s2.candidates[0]
    expected_total = round(
        top.prior_score + top.positive_score + top.coverage_bonus - top.exclusion_penalty, 4
    )
    assert math.isclose(top.total_score, expected_total, abs_tol=1e-3)
