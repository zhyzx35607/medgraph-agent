from medgraph_agent.visit_summary import (
    assemble_visit_summary,
    discover_records,
    render_html,
    render_markdown,
)


def test_assembles_date_filtered_facts_with_separate_edits_and_export_links():
    records = [
        {
            "id": "visit-note",
            "kind": "note",
            "date": "2025-04-01",
            "source": "notes/visit.txt",
            "text": (
                "Reason for visit: fatigue\n"
                "Allergies: penicillin\n"
                "Relevant history: asthma\n"
                "On 2025-03-20, started iron after low ferritin was noted.\n"
                "On 2025-04-01, fatigue improved.\n"
            ),
        },
        {
            "id": "lab-apr",
            "kind": "lab",
            "date": "2025-04-01",
            "source": "labs/results.csv · row 2",
            "text": "Ferritin: 18 ng/mL (reference 20–200)",
        },
        {
            "id": "med-apr",
            "kind": "medication",
            "date": "2025-04-01",
            "source": "medications/list.csv · row 2",
            "text": "Oral iron 325 mg daily — active per medication list",
        },
    ]

    packet = assemble_visit_summary(
        records,
        "2025-03-25",
        "2025-04-05",
        {"reason_for_visit": "Review fatigue and iron use."},
    )
    sections = {section["id"]: section for section in packet["sections"]}

    assert packet["title"] == "就诊摘要"
    assert sections["reason_for_visit"]["title"] == "就诊原因"
    assert sections["reason_for_visit"]["facts"][0]["citation"]["record_id"] == "visit-note"
    assert sections["reason_for_visit"]["user_notes"] == "Review fatigue and iron use."
    assert len(sections["timeline_highlights"]["facts"]) == 1
    assert sections["timeline_highlights"]["facts"][0]["citation"]["date"] == "2025-04-01"
    assert sections["recent_results"]["facts"][0]["text"].startswith("Ferritin")
    assert sections["current_medications"]["facts"][0]["citation"]["href"].startswith("#source-med-apr-")
    assert sections["allergies"]["facts"][0]["text"] == "penicillin"
    assert sections["relevant_history"]["facts"][0]["text"] == "asthma"

    markdown = render_markdown(packet)
    html = render_html(packet)
    assert "本人补充：" in markdown
    assert "检查记录" in markdown
    assert "labs/results.csv · row 2 · 2025-04-01" in markdown
    assert "#source-visit-note-" in markdown
    assert 'id="source-visit-note-' in html
    assert "本人补充：" in html
    assert '<html lang="zh-CN">' in html
    assert "打印 / 保存为 PDF" in html
    assert "window.print()" in html


def test_patient_detail_records_keep_dates_sources_and_chronological_order():
    packet = assemble_visit_summary([
        {
            "id": "exam-later",
            "kind": "exam",
            "date": "2025-05-03",
            "source": "个人记录 / 检查",
            "title": "血常规",
            "summary": "血红蛋白 120 g/L",
        },
        {
            "id": "visit-earlier",
            "kind": "visit",
            "date": "2025-04-28",
            "source": "个人记录 / 就诊",
            "title": "门诊复诊",
            "summary": "记录持续疲劳",
        },
    ])

    timeline = next(section for section in packet["sections"] if section["id"] == "timeline_highlights")
    assert [fact["citation"]["date"] for fact in timeline["facts"]] == ["2025-04-28", "2025-05-03"]
    assert [fact["citation"]["source"] for fact in timeline["facts"]] == ["个人记录 / 就诊", "个人记录 / 检查"]
    assert timeline["facts"][0]["text"] == "门诊复诊：记录持续疲劳"
    assert timeline["facts"][1]["text"] == "血常规：血红蛋白 120 g/L"


def test_symptom_diary_records_remain_source_linked_timeline_facts():
    packet = assemble_visit_summary([
        {
            "id": "symptom:entry-1",
            "kind": "symptom",
            "date": "2025-05-02T09:30:00",
            "source": "症状日记（本人自述）",
            "title": "头痛",
            "summary": "程度：4/10（本人自述）；持续：30 分钟",
        },
    ])

    timeline = next(section for section in packet["sections"] if section["id"] == "timeline_highlights")
    fact = timeline["facts"][0]
    assert fact["text"] == "头痛：程度：4/10（本人自述）；持续：30 分钟"
    assert fact["kind"] == "个人症状记录"
    assert fact["citation"]["date"] == "2025-05-02"
    assert fact["citation"]["source"] == "症状日记（本人自述）"
    assert packet["sources"][0]["id"] == "symptom:entry-1"


def test_record_dates_accept_iso_timestamps_but_not_valid_date_prefixes():
    packet = assemble_visit_summary([
        {
            "id": "timestamped-exam",
            "kind": "exam",
            "date": "2025-05-02T09:30:00Z",
            "source": "个人检查记录",
            "title": "血常规",
            "summary": "血红蛋白 120 g/L",
        },
        {
            "id": "malformed-date-exam",
            "kind": "exam",
            "date": "2025-05-03-extra",
            "source": "个人检查记录",
            "title": "电解质",
            "summary": "钠 140 mmol/L",
        },
    ], "2025-05-01", "2025-05-05")

    timeline = next(section for section in packet["sections"] if section["id"] == "timeline_highlights")
    assert [fact["citation"]["date"] for fact in timeline["facts"]] == ["2025-05-02", "Unknown"]


def test_health_metric_records_keep_date_source_citation_and_source_url():
    packet = assemble_visit_summary([
        {
            "id": "metric:weight-1",
            "kind": "metric",
            "date": "2025-05-02",
            "source": "个人健康指标记录（本人记录）",
            "source_url": "https://records.example/metrics/weight-1",
            "title": "体重",
            "summary": "68 kg",
        },
        {
            "id": "metric:weight-2",
            "kind": "metric",
            "date": "2025-05-10",
            "source": "个人健康指标记录（本人记录）",
            "title": "体重",
            "summary": "67 kg",
        },
    ], "2025-05-01", "2025-05-05")

    timeline = next(section for section in packet["sections"] if section["id"] == "timeline_highlights")
    assert len(timeline["facts"]) == 1
    fact = timeline["facts"][0]
    assert fact["text"] == "体重：68 kg"
    assert fact["kind"] == "健康指标记录"
    assert fact["citation"]["record_id"] == "metric:weight-1"
    assert fact["citation"]["date"] == "2025-05-02"
    assert fact["citation"]["source"] == "个人健康指标记录（本人记录）"
    assert packet["sources"][0]["source_url"] == "https://records.example/metrics/weight-1"


def test_source_urls_are_carried_and_escaped_in_both_exports():
    packet = assemble_visit_summary([
        {
            "id": "http-record",
            "kind": "exam",
            "date": "2025-05-03",
            "source": "个人检查记录",
            "source_url": "http://records.example/exam?id=7&view=full",
            "title": "血常规",
            "summary": "血红蛋白 120 g/L",
        },
        {
            "id": "https-record",
            "kind": "visit",
            "date": "2025-05-04",
            "source": "个人就诊记录",
            "source_url": 'https://records.example/visit?id="8"&view=full',
            "title": "门诊复诊",
            "summary": "记录持续疲劳",
        },
    ])

    sources = {source["id"]: source for source in packet["sources"]}
    assert sources["http-record"]["source_url"] == "http://records.example/exam?id=7&view=full"
    assert sources["https-record"]["source_url"] == 'https://records.example/visit?id="8"&view=full'

    markdown = render_markdown(packet)
    html = render_html(packet)
    assert "[打开原始记录](<http://records.example/exam?id=7&view=full>)" in markdown
    assert "[打开原始记录](<https://records.example/visit?id=%228%22&view=full>)" in markdown
    assert 'href="http://records.example/exam?id=7&amp;view=full"' in html
    assert 'href="https://records.example/visit?id=&quot;8&quot;&amp;view=full"' in html


def test_unsafe_source_urls_are_not_included_in_packet_or_exports():
    packet = assemble_visit_summary([
        {
            "id": "unsafe-record",
            "kind": "exam",
            "date": "2025-05-03",
            "source": "导入检查记录",
            "source_url": "javascript:alert(1)",
            "title": "检查结果",
            "summary": "原始摘要",
        },
    ])

    assert "source_url" not in packet["sources"][0]
    assert "javascript:" not in render_markdown(packet)
    assert "javascript:" not in render_html(packet)
    assert "打开原始记录" not in render_html(packet)


def test_html_export_rebuilds_citation_links_as_local_source_anchors():
    packet = assemble_visit_summary([{
        "id": "record-1",
        "kind": "exam",
        "date": "2025-05-03",
        "source": "个人检查记录",
        "title": "血常规",
        "summary": "血红蛋白 120 g/L",
    }])
    section = next(section for section in packet["sections"] if section["id"] == "timeline_highlights")
    section["facts"][0]["citation"]["href"] = "javascript:alert(1)"

    html = render_html(packet)

    assert "javascript:" not in html
    assert 'href="#source-record-1-' in html


def test_discovers_individual_json_source_records(tmp_path):
    record_path = tmp_path / "lab.json"
    record_path.write_text(
        '{"id":"cbc-1","kind":"lab","date":"2025-02-03",'
        '"source":"lab.csv · row 4","text":"Hemoglobin: 12 g/dL",'
        '"source_url":"https://records.example/labs/cbc-1"}',
        encoding="utf-8",
    )

    assert discover_records(tmp_path) == [{
        "id": "cbc-1",
        "kind": "lab",
        "date": "2025-02-03",
        "source": "lab.csv · row 4",
        "text": "Hemoglobin: 12 g/dL",
        "source_url": "https://records.example/labs/cbc-1",
    }]
