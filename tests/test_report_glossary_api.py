from fastapi.testclient import TestClient

from medgraph_agent.web.app import create_app


def test_glossary_is_reopened_after_restart_and_exports_sources_and_excerpts(tmp_path):
    storage_path = tmp_path / "report-glossaries.json"
    report_text = "Fictional report: hypertension was noted. MRI was performed. MS appears without context."
    owner_id = "1" * 32
    headers = {"X-Report-Glossary-Owner": owner_id}
    first_client = TestClient(create_app(report_glossary_path=storage_path))

    opened = first_client.post(
        "/api/report-glossary/read",
        json={"text": report_text, "source": "Synthetic report"},
        headers=headers,
    ).json()
    assert opened["text"] == report_text
    assert all(report_text[item["start"]:item["end"]] == item["term"] for item in opened["occurrences"])
    terms = {item["label"]: item for item in opened["terms"]}
    assert terms["Hypertension"]["status"] == "explained"
    assert terms["MS"]["status"] == "ambiguous"

    saved = first_client.post(
        "/api/report-glossary/glossaries",
        json={
            "document_id": opened["document_id"],
            "selected_term_ids": [terms["Hypertension"]["id"], terms["MS"]["id"]],
        },
        headers=headers,
    ).json()
    assert storage_path.exists()
    assert storage_path.stat().st_mode & 0o777 == 0o600

    restarted_client = TestClient(create_app(report_glossary_path=storage_path))
    saved_list = restarted_client.get("/api/report-glossary/glossaries", headers=headers).json()
    assert saved_list[0]["id"] == saved["id"]
    assert restarted_client.get("/api/report-glossary/glossaries", headers={
        "X-Report-Glossary-Owner": "2" * 32,
    }).json() == []
    assert restarted_client.get(
        f"/api/report-glossary/glossaries/{saved['id']}",
        headers={"X-Report-Glossary-Owner": "2" * 32},
    ).status_code == 404
    reopened = restarted_client.get(
        f"/api/report-glossary/glossaries/{saved['id']}", headers=headers
    ).json()
    assert [item["label"] for item in reopened["terms"]] == ["Hypertension", "MS"]
    assert reopened["terms"][0]["excerpts"][0]["excerpt"] == "Fictional report: hypertension was noted."

    download = restarted_client.get(
        f"/api/report-glossary/glossaries/{saved['id']}/export", headers=headers
    )
    assert download.status_code == 200
    assert "attachment" in download.headers["content-disposition"]
    assert "Plain-language term definitions" in download.text
    assert "Blood pressure that stays higher than the healthy range over time." in download.text
    assert "https://medlineplus.gov/highbloodpressure.html" in download.text
    assert "Retrieved " in download.text
    assert "Fictional report: hypertension was noted." in download.text
    assert "This abbreviation has more than one possible meaning." in download.text
    assert "do not interpret this report for an individual or provide a diagnosis" in download.text
