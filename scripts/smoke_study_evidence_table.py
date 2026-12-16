"""Smoke-test PubMed study-evidence Markdown export through the real CLI."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERY = "Evidence Table Smoke"
STUDY_ID = "PMID:76543210"
SPARSE_ID = "PMID:76543211"
UNMATCHED_ID = "PMID:76543212"
STUDY_TITLE = "Synthetic Evidence Table Smoke: Randomized Condition Z Trial"
SPARSE_TITLE = "Synthetic Evidence Table Smoke: Abstract Not Provided"
UNMATCHED_TITLE = "Synthetic Unmatched Reference for the Smoke Test"
RESEARCH_QUESTION = "To evaluate whether Drug A reduces Condition Z symptoms."
DESIGN = "Study design: randomized controlled trial with parallel groups."
SAMPLE = "Participants: 42 adults with Condition Z were randomized to Drug A or usual care."
RESULT_QUOTE = "Drug A improved the symptom score by 3 points at week 8."
NBIB = f"""PMID- 76543210
TI  - {STUDY_TITLE}
AU  - Synthetic Smoke Author
DP  - 2025 Jan
AB  - Objective: {RESEARCH_QUESTION}
      {DESIGN}
      {SAMPLE}
      Results: {RESULT_QUOTE}

PMID- 76543211
TI  - {SPARSE_TITLE}
AU  - Sparse Smoke Author

PMID- 76543212
TI  - {UNMATCHED_TITLE}
AB  - This unmatched record should not appear in the filtered evidence table.
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(store: Path, *arguments: str) -> tuple[str, str]:
    command = [
        sys.executable,
        "-m",
        "medgraph_agent.cli",
        "pubmed",
        "--store",
        str(store),
        *arguments,
    ]
    environment = os.environ.copy()
    python_paths = [str(ROOT), str(ROOT / "src")]
    if environment.get("PYTHONPATH"):
        python_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(python_paths)
    environment["PYTHONHASHSEED"] = "0"
    environment["MEDGRAPH_PUBMED_DB"] = str(store)

    print(f"\n$ {shlex.join(command)}", flush=True)
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    print(f"[exit {result.returncode}]", flush=True)
    print("[stdout]", flush=True)
    print(result.stdout.rstrip() or "<empty>", flush=True)
    print("[stderr]", flush=True)
    print(result.stderr.rstrip() or "<empty>", flush=True)
    _require(
        result.returncode == 0,
        "real PubMed CLI exited with "
        f"{result.returncode}: {result.stderr.strip() or result.stdout.strip() or '(no diagnostic output)'}",
    )
    return result.stdout, result.stderr


def _validate_export(markdown: str) -> None:
    for marker in (
        STUDY_TITLE,
        STUDY_ID,
        RESEARCH_QUESTION,
        "randomized controlled trial",
        "42 adults",
        RESULT_QUOTE,
    ):
        _require(marker.casefold() in markdown.casefold(), f"Markdown export is missing {marker!r}")
    _require(SPARSE_TITLE in markdown, "filtered export is missing the sparse study")
    _require(UNMATCHED_TITLE not in markdown, "filtered export included an unrelated record")
    sparse_rows = [line for line in markdown.splitlines() if SPARSE_TITLE in line]
    _require(sparse_rows, "sparse study has no row in the Markdown table")
    _require(
        any("未提供" in line for line in sparse_rows),
        "sparse study row does not mark missing fields as 未提供",
    )

    links = re.findall(r"\[[^\]]+\]\(#(quote-[^)]+)\)", markdown)
    anchors = {
        match.group(1): match.start()
        for match in re.finditer(r'<a\s+id=["\'](quote-[^"\']+)["\']\s*></a>', markdown)
    }
    _require(links, "Markdown has no table links to source-quote anchors")
    _require(anchors, "Markdown has no source-quote anchor definitions")
    _require(set(links).issubset(anchors), "a source-quote link has no matching anchor")

    for anchor, offset in anchors.items():
        next_anchor = re.search(r'<a\s+id=["\']quote-[^"\']+["\']\s*></a>', markdown[offset + 1 :])
        source_block = markdown[offset : offset + 1 + next_anchor.start() if next_anchor else None]
        if RESULT_QUOTE in source_block:
            _require(STUDY_ID in source_block, "result quote is not paired with its exact PMID locator")
            _require(
                "摘要" in source_block or "abstract" in source_block.casefold(),
                "result quote anchor does not identify its abstract source locator",
            )
            _require(anchor in links, "result quote anchor is not linked from the table")
            return
    raise AssertionError("exact result quote was not found under a linked source locator/anchor")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="study-evidence-table-smoke-") as temporary:
            directory = Path(temporary)
            store = directory / "evidence.sqlite3"
            input_path = directory / "synthetic.nbib"
            output_path = directory / "study-evidence-table.md"
            input_path.write_text(NBIB, encoding="utf-8")

            imported, _ = _run_cli(store, "import-nbib", str(input_path))
            for marker in (STUDY_TITLE, SPARSE_TITLE, UNMATCHED_TITLE):
                _require(marker in imported, f"NBIB import preview is missing {marker}")

            listed, _ = _run_cli(
                store,
                "list",
                "--query",
                QUERY,
                "--export-evidence-table",
                str(output_path),
            )
            _require(STUDY_ID in listed and SPARSE_ID in listed, "filtered CLI listing omitted a target study")
            _require(UNMATCHED_ID not in listed, "filtered CLI listing included an unrelated record")
            _require(output_path.is_file(), "PubMed CLI did not create the evidence-table Markdown file")
            markdown = output_path.read_text(encoding="utf-8")
            print("\n[exported Markdown]", flush=True)
            print(markdown.rstrip(), flush=True)
            _validate_export(markdown)
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"Study evidence-table smoke failed: {error}", file=sys.stderr)
        return 1

    print(
        "Study evidence-table CLI smoke passed: filtered studies, reported fields, missing values, "
        "and exact source quote anchors verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
