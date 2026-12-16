from datetime import datetime

from medgraph_agent.report_glossary import read_report


def test_occurrences_keep_original_text_and_offsets():
    text = "BP was elevated. Mild edema was noted."

    result = read_report(text, "Synthetic report")

    assert result["text"] == text
    assert result["source"] == "Synthetic report"
    assert [(item["term"], text[item["start"]:item["end"]]) for item in result["occurrences"]] == [
        ("BP", "BP"), ("edema", "edema")
    ]
    assert result["occurrences"][0]["excerpt"] == "BP was elevated."


def test_occurrence_offsets_remain_exact_after_non_bmp_characters():
    text = "💬 Hypertension was noted."

    occurrence = read_report(text)["occurrences"][0]

    assert text[occurrence["start"]:occurrence["end"]] == "Hypertension"


def test_ambiguous_and_unresolved_abbreviations_are_not_guessed():
    result = read_report("History lists MS and XYZ.")

    assert [(term["label"], term["status"]) for term in result["terms"]] == [
        ("MS", "ambiguous"), ("XYZ", "unresolved")
    ]
    assert all(term["source_url"] is None for term in result["terms"])


def test_explanations_include_source_link_and_retrieval_date():
    result = read_report("The patient has hypertension.")
    term = result["terms"][0]

    assert term["status"] == "explained"
    assert term["source"] == "MedlinePlus, U.S. National Library of Medicine"
    assert term["source_url"].startswith("https://medlineplus.gov/")
    assert term["retrieved_at"] == datetime.now().astimezone().date().isoformat()
