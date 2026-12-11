"""健康时间线的排序、筛选和来源字段归一化烟测。"""

from medgraph_agent.visit_timeline.core import filter_records, group_records_by_date, render_html


def test_timeline_filters_types_normalizes_source_and_sorts_same_day_events():
    records = [
        {
            "id": "symptom-late",
            "date": "2026-05-01T11:30:00+08:00",
            "type": " Symptom ",
            "title": "头痛",
            "source_label": "症状日记",
            "href": "/symptoms/late",
        },
        {
            "id": "lab",
            "date": "2026-05-01",
            "kind": "lab",
            "title": "血常规",
            "source": "检验报告",
        },
        {
            "id": "symptom-early",
            "date": "2026-05-01T09:10:00+08:00",
            "kind": "symptom",
            "title": "头痛",
            "source": "症状日记",
        },
        {
            "id": "exam",
            "date": "2026-05-01",
            "type": "exam",
            "title": "心电图",
            "source_label": "检查单",
        },
    ]

    ordered = filter_records(records)
    assert [record["id"] for record in ordered] == [
        "exam",
        "lab",
        "symptom-early",
        "symptom-late",
    ]
    assert ordered[-1]["kind"] == "symptom"
    assert ordered[-1]["source"] == "症状日记"
    assert ordered[-1]["source_url"] == "/symptoms/late"
    assert 'href="/symptoms/late"' in render_html("测试患者", records)

    labs = filter_records(records, record_types=[" LAB "])
    assert [record["title"] for record in labs] == ["血常规"]

    groups = group_records_by_date(ordered)
    assert [group["date"] for group in groups] == ["2026-05-01"]
    assert [record["id"] for record in groups[0]["records"]] == [
        "exam",
        "lab",
        "symptom-early",
        "symptom-late",
    ]
