"""Exercise the patient brief through the source-backed workbench API."""

import re
from html import escape

from fastapi.testclient import TestClient

from medgraph_agent.web.app import app


def test_sample_brief_keeps_facts_cited_and_questions_separate():
    client = TestClient(app)
    sample = client.get("/api/treatment-timeline/sample").json()
    timeline = client.post(
        "/api/treatment-timeline",
        json={"text": sample["text"], "source": sample["source"]},
    ).json()
    consultation = client.post(
        "/api/consult", json={"clinical_text": sample["text"]}
    ).json()
    guideline = consultation["stage4_evidence"]["evidence_cards"][0]
    assert guideline["guideline_id"] == "GL-2024-AACG"
    discussion_question = "DISCUSS: What should I ask my care team next?"

    response = client.post(
        "/api/patient-brief",
        json={
            "timeline_text": sample["text"],
            "timeline_source": sample["source"],
            "event_indexes": list(range(len(timeline["events"]))),
            "guideline_ids": [guideline["guideline_id"]],
            "questions": [discussion_question],
            "sections": {"current_status": "Reviewed with my clinician"},
        },
    )
    assert response.status_code == 200
    result = response.json()
    sections = result["brief"]["sections"]
    facts = [fact for section in sections for fact in section["facts"]]
    evidence = [item for section in sections for item in section["evidence"]]
    questions = [question for section in sections for question in section["questions"]]
    timeline_quotes = {event["source_quote"] for event in timeline["events"]}
    source_articles = {
        match.group(1): match.group(2)
        for match in re.finditer(
            r'<article class="item" id="(source-\d+)">(.*?)</article>', result["html"], re.DOTALL
        )
    }

    assert result["brief"]["notice"] in result["html"]
    assert result["brief"]["notice"] in result["text"]
    assert facts and len(evidence) == 1
    for fact in facts:
        citation = fact["citation"]
        assert citation["quote"]
        assert citation["reference"]
        assert citation["uncertainty"]
        assert citation["quote"] in timeline_quotes
        _assert_html_claim_links_to_source(fact["text"], citation["quote"], result["html"], source_articles)
    excerpt = evidence[0]
    assert excerpt["text"] == guideline["key_points"]
    assert excerpt["citation"]["date"] == str(guideline["year"])
    assert excerpt["citation"]["evidence_level"] == guideline["evidence_level"]
    assert excerpt["citation"]["grade"] == guideline["grade"]
    _assert_html_claim_links_to_source(
        excerpt["text"], excerpt["citation"]["quote"], result["html"], source_articles
    )
    assert any(question["text"] == discussion_question for question in questions)
    assert all(discussion_question not in fact["text"] for fact in facts)
    assert discussion_question in result["text"]
    assert result["brief"]["sections"][0]["intro"] == "Reviewed with my clinician"


def _assert_html_claim_links_to_source(claim, quote, rendered, source_articles):
    escaped_claim = escape(claim)
    article = next(
        block for block in re.findall(r'<article class="item">(.*?)</article>', rendered, re.DOTALL)
        if f"<p>{escaped_claim}</p>" in block
    )
    link = re.search(r'href="#(source-\d+)"', article)
    assert link
    assert escape(quote) in source_articles[link.group(1)]
