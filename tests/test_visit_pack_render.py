from medgraph_agent.visit_pack.render import render_visit_pack_html


def test_visit_pack_preview_renders_sections_selection_controls_and_safe_source_links():
    html = render_visit_pack_html(
        {
            "patient_name": "示例患者",
            "generated_on": "2025-04-05",
            "start_date": "2025-02-01",
            "end_date": "2025-02-28",
            "visits": [{"date": "2025-02-10", "kind": "visit", "title": "复诊 <记录>", "detail_url": "/api/visit-timeline/entries/v1?patient_id=p1"}],
            "medications": [{"medication_name": "本人记录的药物", "dose": "每日一次", "active": True}],
            "questions": [{"text": "向医生询问的问题", "visit_date": "2025-03-01", "topic": "复诊", "detail_url": "https://untrusted.example/"}],
        }
    )

    assert "资料生成日期：2025-04-05" in html
    assert all(title in html for title in ("近期记录", "当前用药", "问题清单"))
    assert "复诊 &lt;记录&gt;" in html and "本人记录的药物" in html and "向医生询问的问题" in html
    assert 'href="/api/visit-timeline/entries/v1?patient_id=p1"' in html
    assert "untrusted.example" not in html
    assert 'class="include-control"' in html and 'id="printButton"' in html
