"""Conservative residual-specificity check for transparent two-disease hypotheses."""

from dataclasses import dataclass

from medgraph_agent.schemas import Stage1ExtractionResult, Stage2ReasoningResult


@dataclass(frozen=True)
class ComorbidityHypothesis:
    disease_ids: tuple[str, str]
    disease_names: tuple[str, str]
    explained_phenotype_ids: tuple[str, ...]
    combined_coverage: float
    explanation: str


class ComorbidityReasoner:
    def __init__(self, reasoner, minimum_residual_ic: float = 1.0) -> None:
        self.reasoner = reasoner
        self.minimum_residual_ic = minimum_residual_ic

    def reason(self, extraction: Stage1ExtractionResult, reasoning: Stage2ReasoningResult) -> list[ComorbidityHypothesis]:
        if len(reasoning.candidates) < 2:
            return []
        positives = {phenotype.id for phenotype in extraction.present_phenotypes}
        leader = self.reasoner.diseases[reasoning.candidates[0].disease_id]
        if not any(self.reasoner.get_ic(pid) >= self.minimum_residual_ic
                   for pid in positives - leader.phenotypes.keys()):
            return []
        best: tuple[float, ComorbidityHypothesis] | None = None
        for index, first in enumerate(reasoning.candidates[:5]):
            first_node = self.reasoner.diseases[first.disease_id]
            first_covered = {pid for pid in positives if pid in first_node.phenotypes}
            residual = positives - first_covered
            if not any(self.reasoner.get_ic(pid) >= self.minimum_residual_ic for pid in residual):
                continue
            for second in reasoning.candidates[index + 1:8]:
                second_node = self.reasoner.diseases[second.disease_id]
                additional = {pid for pid in residual if pid in second_node.phenotypes}
                if not any(self.reasoner.get_ic(pid) >= self.minimum_residual_ic for pid in additional):
                    continue
                combined = first_covered | additional
                covered_weight = sum(
                    self.reasoner.get_ic(pid)
                    * max(first_node.phenotypes.get(pid).weight if pid in first_node.phenotypes else 0.0,
                          second_node.phenotypes.get(pid).weight if pid in second_node.phenotypes else 0.0)
                    for pid in combined
                )
                first_weight = sum(
                    self.reasoner.get_ic(pid) * first_node.phenotypes[pid].weight for pid in first_covered
                )
                if covered_weight <= first_weight:
                    continue
                hypothesis = ComorbidityHypothesis(
                    disease_ids=(first.disease_id, second.disease_id),
                    disease_names=(first.name_zh, second.name_zh),
                    explained_phenotype_ids=tuple(sorted(combined)),
                    combined_coverage=round(covered_weight, 4),
                    explanation=f"联合假说覆盖首位疾病未解释的特异性表型 {', '.join(sorted(additional))}",
                )
                if best is None or covered_weight > best[0]:
                    best = covered_weight, hypothesis
        return [best[1]] if best else []
