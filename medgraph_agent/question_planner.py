"""Stage 3: Maximum Information-Gain Differential Question Planner."""

from __future__ import annotations

import math
from operator import mul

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

        scored_questions: list[tuple[float, float, str, float]] = []

        entries = {pid: self.reasoner.extractor.entries[pid] for pid in unconfirmed_pids
                   if pid in self.reasoner.extractor.entries}
        options = {}
        groups: dict[tuple[float, ...], list[str]] = {}
        for pid, entry in entries.items():
            rates = tuple(self._likelihood(c.disease_id, pid) for c in candidates)
            groups.setdefault(rates, []).append(pid)
            options[pid] = (rates, self._question_cost(entry.category, entry.name_zh))

        # Distinct findings can have identical likelihood vectors. Evaluate each
        # conditional distribution once; only the cheapest eligible follow-up
        # with that vector can maximize its branch's cost-weighted gain.
        vectors = list(groups)
        cheapest = {rates: sorted(groups[rates], key=lambda pid: options[pid][1])[:2]
                    for rates in vectors}
        weights = {rates: tuple(map(mul, prior_dist, rates)) for rates in vectors}
        masses = {rates: sum(weights[rates]) for rates in vectors}
        entropies = {rates: tuple(map(self._binary_entropy, rates)) for rates in vectors}
        unconditional = {rates: sum(map(mul, prior_dist, entropies[rates]))
                         for rates in vectors}

        def conditional_gain(first, second, joint):
            mass = masses[first]
            yes_entropy = sum(map(mul, weights[first], entropies[second]))
            return (
                max(0.0, mass * self._binary_entropy(joint / mass) - yes_entropy),
                max(0.0, (1 - mass) * self._binary_entropy((masses[second] - joint) / (1 - mass))
                    - (unconditional[second] - yes_entropy)),
            )

        cross_gains = {rates: [0.0, 0.0] for rates in vectors}
        costs = {rates: options[cheapest[rates][0]][1] for rates in vectors}

        def update(first, second, joint):
            yes, no = conditional_gain(first, second, joint)
            gains = cross_gains[first]
            cost = costs[second]
            gains[0] = max(gains[0], yes / cost)
            gains[1] = max(gains[1], no / cost)

        same_gains = {}
        for index, first in enumerate(vectors):
            if len(groups[first]) > 1:
                same_gains[first] = conditional_gain(first, first, sum(map(mul, weights[first], first)))
            for second in vectors[index + 1:]:
                joint = sum(map(mul, weights[first], second))
                update(first, second, joint)
                update(second, first, joint)

        posteriors = {}
        for rates in vectors:
            p_pos = masses[rates]
            p_neg = 1.0 - p_pos
            post_pos = [w / p_pos for w in weights[rates]]
            post_neg = [(p * (1 - q)) / p_neg for p, q in zip(prior_dist, rates)]
            entropy = p_pos * shannon_entropy_bits(post_pos) + p_neg * shannon_entropy_bits(post_neg)
            posteriors[rates] = (post_pos, post_neg, entropy, max(0.0, prior_entropy - entropy))

        has_red_flag = any(c.is_red_flag for c in candidates)
        for pid, entry in entries.items():
            likelihoods, cost = options[pid]
            info_gain = posteriors[likelihoods][3]
            cost_weighted_ig = info_gain / cost
            branch_gains = cross_gains[likelihoods]
            if likelihoods in same_gains:
                cheapest_pid, backup_pid = cheapest[likelihoods]
                next_cost = options[backup_pid if cheapest_pid == pid else cheapest_pid][1]
                future_gain = sum(max(gain, same / next_cost)
                                  for gain, same in zip(branch_gains, same_gains[likelihoods]))
            else:
                future_gain = sum(branch_gains)
            lookahead = cost_weighted_ig + future_gain
            red_bonus = 0.04 if entry.is_red_flag_signal and has_red_flag else 0.0
            scored_questions.append((lookahead + red_bonus, info_gain, pid, lookahead))

        scored_questions.sort(key=lambda item: (-item[0], -item[1], item[2]))
        top_questions = []
        for _, info_gain, pid, lookahead in scored_questions[:max_questions]:
            if info_gain < 1e-4:
                continue
            entry = entries[pid]
            likelihoods, cost = options[pid]
            post_pos, post_neg, expected_entropy, _ = posteriors[likelihoods]
            cost_weighted_ig = info_gain / cost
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

            question_text = entry.question_prompt or f"患者是否存在「{entry.name_zh}」表现？"
            rationale = (
                f"预期信息增益 ΔH={info_gain:.3f} bits（区分度 {disc_power:.2f}）："
                f"若阳性更支持「{pos_leader}」，若阴性更倾向「{neg_leader}」。"
            )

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
            top_questions.append(q_obj)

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
