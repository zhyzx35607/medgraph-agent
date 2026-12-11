"""Exercise fixture loading, range filtering, edits, and source links through the workbench API."""

from fastapi.testclient import TestClient

from medgraph_agent.web.app import app, create_app


def test_fixture_visit_summary_round_trips_citations_and_user_notes():
    client = TestClient(app)
    records = client.get("/api/visit-summary/sample").json()["records"]

    response = client.post(
        "/api/visit-summary",
        json={
            "records": records,
            "start_date": "2024-10-10",
            "end_date": "2024-10-13",
            "edits": {"reason_for_visit": "Review persistent blurred vision."},
        },
    )

    assert response.status_code == 200
    result = response.json()
    sections = {section["id"]: section for section in result["packet"]["sections"]}
    assert sections["reason_for_visit"]["user_notes"] == "Review persistent blurred vision."
    assert sections["recent_results"]["facts"]
    assert sections["current_medications"]["facts"]
    assert sections["allergies"]["facts"]
    assert sections["relevant_history"]["facts"]

    citations = [fact["citation"] for section in sections.values() for fact in section["facts"]]
    anchors = {f"#source-{source['anchor_id']}" for source in result["packet"]["sources"]}
    assert citations and all(citation["href"] in anchors for citation in citations)
    assert "Routine blood count" not in result["markdown"]
    assert "本人补充" in result["markdown"]
    assert all(f'href="{target}"' in result["html"] for target in anchors)


def test_personal_records_generate_an_editable_print_preview(tmp_path):
    patient_id = "demo-linlan"
    other_patient_id = "demo-zhoucen"
    start_date = "2026-05-01"
    end_date = "2026-05-03"

    with TestClient(create_app(visit_timeline_path=tmp_path / "timeline.sqlite3")) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert all(
            element_id in page.text
            for element_id in (
                'id="visitSummaryPanel"',
                'id="buildVisitSummaryBtn"',
                'id="openVisitSummaryHtmlBtn"',
            )
        )

        created = []
        for record in (
            {
                "date": "2026-05-02",
                "kind": "exam",
                "title": "血常规复查",
                "institution": "烟测市第一医院",
                "summary": "按医生安排完成复查",
            },
            {
                "date": "2026-04-30",
                "kind": "visit",
                "title": "范围外记录",
                "institution": "烟测门诊",
                "summary": "不应进入本次摘要",
            },
        ):
            response = client.post(
                "/api/visit-timeline/entries",
                json={"patient_id": patient_id, **record},
            )
            assert response.status_code == 200
            created.append(response.json()["entry"])

        other_patient_record = client.post(
            "/api/visit-timeline/entries",
            json={
                "patient_id": other_patient_id,
                "date": "2026-05-02",
                "kind": "exam",
                "title": "另一位患者的记录",
                "institution": "烟测市第二医院",
                "summary": "不能进入当前患者的摘要",
            },
        )
        assert other_patient_record.status_code == 200

        listing = client.get(
            "/api/visit-timeline",
            params={
                "patient_id": patient_id,
                "start_date": start_date,
                "end_date": end_date,
            },
        )
        assert listing.status_code == 200
        records = listing.json()["records"]
        selected = next(record for record in records if record["id"] == f"personal:{created[0]['id']}")
        assert selected["date"] == "2026-05-02"
        assert selected["source"] == "烟测市第一医院"
        assert all(record["id"] != f"personal:{created[1]['id']}" for record in records)

        response = client.post(
            "/api/visit-summary/personal",
            json={
                "patient_id": patient_id,
                "selected_record_ids": [selected["id"]],
                "start_date": start_date,
                "end_date": end_date,
                "edits": {"reason_for_visit": "请医生核对复查安排。"},
            },
        )
        foreign_record_id = f"personal:{other_patient_record.json()['entry']['id']}"
        cross_patient = client.post(
            "/api/visit-summary/personal",
            json={
                "patient_id": patient_id,
                "selected_record_ids": [foreign_record_id],
                "start_date": start_date,
                "end_date": end_date,
            },
        )
        outside_range = client.post(
            "/api/visit-summary/personal",
            json={
                "patient_id": patient_id,
                "selected_record_ids": [selected["id"]],
                "start_date": start_date,
                "end_date": "2026-05-01",
            },
        )

    assert response.status_code == 200
    assert cross_patient.status_code == 422
    assert outside_range.status_code == 422
    result = response.json()
    facts = [
        fact
        for section in result["packet"]["sections"]
        for fact in section["facts"]
    ]
    assert len(facts) == 1
    assert facts[0]["citation"]["date"] == "2026-05-02"
    assert facts[0]["citation"]["source"] == "烟测市第一医院"
    assert "血常规复查：按医生安排完成复查" == facts[0]["text"]
    assert result["packet"]["sources"][0]["id"] == selected["id"]
    assert "请医生核对复查安排。" in result["html"]
    assert "window.print()" in result["html"]
    assert "烟测市第一医院 · 2026-05-02" in result["html"]
    assert result["records"][0]["id"] == selected["id"]
    assert result["records"][0]["date"] == "2026-05-02"
    assert result["records"][0]["source"] == "烟测市第一医院"
