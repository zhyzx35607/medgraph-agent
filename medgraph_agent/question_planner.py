"""Stage 3: Maximum Information-Gain Differential Question Planner."""

from __future__ import annotations

import math

from medgraph_agent.kg_reasoner import KnowledgeGraphReasoner
from medgraph_agent.schemas import (
    DifferentialQuestion,
    QuestionOption,
    Stage1ExtractionResult,
    Stage2ReasoningResult,
    Stage3QuestionResult,
)


def shannon_entropy_bits(probs: list[float]) -> float:
    """Computes Shannon entropy H(D) in bits over a discrete probability vector."""
    entropy = 0.0
    for p in probs:
        if p > 1e-12:
            entropy -= p * math.log2(p)
    return entropy


class InformationGainQuestionPlanner:
    """Selects targeted follow-up questions that maximize expected Shannon entropy reduction."""

    BACKGROUND_RATE = 0.05
    MIN_MEANINGFUL_IG_BITS = 0.015

    def __init__(self, reasoner: KnowledgeGraphReasoner | None = None) -> None:
        self.reasoner = reasoner or KnowledgeGraphReasoner()

    def _likelihood(self, disease_id: str, phenotype_id: str) -> float:
        disease = self.reasoner.diseases.get(disease_id)
        if not disease:
            return self.BACKGROUND_RATE
        edge = disease.phenotypes.get(phenotype_id)
        if edge is None:
            return self.BACKGROUND_RATE
        return min(max(edge.weight, 0.08), 0.96)

    @staticmethod
    def _question_cost(category: str, phenotype_name: str) -> float:
        if any(term in phenotype_name for term in ("影像", "CT", "MRI", "造影", "穿刺", "活检")):
            return 4.0
        if any(term in phenotype_name for term in ("压", "血糖", "血氧", "体温", "白细胞", "肌钙蛋白", "眼压")):
            return 1.5
        return 1.0 if "symptom" in category else 1.25

    @staticmethod
    def _binary_entropy(p: float) -> float:
        return -p * math.log2(p) - (1 - p) * math.log2(1 - p)

    def plan(
        self,
        extraction: Stage1ExtractionResult,
        reasoning: Stage2ReasoningResult,
        max_questions: int = 3,
    ) -> Stage3QuestionResult:
        """Ranks unconfirmed phenotypes by Shannon Information Gain IG(D; p) = H(D) - H(D|p)."""
        candidates = reasoning.candidates[:5]
        if len(candidates) < 2:
            return Stage3QuestionResult(
                prior_entropy_bits=0.0,
                can_improve_differential=False,
                competing_diseases=[c.name_zh for c in candidates],
                questions=[],
            )

        raw_probs = [max(c.posterior_probability, 1e-6) for c in candidates]
        total_p = sum(raw_probs)
        prior_dist = [p / total_p for p in raw_probs]
        prior_entropy = shannon_entropy_bits(prior_dist)

        known_ids = (
            {p.id for p in extraction.present_phenotypes}
            | {p.id for p in extraction.excluded_phenotypes}
            | set(extraction.unknown_phenotype_ids)
        )

        # Gather all unconfirmed phenotypes connected to any of the Top-K competing diseases
        candidate_pids: set[str] = set()
        for cand in candidates:
            dnode = self.reasoner.diseases.get(cand.disease_id)
            if dnode:
                candidate_pids.update(dnode.phenotypes.keys())
        unconfirmed_pids = sorted(pid for pid in candidate_pids if pid not in known_ids)

        scored_questions: list[tuple[float, float, str, DifferentialQuestion]] = []

        entries = {pid: self.reasoner.extractor.entries[pid] for pid in unconfirmed_pids
                   if pid in self.reasoner.extractor.entries}
        options = {}
        groups: dict[tuple[float, ...], list[str]] = {}
        for pid, entry in entries.items():
            rates = tuple(self._likelihood(c.disease_id, pid) for c in candidates)
            groups.setdefault(rates, []).append(pid)
            options[pid] = (rates, [self._binary_entropy(q) for q in rates],
                            self._question_cost(entry.category, entry.name_zh))

        # Distinct findings can have identical likelihood vectors. Evaluate each
        # conditional distribution once; only the cheapest eligible follow-up
        # with that vector can maximize its branch's cost-weighted gain.
        vectors = list(groups)
        cheapest = {rates: sorted(groups[rates], key=lambda pid: options[pid][2])[:2]
                    for rates in vectors}
        weights = {rates: tuple(p * q for p, q in zip(prior_dist, rates)) for rates in vectors}
        masses = {rates: sum(weights[rates]) for rates in vectors}
        entropies = {rates: options[groups[rates][0]][1] for rates in vectors}
        unconditional = {rates: sum(p * h for p, h in zip(prior_dist, entropies[rates]))
                         for rates in vectors}

        def conditional_gain(first, second, joint):
            mass = masses[first]
            yes_entropy = sum(p * h for p, h in zip(weights[first], entropies[second]))
            return (
                max(0.0, mass * self._binary_entropy(joint / mass) - yes_entropy),
                max(0.0, (1 - mass) * self._binary_entropy((masses[second] - joint) / (1 - mass))
                    - (unconditional[second] - yes_entropy)),
            )

        cross_gains = {rates: [0.0, 0.0] for rates in vectors}

        def update(first, second, joint):
            cost = options[cheapest[second][0]][2]
            for branch, gain in enumerate(conditional_gain(first, second, joint)):
                cross_gains[first][branch] = max(cross_gains[first][branch], gain / cost)

        same_gains = {}
        for i, first in enumerate(vectors):
            if len(groups[first]) > 1:
                same_gains[first] = conditional_gain(first, first, sum(p * q for p, q in zip(weights[first], first)))
            for second in vectors[i + 1:]:
                joint = sum(p * q for p, q in zip(weights[first], second))
                update(first, second, joint)
                update(second, first, joint)

        for pid, entry in entries.items():
            likelihoods, _, cost = options[pid]
            p_pos = sum(p_d * q for p_d, q in zip(prior_dist, likelihoods))
            p_neg = 1.0 - p_pos

            if p_pos <= 1e-9 or p_neg <= 1e-9:
                continue

            post_pos = [(p_d * q) / p_pos for p_d, q in zip(prior_dist, likelihoods)]
            post_neg = [(p_d * (1.0 - q)) / p_neg for p_d, q in zip(prior_dist, likelihoods)]

            expected_entropy = p_pos * shannon_entropy_bits(post_pos) + p_neg * shannon_entropy_bits(post_neg)
            info_gain = max(0.0, prior_entropy - expected_entropy)
            disc_power = max(likelihoods) - min(likelihoods)

            # Identify which disease leads if phenotype is present vs. excluded
            pos_idx = max(range(len(candidates)), key=lambda i: post_pos[i])
            neg_idx = max(range(len(candidates)), key=lambda i: post_neg[i])
            pos_leader = candidates[pos_idx].name_zh
            neg_leader = candidates[neg_idx].name_zh

            # Target diseases that have strong positive association with this phenotype
            targets = [
                c.name_zh for c, q in zip(candidates, likelihoods) if q >= 0.45
            ] or [pos_leader]

            # Urgent red-flag tie-breaker bonus only when IG is comparable
            red_bonus = 0.04 if (entry.is_red_flag_signal and any(c.is_red_flag for c in candidates)) else 0.0

            question_text = entry.question_prompt or f"患者是否存在「{entry.name_zh}」表现？"
            rationale = (
                f"预期信息增益 ΔH={info_gain:.3f} bits（区分度 {disc_power:.2f}）："
                f"若阳性更支持「{pos_leader}」，若阴性更倾向「{neg_leader}」。"
            )

            cost_weighted_ig = info_gain / cost
            future_gain = sum(cross_gains[likelihoods])
            if likelihoods in same_gains:
                first, second = cheapest[likelihoods]
                next_cost = options[second if first == pid else first][2]
                future_gain = sum(max(gain, same / next_cost)
                                  for gain, same in zip(cross_gains[likelihoods], same_gains[likelihoods]))
            lookahead = cost_weighted_ig + future_gain
            ranking_score = lookahead + red_bonus
            q_obj = DifferentialQuestion(
                question_id=f"Q_{pid.replace(':', '_')}",
                phenotype_id=pid,
                phenotype_name=entry.name_zh,
                question_text=question_text,
                information_gain_bits=round(info_gain, 4),
                test_cost=cost,
                cost_weighted_information_gain=round(cost_weighted_ig, 4),
                two_step_cost_weighted_information_gain=round(lookahead, 4),
                discriminative_power=round(disc_power, 4),
                expected_posterior_entropy_bits=round(expected_entropy, 4),
                positive_likelihood_leader=pos_leader,
                negative_likelihood_leader=neg_leader,
                target_diseases=targets[:3],
                rationale=rationale,
                options=[
                    QuestionOption(
                        label=f"存在 / 阳性（{entry.name_zh}）",
                        status="present",
                        impact_hint=f"支持 {pos_leader}",
                    ),
                    QuestionOption(
                        label=f"否认 / 阴性（无{entry.name_zh}）",
                        status="excluded",
                        impact_hint=f"倾向 {neg_leader}",
                    ),
                    QuestionOption(
                        label="未检查 / 暂不明确",
                        status="unknown",
                        impact_hint="跳过此维度并保留当前排序",
                    ),
                ],
            )
            scored_questions.append((ranking_score, info_gain, pid, q_obj))

        scored_questions.sort(key=lambda item: (-item[0], -item[1], item[2]))
        top_questions = [item[3] for item in scored_questions[:max_questions] if item[1] >= 1e-4]

        # Can still improve differential if top candidate is not overwhelmingly dominant or significant IG exists
        top_prob = prior_dist[0]
        max_ig = top_questions[0].information_gain_bits if top_questions else 0.0
        can_improve = bool(top_questions) and (top_prob < 0.90 or max_ig >= self.MIN_MEANINGFUL_IG_BITS)

        return Stage3QuestionResult(
            prior_entropy_bits=round(prior_entropy, 4),
            cost_weighted_ig=True,
            can_improve_differential=can_improve,
            competing_diseases=[c.name_zh for c in candidates[:3]],
            questions=top_questions,
        )
