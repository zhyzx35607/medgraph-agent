"""Stage 2: Knowledge-Graph Information-Content Specificity & Bayesian Disease Reasoner."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from medgraph_agent.knowledge import catalog_rows
from medgraph_agent.phenotype_extractor import ClinicalPhenotypeExtractor
from medgraph_agent.schemas import (
    DiseaseCandidate,
    RedFlagAlert,
    ScoreContribution,
    Stage1ExtractionResult,
    Stage2ReasoningResult,
)

DEFAULT_GRAPH_PATH = Path(__file__).resolve().parent / "data" / "disease_graph.json"


@dataclass(frozen=True)
class PhenotypeEdge:
    weight: float
    frequency: str
    is_core: bool


@dataclass(frozen=True)
class DiseaseNode:
    id: str
    name_zh: str
    name_en: str
    icd10: str
    specialty: str
    prior: float
    is_red_flag: bool
    red_flag_reason: str
    urgency_level: str
    contraindicated_drug_classes: tuple[str, ...]
    recommended_workup: tuple[str, ...]
    phenotypes: dict[str, PhenotypeEdge]
    exclusion_penalties: dict[str, float]


class KnowledgeGraphReasoner:
    """Computes explainable IC-weighted specificity scores, rule-out penalties, and calibrated posteriors."""

    SOFTMAX_TEMPERATURE = 0.72
    OTHER_HYPOTHESIS_ANCHOR = 1.75

    def __init__(
        self,
        extractor: ClinicalPhenotypeExtractor | None = None,
        graph_path: Path | None = None,
    ) -> None:
        self.extractor = extractor or ClinicalPhenotypeExtractor()
        rows = catalog_rows(graph_path or DEFAULT_GRAPH_PATH, "diseases", graph_path is None)

        self.diseases: dict[str, DiseaseNode] = {}
        phenotype_doc_freq: dict[str, int] = {}

        for item in rows:
            edges: dict[str, PhenotypeEdge] = {}
            for pid, meta in item["phenotypes"].items():
                edges[pid] = PhenotypeEdge(
                    weight=float(meta["weight"]),
                    frequency=str(meta.get("frequency", "frequent")),
                    is_core=bool(meta.get("is_core", False)),
                )
                phenotype_doc_freq[pid] = phenotype_doc_freq.get(pid, 0) + 1

            node = DiseaseNode(
                id=item["id"],
                name_zh=item["name_zh"],
                name_en=item["name_en"],
                icd10=item["icd10"],
                specialty=item["specialty"],
                prior=float(item.get("prior", 0.04)),
                is_red_flag=bool(item.get("is_red_flag", False)),
                red_flag_reason=str(item.get("red_flag_reason", "")),
                urgency_level=str(item.get("urgency_level", "routine")),
                contraindicated_drug_classes=tuple(item.get("contraindicated_drug_classes", [])),
                recommended_workup=tuple(item.get("recommended_workup", [])),
                phenotypes=edges,
                exclusion_penalties={k: float(v) for k, v in item.get("exclusion_penalties", {}).items()},
            )
            self.diseases[node.id] = node

        self.phenotype_diseases: dict[str, set[str]] = {}
        for disease in self.diseases.values():
            for pid in disease.phenotypes:
                self.phenotype_diseases.setdefault(pid, set()).add(disease.id)

        self.phenotype_doc_freq = phenotype_doc_freq.copy()
        total_diseases = max(len(self.diseases), 1)
        self.mean_prior = sum(d.prior for d in self.diseases.values()) / total_diseases

        # Smoothed Information Content: IC(p) = -ln((df(p) + 0.5) / (|D| + 1.0)) + 0.65
        # Bounded strictly > 0 so rarer clinical signs yield markedly higher diagnostic specificity
        self.ic_weights: dict[str, float] = {}
        all_pids = set(self.extractor.entries.keys()) | set(phenotype_doc_freq.keys())
        for pid in all_pids:
            df = phenotype_doc_freq.get(pid, 0)
            ic = -math.log((df + 0.5) / (total_diseases + 1.0)) + 0.65
            self.ic_weights[pid] = round(max(ic, 0.50), 4)

    def get_ic(self, phenotype_id: str) -> float:
        return self.ic_weights.get(phenotype_id, 1.50)

    def _phenotype_label(self, phenotype_id: str) -> str:
        entry = self.extractor.get_entry(phenotype_id)
        return entry.name_zh if entry else phenotype_id

    def score_disease(
        self,
        disease: DiseaseNode,
        present_ids: set[str],
        excluded_ids: set[str],
        collect_details: bool = True,
    ) -> tuple[float, float, float, float, float, list[str], list[str], list[str], list[ScoreContribution]]:
        """Computes transparent additive log-odds components for one disease node."""
        prior_score = 0.30 * math.log(max(disease.prior, 1e-4) / max(self.mean_prior, 1e-4))
        positive_score = 0.0
        exclusion_penalty = 0.0
        matched_present: list[str] = []
        matched_excluded: list[str] = []
        core_hits = 0
        contributions: list[ScoreContribution] = []

        # 1. Positive phenotype specificity scoring
        for pid in sorted(present_ids):
            edge = disease.phenotypes.get(pid)
            if edge is not None:
                ic = self.get_ic(pid)
                core_mult = 1.22 if edge.is_core else 1.0
                delta = round(ic * edge.weight * core_mult, 4)
                positive_score += delta
                matched_present.append(pid)
                if edge.is_core:
                    core_hits += 1
                if collect_details:
                    contributions.append(
                        ScoreContribution(
                            phenotype_id=pid,
                            phenotype_name=self._phenotype_label(pid),
                            polarity="present",
                            ic_weight=ic,
                            edge_weight=edge.weight,
                            delta_score=delta,
                            explanation=(
                                f"阳性命中{'核心' if edge.is_core else '关联'}表型 "
                                f"(IC={ic:.2f} × 关联度={edge.weight:.2f})"
                            ),
                        )
                    )

        # 2. Core syndrome synergy bonus when >= 2 core phenotypes co-occur
        coverage_bonus = round(0.38 * (core_hits - 1), 4) if core_hits >= 2 else 0.0

        # 3. Explicit negative phenotype rule-out penalties (or protective negative confirmation)
        for pid in sorted(excluded_ids):
            ic = self.get_ic(pid)
            if pid in disease.exclusion_penalties:
                pen_coeff = disease.exclusion_penalties[pid]
                if pen_coeff >= 0:
                    penalty_val = round(pen_coeff * (1.25 + 0.55 * ic), 4)
                    exclusion_penalty += penalty_val
                    matched_excluded.append(pid)
                    if collect_details:
                        contributions.append(
                            ScoreContribution(
                                phenotype_id=pid,
                                phenotype_name=self._phenotype_label(pid),
                                polarity="excluded",
                                ic_weight=ic,
                                edge_weight=pen_coeff,
                                delta_score=-penalty_val,
                                explanation=f"关键阴性排除惩罚：否认/排除该病高敏特征 (惩罚系数={pen_coeff:.2f})",
                            )
                        )
                else:
                    # Negative pen_coeff represents supportive absence (e.g., no curtain field defect in simple PVD)
                    support_val = round(abs(pen_coeff) * (0.8 + 0.3 * ic), 4)
                    positive_score += support_val
                    matched_excluded.append(pid)
                    if collect_details:
                        contributions.append(
                            ScoreContribution(
                                phenotype_id=pid,
                                phenotype_name=self._phenotype_label(pid),
                                polarity="excluded",
                                ic_weight=ic,
                                edge_weight=abs(pen_coeff),
                                delta_score=support_val,
                                explanation="鉴别性阴性支持：排除重症伴随征象后支持良性鉴别诊断",
                            )
                        )
            elif pid in disease.phenotypes:
                edge = disease.phenotypes[pid]
                penalty_val = round(0.42 * edge.weight * ic, 4)
                exclusion_penalty += penalty_val
                matched_excluded.append(pid)
                contributions.append(
                    ScoreContribution(
                        phenotype_id=pid,
                        phenotype_name=self._phenotype_label(pid),
                        polarity="excluded",
                        ic_weight=ic,
                        edge_weight=edge.weight,
                        delta_score=-penalty_val,
                        explanation=f"常规阴性扣分：否认常见伴随表型 (权重={edge.weight:.2f})",
                    )
                )

        missing_core = [
            pid for pid, edge in disease.phenotypes.items() if edge.is_core and pid not in present_ids
        ]

        total_score = round(prior_score + positive_score + coverage_bonus - exclusion_penalty, 4)
        return (
            round(prior_score, 4),
            round(positive_score, 4),
            coverage_bonus,
            round(exclusion_penalty, 4),
            total_score,
            matched_present,
            matched_excluded,
            missing_core,
            contributions,
        )

    def reason(
        self,
        extraction: Stage1ExtractionResult,
        top_k: int = 6,
    ) -> Stage2ReasoningResult:
        """Ranks candidate diseases with calibrated Bayesian posteriors and red-flag alerts."""
        present_ids = {p.id for p in extraction.present_phenotypes}
        excluded_ids = {p.id for p in extraction.excluded_phenotypes}
        red_flag_signal_ids = {p.id for p in extraction.present_phenotypes if p.is_red_flag_signal}

        active_diseases = (
            self.diseases.values()
            if not present_ids
            else (
                self.diseases[did]
                for did in {did for pid in present_ids for did in self.phenotype_diseases.get(pid, ())}
            )
        )
        raw_rows = []
        for disease in active_diseases:
            row = self.score_disease(disease, present_ids, excluded_ids, collect_details=False)
            if row[5] or not present_ids:
                raw_rows.append((disease, *row))

        if not raw_rows:
            return Stage2ReasoningResult(candidates=[], red_flag_alerts=[], unmodeled_other_probability=1.0)

        # Calibrated Softmax with an explicit unmodeled 'Other' anchor term
        temp = self.SOFTMAX_TEMPERATURE
        max_logit = max([temp * row[5] for row in raw_rows] + [temp * self.OTHER_HYPOTHESIS_ANCHOR])
        exp_other = math.exp(temp * self.OTHER_HYPOTHESIS_ANCHOR - max_logit)
        exp_diseases = [math.exp(temp * row[5] - max_logit) for row in raw_rows]
        denom = exp_other + sum(exp_diseases)

        other_prob = round(exp_other / denom, 4)

        scored_items = []
        for row, exp_val in zip(raw_rows, exp_diseases):
            post_prob = exp_val / denom
            scored_items.append((post_prob, row))

        # Sort deterministically by total_score desc, posterior desc, disease_id asc
        scored_items.sort(key=lambda item: (-item[1][5], -item[0], item[1][0].id))

        candidates: list[DiseaseCandidate] = []
        red_flag_alerts: list[RedFlagAlert] = []
        detailed_rows = {}
        for _, row in scored_items[:top_k]:
            disease = row[0]
            detailed_rows[disease.id] = self.score_disease(
                disease, present_ids, excluded_ids, collect_details=True
            )

        for idx, (post_prob, row) in enumerate(scored_items[:top_k], start=1):
            row = (row[0], *detailed_rows[row[0].id])
            (
                disease,
                prior_s,
                pos_s,
                cov_b,
                exc_p,
                total_s,
                m_pres,
                m_excl,
                miss_core,
                contribs,
            ) = row

            candidate = DiseaseCandidate(
                rank=idx,
                disease_id=disease.id,
                name_zh=disease.name_zh,
                name_en=disease.name_en,
                icd10=disease.icd10,
                specialty=disease.specialty,
                urgency_level=disease.urgency_level,  # type: ignore[arg-type]
                is_red_flag=disease.is_red_flag,
                red_flag_reason=disease.red_flag_reason,
                prior_score=prior_s,
                positive_score=pos_s,
                coverage_bonus=cov_b,
                exclusion_penalty=exc_p,
                total_score=total_s,
                posterior_probability=post_prob,
                matched_present_ids=m_pres,
                matched_excluded_ids=m_excl,
                missing_core_ids=miss_core,
                contributions=contribs,
                recommended_workup=list(disease.recommended_workup),
                contraindicated_drug_classes=list(disease.contraindicated_drug_classes),
            )
            candidates.append(candidate)

        # Evaluate all active red-flag diseases across top candidates
        for cand in candidates:
            if not cand.is_red_flag:
                continue
            red_overlap = [pid for pid in cand.matched_present_ids if pid in red_flag_signal_ids]
            should_alert = (
                cand.posterior_probability >= 0.08
                or (cand.rank == 1 and cand.total_score > 0.5)
                or (cand.posterior_probability >= 0.03 and len(red_overlap) >= 1 and cand.total_score > 0.6)
            )
            if should_alert:
                severity = (
                    "critical"
                    if cand.urgency_level == "emergency" or cand.posterior_probability >= 0.25
                    else "high"
                )
                trigger_labels = [self._phenotype_label(pid) for pid in cand.matched_present_ids]
                red_flag_alerts.append(
                    RedFlagAlert(
                        alert_id=f"RF-{cand.disease_id.split(':')[-1]}",
                        severity=severity,  # type: ignore[arg-type]
                        disease_id=cand.disease_id,
                        disease_name=cand.name_zh,
                        posterior_probability=cand.posterior_probability,
                        trigger_phenotypes=trigger_labels,
                        reason=cand.red_flag_reason,
                        immediate_actions=cand.recommended_workup[:3],
                    )
                )

        return Stage2ReasoningResult(
            candidates=candidates,
            red_flag_alerts=red_flag_alerts,
            unmodeled_other_probability=other_prob,
        )
