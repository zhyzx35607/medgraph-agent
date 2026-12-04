#!/usr/bin/env python3
"""Exercise the family-history CLI and workbench against one temporary patient record."""

from __future__ import annotations

import io
import json
import os
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    from medgraph_agent.cli import main as cli_main

    with tempfile.TemporaryDirectory(prefix=".family-history-smoke-", dir=ROOT) as temp_dir:
        store = Path(temp_dir) / "family-history.json"
        markdown_path = Path(temp_dir) / "family-history.md"
        html_path = Path(temp_dir) / "family-history.html"
        environment = os.environ.copy()
        environment["MEDGRAPH_FAMILY_HISTORY_PATH"] = str(store)

        def run(*arguments: str) -> str:
            output = io.StringIO()
            with patch.dict(os.environ, environment), redirect_stdout(output), redirect_stderr(output):
                return_code = cli_main(["family-history", *arguments])
            if return_code:
                raise AssertionError(
                    f"Command failed: medgraph family-history {' '.join(arguments)}\n"
                    f"{output.getvalue()}"
                )
            return output.getvalue()

        def record() -> dict:
            return json.loads(store.read_text(encoding="utf-8"))

        def relative_id(relationship: str) -> str:
            return next(
                item["id"] for item in record()["relatives"] if item["relationship"] == relationship
            )

        def condition_id(relative: str, condition: str) -> str:
            relative_key = relative_id(relative)
            return next(
                item["id"]
                for item in record()["conditions"]
                if item["relative_id"] == relative_key and item["condition"] == condition
            )

        run("add-relative", "grandmother", "--side", "maternal")
        grandmother_id = relative_id("grandmother")
        run(
            "add-condition",
            grandmother_id,
            "breast cancer",
            "--age-at-diagnosis",
            "60",
            "--source-note",
            "Fictional intake note, page 1",
        )
        breast_cancer_id = condition_id("grandmother", "breast cancer")
        run("edit-relative", grandmother_id, "--relationship", "maternal grandmother")
        run("edit-condition", breast_cancer_id, "--age-at-diagnosis", "61")

        run("add-relative", "maternal aunt", "--side", "maternal")
        aunt_id = relative_id("maternal aunt")
        run(
            "add-condition",
            aunt_id,
            "hypertension",
            "--age-at-diagnosis",
            "unknown",
            "--source-note",
            "Fictional family interview",
        )

        run("add-relative", "paternal grandfather", "--side", "paternal")
        grandfather_id = relative_id("paternal grandfather")
        run(
            "add-condition",
            grandfather_id,
            "type 2 diabetes",
            "--age-at-diagnosis",
            "unknown",
        )

        run("add-relative", "temporary entry", "--side", "unknown")
        temporary_id = relative_id("temporary entry")
        run("delete-relative", temporary_id)
        assert all(item["id"] != temporary_id for item in record()["relatives"])

        overview = run()
        assert "maternal grandmother" in overview
        assert "maternal aunt" in overview
        assert "paternal grandfather" in overview
        assert "Unknown" in overview

        maternal = run("list", "--side", "maternal")
        assert "maternal grandmother" in maternal and "maternal aunt" in maternal
        assert "paternal grandfather" not in maternal

        run("export", "--format", "markdown", "--output", str(markdown_path))
        run("export", "--format", "html", "--output", str(html_path))
        markdown = markdown_path.read_text(encoding="utf-8")
        html = html_path.read_text(encoding="utf-8")
        for rendered in (markdown, html):
            assert "Patient-reported information" in rendered
            assert "Approximate age at diagnosis" in rendered
            assert "Unknown" in rendered
        assert "[Source note]" in markdown
        assert any(
            condition["source_note"] == "Fictional intake note, page 1"
            for condition in record()["conditions"]
        )
        assert "61" in markdown and "type 2 diabetes" in html

        from fastapi.testclient import TestClient

        from medgraph_agent.web.app import create_app

        with patch.dict(os.environ, {"MEDGRAPH_FAMILY_HISTORY_PATH": str(store)}), TestClient(create_app()) as client:
            workbench = client.get("/")
            assert workbench.status_code == 200
            assert "Family history" in workbench.text

            saved_history = client.get("/api/family-history")
            assert saved_history.status_code == 200
            workbench_relatives = {
                relative["relationship"]: relative
                for relative in saved_history.json()["relatives"]
            }
            assert set(workbench_relatives) == {
                "maternal grandmother",
                "maternal aunt",
                "paternal grandfather",
            }
            workbench_conditions = {
                condition["condition"]: condition
                for relative in workbench_relatives.values()
                for condition in relative["conditions"]
            }
            assert workbench_conditions["breast cancer"]["age_at_diagnosis"] == 61
            assert workbench_conditions["hypertension"]["age_at_diagnosis"] is None

            printable = client.get("/api/family-history/export?format=html")
            assert printable.status_code == 200
            assert "Patient-reported information" in printable.text
            assert "Approximate age at diagnosis" in printable.text
            assert "Unknown" in printable.text
            assert "type 2 diabetes" in printable.text

        print("Family history CLI smoke passed: save, edit, reload, filter, delete, and export.")
        print("Workbench opened the same saved history and returned this relationship summary:")
        for relationship, relative in workbench_relatives.items():
            print(f"  {relationship} ({relative['side']})")
            for condition in relative["conditions"]:
                age = condition["age_at_diagnosis"]
                age_label = "Unknown" if age is None else str(age)
                print(f"    {condition['condition']}: approximate diagnosis age {age_label}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
