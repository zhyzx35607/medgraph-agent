"""Stage 1 unit tests: clinical phenotype normalization, negation scope, modifiers & numeric rules."""

from medgraph_agent.phenotype_extractor import ClinicalPhenotypeExtractor
from medgraph_agent.schemas import FollowUpAnswer, PatientProfile


def test_exact_and_synonym_positive_extraction():
    extractor = ClinicalPhenotypeExtractor()
    res = extractor.extract("患者右眼突然眼红、怕光、流眼泪，看灯光有彩虹圈。")
    pos_ids = {p.id for p in res.present_phenotypes}
    assert "HP:0030833" in pos_ids  # 结膜充血 (眼红)
    assert "HP:0000992" in pos_ids  # 畏光 (怕光)
    assert "HP:0009926" in pos_ids  # 流泪 (流眼泪)
    assert "HP:0012798" in pos_ids  # 虹视 (看灯光有彩虹圈)


def test_explicit_negation_scope_extraction():
    extractor = ClinicalPhenotypeExtractor()
    res = extractor.extract("左眼突发视力下降，否认眼痛，无高血压病史，未见脓性分泌物。")
    pos_ids = {p.id for p in res.present_phenotypes}
    excl_ids = {p.id for p in res.excluded_phenotypes}

    assert "HP:0007663" in pos_ids
    assert "HP:0200026" in excl_ids
    assert "HP:0000822" in excl_ids
    assert "HP:0030839" in excl_ids
    assert "HP:0200026" not in pos_ids


def test_negation_scope_resets_at_clause_and_positive_cue():
    extractor = ClinicalPhenotypeExtractor()
    res = extractor.extract("否认眼痛，但见明显畏光流泪及眼红。")
    pos_ids = {p.id for p in res.present_phenotypes}
    excl_ids = {p.id for p in res.excluded_phenotypes}

    assert "HP:0200026" in excl_ids
    assert "HP:0000992" in pos_ids
    assert "HP:0009926" in pos_ids
    assert "HP:0030833" in pos_ids


def test_painless_sudden_vision_loss_is_positive_and_excludes_pain():
    extractor = ClinicalPhenotypeExtractor()
    res = extractor.extract("突发无痛性视力丧失1小时，无眼红。")
    pos_ids = {p.id for p in res.present_phenotypes}
    excl_ids = {p.id for p in res.excluded_phenotypes}

    assert "HP:0025586" in pos_ids
    assert "HP:0200026" in excl_ids
    assert "HP:0030833" in excl_ids


def test_laterality_detection_right_left_bilateral():
    extractor = ClinicalPhenotypeExtractor()
    assert extractor.extract("右眼视物模糊2天").dominant_laterality == "right"
    assert extractor.extract("OS 结膜充血伴畏光").dominant_laterality == "left"
    assert extractor.extract("双眼干涩异物感半年").dominant_laterality == "bilateral"
    assert extractor.extract("右眼疼痛伴左眼异物感").dominant_laterality == "bilateral"


def test_onset_and_duration_modifiers():
    extractor = ClinicalPhenotypeExtractor()
    res_hyper = extractor.extract("右眼突发剧烈眼痛3小时")
    assert res_hyper.dominant_onset == "hyperacute"
    assert "3小时" in res_hyper.duration_summary

    res_chronic = extractor.extract("双眼渐进性视力下降2年")
    assert res_chronic.dominant_onset == "chronic"
    assert "2年" in res_chronic.duration_summary


def test_numeric_iop_hypertension_and_normal_iop_exclusion():
    extractor = ClinicalPhenotypeExtractor()
    high_res = extractor.extract("右眼眼压52mmHg，角膜水肿")
    assert any(p.id == "HP:0007906" and p.polarity == "present" for p in high_res.present_phenotypes)

    norm_res = extractor.extract("左眼眼压14mmHg，前房闪辉")
    assert any(p.id == "HP:0007906" and p.polarity == "excluded" for p in norm_res.excluded_phenotypes)


def test_numeric_visual_acuity_myopia_and_blood_pressure():
    extractor = ClinicalPhenotypeExtractor()
    res = extractor.extract("右眼视力0.1，屈光度-7.5D，血压185/112mmHg")
    pos_ids = {p.id for p in res.present_phenotypes}
    assert "HP:0007663" in pos_ids
    assert "HP:0000545" in pos_ids
    assert "HP:0000822" in pos_ids


def test_patient_profile_past_history_merging():
    extractor = ClinicalPhenotypeExtractor()
    profile = PatientProfile(age=58, sex="male", past_history=["2型糖尿病", "心房颤动"])
    res = extractor.extract("右眼视物模糊1周", patient_profile=profile)
    pos_ids = {p.id for p in res.present_phenotypes}
    assert "HP:0000819" in pos_ids
    assert "HP:0001638" in pos_ids


def test_followup_answers_override_and_track_unknowns():
    extractor = ClinicalPhenotypeExtractor()
    followups = [
        FollowUpAnswer(phenotype_id="HP:0007906", status="excluded", note="眼压15mmHg"),
        FollowUpAnswer(phenotype_id="HP:0012373", status="unknown", note="暂未行裂隙灯"),
    ]
    res = extractor.extract("右眼眼压升高待查，眼痛", followup_answers=followups)
    excl_ids = {p.id for p in res.excluded_phenotypes}
    assert "HP:0007906" in excl_ids
    assert "HP:0012373" in res.unknown_phenotype_ids


def test_english_clinical_terms_and_word_boundaries():
    extractor = ClinicalPhenotypeExtractor()
    res = extractor.extract("Acute photophobia and ocular pain without purulent discharge.")
    pos_ids = {p.id for p in res.present_phenotypes}
    excl_ids = {p.id for p in res.excluded_phenotypes}
    assert "HP:0000992" in pos_ids
    assert "HP:0200026" in pos_ids
    assert "HP:0030839" in excl_ids
