"""Core tests for selected evidence RIS rendering."""

import pytest

from medgraph_agent.evidence_ris import render_selected_evidence_ris
from medgraph_agent.schemas import EvidenceCard, Stage4EvidenceResult


def _card(guideline_id: str, title: str, **overrides: object) -> EvidenceCard:
    values: dict[str, object] = {
        "guideline_id": guideline_id,
        "title": title,
        "source": "示例专业学会指南",
        "year": 2025,
        "evidence_level": "Level I",
        "grade": "High (A)",
        "bm25_score": 1.2,
        "entity_boost": 0.5,
        "total_score": 1.7,
        "matched_diseases": ["示例疾病"],
        "matched_phenotypes": ["示例表型"],
        "key_points": "保留原指南要点。",
        "differential_pearls": "保留原指南鉴别提示。",
    }
    values.update(overrides)
    return EvidenceCard.model_validate(values)


def _record_blocks(ris: str) -> list[str]:
    return [block for block in ris.split("\n\n") if block]


def test_ris_renders_explicit_bibliographic_metadata():
    card = _card(
        "GL-TEST-001",
        "示例循证指南",
        authors=["王明", "Chen Li"],
        journal="眼科学杂志",
        doi="10.1234/example.2025.001",
        source_url="https://guidelines.example/GL-TEST-001",
    )

    rendered = render_selected_evidence_ris(Stage4EvidenceResult(evidence_cards=[card]))

    assert rendered.splitlines() == [
        "TY  - RPRT",
        "ID  - GL-TEST-001",
        "AU  - 王明",
        "AU  - Chen Li",
        "TI  - 示例循证指南",
        "JF  - 眼科学杂志",
        "T2  - 示例专业学会指南",
        "PY  - 2025",
        "DO  - 10.1234/example.2025.001",
        "UR  - https://guidelines.example/GL-TEST-001",
        "ER  -",
    ]


def test_ris_does_not_infer_doi_from_url_or_other_fields():
    card = _card(
        "GL-TEST-002",
        "无 DOI 的指南",
        source_url="https://doi.org/10.1234/example.2025.002",
    )

    rendered = render_selected_evidence_ris(Stage4EvidenceResult(evidence_cards=[card]))

    assert "UR  - https://doi.org/10.1234/example.2025.002" in rendered
    assert "DO  -" not in rendered


def test_ris_renders_supplied_authors_journal_and_doi():
    card = _card(
        "GL-TEST-002",
        "另一条指南",
        authors=["第一作者", "第二作者"],
        journal="中华眼科杂志",
        doi="10.1234/example.2025.02",
    )

    rendered = render_selected_evidence_ris(Stage4EvidenceResult(evidence_cards=[card]))

    assert "AU  - 第一作者" in rendered
    assert "AU  - 第二作者" in rendered
    assert "JF  - 中华眼科杂志" in rendered
    assert "DO  - 10.1234/example.2025.02" in rendered


def test_ris_selection_deduplicates_ids_and_cards_in_source_order():
    source = Stage4EvidenceResult(
        evidence_cards=[
            _card("GL-A", "指南 A"),
            _card("GL-B", "指南 B"),
            _card("GL-A", "重复的指南 A"),
            _card("GL-C", "未选择的指南 C"),
        ]
    )

    rendered = render_selected_evidence_ris(
        source,
        selected_ids=["GL-B", "GL-A", "GL-B"],
    )

    blocks = _record_blocks(rendered)
    assert len(blocks) == 2
    assert [
        next(line.removeprefix("TI  - ") for line in block.splitlines() if line.startswith("TI  - "))
        for block in blocks
    ] == ["指南 A", "指南 B"]
    assert "重复的指南 A" not in rendered
    assert "未选择的指南 C" not in rendered


def test_ris_returns_empty_text_for_empty_selection_and_rejects_unknown_ids():
    source = Stage4EvidenceResult(evidence_cards=[_card("GL-A", "指南 A")])

    assert render_selected_evidence_ris(source, selected_ids=[]) == ""

    with pytest.raises(ValueError, match="GL-MISSING"):
        render_selected_evidence_ris(source, selected_ids=["GL-A", "GL-MISSING"])
