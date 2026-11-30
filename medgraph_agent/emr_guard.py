"""Stage 5: Self-Reflection Verification & Structured EMR Deterministic Conflict Guard."""

from __future__ import annotations

import re

from medgraph_agent.safety import medication_conflicts
from medgraph_agent.schemas import (
    PatientProfile,
    QualityIssue,
    Stage1ExtractionResult,
    Stage2ReasoningResult,
    Stage3QuestionResult,
    Stage4EvidenceResult,
    Stage5GuardResult,
    StructuredEMR,
)

# Sulfonamide cross-reactivity drugs (carbonic anhydrase inhibitors & sulfa antibiotics)
SULFA_CLASS_DRUGS = ("乙酰唑胺", "醋甲唑胺", "布林佐胺", "多佐胺", "磺胺", "复方新诺明", "acetazolamide")
MYDRIATIC_DRUGS = ("阿托品", "托吡卡胺", "复方托吡卡胺", "后马托品", "去氧肾上腺素", "散瞳")
MIOTIC_DRUGS = ("毛果芸香碱", "匹罗卡品", "pilocarpine", "缩瞳")
STEROID_DRUGS = ("泼尼松", "地塞米松", "氟米龙", "糖皮质激素", "甲泼尼龙", "醋酸泼尼松龙")
BETA_BLOCKER_DRUGS = ("噻吗洛尔", "卡替洛尔", "左布诺洛尔", "美替洛尔", "倍他洛尔", "timolol")
PENICILLIN_DRUGS = ("青霉素", "阿莫西林", "氨苄西林", "哌拉西林")
PREGNANCY_CONTRA_DRUGS = ("氟喹诺酮", "左氧氟沙星", "莫西沙星", "乙酰唑胺", "四环素")


class EMRQualityGuard:
    """Synthesizes structured outpatient EMR and runs deterministic safety & consistency checks."""

    @staticmethod
    def _laterality_label(lat: str) -> str:
        return {
            "right": "右眼",
            "left": "左眼",
            "bilateral": "双眼",
            "unspecified": "眼部（侧别待核实）",
        }.get(lat, "眼部")

    @staticmethod
    def _plan_laterality(plan_blob: str) -> str:
        has_right = bool(re.search(r"(右眼|右侧|\bOD\b)", plan_blob, re.IGNORECASE))
        has_left = bool(re.search(r"(左眼|左侧|\bOS\b)", plan_blob, re.IGNORECASE))
        has_bi = bool(re.search(r"(双眼|双侧|\bOU\b)", plan_blob, re.IGNORECASE))
        if has_bi or (has_right and has_left):
            return "bilateral"
        if has_right:
            return "right"
        if has_left:
            return "left"
        return "unspecified"

    def evaluate(
        self,
        clinical_text: str,
        patient_profile: PatientProfile,
        extraction: Stage1ExtractionResult,
        reasoning: Stage2ReasoningResult,
        questions: Stage3QuestionResult,
        evidence: Stage4EvidenceResult,
        proposed_plan: list[str],
    ) -> Stage5GuardResult:
        """Executes 6 deterministic verification rules and compiles the structured EMR."""
        issues: list[QualityIssue] = []
        plan_blob = "；".join(proposed_plan)
        allergy_blob = "；".join(patient_profile.allergies)
        history_blob = "；".join(patient_profile.past_history)
        top_cand = reasoning.candidates[0] if reasoning.candidates else None
        top_ids = {c.disease_id for c in reasoning.candidates[:2]}

        # Rule 1: Laterality conflict between clinical findings and proposed plan
        plan_lat = self._plan_laterality(plan_blob)
        dom_lat = extraction.dominant_laterality
        if (
            dom_lat in {"right", "left"}
            and plan_lat in {"right", "left"}
            and dom_lat != plan_lat
        ):
            issues.append(
                QualityIssue(
                    rule_id="QC-LAT-001",
                    severity="blocker",
                    category="laterality_conflict",
                    title="拟定处置眼别与主诉/体征侧别矛盾",
                    detail=(
                        f"主诉及体征明确指向「{self._laterality_label(dom_lat)}」，"
                        f"但拟定处置计划中出现「{self._laterality_label(plan_lat)}」操作/用药指令。"
                    ),
                    recommendation=f"立即暂停执行并核对患眼侧别，确认是否应修正为「{self._laterality_label(dom_lat)}」。",
                )
            )
        # Also detect internal laterality contradiction within free text when bilateral is not indicated
        if (
            dom_lat == "bilateral"
            and re.search(r"(左眼.*右眼|右眼.*左眼)", clinical_text)
            and re.search(r"拟.*(左眼|右眼)", clinical_text)
        ):
            issues.append(
                QualityIssue(
                    rule_id="QC-LAT-002",
                    severity="warning",
                    category="laterality_conflict",
                    title="病历文本内存在左右眼混用风险",
                    detail="同一份现病史/拟诊记录中同时出现左眼与右眼表述，需人工确认是否确为双眼受累。",
                    recommendation="明确标注 OD（右眼）/ OS（左眼）各自独立体征与处置眼别。",
                )
            )

        # Rule 2: Allergy & cross-reactivity check (Sulfonamide <-> Acetazolamide / Brinzolamide; Penicillin)
        if any(k in allergy_blob for k in ("磺胺", "sulfa", "复方新诺明")):
            matched_sulfa = [d for d in SULFA_CLASS_DRUGS if d in plan_blob.lower()]
            if matched_sulfa:
                issues.append(
                    QualityIssue(
                        rule_id="QC-ALG-001",
                        severity="blocker",
                        category="allergy_cross_reactivity",
                        title="磺胺类过敏与碳酸酐酶抑制剂交叉过敏拦截",
                        detail=(
                            f"患者记录存在「{allergy_blob}」，拟定方案包含碳酸酐酶抑制剂/磺胺类药物"
                            f"（{', '.join(matched_sulfa)}），存在交叉过敏与严重药疹风险。"
                        ),
                        recommendation="立即停用乙酰唑胺/布林佐胺等磺胺衍生结构药物，改用甘露醇等非磺胺降眼压方案。",
                    )
                )
        if any(k in allergy_blob for k in ("青霉素", "penicillin")):
            matched_pcn = [d for d in PENICILLIN_DRUGS if d in plan_blob.lower()]
            if matched_pcn:
                issues.append(
                    QualityIssue(
                        rule_id="QC-ALG-002",
                        severity="blocker",
                        category="allergy_cross_reactivity",
                        title="青霉素过敏用药冲突拦截",
                        detail=f"患者存在青霉素过敏史，拟定方案包含 {', '.join(matched_pcn)}。",
                        recommendation="更换为非β-内酰胺类替代抗菌方案。",
                    )
                )

        # Rule 3: Disease-Drug contraindication check
        # 3a. Acute Angle-Closure Glaucoma (DIS:OPH_001) + Mydriatics
        if "DIS:OPH_001" in top_ids or (
            top_cand and top_cand.disease_id == "DIS:OPH_001"
        ):
            hit_mydriatics = [d for d in MYDRIATIC_DRUGS if d in plan_blob]
            if hit_mydriatics:
                issues.append(
                    QualityIssue(
                        rule_id="QC-DRUG-001",
                        severity="blocker",
                        category="disease_drug_contraindication",
                        title="急性闭角型青光眼严禁使用散瞳剂",
                        detail=(
                            f"候选诊断高概率指向急性闭角型青光眼（DIS:OPH_001），"
                            f"拟定方案中含散瞳药物（{', '.join(hit_mydriatics)}），可进一步阻塞房角诱发暴发性眼压危象。"
                        ),
                        recommendation="立即撤除散瞳药物，优先采用缩瞳（毛果芸香碱）+ 高渗脱水剂降眼压。",
                    )
                )

        # 3b. Acute Anterior Uveitis (DIS:OPH_006) + Miotics (Pilocarpine)
        if top_cand and top_cand.disease_id == "DIS:OPH_006":
            hit_miotics = [d for d in MIOTIC_DRUGS if d in plan_blob.lower()]
            if hit_miotics:
                issues.append(
                    QualityIssue(
                        rule_id="QC-DRUG-002",
                        severity="blocker",
                        category="disease_drug_contraindication",
                        title="急性前葡萄膜炎禁忌使用缩瞳剂",
                        detail=(
                            f"首选诊断为急性前葡萄膜炎，方案中的 {', '.join(hit_miotics)} "
                            "会加重睫状肌痉挛并促进虹膜后粘连及瞳孔闭锁。"
                        ),
                        recommendation="更换为短效睫状肌麻痹散瞳剂（如复方托吡卡胺）联合局部抗炎。",
                    )
                )

        # 3c. Infectious Keratitis / Corneal Ulcer (DIS:OPH_007) + Steroids
        if "DIS:OPH_007" in top_ids:
            hit_steroids = [d for d in STEROID_DRUGS if d in plan_blob]
            if hit_steroids:
                issues.append(
                    QualityIssue(
                        rule_id="QC-DRUG-003",
                        severity="blocker",
                        category="disease_drug_contraindication",
                        title="感染性角膜溃疡未明病原前禁忌单用糖皮质激素",
                        detail=f"存在角膜浸润/溃疡高危证据，方案中含激素类药物（{', '.join(hit_steroids)}），可能诱发角膜融解穿孔。",
                        recommendation="先完成角膜刮片涂片与培养，在明确敏感抗感染控制前避免使用糖皮质激素。",
                    )
                )

        # Rule 4: Systemic comorbidity contraindication (Asthma / COPD + Beta-blockers)
        if any(k in history_blob for k in ("哮喘", "慢阻肺", "COPD", "房室传导阻滞", "心动过缓")):
            hit_bb = [d for d in BETA_BLOCKER_DRUGS if d in plan_blob.lower()]
            if hit_bb:
                issues.append(
                    QualityIssue(
                        rule_id="QC-COMORB-001",
                        severity="blocker",
                        category="comorbidity_contraindication",
                        title="支气管哮喘/传导阻滞禁用β受体阻滞剂滴眼液",
                        detail=(
                            f"患者既往史含「{history_blob}」，局部使用 {', '.join(hit_bb)} "
                            "经鼻泪管吸收后可诱发致命性支气管痉挛。"
                        ),
                        recommendation="停用非选择性β受体阻滞剂滴眼液，改选前列腺素衍生物或α2受体激动剂。",
                    )
                )

        # Rule 5: Demographic contraindication (Pregnancy / Pediatric)
        if patient_profile.pregnant:
            hit_preg = [d for d in PREGNANCY_CONTRA_DRUGS if d in plan_blob]
            if hit_preg:
                issues.append(
                    QualityIssue(
                        rule_id="QC-DEMO-001",
                        severity="blocker",
                        category="demographic_contraindication",
                        title="妊娠期高风险用药拦截",
                        detail=f"患者标注为妊娠期，拟定方案含妊娠禁忌/高风险药物：{', '.join(hit_preg)}。",
                        recommendation="请临床药师会诊替换为妊娠安全性更高的一线替代方案。",
                    )
                )
        if (
            patient_profile.age is not None
            and patient_profile.age < 12
            and "阿托品" not in plan_blob
            and any(k in plan_blob for k in ("左氧氟沙星", "莫西沙星"))
        ):
            issues.append(
                QualityIssue(
                    rule_id="QC-DEMO-002",
                    severity="warning",
                    category="demographic_contraindication",
                    title="儿童全身喹诺酮类用药警示",
                    detail=f"患者年龄 {patient_profile.age} 岁，若涉及全身喹诺酮类用药需严格评估软骨发育风险。",
                    recommendation="仅限局部滴眼且在儿科眼科医师指导下权衡获益后使用。",
                )
            )

        # Rule 6: Red-flag omission check (urgent/emergency alert triggered, but plan lacks emergency escalation)
        if reasoning.red_flag_alerts and proposed_plan:
            emergency_keywords = ("急诊", "降眼压", "甘露醇", "卒中", "激素", "会诊", "手术", "刮片", "血沉", "B超")
            if not any(kw in plan_blob for kw in emergency_keywords):
                top_rf = reasoning.red_flag_alerts[0]
                issues.append(
                    QualityIssue(
                        rule_id="QC-RF-001",
                        severity="blocker",
                        category="red_flag_omission",
                        title="高危红旗预警未在处置计划中体现急救升级",
                        detail=(
                            f"系统已触发「{top_rf.disease_name}」{top_rf.severity} 级红旗警报，"
                            "但当前拟定处置方案缺少对应的急诊分诊、紧急降压/卒中通道或专科急救措施。"
                        ),
                        recommendation=f"建议立即补充紧急处置路径：{'；'.join(top_rf.immediate_actions)}",
                    )
                )
        elif reasoning.red_flag_alerts and not proposed_plan:
            top_rf = reasoning.red_flag_alerts[0]
            issues.append(
                QualityIssue(
                    rule_id="QC-RF-002",
                    severity="warning",
                    category="red_flag_omission",
                    title="存在红旗危重症预警，待临床医生制定急诊处置方案",
                    detail=f"已识别红旗线索（{top_rf.disease_name}），当前尚未提交具体处置医嘱。",
                    recommendation=f"优先完成关键评估：{'；'.join(top_rf.immediate_actions)}",
                )
            )

        issues.extend(medication_conflicts(patient_profile, proposed_plan, top_ids))

        # Self-reflection consistency checks
        reflection_notes: list[str] = []
        if reasoning.candidates:
            top1 = reasoning.candidates[0]
            reflection_notes.append(
                f"核心诊断核验：首位候选「{top1.name_zh}」由 {len(top1.matched_present_ids)} 项阳性表型支持，"
                f"后验概率 {top1.posterior_probability * 100:.1f}%。"
            )
            if top1.matched_excluded_ids:
                reflection_notes.append(
                    f"阴性排除核验：已显式扣除 {len(top1.matched_excluded_ids)} 项阴性特征惩罚分（-{top1.exclusion_penalty:.2f}），避免误升高概率。"
                )
        if questions.can_improve_differential and questions.questions:
            reflection_notes.append(
                f"鉴别不确定度核验：当前竞争熵 H={questions.prior_entropy_bits:.2f} bits，"
                f"建议优先追问「{questions.questions[0].phenotype_name}」（预期降熵 ΔH={questions.questions[0].information_gain_bits:.3f} bits）。"
            )
        if evidence.evidence_cards:
            top_ev = evidence.evidence_cards[0]
            reflection_notes.append(
                f"循证锚定核验：已对齐 {len(evidence.evidence_cards)} 份指南证据（最高 {top_ev.evidence_level} · {top_ev.guideline_id}）。"
            )

        blocker_count = sum(1 for i in issues if i.severity == "blocker")
        warning_count = sum(1 for i in issues if i.severity == "warning")
        quality_score = max(0, 100 - blocker_count * 25 - warning_count * 10)
        passed = blocker_count == 0

        # Build Structured EMR Draft
        lat_str = self._laterality_label(dom_lat)
        top_symptoms = "、".join(p.name_zh for p in extraction.present_phenotypes[:3]) or "待补充主诉症状"
        dur_str = extraction.duration_summary or "起病时间待补充"
        chief_complaint = f"{lat_str}{top_symptoms}（{dur_str}）"

        pos_summary = "；".join(
            f"{p.name_zh} [{p.id}]" for p in extraction.present_phenotypes
        ) or "未检出明确阳性表型"
        neg_summary = "；".join(
            f"否认/排除 {p.name_zh} [{p.id}]" for p in extraction.excluded_phenotypes
        ) or "无显式阴性排除记录"

        age_sex = (
            f"{patient_profile.age}岁" if patient_profile.age is not None else "年龄未详"
        ) + (
            {"male": "男性", "female": "女性", "unknown": ""}.get(patient_profile.sex, "")
        )
        history_parts = [f"基本特征：{age_sex}"]
        if patient_profile.past_history:
            history_parts.append(f"既往史：{'、'.join(patient_profile.past_history)}")
        if patient_profile.allergies:
            history_parts.append(f"过敏史：{'、'.join(patient_profile.allergies)}")
        else:
            history_parts.append("过敏史：暂未报告药物过敏（待接诊复核）")

        prelim = [
            f"{c.name_zh}（{c.icd10}，图谱后验 {c.posterior_probability * 100:.1f}%）"
            for c in reasoning.candidates[:1]
        ]
        diffs = [
            f"{c.name_zh}（{c.icd10}，{c.posterior_probability * 100:.1f}%）"
            for c in reasoning.candidates[1:4]
        ]

        workup_seen: list[str] = []
        for cand in reasoning.candidates[:2]:
            for w in cand.recommended_workup:
                if w not in workup_seen:
                    workup_seen.append(w)

        disposition: list[str] = []
        if reasoning.red_flag_alerts:
            disposition.append(f"【红旗优先】{reasoning.red_flag_alerts[0].reason}")
        if proposed_plan:
            disposition.extend(proposed_plan)
        if not passed:
            disposition.append("【质控拦截】请先修正上述 Blocker 级用药/侧别冲突后再签发医嘱。")

        emr = StructuredEMR(
            chief_complaint=chief_complaint,
            present_illness=clinical_text.strip(),
            past_and_allergy_history="；".join(history_parts),
            positive_phenotypes_summary=pos_summary,
            negative_phenotypes_summary=neg_summary,
            preliminary_diagnosis=prelim,
            differential_diagnosis=diffs,
            recommended_workup=workup_seen[:6],
            treatment_and_disposition=disposition,
        )

        return Stage5GuardResult(
            passed=passed,
            quality_score=quality_score,
            blocker_count=blocker_count,
            warning_count=warning_count,
            issues=issues,
            reflection_notes=reflection_notes,
            structured_emr=emr,
        )
