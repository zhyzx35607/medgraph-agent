"""Stage 5 unit tests: deterministic EMR quality guard & conflict interception."""

from medgraph_agent.pipeline import MedGraphPipeline
from medgraph_agent.schemas import ConsultationRequest, PatientProfile


def test_laterality_conflict_blocker_triggered():
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="右眼突发剧烈眼痛，虹视，角膜水肿，瞳孔散大固定，眼压50mmHg",
        patient_profile=PatientProfile(age=65, sex="female"),
        proposed_plan=["拟行左眼激光周边虹膜切除术", "甘露醇降眼压"],
    )
    resp = pipeline.run_sync(req)
    rule_ids = {i.rule_id for i in resp.stage5_emr_guard.issues}
    assert "QC-LAT-001" in rule_ids
    assert resp.stage5_emr_guard.passed is False


def test_sulfonamide_cross_allergy_intercepts_acetazolamide():
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="右眼急性闭角型青光眼发作，眼压48mmHg，眼痛虹视",
        patient_profile=PatientProfile(age=62, sex="female", allergies=["磺胺类过敏"]),
        proposed_plan=["口服乙酰唑胺片250mg", "甘露醇静脉滴注降眼压"],
    )
    resp = pipeline.run_sync(req)
    rule_ids = {i.rule_id for i in resp.stage5_emr_guard.issues}
    assert "QC-ALG-001" in rule_ids
    assert resp.stage5_emr_guard.passed is False


def test_penicillin_allergy_blocker():
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="右眼眼睑红肿热痛硬结，诊断睑腺炎",
        patient_profile=PatientProfile(age=30, sex="male", allergies=["青霉素过敏"]),
        proposed_plan=["口服阿莫西林胶囊抗感染"],
    )
    resp = pipeline.run_sync(req)
    rule_ids = {i.rule_id for i in resp.stage5_emr_guard.issues}
    assert "QC-ALG-002" in rule_ids


def test_aacg_mydriatic_atropine_contraindication():
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="右眼突发剧痛、虹视、角膜水肿、瞳孔散大固定、眼压50mmHg",
        patient_profile=PatientProfile(age=68, sex="female"),
        proposed_plan=["阿托品滴眼液散瞳检查", "急诊降眼压"],
    )
    resp = pipeline.run_sync(req)
    rule_ids = {i.rule_id for i in resp.stage5_emr_guard.issues}
    assert "QC-DRUG-001" in rule_ids
    assert resp.stage5_emr_guard.passed is False


def test_anterior_uveitis_miotic_pilocarpine_contraindication():
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="左眼眼痛畏光流泪，睫状充血，前房房水闪辉，瞳孔缩小，眼压14mmHg",
        patient_profile=PatientProfile(age=28, sex="male", past_history=["强直性脊柱炎"]),
        proposed_plan=["毛果芸香碱缩瞳治疗", "醋酸泼尼松龙滴眼液"],
    )
    resp = pipeline.run_sync(req)
    rule_ids = {i.rule_id for i in resp.stage5_emr_guard.issues}
    assert "QC-DRUG-002" in rule_ids


def test_infectious_keratitis_steroid_contraindication():
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="配戴隐形眼镜过夜后右眼剧痛畏光，角膜溃疡伴前房积脓",
        patient_profile=PatientProfile(age=25, sex="female"),
        proposed_plan=["地塞米松滴眼液抗炎", "角膜病灶刮片培养"],
    )
    resp = pipeline.run_sync(req)
    rule_ids = {i.rule_id for i in resp.stage5_emr_guard.issues}
    assert "QC-DRUG-003" in rule_ids


def test_asthma_comorbidity_blocks_timolol_beta_blocker():
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="双眼视盘杯盘比增大，周边视野缺损，眼压26mmHg",
        patient_profile=PatientProfile(age=60, sex="male", past_history=["支气管哮喘"]),
        proposed_plan=["噻吗洛尔滴眼液双眼点眼"],
    )
    resp = pipeline.run_sync(req)
    rule_ids = {i.rule_id for i in resp.stage5_emr_guard.issues}
    assert "QC-COMORB-001" in rule_ids


def test_pregnancy_contraindication_blocker():
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="右眼眼红，脓性分泌物增多",
        patient_profile=PatientProfile(age=29, sex="female", pregnant=True),
        proposed_plan=["左氧氟沙星滴眼液点眼"],
    )
    resp = pipeline.run_sync(req)
    rule_ids = {i.rule_id for i in resp.stage5_emr_guard.issues}
    assert "QC-DEMO-001" in rule_ids


def test_red_flag_omission_blocker_when_plan_lacks_emergency_action():
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="左眼突发无痛性视力丧失1小时，黄斑樱桃红斑，RAPD阳性",
        patient_profile=PatientProfile(age=70, sex="male", past_history=["心房颤动"]),
        proposed_plan=["开具人工泪液滴眼，1个月后门诊复查"],
    )
    resp = pipeline.run_sync(req)
    rule_ids = {i.rule_id for i in resp.stage5_emr_guard.issues}
    assert "QC-RF-001" in rule_ids


def test_clean_compliant_plan_passes_qc_with_full_emr():
    pipeline = MedGraphPipeline()
    req = ConsultationRequest(
        clinical_text="右眼突发剧烈眼痛3小时，虹视，角膜水肿，瞳孔散大固定，眼压52mmHg",
        patient_profile=PatientProfile(age=66, sex="female", allergies=["磺胺类过敏"]),
        proposed_plan=["右眼急诊降眼压：甘露醇静脉滴注", "毛果芸香碱右眼缩瞳", "前房角镜评估"],
    )
    resp = pipeline.run_sync(req)
    guard = resp.stage5_emr_guard
    assert guard.passed is True
    assert guard.quality_score == 100
    assert "右眼" in guard.structured_emr.chief_complaint
    assert len(guard.structured_emr.preliminary_diagnosis) == 1
