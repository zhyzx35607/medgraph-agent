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

    assert response.status_code == 200, response.text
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
                "date": "2026-05-01",
                "kind": "visit",
                "title": "门诊复诊记录",
                "institution": "烟测市门诊",
                "summary": "按计划复诊",
            },
            {
                "date": "2026-05-02",
                "kind": "exam",
                "title": "血常规复查",
                "institution": "烟测市第一医院",
                "summary": "按医生安排完成复查",
            },
            {
                "date": "2026-05-03",
                "kind": "treatment",
                "title": "伤口换药",
                "institution": "烟测市第二医院",
                "summary": "完成伤口换药",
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
        selected_exam = next(record for record in records if record["id"] == f"personal:{created[1]['id']}")
        selected_treatment = next(record for record in records if record["id"] == f"personal:{created[2]['id']}")
        assert selected_exam["date"] == "2026-05-02"
        assert selected_exam["source"] == "烟测市第一医院"
        assert selected_treatment["date"] == "2026-05-03"
        assert selected_treatment["source"] == "烟测市第二医院"
        assert all(record["id"] != f"personal:{created[3]['id']}" for record in records)

        response = client.post(
            "/api/visit-summary/personal",
            json={
                "patient_id": patient_id,
                "selected_record_ids": [selected_exam["id"], selected_treatment["id"]],
                "start_date": start_date,
                "end_date": end_date,
                "edits": {
                    "reason_for_visit": "请医生核对复查安排。",
                    "timeline_highlights": "本人补充伤口恢复情况。",
                },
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
                "selected_record_ids": [selected_exam["id"]],
                "start_date": start_date,
                "end_date": "2026-05-01",
            },
        )

    assert response.status_code == 200
    assert cross_patient.status_code == 422
    assert outside_range.status_code == 422
    result = response.json()
    sections = {section["id"]: section for section in result["packet"]["sections"]}
    assert sections["reason_for_visit"]["user_notes"] == "请医生核对复查安排。"
    assert sections["timeline_highlights"]["user_notes"] == "本人补充伤口恢复情况。"
    facts = [
        fact
        for section in result["packet"]["sections"]
        for fact in section["facts"]
    ]
    citations = {fact["citation"]["record_id"]: fact["citation"] for fact in facts}
    assert len(facts) == 2
    assert citations[selected_exam["id"]]["date"] == "2026-05-02"
    assert citations[selected_exam["id"]]["source"] == "烟测市第一医院"
    assert citations[selected_treatment["id"]]["date"] == "2026-05-03"
    assert citations[selected_treatment["id"]]["source"] == "烟测市第二医院"
    assert {
        fact["text"] for fact in facts
    } == {"血常规复查：按医生安排完成复查", "伤口换药：完成伤口换药"}
    assert {source["id"] for source in result["packet"]["sources"]} == {
        selected_exam["id"], selected_treatment["id"]
    }
    assert "请医生核对复查安排。" in result["html"]
    assert "本人补充伤口恢复情况。" in result["html"]
    assert "window.print()" in result["html"]
    assert "烟测市第一医院 · 2026-05-02" in result["html"]
    assert "烟测市第二医院 · 2026-05-03" in result["html"]
    assert {record["id"] for record in result["records"]} == {
        selected_exam["id"], selected_treatment["id"]
    }


def test_personal_medication_list_records_keep_dates_sources_and_patient_scope(tmp_path):
    patient_id = "demo-linlan"
    other_patient_id = "demo-zhoucen"

    with TestClient(
        create_app(
            medication_list_path=tmp_path / "medication-list.sqlite3",
            visit_timeline_path=tmp_path / "timeline.sqlite3",
        )
    ) as client:
        dated_entry = client.post(
            "/api/medication-list",
            json={
                "patient_id": patient_id,
                "medication_name": "烟测虚构降压药",
                "dose": "5 毫克",
                "frequency": "每日一次",
                "start_date": "2026-05-01",
                "notes": "本人记录的服药备注",
            },
        )
        fallback_entry = client.post(
            "/api/medication-list",
            json={
                "patient_id": patient_id,
                "medication_name": "烟测虚构维生素",
                "dose": "1 片",
                "frequency": "每日一次",
            },
        )
        foreign_entry = client.post(
            "/api/medication-list",
            json={
                "patient_id": other_patient_id,
                "medication_name": "不应泄露的药物",
                "dose": "1 片",
                "frequency": "每日一次",
                "start_date": "2026-05-02",
            },
        )
        assert dated_entry.status_code == fallback_entry.status_code == foreign_entry.status_code == 200
        dated = dated_entry.json()["entry"]
        fallback = fallback_entry.json()["entry"]
        foreign = foreign_entry.json()["entry"]

        listing = client.get("/api/visit-timeline", params={"patient_id": patient_id})
        records = listing.json()["records"]
        dated_record = next(record for record in records if record["id"] == f"medication-list:{dated['id']}")
        fallback_record = next(record for record in records if record["id"] == f"medication-list:{fallback['id']}")
        assert dated_record["date"] == "2026-05-01"
        assert fallback_record["date"] == fallback["created_at"][:10]
        assert dated_record["source"] == "个人用药清单（本人记录）"
        assert f"?patient_id={patient_id}" in dated_record["source_url"]
        assert all(foreign["id"] not in record["id"] for record in records)
        start_date = min(dated_record["date"], fallback_record["date"])
        end_date = max(dated_record["date"], fallback_record["date"])

        response = client.post(
            "/api/visit-summary/personal",
            json={
                "patient_id": patient_id,
                "selected_record_ids": [dated_record["id"], fallback_record["id"]],
                "start_date": start_date,
                "end_date": end_date,
            },
        )
        cross_patient = client.post(
            "/api/visit-summary/personal",
            json={
                "patient_id": patient_id,
                "selected_record_ids": [f"medication-list:{foreign['id']}"],
                "start_date": start_date,
                "end_date": end_date,
            },
        )

    assert response.status_code == 200, response.text
    assert cross_patient.status_code == 422
    result = response.json()
    medication_facts = next(
        section["facts"]
        for section in result["packet"]["sections"]
        if section["id"] == "current_medications"
    )
    assert len(medication_facts) == 2
    citations = {fact["citation"]["record_id"]: fact["citation"] for fact in medication_facts}
    assert citations[dated_record["id"]]["date"] == "2026-05-01"
    assert citations[fallback_record["id"]]["date"] == fallback["created_at"][:10]
    assert all(fact["kind"] == "个人用药清单（本人记录）" for fact in medication_facts)
    assert "本人记录的服药备注" in result["html"]
    assert "不应泄露的药物" not in result["html"]
    assert any(source["id"] == dated_record["id"] for source in result["packet"]["sources"])
