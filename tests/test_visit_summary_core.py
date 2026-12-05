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
    assert "Your note (user-entered)" in markdown
    assert "#source-visit-note-" in markdown
    assert 'id="source-visit-note-' in html
    assert "Your note (user-entered)" in html
    assert "window.print()" in html


def test_discovers_individual_json_source_records(tmp_path):
    record_path = tmp_path / "lab.json"
    record_path.write_text(
        '{"id":"cbc-1","kind":"lab","date":"2025-02-03",'
        '"source":"lab.csv · row 4","text":"Hemoglobin: 12 g/dL"}',
        encoding="utf-8",
    )

    assert discover_records(tmp_path) == [{
        "id": "cbc-1",
        "kind": "lab",
        "date": "2025-02-03",
        "source": "lab.csv · row 4",
        "text": "Hemoglobin: 12 g/dL",
    }]
