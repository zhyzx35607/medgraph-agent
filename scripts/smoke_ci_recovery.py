#!/usr/bin/env python3
"""Verify the deterministic demo still returns its expected guideline evidence."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_GUIDELINE_ID = "GL-2024-AACG"
OUTPUT_PATH = Path(os.environ.get("TMPDIR", tempfile.gettempdir())) / "medgraph-ci-recovery-cli-output.txt"
CLI_COMMAND = [
    sys.executable,
    "-m",
    "medgraph_agent.cli",
    "demo",
    "--case",
    "acute_glaucoma",
    "--json",
]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _validate_result(payload: Any) -> None:
    _require(isinstance(payload, dict), "CLI JSON root is not an object")
    stage4 = payload.get("stage4_evidence")
    _require(isinstance(stage4, dict), "CLI JSON has no Stage 4 evidence result")
    cards = stage4.get("evidence_cards")
    _require(isinstance(cards, list) and cards, "Stage 4 returned no evidence cards")

    expected = next(
        (card for card in cards if isinstance(card, dict) and card.get("guideline_id") == EXPECTED_GUIDELINE_ID),
        None,
    )
    _require(expected is not None, f"Stage 4 did not return {EXPECTED_GUIDELINE_ID}")
    for field in ("title", "source", "grade"):
        _require(
            isinstance(expected.get(field), str) and expected[field].strip(),
            f"{EXPECTED_GUIDELINE_ID} has no {field} citation field",
        )
    _require(
        isinstance(expected.get("year"), int),
        f"{EXPECTED_GUIDELINE_ID} has no numeric year citation field",
    )
    _require(
        expected.get("evidence_level") == "Level I",
        f"{EXPECTED_GUIDELINE_ID} is not marked Level I",
    )


def main() -> int:
    environment = os.environ.copy()
    python_path = [str(ROOT / "src")]
    if environment.get("PYTHONPATH"):
        python_path.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(python_path)

    try:
        result = subprocess.run(
            CLI_COMMAND,
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        transcript = (
            f"$ {' '.join(CLI_COMMAND)}\n"
            f"\n[stdout]\n{result.stdout}"
            f"\n[stderr]\n{result.stderr}"
        )
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT_PATH.write_text(transcript, encoding="utf-8")
        print(transcript, end="" if transcript.endswith("\n") else "\n")
        _require(
            result.returncode == 0,
            "real CLI exited with "
            f"{result.returncode}: "
            f"{result.stderr.strip() or result.stdout.strip() or '(no diagnostic output)'}",
        )
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise AssertionError(f"CLI did not produce valid JSON: {error}") from error
        _validate_result(payload)
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"CI recovery smoke failed: {error}", file=sys.stderr)
        return 1

    print(
        f"CI recovery smoke passed: {EXPECTED_GUIDELINE_ID} returned with citation fields. "
        f"Full CLI output saved to {OUTPUT_PATH}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
