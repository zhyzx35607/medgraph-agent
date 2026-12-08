"""JSONL command line interface for evidence graph ingestion."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator

from evidence_graph.ingest import IngestionLimits, ingest_records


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
    parser = _ChineseArgumentParser(
        description="导入受限且带版本信息的临床证据 JSONL 文件。"
    )
    parser.add_argument("input", nargs="?", default="-", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--max-records", type=int, default=10_000, help="最多读取的记录数")
    parser.add_argument("--max-record-bytes", type=int, default=64_000, help="单条记录的最大字节数")
    parser.add_argument("--max-text-chars", type=int, default=16_000, help="文本字段的最大字符数")
    args = parser.parse_args()
    if min(args.max_records, args.max_record_bytes, args.max_text_chars) <= 0:
        parser.error("所有限制值都必须为正数")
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
