"""Exercise fixture loading, range filtering, edits, and source links through the workbench API."""

from fastapi.testclient import TestClient

from medgraph_agent.web.app import app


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
    assert "Your note (user-entered)" in result["markdown"]
    assert all(f'href="{target}"' in result["html"] for target in anchors)
