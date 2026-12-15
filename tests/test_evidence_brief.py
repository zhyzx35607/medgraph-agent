"""Focused tests for the source-checkable Stage 4 evidence brief."""

from pathlib import Path

from medgraph_agent.cli import main as cli_main
from medgraph_agent.evidence_brief import render_evidence_brief
from medgraph_agent.schemas import EvidenceCard, Stage4EvidenceResult


def _card(**overrides: object) -> EvidenceCard:
    values: dict[str, object] = {
        "guideline_id": "GL-TEST-001",
        "title": "示例指南",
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


def test_render_brief_preserves_traceable_card_fields_and_explicit_url():
    # URL-bearing mappings are accepted at the presentation boundary even
    # though the bundled EvidenceCard schema keeps source as a plain label.
    source = {
        "evidence_cards": [
            {
                **_card().model_dump(),
                "source_url": "https://guidelines.example/GL-TEST-001",
            }
        ],
        "evidence_summary": {"Level I": 1},
    }

    rendered = render_evidence_brief(source, title="测试摘要")

    assert "# 测试摘要" in rendered
    assert "GL-TEST-001" in rendered
    assert "示例专业学会指南" in rendered
    assert "2025" in rendered
    assert "Level I" in rendered
    assert "Grade：High (A)" in rendered
    assert "https://guidelines.example/GL-TEST-001" in rendered
    assert "未提供 URL" not in rendered


def test_render_brief_marks_missing_source_without_inventing_citation():
    card = _card(source="", title="无来源指南")

    rendered = render_evidence_brief(Stage4EvidenceResult(evidence_cards=[card]))

    assert "来源信息缺失" in rendered
    assert "无来源指南" in rendered
    assert "https://" not in rendered


def test_render_brief_marks_empty_stage4_result():
    rendered = render_evidence_brief(Stage4EvidenceResult())

    assert "未检索到可核对的指南证据" in rendered
    assert "## 来源核对" in rendered


def test_render_brief_can_select_guideline_ids_and_reports_unknown_ids():
    source = Stage4EvidenceResult(
        evidence_cards=[_card(), _card(guideline_id="GL-TEST-002", title="第二份指南")]
    )

    rendered = render_evidence_brief(source, selected_ids=["GL-TEST-002", "GL-MISSING"])

    assert "第二份指南" in rendered
    assert "示例指南" not in rendered
    assert "GL-MISSING" in rendered


def test_cli_evidence_brief_exports_markdown(tmp_path: Path):
    output = tmp_path / "evidence-brief.md"

    exit_code = cli_main(
        [
            "evidence-brief",
            "--query",
            "右眼突发剧痛，虹视，角膜水肿，瞳孔散大固定，眼压52mmHg",
            "--output",
            str(output),
        ]
    )

    assert exit_code == 0
    rendered = output.read_text(encoding="utf-8")
    assert rendered.startswith("# 循证证据摘要")
    assert "证据标识：GL-2024-AACG" in rendered

