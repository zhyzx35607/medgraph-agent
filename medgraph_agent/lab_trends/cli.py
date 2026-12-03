"""Import dated lab results and export an interactive discussion sheet."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from medgraph_agent.lab_trends.core import group_trends, load_results
from medgraph_agent.lab_trends.render import render_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="medgraph-lab-trends",
        description="Import dated lab results and export source-linked trends for discussion.",
    )
    parser.add_argument("--input", required=True, help="CSV or JSON lab result file")
    parser.add_argument("--export", required=True, help="Output HTML discussion sheet")
    parser.add_argument(
        "--analyte",
        action="append",
        default=[],
        help="Select an analyte in the exported discussion sheet. May be repeated.",
    )
    parser.add_argument(
        "--question",
        action="append",
        default=[],
        help="Add a question to the printable discussion sheet. May be repeated.",
    )
    args = parser.parse_args(argv)

    try:
        results = load_results(args.input)
        trends = group_trends(results)
        unknown = sorted(set(args.analyte) - trends.keys())
        if unknown:
            raise ValueError(f"unknown analyte: {', '.join(unknown)}")
        report = render_report(results, selected_analytes=args.analyte, questions=args.question)
        output_path = Path(args.export)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(report, encoding="utf-8")
    except (OSError, TypeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(f"Imported {len(results)} rows across {len(trends)} analytes. Exported {output_path}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
