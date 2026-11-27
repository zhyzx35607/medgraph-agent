"""Stage 4 unit tests: BM25 + entity-weighted evidence-graded guideline retrieval."""

from medgraph_agent.evidence_retriever import EvidenceGuidelineRetriever, tokenize_clinical_text
from medgraph_agent.kg_reasoner import KnowledgeGraphReasoner
from medgraph_agent.phenotype_extractor import ClinicalPhenotypeExtractor


def test_bilingual_tokenizer_handles_chinese_bigrams_and_english():
    tokens = tokenize_clinical_text("Acute Angle-Closure 青光眼眼压")
    assert "acute" in tokens
    assert "青光" in tokens
    assert "光眼" in tokens


def test_aacg_query_retrieves_level_1_glaucoma_guideline_first():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    retriever = EvidenceGuidelineRetriever(reasoner=reasoner)

    text = "右眼突发剧痛，虹视，角膜水肿，瞳孔散大固定，眼压52mmHg"
    s1 = extractor.extract(text)
    s2 = reasoner.reason(s1)
    s4 = retriever.retrieve(text, s1, s2, top_n=3)

    assert len(s4.evidence_cards) >= 1
    assert s4.evidence_cards[0].guideline_id == "GL-2024-AACG"
    assert s4.evidence_cards[0].evidence_level == "Level I"


def test_crao_query_retrieves_crao_and_gca_guidelines():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    retriever = EvidenceGuidelineRetriever(reasoner=reasoner)

    text = "突发无痛性视力丧失，黄斑樱桃红斑，RAPD阳性"
    s1 = extractor.extract(text)
    s2 = reasoner.reason(s1)
    s4 = retriever.retrieve(text, s1, s2, top_n=4)

    gids = {c.guideline_id for c in s4.evidence_cards}
    assert "GL-2023-CRAO" in gids
    assert "GL-2024-GCA" in gids


def test_keratitis_query_retrieves_infectious_keratitis_guideline():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    retriever = EvidenceGuidelineRetriever(reasoner=reasoner)

    text = "配戴隐形眼镜过夜后右眼剧痛畏光，角膜溃疡伴前房积脓"
    s1 = extractor.extract(text)
    s2 = reasoner.reason(s1)
    s4 = retriever.retrieve(text, s1, s2, top_n=3)

    assert s4.evidence_cards[0].guideline_id == "GL-2024-IK"


def test_evidence_summary_counts_match_returned_cards():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    retriever = EvidenceGuidelineRetriever(reasoner=reasoner)

    text = "眼痒，结膜充血，过敏性鼻炎"
    s1 = extractor.extract(text)
    s2 = reasoner.reason(s1)
    s4 = retriever.retrieve(text, s1, s2, top_n=4)

    assert sum(s4.evidence_summary.values()) == len(s4.evidence_cards)


def test_evidence_cards_include_entity_matches():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    retriever = EvidenceGuidelineRetriever(reasoner=reasoner)

    text = "糖尿病视网膜病变微血管瘤与玻璃体积血"
    s1 = extractor.extract(text)
    s2 = reasoner.reason(s1)
    s4 = retriever.retrieve(text, s1, s2, top_n=2)

    assert s4.evidence_cards[0].guideline_id == "GL-2024-DR"
    assert len(s4.evidence_cards[0].matched_diseases) >= 1


def test_evidence_cards_have_monotonic_total_scores():
    extractor = ClinicalPhenotypeExtractor()
    reasoner = KnowledgeGraphReasoner(extractor=extractor)
    retriever = EvidenceGuidelineRetriever(reasoner=reasoner)

    text = "飞蚊症，闪光感，幕样视野遮挡"
    s1 = extractor.extract(text)
    s2 = reasoner.reason(s1)
    s4 = retriever.retrieve(text, s1, s2, top_n=4)

    scores = [c.total_score for c in s4.evidence_cards]
    assert scores == sorted(scores, reverse=True)
