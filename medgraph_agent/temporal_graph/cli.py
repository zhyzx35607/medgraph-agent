"""Versioned JSONL import and query command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from medgraph_agent.temporal_graph.cohort import CohortQuery, execute_cohort_query
from medgraph_agent.temporal_graph.core import (
    Assertion,
    Entity,
    Interval,
    Provenance,
    Relation,
    TemporalGraph,
)

FORMAT_VERSION = 1


def import_jsonl(path: str | Path) -> TemporalGraph:
    graph = TemporalGraph()
    try:
        with Path(path).open(encoding="utf-8") as source:
            return _read_records(source, path, graph)
    except OSError as exc:
        raise ValueError(f"cannot open {path}: {exc}") from exc


def _read_records(source: Any, path: str | Path, graph: TemporalGraph) -> TemporalGraph:
    for line_number, line in enumerate(source, 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            if not isinstance(record, dict):
                raise TypeError("record must be a JSON object")
            if record.get("version") != FORMAT_VERSION:
                raise ValueError(f"unsupported or missing format version, expected {FORMAT_VERSION}")
            kind = record.get("type")
            if kind == "entity":
                graph.add_entity(Entity(record["id"], record["entity_type"], record.get("attributes", {})))
            elif kind == "assertion":
                relation = record["relation"]
                provenance = record["provenance"]
                tx = record["transaction_time"]
                if tx.get("end") is not None:
                    raise ValueError("imported assertion transaction_time.end must be null")
                graph.assert_fact(Assertion(
                    record["id"],
                    Relation(relation["id"], relation["subject"], relation["predicate"],
                             relation.get("object"), relation.get("value")),
                    Interval(record["valid_time"]["start"], record["valid_time"].get("end")),
                    Interval(tx["start"], None, "instant"),
                    Provenance(provenance["source_id"], provenance["source_type"],
                               provenance["recorded_at"], provenance.get("details", {})),
                ))
            elif kind == "correct":
                replacement_record = record["replacement"]
                if replacement_record.pop("_deferred", False):
                    graph.retract(record["assertion_id"], record["recorded_at"])
                    graph.assert_fact(_parse_assertion(replacement_record))
                    continue
                graph.correct(record["assertion_id"], _parse_assertion(replacement_record),
                              record["recorded_at"])
            elif kind == "retract":
                graph.retract(record["assertion_id"], record["recorded_at"])
            else:
                raise ValueError(f"unknown record type {kind!r}")
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f"{path}:{line_number}: {exc}") from exc
    return graph


def _parse_assertion(record: dict[str, Any]) -> Assertion:
    relation = record["relation"]
    provenance = record["provenance"]
    tx = record["transaction_time"]
    if tx.get("end") is not None:
        raise ValueError("replacement transaction_time.end must be null")
    return Assertion(
        record["id"],
        Relation(relation["id"], relation["subject"], relation["predicate"],
                 relation.get("object"), relation.get("value")),
        Interval(record["valid_time"]["start"], record["valid_time"].get("end")),
        Interval(tx["start"], None, "instant"),
        Provenance(provenance["source_id"], provenance["source_type"],
                   provenance["recorded_at"], provenance.get("details", {})),
    )


def _render(snapshot: Any) -> dict[str, Any]:
    assertions = []
    for item in snapshot.assertions:
        assertions.append({
            "assertion_id": item.assertion_id,
            "relation": {"subject": item.relation.subject_id, "predicate": item.relation.predicate,
                         "object": item.relation.object_id, "value": item.relation.value},
            "valid_time": item.valid_time.as_dict(),
            "provenance": {"source_id": item.provenance.source_id,
                           "source_type": item.provenance.source_type,
                           "recorded_at": item.provenance.recorded_at.isoformat(),
                           "details": item.provenance.details},
        })
    conflicts = [{
        "relation_key": list(conflict.relation_key),
        "assertion_ids": [item.assertion_id for item in conflict.assertions],
        "values": [item.relation.value if item.relation.value is not None else item.relation.object_id
                   for item in conflict.assertions],
        "provenance": [{"source_id": item.provenance.source_id,
                        "recorded_at": item.provenance.recorded_at.isoformat()}
                       for item in conflict.assertions],
    } for conflict in snapshot.conflicts]
    return {"valid_at": snapshot.valid_at.isoformat(), "known_at": snapshot.known_at.isoformat(),
            "assertions": assertions, "conflicts": conflicts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="medgraph-temporal")
    commands = parser.add_subparsers(dest="command", required=True)
    import_parser = commands.add_parser("import", help="Validate a versioned JSONL graph")
    import_parser.add_argument("input")
    query_parser = commands.add_parser("query", help="Query valid-time and transaction-time snapshot")
    query_parser.add_argument("input")
    query_parser.add_argument("--valid-at", required=True)
    query_parser.add_argument("--known-at", required=True)
    cohort_parser = commands.add_parser("cohort", help="Evaluate a bounded temporal patient cohort")
    cohort_parser.add_argument("input", help="Versioned temporal graph JSONL")
    cohort_parser.add_argument("criteria", help="JSON cohort query criteria")
    args = parser.parse_args(argv)
    try:
        graph = import_jsonl(args.input)
        if args.command == "import":
            print(json.dumps({"version": FORMAT_VERSION, "entities": len(graph.entities),
                              "assertions": len(graph.assertions), "events": len(graph.history())}, sort_keys=True))
        elif args.command == "query":
            print(json.dumps(_render(graph.snapshot(args.valid_at, args.known_at)),
                             ensure_ascii=False, indent=2, sort_keys=True))
        else:
            try:
                with Path(args.criteria).open(encoding="utf-8") as source:
                    criteria = json.load(source)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{args.criteria}:{exc.lineno}:{exc.colno}: invalid JSON: {exc.msg}") from exc
            query = CohortQuery.from_dict(criteria)
            result = execute_cohort_query(graph, query)
            print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2, sort_keys=True))
    except (ValueError, TypeError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
