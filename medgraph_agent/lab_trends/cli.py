"""Import dated lab results and export an interactive discussion sheet."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from medgraph_agent.lab_trends.core import group_trends, load_results
from medgraph_agent.lab_trends.render import render_report


class _ChineseArgumentParser(argparse.ArgumentParser):
    def add_argument(self, *args, **kwargs):
        if kwargs.get("action") == "help":
            kwargs["help"] = "显示此帮助信息并退出"
        return super().add_argument(*args, **kwargs)

    def format_usage(self) -> str:
        return super().format_usage().replace("usage:", "用法：", 1)

    def format_help(self) -> str:
        return (
            super()
            .format_help()
            .replace("usage:", "用法：", 1)
            .replace("options:", "选项：")
            .replace("optional arguments:", "选项：")
        )


def main(argv: list[str] | None = None) -> int:
    parser = _ChineseArgumentParser(
        prog="medgraph-lab-trends",
        description="导入带日期的检验结果，并导出带来源信息的趋势讨论页。",
    )
    parser.add_argument("--input", required=True, help="CSV 或 JSON 格式的检验结果文件")
    parser.add_argument("--export", required=True, help="导出的 HTML 讨论页路径")
    parser.add_argument(
        "--analyte",
        action="append",
        default=[],
        help="选择讨论页中的检验项目，可重复指定。",
    )
    parser.add_argument(
        "--question",
        action="append",
        default=[],
        help="添加到打印讨论页的问题，可重复指定。",
    )
    args = parser.parse_args(argv)

    try:
        results = load_results(args.input)
        trends = group_trends(results)
        unknown = sorted(set(args.analyte) - trends.keys())
        if unknown:
            raise ValueError(f"未知检验项目：{', '.join(unknown)}")
        report = render_report(results, selected_analytes=args.analyte, questions=args.question)
        output_path = Path(args.export)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(report, encoding="utf-8")
    except (OSError, TypeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(f"已导入 {len(results)} 条检验结果，涉及 {len(trends)} 个项目。讨论页已导出到 {output_path}。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
