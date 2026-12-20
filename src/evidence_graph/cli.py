"""Command-line ingestion, relationship exploration, and evidence graph exports."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from pathlib import Path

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


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Share evidence graph arguments between both installed CLI entry points."""
    parser.add_argument("input", nargs="?", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--input", "-i", dest="input_option", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--entity", help="按实体 ID、名称或别名展开关系；省略输入文件时查询内置医学图谱")
    parser.add_argument("--depth", type=int, choices=(1, 2), default=1, help="关系展开层数（默认：1）")
    parser.add_argument(
        "--format", choices=("json", "html", "markdown", "mermaid"), default="json",
        help="导出格式；markdown 为含关系方向、出处和原文片段的可读资料（默认：json）",
    )
    parser.add_argument("--output", "-o", type=Path, help="将内容写入文件（默认输出到终端）")
    parser.add_argument("--max-records", type=int, default=10_000, help="最多读取的记录数")
    parser.add_argument("--max-record-bytes", type=int, default=64_000, help="单条记录的最大字节数")
    parser.add_argument("--max-text-chars", type=int, default=16_000, help="文本字段的最大字符数")


def run_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Execute a parsed evidence graph command without changing stdout contracts."""
    from evidence_graph.relationships import (
        expand_relationships,
        render_html,
        render_json,
        render_markdown,
        render_mermaid,
    )

    if args.input is not None and args.input_option is not None:
        parser.error("输入路径只能通过位置参数或 --input 指定一次")
    if min(args.max_records, args.max_record_bytes, args.max_text_chars) <= 0:
        parser.error("所有限制值都必须为正数")
    if args.entity is not None and not args.entity.strip():
        parser.error("实体名称或 ID 不能为空")

    input_path = args.input_option if args.input_option is not None else args.input
    limits = IngestionLimits(args.max_records, args.max_record_bytes, args.max_text_chars)
    try:
        if input_path is None and args.entity is not None:
            from medgraph_agent.evidence_graph import build_builtin_graph

            graph = build_builtin_graph()
        elif input_path in (None, "-"):
            graph = ingest_records(_read_jsonl(iter(sys.stdin)), limits)
        else:
            with open(input_path, encoding="utf-8") as stream:
                graph = ingest_records(_read_jsonl(iter(stream)), limits)

        result = expand_relationships(graph, args.entity, args.depth) if args.entity is not None else graph
        status = getattr(result, "status", "ok")
        if status == "no_match":
            print(f"未找到匹配实体：{args.entity}。", file=sys.stderr)
        elif status == "no_relationships":
            print(f"实体“{args.entity}”在 {args.depth} 层范围内没有关系。", file=sys.stderr)

        render = {
            "json": render_json,
            "html": render_html,
            "markdown": render_markdown,
            "mermaid": render_mermaid,
        }[args.format]
        content = render(result)
        if args.output is not None:
            args.output.write_text(content, encoding="utf-8")
        else:
            print(content, end="" if content.endswith("\n") else "\n")
    except (OSError, UnicodeError, ValueError) as error:
        print(f"evidence-graph: {error}", file=sys.stderr)
        return 2
    return 1 if any(item.severity == "error" for item in graph.diagnostics) else 0


def main(argv: list[str] | None = None) -> int:
    parser = _ChineseArgumentParser(
        prog="evidence-graph",
        description="查询内置实体或导入证据 JSONL，展开关系并导出带出处的图谱或 Markdown 资料。",
    )
    add_arguments(parser)
    args = parser.parse_args(argv)
    return run_command(args, parser)


if __name__ == "__main__":
    raise SystemExit(main())
