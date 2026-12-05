#!/usr/bin/env python3
"""Exercise visit-summary creation, editing, citations, and exports with fictional records."""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "medgraph_agent" / "visit_summary" / "fixtures" / "riley"
SELECTED_RECORDS = (
    "emergency-note-2024-10-11",
    "follow-up-note-2024-10-12",
    "eye-pressure-lab-2024-10-12",
    "timolol-active-2024-10-11",
)
EDITED_REASON = "Review persistent blurred vision and right-eye pressure."


def run_cli(*arguments: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "medgraph_agent.cli", *arguments],
        cwd=ROOT,
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode:
        raise AssertionError(
            f"Command failed: python -m medgraph_agent.cli {' '.join(arguments)}\n"
            f"{result.stdout}{result.stderr}"
        )
    return result.stdout


def main() -> int:
    with tempfile.TemporaryDirectory(prefix=".visit-summary-smoke-", dir=ROOT) as temp_dir:
        temporary = Path(temp_dir)
        draft = temporary / "riley-visit-summary.json"
        markdown_path = temporary / "riley-visit-summary.md"
        html_path = temporary / "riley-visit-summary.html"
        selections = [argument for record_id in SELECTED_RECORDS for argument in ("--select", record_id)]

        run_cli(
            "visit-summary",
            "create",
            "--workspace",
            str(WORKSPACE),
            "--start-date",
            "2024-10-10",
            "--end-date",
            "2024-10-13",
            *selections,
            "--output",
            str(draft),
        )
        run_cli(
            "visit-summary",
            "edit",
            str(draft),
            "--section",
            "reason_for_visit",
            "--text",
            EDITED_REASON,
        )
        run_cli(
            "visit-summary",
            "export",
            str(draft),
            "--format",
            "markdown",
            "--output",
            str(markdown_path),
        )
        run_cli(
            "visit-summary",
            "export",
            str(draft),
            "--format",
            "html",
            "--output",
            str(html_path),
        )

        markdown = markdown_path.read_text(encoding="utf-8")
        html = html_path.read_text(encoding="utf-8")
        for exported in (markdown, html):
            assert EDITED_REASON in exported
            assert "2024-10-11-emergency-note.json" in exported
            assert "2024-10-12-eye-pressure-lab.json" in exported
            assert "Timolol 0.5%" in exported
            assert "Right intraocular pressure: 24 mmHg" in exported
            assert "Routine blood count" not in exported
            assert re.search(r"user[- ]entered|patient[- ]entered", exported, re.IGNORECASE), (
                "the edited text must be labeled separately from sourced content"
            )

        cited_targets = set(re.findall(r'href="#source-([^\"]+)"', html))
        source_ids = set(re.findall(r'id="source-([^\"]+)"', html))
        assert cited_targets, "HTML export must link facts to source excerpts"
        assert cited_targets <= source_ids, "every HTML source link must resolve inside the export"
        assert "2024-10-11" in markdown and "2024-10-12" in markdown

    print("Visit summary smoke passed: selected dated records, edited notes, source links, and Markdown/HTML exports.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
