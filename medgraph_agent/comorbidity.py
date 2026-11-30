"""Conservative residual-specificity check for transparent two-disease hypotheses."""

from dataclasses import dataclass

from medgraph_agent.kg_reasoner import KnowledgeGraphReasoner
from medgraph_agent.schemas import Stage1ExtractionResult, Stage2ReasoningResult


@dataclass(frozen=True)
class ComorbidityHypothesis:
    disease_ids: tuple[str, str]
    disease_names: tuple[str, str]
    explained_phenotype_ids: tuple[str, ...]
    combined_coverage: float
    explanation: str


class ComorbidityReasoner:
    def __init__(self, reasoner: KnowledgeGraphReasoner, minimum_residual_ic: float = 1.0) -> None:
        self.reasoner = reasoner
        self.minimum_residual_ic = minimum_residual_ic

    def reason(self, extraction: Stage1ExtractionResult, reasoning: Stage2ReasoningResult) -> list[ComorbidityHypothesis]:
        if len(reasoning.candidates) < 2:
            return []
        positives = {phenotype.id for phenotype in extraction.present_phenotypes}
        specific = {pid for pid in positives if self.reasoner.get_ic(pid) >= self.minimum_residual_ic}
        leader = self.reasoner.diseases[reasoning.candidates[0].disease_id]
        leader_residual = specific - leader.phenotypes.keys()
        if not leader_residual:
            return []
        leader_weight = sum(
            self.reasoner.get_ic(pid) * leader.phenotypes[pid].weight
            for pid in sorted(positives & leader.phenotypes.keys())
        )
        best: tuple[float, ComorbidityHypothesis] | None = None
        for index, first in enumerate(reasoning.candidates[:5]):
            first_node = self.reasoner.diseases[first.disease_id]
            first_covered = positives & first_node.phenotypes.keys()
            for second in reasoning.candidates[index + 1:8]:
                second_node = self.reasoner.diseases[second.disease_id]
                second_covered = positives & second_node.phenotypes.keys()
                if not ((first_covered - second_covered) & specific and (second_covered - first_covered) & specific):
                    continue
                combined = tuple(sorted(first_covered | second_covered))
                explained_residual = leader_residual.intersection(combined)
                if not explained_residual:
                    continue
                covered_weight = sum(
                    self.reasoner.get_ic(pid)
                    * max(first_node.phenotypes[pid].weight if pid in first_covered else 0.0,
                          second_node.phenotypes[pid].weight if pid in second_covered else 0.0)
                    for pid in combined
                )
                if covered_weight <= leader_weight:
                    continue
                hypothesis = ComorbidityHypothesis(
                    disease_ids=(first.disease_id, second.disease_id),
                    disease_names=(first.name_zh, second.name_zh),
                    explained_phenotype_ids=combined,
                    combined_coverage=round(covered_weight, 4),
                    explanation=f"联合假说覆盖首位疾病未解释的特异性表型 {', '.join(sorted(explained_residual))}",
                )
                if best is None or covered_weight > best[0]:
                    best = covered_weight, hypothesis
        return [best[1]] if best else []
