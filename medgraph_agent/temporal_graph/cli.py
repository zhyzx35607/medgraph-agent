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


class _ChineseArgumentParser(argparse.ArgumentParser):
    """为 argparse 帮助输出提供简体中文标题。"""

    def format_usage(self):
        return super().format_usage().replace("usage:", "用法：", 1)

    def format_help(self):
        return (
            super()
            .format_help()
            .replace("usage:", "用法：", 1)
            .replace("positional arguments:", "位置参数：")
            .replace("optional arguments:", "选项：")
            .replace("options:", "选项：")
        )

    def add_argument(self, *args, **kwargs):
        if kwargs.get("action") == "help":
            kwargs["help"] = "显示此帮助信息并退出"
        return super().add_argument(*args, **kwargs)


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
    parser = _ChineseArgumentParser(
        prog="medgraph-temporal",
        description="导入版本化 JSONL 时间图谱，并查询历史快照或患者队列。",
    )
    commands = parser.add_subparsers(
        dest="command", required=True, parser_class=_ChineseArgumentParser
    )
    import_parser = commands.add_parser("import", help="校验版本化 JSONL 图谱")
    import_parser.add_argument("input", help="JSONL 图谱文件")
    query_parser = commands.add_parser("query", help="查询有效时间与事务时间快照")
    query_parser.add_argument("input", help="JSONL 图谱文件")
    query_parser.add_argument("--valid-at", required=True, help="要查询的有效时间")
    query_parser.add_argument("--known-at", required=True, help="要查询的已知时间")
    cohort_parser = commands.add_parser("cohort", help="筛选符合条件的患者队列")
    cohort_parser.add_argument("input", help="版本化时间图谱 JSONL 文件")
    cohort_parser.add_argument("criteria", help="JSON 格式的队列查询条件文件")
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
