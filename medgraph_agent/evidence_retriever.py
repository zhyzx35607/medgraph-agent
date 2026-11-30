"""Stage 4: BM25 + Entity-Weighted Evidence-Based Clinical Guideline Retriever."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from medgraph_agent.kg_reasoner import KnowledgeGraphReasoner
from medgraph_agent.knowledge import catalog_rows
from medgraph_agent.schemas import (
    EvidenceCard,
    Stage1ExtractionResult,
    Stage2ReasoningResult,
    Stage4EvidenceResult,
)

DEFAULT_GUIDELINES_PATH = Path(__file__).resolve().parent / "data" / "guidelines.json"

EVIDENCE_LEVEL_MULTIPLIER = {
    "Level I": 1.25,
    "Level II": 1.12,
    "Level III": 1.00,
    "Level IV": 0.90,
}


@lru_cache(maxsize=4096)
def tokenize_clinical_text(text: str) -> tuple[str, ...]:
    """Bilingual tokenizer combining English/alphanumeric words with Chinese unigrams & bigrams."""
    text_lower = text.lower()
    tokens: list[str] = []
    for seg in re.findall(r"[a-z0-9\-]+|[\u4e00-\u9fff]+", text_lower):
        if seg.isascii():
            if len(seg) >= 2:
                tokens.append(seg)
        else:
            chars = list(seg)
            tokens.extend(chars)
            tokens.extend(chars[i] + chars[i + 1] for i in range(len(chars) - 1))
    return tuple(tokens)


@dataclass(frozen=True)
class GuidelineEntry:
    id: str
    title: str
    source: str
    year: int
    evidence_level: str
    grade: str
    disease_ids: tuple[str, ...]
    phenotype_ids: tuple[str, ...]
    key_points: str
    differential_pearls: str
    tokens: tuple[str, ...]


class EvidenceGuidelineRetriever:
    """Retrieves and grades clinical practice guidelines via BM25 + entity graph boosting."""

    K1 = 1.5
    B = 0.75

    def __init__(
        self,
        reasoner: KnowledgeGraphReasoner | None = None,
        guidelines_path: Path | None = None,
    ) -> None:
        self.reasoner = reasoner or KnowledgeGraphReasoner()
        rows = catalog_rows(guidelines_path or DEFAULT_GUIDELINES_PATH, "guidelines", guidelines_path is None)

        self.guidelines: list[GuidelineEntry] = []
        self.doc_tf: list[Counter[str]] = []
        df: Counter[str] = Counter()

        for item in rows:
            combined = " ".join(
                [item["title"], item["source"], item["key_points"], item["differential_pearls"]]
            )
            toks = tokenize_clinical_text(combined)
            entry = GuidelineEntry(
                id=item["id"],
                title=item["title"],
                source=item["source"],
                year=int(item["year"]),
                evidence_level=item["evidence_level"],
                grade=item["grade"],
                disease_ids=tuple(item.get("disease_ids", [])),
                phenotype_ids=tuple(item.get("phenotype_ids", [])),
                key_points=item["key_points"],
                differential_pearls=item["differential_pearls"],
                tokens=tuple(toks),
            )
            self.guidelines.append(entry)
            tf = Counter(toks)
            self.doc_tf.append(tf)
            df.update(tf.keys())

        n_docs = max(len(self.guidelines), 1)
        self.avgdl = sum(len(g.tokens) for g in self.guidelines) / n_docs
        self.idf: dict[str, float] = {
            tok: math.log((n_docs - freq + 0.5) / (freq + 0.5) + 1.0)
            for tok, freq in df.items()
        }
        self.token_documents: dict[str, list[tuple[int, int]]] = {}
        for doc_idx, frequencies in enumerate(self.doc_tf):
            for token, frequency in frequencies.items():
                self.token_documents.setdefault(token, []).append((doc_idx, frequency))

    def _bm25(self, query_tokens: list[str], doc_idx: int) -> float:
        tf_map = self.doc_tf[doc_idx]
        doc_len = len(self.guidelines[doc_idx].tokens)
        score = 0.0
        for tok in set(query_tokens):
            freq = tf_map.get(tok, 0)
            if freq == 0:
                continue
            idf_val = self.idf.get(tok, 0.0)
            denom = freq + self.K1 * (1.0 - self.B + self.B * (doc_len / max(self.avgdl, 1.0)))
            score += idf_val * (freq * (self.K1 + 1.0)) / denom
        return score

    def retrieve(
        self,
        clinical_text: str,
        extraction: Stage1ExtractionResult,
        reasoning: Stage2ReasoningResult,
        top_n: int = 4,
    ) -> Stage4EvidenceResult:
        """Ranks evidence cards using BM25 lexical similarity + disease/phenotype graph overlap + GRADE weight."""
        top_candidates = reasoning.candidates[:4]
        top_disease_weights = {c.disease_id: max(c.posterior_probability, 0.15) for c in top_candidates}
        present_ids = {p.id for p in extraction.present_phenotypes}

        query_parts = [p.name_zh for p in extraction.present_phenotypes]
        query_parts.extend(p.name_en for p in extraction.present_phenotypes)
        query_parts.extend(c.name_zh for c in top_candidates[:3])
        if not query_parts:
            query_parts.append(clinical_text)
        query_tokens = tokenize_clinical_text(" ".join(query_parts))

        lexical_scores: dict[int, float] = {}
        query_terms = set(query_tokens)
        for token in query_terms:
            idf_val = self.idf.get(token, 0.0)
            for idx, frequency in self.token_documents.get(token, ()):
                doc_len = len(self.guidelines[idx].tokens)
                denominator = frequency + self.K1 * (
                    1.0 - self.B + self.B * (doc_len / max(self.avgdl, 1.0))
                )
                lexical_scores[idx] = lexical_scores.get(idx, 0.0) + (
                    idf_val * frequency * (self.K1 + 1.0) / denominator
                )

        disease_guidelines = {
            disease_id: [idx for idx, guideline in enumerate(self.guidelines)
                         if disease_id in guideline.disease_ids]
            for disease_id in top_disease_weights
        }
        phenotype_guidelines = {
            phenotype_id: [idx for idx, guideline in enumerate(self.guidelines)
                           if phenotype_id in guideline.phenotype_ids]
            for phenotype_id in present_ids
        }
        disease_matches: dict[int, list[str]] = {}
        phenotype_matches: dict[int, list[str]] = {}
        for disease_id, indices in disease_guidelines.items():
            for idx in indices:
                disease_matches.setdefault(idx, []).append(disease_id)
        for phenotype_id, indices in phenotype_guidelines.items():
            for idx in indices:
                phenotype_matches.setdefault(idx, []).append(phenotype_id)

        selected_indices = set(lexical_scores) | set(disease_matches) | set(phenotype_matches)
        scored_cards: list[EvidenceCard] = []
        for idx in selected_indices:
            g = self.guidelines[idx]
            bm25_raw = lexical_scores.get(idx, 0.0)

            matched_dis_ids = disease_matches.get(idx, [])
            matched_phen_ids = phenotype_matches.get(idx, [])

            dis_boost = sum(3.2 * top_disease_weights[did] for did in matched_dis_ids)
            phen_boost = 0.65 * len(matched_phen_ids)
            entity_boost = dis_boost + phen_boost

            # Exclude completely unrelated guidelines when strong entity matches exist elsewhere
            if bm25_raw <= 0.1 and entity_boost == 0.0:
                continue

            level_mult = EVIDENCE_LEVEL_MULTIPLIER.get(g.evidence_level, 1.0)
            total = (bm25_raw + entity_boost) * level_mult

            matched_dis_names = [
                self.reasoner.diseases[did].name_zh
                for did in matched_dis_ids
                if did in self.reasoner.diseases
            ]
            matched_phen_names = [
                self.reasoner.extractor.entries[pid].name_zh
                for pid in matched_phen_ids
                if pid in self.reasoner.extractor.entries
            ]

            scored_cards.append(
                EvidenceCard(
                    guideline_id=g.id,
                    title=g.title,
                    source=g.source,
                    year=g.year,
                    evidence_level=g.evidence_level,  # type: ignore[arg-type]
                    grade=g.grade,
                    bm25_score=round(bm25_raw, 4),
                    entity_boost=round(entity_boost, 4),
                    total_score=round(total, 4),
                    matched_diseases=matched_dis_names,
                    matched_phenotypes=matched_phen_names,
                    key_points=g.key_points,
                    differential_pearls=g.differential_pearls,
                )
            )

        scored_cards.sort(key=lambda c: (-c.total_score, c.guideline_id))
        selected = scored_cards[:top_n]

        summary: dict[str, int] = {"Level I": 0, "Level II": 0, "Level III": 0, "Level IV": 0}
        for card in selected:
            summary[card.evidence_level] = summary.get(card.evidence_level, 0) + 1

        return Stage4EvidenceResult(evidence_cards=selected, evidence_summary=summary)
