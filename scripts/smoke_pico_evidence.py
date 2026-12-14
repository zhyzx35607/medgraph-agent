#!/usr/bin/env python3
"""Exercise the PICO evidence-table CLI against its synthetic example papers."""

from __future__ import annotations

import html
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "pico-evidence"
PICO_FIELDS = ("population", "intervention", "comparison", "outcome")
FIELD_ALIASES = {
    "population": ("population", "participants", "人群", "参与者", "p"),
    "intervention": ("intervention", "treatment", "干预", "治疗", "i"),
    "comparison": ("comparison", "comparator", "control", "对照", "比较", "c"),
    "outcome": ("outcome", "endpoint", "结局", "结果", "o"),
}
EXPECTED_MISSING = {
    "01-complete.md": frozenset(),
    "02-missing-comparison.md": frozenset({"comparison"}),
    "03-multiple-fields-missing.md": frozenset({"population", "intervention", "outcome"}),
}
NOT_REPORTED = re.compile("未报告")
NONVALUE = re.compile(r"^(?:—|–|-|n/?a|none|blank)?$", re.IGNORECASE)


def _markdown_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _plain_text(value: str) -> str:
    value = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", value)
    value = re.sub(r"<[^>]*>", " ", value)
    value = re.sub(r"[`*_~]", "", value)
    return html.unescape(value).strip()


def _header_field(header: str) -> str | None:
    normalized = _plain_text(header).casefold()
    tokens = re.findall(r"[a-z]+|[\u3400-\u9fff]+", normalized)
    for field, aliases in FIELD_ALIASES.items():
        if any(token in aliases for token in tokens):
            return field
    return None


def _markdown_tables(markdown: str) -> list[tuple[list[str], list[list[str]]]]:
    lines = markdown.splitlines()
    tables: list[tuple[list[str], list[list[str]]]] = []
    index = 0
    while index + 1 < len(lines):
        if not lines[index].lstrip().startswith("|") or not lines[index + 1].lstrip().startswith("|"):
            index += 1
            continue
        header = _markdown_cells(lines[index])
        separator = _markdown_cells(lines[index + 1])
        if not separator or not all(
            re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in separator
        ):
            index += 1
            continue
        rows: list[list[str]] = []
        index += 2
        while index < len(lines) and lines[index].lstrip().startswith("|"):
            row = _markdown_cells(lines[index])
            if len(row) == len(header):
                rows.append(row)
            index += 1
        tables.append((header, rows))
    return tables


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _validate_markdown(markdown: str) -> None:
    _require(markdown.strip(), "CLI produced an empty Markdown report")
    tables = _markdown_tables(markdown)
    selected: tuple[list[str], list[list[str]], dict[str, int]] | None = None
    for header, rows in tables:
        field_indexes = {
            field: index for index, cell in enumerate(header) if (field := _header_field(cell)) is not None
        }
        if all(field in field_indexes for field in PICO_FIELDS):
            selected = header, rows, field_indexes
            break
    _require(
        selected is not None,
        "Markdown table is missing a Population/Intervention/Comparison/Outcome column",
    )
    _, rows, field_indexes = selected
    _require(rows, "Markdown PICO table contains no study rows")

    rows_by_filename: dict[str, list[str]] = {}
    for row in rows:
        filename = Path(_plain_text(row[0])).name
        if filename in EXPECTED_MISSING:
            rows_by_filename[filename] = row
    _require(
        set(rows_by_filename) == set(EXPECTED_MISSING),
        "Markdown table does not include all three synthetic example papers",
    )

    for filename, missing_fields in EXPECTED_MISSING.items():
        row = rows_by_filename[filename]
        for field in PICO_FIELDS:
            value = _plain_text(row[field_indexes[field]])
            is_missing = bool(NOT_REPORTED.search(value))
            _require(
                is_missing == (field in missing_fields),
                f"{filename}: {field} should be {'marked 未报告' if field in missing_fields else 'reported'}",
            )
            if field not in missing_fields:
                _require(
                    value and not NONVALUE.fullmatch(value),
                    f"{filename}: {field} is unexpectedly blank",
                )

    table_text = "\n".join(line for line in markdown.splitlines() if line.lstrip().startswith("|"))
    table_links = re.findall(r"\[([^\]]+)\]\(#(quote-[\w-]+)\)", table_text)
    _require(table_links, "PICO table cells have no jump links to source quotations")

    anchors = {
        anchor: match.start()
        for match in re.finditer(r'<a\s+(?:id|name)=["\'](quote-[\w-]+)["\']\s*></a>', markdown)
        for anchor in [match.group(1)]
    }
    _require(anchors, "Markdown has no source quotation anchors")
    example_sources = {path.name: path.read_text(encoding="utf-8") for path in EXAMPLES.glob("*.md")}
    linked_filenames = {Path(_plain_text(row[0])).name for row in rows}

    for _, anchor in table_links:
        _require(anchor in anchors, f"table link #{anchor} has no matching source anchor")
        anchor_tail = markdown[anchors[anchor] :]
        next_anchor = re.search(r'<a\s+(?:id|name)=["\']quote-[\w-]+["\']\s*></a>', anchor_tail[1:])
        quotation = anchor_tail[: next_anchor.start() + 1 if next_anchor else None]
        quoted_lines = [
            line.lstrip()[1:].strip() for line in quotation.splitlines() if line.lstrip().startswith(">")
        ]
        _require(quoted_lines, f"source anchor #{anchor} has no original-text quotation")
        quoted_text = _plain_text(" ".join(quoted_lines))
        _require(quoted_text, f"source anchor #{anchor} contains an empty quotation")
        _require(
            any(filename in quotation for filename in linked_filenames),
            f"source anchor #{anchor} has no source-file citation",
        )
        normalized_quote = re.sub(r"\s+", " ", quoted_text)
        source_match = False
        for filename, source in example_sources.items():
            normalized_source = re.sub(r"\s+", " ", _plain_text(source))
            if filename in quotation and normalized_quote in normalized_source:
                source_match = True
                break
        _require(source_match, f"source anchor #{anchor} does not quote text from its cited example")


def main() -> int:
    missing_examples = sorted(
        filename for filename in EXPECTED_MISSING if not (EXAMPLES / filename).is_file()
    )
    if missing_examples:
        print(
            f"PICO evidence smoke failed: missing fixture(s): {', '.join(missing_examples)}",
            file=sys.stderr,
        )
        return 1

    try:
        with tempfile.TemporaryDirectory(prefix="pico-evidence-smoke-") as temporary:
            output = Path(temporary) / "evidence-table.md"
            environment = os.environ.copy()
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "medgraph_agent.cli",
                    "evidence-table",
                    "compare",
                    str(EXAMPLES),
                    "--output",
                    str(output),
                ],
                cwd=ROOT,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
                check=False,
            )
            _require(
                result.returncode == 0,
                "real CLI exited with "
                f"{result.returncode}: "
                f"{result.stderr.strip() or result.stdout.strip() or '(no diagnostic output)'}",
            )
            _require(output.is_file(), "real CLI did not create the requested Markdown output")
            _validate_markdown(output.read_text(encoding="utf-8"))
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"PICO evidence smoke failed: {error}", file=sys.stderr)
        return 1

    print("PICO evidence CLI smoke passed: four fields, missing markers, and source links verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
