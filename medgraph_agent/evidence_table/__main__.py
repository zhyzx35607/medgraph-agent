"""Command line entry point for ``python -m medgraph_agent.evidence_table``."""

from __future__ import annotations

import argparse
from pathlib import Path

from medgraph_agent.evidence_table import compare_directory, to_csv, to_markdown


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m medgraph_agent.evidence_table",
        description="Compare supported statements in local TXT and Markdown papers.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    compare = subparsers.add_parser("compare", help="extract a comparison table from a folder")
    compare.add_argument("directory", type=Path)
    compare.add_argument("--output", "-o", type=Path)
    compare.add_argument("--format", choices=("markdown", "csv"))
    args = parser.parse_args()

    table = compare_directory(args.directory)
    output_format = args.format or ("csv" if args.output and args.output.suffix.lower() == ".csv" else "markdown")
    rendered = to_csv(table) if output_format == "csv" else to_markdown(table)
    if args.output:
        args.output.write_text(rendered, encoding="utf-8", newline="")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
