from __future__ import annotations

from medgraph_agent.cli import main


def test_visit_question_cli_create_edit_add_and_export(tmp_path) -> None:
    source = tmp_path / "selected-notes.txt"
    source.write_text(
        "\nA1c 8.2% recorded on 2026-10-02.\n",
        encoding="utf-8",
    )
    draft = tmp_path / "visit-questions.json"
    markdown = tmp_path / "visit-questions.md"
    html = tmp_path / "visit-questions.html"

    assert main(
        [
            "visit-questions",
            "create",
            str(source),
            "--output",
            str(draft),
            "--title",
            "Next visit",
            "--suggestion",
            "Could we review what matters most before the next appointment?",
        ]
    ) == 0
    assert draft.is_file()

    assert main(
        [
            "visit-questions",
            "edit",
            str(draft),
            "--id",
            "Q001",
            "--text",
            "What should I ask about this A1c result?",
            "--priority",
            "high",
        ]
    ) == 0
    assert main(
        [
            "visit-questions",
            "add",
            str(draft),
            "--text",
            "Should we review <script>alert('x')</script> together?",
            "--priority",
            "low",
        ]
    ) == 0

    assert main(
        ["visit-questions", "export", str(draft), "--format", "markdown", "--output", str(markdown)]
    ) == 0
    assert main(["visit-questions", "export", str(draft), "--format", "html", "--output", str(html)]) == 0

    markdown_text = markdown.read_text(encoding="utf-8")
    assert "Next visit" in markdown_text
    assert "A1c 8.2% recorded on 2026-10-02." in markdown_text
    assert "selected-notes.txt:2" in markdown_text
    assert "Your question" in markdown_text
    assert "Could we review what matters most before the next appointment?" in markdown_text
    assert "What should I ask about this A1c result?" in markdown_text
    assert "Should we review <script>alert('x')</script> together?" in markdown_text
    # The edited high-priority question comes before the uncited normal-priority suggestion,
    # which comes before the low-priority added question.
    assert markdown_text.index("What should I ask about this A1c result?") < markdown_text.index(
        "Could we review what matters most"
    ) < markdown_text.index("Should we review <script>")

    html_text = html.read_text(encoding="utf-8")
    assert "A1c 8.2% recorded on 2026-10-02." in html_text
    assert "selected-notes.txt:2" in html_text
    assert "@media print" in html_text
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;" in html_text
    assert "<script>alert('x')</script>" not in html_text
