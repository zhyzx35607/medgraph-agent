"""Command line entry point for ``python -m medgraph_agent.evidence_table``."""

from __future__ import annotations

import argparse
from pathlib import Path

from medgraph_agent.evidence_table import compare_directory, to_csv, to_markdown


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


def main() -> int:
    parser = _ChineseArgumentParser(
        prog="python -m medgraph_agent.evidence_table",
        description="比较本地 TXT 和 Markdown 文献中的有依据陈述。",
    )
    subparsers = parser.add_subparsers(
        dest="command", required=True, parser_class=_ChineseArgumentParser
    )
    compare = subparsers.add_parser("compare", help="从文件夹提取对比表")
    compare.add_argument("directory", type=Path, help="包含 TXT 或 Markdown 文献的文件夹")
    compare.add_argument(
        "--select",
        action="append",
        dest="select",
        help="选择要比较的文献 ID（可重复指定；ID 来自同名 JSON sidecar）",
    )
    compare.add_argument("--output", "-o", type=Path, help="导出文件的路径")
    compare.add_argument("--format", choices=("markdown", "csv"), help="导出格式")
    args = parser.parse_args()

    table = compare_directory(args.directory, selected_ids=args.select)
    output_format = args.format or ("csv" if args.output and args.output.suffix.lower() == ".csv" else "markdown")
    rendered = to_csv(table) if output_format == "csv" else to_markdown(table)
    if args.output:
        args.output.write_text(rendered, encoding="utf-8", newline="")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
