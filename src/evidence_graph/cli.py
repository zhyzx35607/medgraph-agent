"""JSONL command line interface for evidence graph ingestion."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator

from evidence_graph.ingest import IngestionLimits, ingest_records


def _read_jsonl(stream: Iterator[str]) -> Iterator[dict[str, object]]:
    for line_number, line in enumerate(stream, start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            yield {"_invalid_line": line_number, "_error": str(error)}
            continue
        if isinstance(value, dict):
            yield value
        else:
            yield {"_invalid_line": line_number, "_error": "JSONL value must be an object"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest bounded versioned clinical evidence JSONL")
    parser.add_argument("input", nargs="?", default="-", help="JSONL input file, or - for stdin")
    parser.add_argument("--max-records", type=int, default=10_000)
    parser.add_argument("--max-record-bytes", type=int, default=64_000)
    parser.add_argument("--max-text-chars", type=int, default=16_000)
    args = parser.parse_args()
    if min(args.max_records, args.max_record_bytes, args.max_text_chars) <= 0:
        parser.error("all limits must be positive")
    if args.input == "-":
        records = _read_jsonl(iter(sys.stdin))
        graph = ingest_records(records, IngestionLimits(args.max_records, args.max_record_bytes, args.max_text_chars))
        print(graph.stable_json())
        return 1 if any(item.severity == "error" for item in graph.diagnostics) else 0
    try:
        with open(args.input, encoding="utf-8") as stream:
            graph = ingest_records(_read_jsonl(iter(stream)), IngestionLimits(args.max_records, args.max_record_bytes, args.max_text_chars))
    except OSError as error:
        print(f"evidence-graph: {error}", file=sys.stderr)
        return 2
    print(graph.stable_json())
    return 1 if any(item.severity == "error" for item in graph.diagnostics) else 0


if __name__ == "__main__":
    raise SystemExit(main())
