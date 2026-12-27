"""Command-line ingestion, relationship exploration, and evidence graph exports."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from pathlib import Path

from evidence_graph.ingest import IngestionLimits, ingest_records
from evidence_graph.models import EvidenceGraph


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
    parser.epilog = "结果保留关系方向、来源定位与原文片段；仅用于知识整理，不构成诊断、治疗或临床决策建议。"
    parser.add_argument("input", nargs="?", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--input", "-i", dest="input_option", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--entity", help="按实体 ID、名称或别名展开关系；省略输入文件时查询内置医学图谱")
    parser.add_argument(
        "--source",
        dest="source_ids",
        action="append",
        metavar="来源ID",
        help="仅查询指定来源 ID 的证据；可重复指定；不指定时不限制来源",
    )
    parser.add_argument("--depth", type=int, choices=(1, 2), default=1, help="关系展开层数（默认：1）")
    parser.add_argument(
        "--format", choices=("json", "html", "markdown", "mermaid", "graphml"), default="json",
        help=(
            "导出格式；html 为单文件离线交互证据图，markdown 为含关系方向、出处和原文片段的可读资料，"
            "graphml 为可供图分析工具导入的 GraphML 文件（默认：json）"
        ),
    )
    parser.add_argument("--output", "-o", type=Path, help="将内容写入文件（默认输出到终端）")
    parser.add_argument("--max-records", type=int, default=10_000, help="最多读取的记录数")
    parser.add_argument("--max-record-bytes", type=int, default=64_000, help="单条记录的最大字节数")
    parser.add_argument("--max-text-chars", type=int, default=16_000, help="文本字段的最大字符数")


def add_comparison_arguments(parser: argparse.ArgumentParser) -> None:
    """Add arguments for comparing two entities from a JSONL or built-in graph."""
    parser.epilog = "结果保留关系方向、来源定位与原文片段；仅用于知识整理，不构成诊断、治疗或临床决策建议。"
    parser.add_argument("left_id", metavar="左侧实体查询", help="左侧实体的 ID、精确名称或别名")
    parser.add_argument("right_id", metavar="右侧实体查询", help="右侧实体的 ID、精确名称或别名")
    parser.add_argument("input", nargs="?", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--input", "-i", dest="input_option", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--output", "-o", type=Path, help="将 Markdown 内容写入文件（默认输出到终端）")
    parser.add_argument("--max-records", type=int, default=10_000, help="最多读取的记录数")
    parser.add_argument("--max-record-bytes", type=int, default=64_000, help="单条记录的最大字节数")
    parser.add_argument("--max-text-chars", type=int, default=16_000, help="文本字段的最大字符数")


def add_relation_source_comparison_arguments(parser: argparse.ArgumentParser) -> None:
    """Add arguments for comparing sources supporting one explicit relation."""
    parser.add_argument("subject_id", metavar="主语实体ID", help="关系主语的明确实体 ID")
    parser.add_argument("predicate", metavar="关系谓词", help="要比较出处的关系谓词")
    parser.add_argument("object_id", metavar="宾语实体ID", help="关系宾语的明确实体 ID")
    parser.add_argument("input", nargs="?", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--input", "-i", dest="input_option", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--output", "-o", type=Path, help="将 Markdown 内容写入文件（默认输出到终端）")
    parser.add_argument("--max-records", type=int, default=10_000, help="最多读取的记录数")
    parser.add_argument("--max-record-bytes", type=int, default=64_000, help="单条记录的最大字节数")
    parser.add_argument("--max-text-chars", type=int, default=16_000, help="文本字段的最大字符数")


def add_concept_path_arguments(parser: argparse.ArgumentParser) -> None:
    """Add arguments for a cited, directed path between two concept queries."""
    parser.epilog = "结果保留关系方向、来源定位与原文片段；仅用于知识整理，不构成诊断、治疗或临床决策建议。"
    parser.add_argument("start_query", metavar="起点查询", help="起点实体的 ID、名称或别名")
    parser.add_argument("end_query", metavar="终点查询", help="终点实体的 ID、名称或别名")
    parser.add_argument("input", nargs="?", help="JSONL 文件路径；使用 - 从标准输入读取；默认为内置医学图谱")
    parser.add_argument("--input", "-i", dest="input_option", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--max-hops", type=int, default=3, help="允许的最大有向关系跳数（默认：3）")
    parser.add_argument(
        "--source",
        dest="source_ids",
        action="append",
        metavar="来源ID",
        help="仅查询指定来源 ID 的证据；可重复指定；不指定时不限制来源",
    )
    parser.add_argument(
        "--format",
        choices=("terminal", "json", "markdown"),
        default="json",
        help="输出格式（terminal 为逐跳终端摘要；默认：json）",
    )
    parser.add_argument("--output", "-o", type=Path, help="将内容写入文件（默认输出到终端）")
    parser.add_argument("--max-records", type=int, default=10_000, help="最多读取的记录数")
    parser.add_argument("--max-record-bytes", type=int, default=64_000, help="单条记录的最大字节数")
    parser.add_argument("--max-text-chars", type=int, default=16_000, help="文本字段的最大字符数")


def add_relation_paths_arguments(parser: argparse.ArgumentParser) -> None:
    """Add arguments for listing directed relationship paths from one query."""
    parser.epilog = "结果保留关系方向、来源定位与原文片段；仅用于知识整理，不构成诊断、治疗或临床决策建议。"
    parser.add_argument("start_query", metavar="起点查询", help="起点实体的 ID、名称或别名")
    parser.add_argument("input", nargs="?", help="JSONL 文件路径；使用 - 从标准输入读取；默认为内置医学图谱")
    parser.add_argument("--input", "-i", dest="input_option", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--max-hops", type=int, default=3, help="允许的最大有向关系跳数（默认：3）")
    parser.add_argument(
        "--source",
        dest="source_ids",
        action="append",
        metavar="来源ID",
        help="仅查询指定来源 ID 的证据；可重复指定；不指定时不限制来源",
    )
    parser.add_argument(
        "--format",
        choices=("terminal", "json", "markdown"),
        default="terminal",
        help="输出格式；terminal 为可读终端资料，markdown 为可保存报告（默认：terminal）",
    )
    parser.add_argument("--output", "-o", type=Path, help="将内容写入文件（默认输出到终端）")
    parser.add_argument("--max-records", type=int, default=10_000, help="最多读取的记录数")
    parser.add_argument("--max-record-bytes", type=int, default=64_000, help="单条记录的最大字节数")
    parser.add_argument("--max-text-chars", type=int, default=16_000, help="文本字段的最大字符数")


def add_source_relations_arguments(parser: argparse.ArgumentParser) -> None:
    """Add arguments for looking up relationships from a source ID or title."""
    parser.add_argument("source_query", metavar="来源查询", help="来源的完整 ID 或标题片段；多个匹配时仅返回候选来源")
    parser.add_argument("input", nargs="?", help="JSONL 文件路径；使用 - 从标准输入读取；默认为内置医学图谱")
    parser.add_argument("--input", "-i", dest="input_option", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--source-version", help="明确选择来源版本；同一来源 ID 有多个版本时必须指定")
    parser.add_argument("--format", choices=("json", "markdown"), default="json", help="输出格式（默认：json）")
    parser.add_argument("--output", "-o", type=Path, help="将内容写入文件（默认输出到终端）")
    parser.add_argument("--max-records", type=int, default=10_000, help="最多读取的记录数")
    parser.add_argument("--max-record-bytes", type=int, default=64_000, help="单条记录的最大字节数")
    parser.add_argument("--max-text-chars", type=int, default=16_000, help="文本字段的最大字符数")


def add_citation_list_arguments(parser: argparse.ArgumentParser) -> None:
    """Add arguments for listing citations attached to a queried entity's relationships."""
    parser.add_argument("query", metavar="概念查询", help="关系中心实体的 ID、名称或别名")
    parser.add_argument("--input", "-i", dest="input_path", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--depth", type=int, choices=(1, 2), default=1, help="关系展开层数（默认：1）")
    parser.add_argument(
        "--format",
        choices=("terminal", "markdown"),
        default="terminal",
        help="输出格式（默认：terminal）",
    )
    parser.add_argument("--output", "-o", type=Path, help="将内容写入文件（默认输出到终端）")
    parser.add_argument("--max-records", type=int, default=10_000, help="最多读取的记录数")
    parser.add_argument("--max-record-bytes", type=int, default=64_000, help="单条记录的最大字节数")
    parser.add_argument("--max-text-chars", type=int, default=16_000, help="文本字段的最大字符数")


def run_citation_list_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Render each supplied provenance occurrence for a queried entity."""
    from evidence_graph.relationships import (
        expand_relationships,
        render_citation_list_markdown,
        render_citation_list_terminal,
    )

    if min(args.max_records, args.max_record_bytes, args.max_text_chars) <= 0:
        parser.error("所有限制值都必须为正数")
    if not args.query.strip():
        parser.error("概念查询不能为空")

    limits = IngestionLimits(args.max_records, args.max_record_bytes, args.max_text_chars)
    try:
        if args.input_path is None:
            from medgraph_agent.evidence_graph import build_builtin_graph

            graph = build_builtin_graph()
        elif args.input_path == "-":
            graph = ingest_records(_read_jsonl(iter(sys.stdin)), limits)
        else:
            input_file = Path(args.input_path)
            if args.output is not None and (
                args.output.resolve() == input_file.resolve()
                or (args.output.exists() and input_file.exists() and args.output.samefile(input_file))
            ):
                raise ValueError("输出路径不能与输入 JSONL 文件相同")
            with input_file.open(encoding="utf-8") as stream:
                graph = ingest_records(_read_jsonl(iter(stream)), limits)

        for diagnostic in graph.diagnostics:
            record = f"，记录 {diagnostic.record_index}" if diagnostic.record_index is not None else ""
            print(
                f"evidence-graph: {diagnostic.severity} · {diagnostic.code}{record}：{diagnostic.message}",
                file=sys.stderr,
            )

        result = expand_relationships(graph, args.query, args.depth)
        if result.status == "no_match":
            print(f"未找到匹配实体：{args.query}。", file=sys.stderr)
        elif result.status == "no_relationships":
            print(f"实体“{args.query}”在 {args.depth} 层范围内没有关系。", file=sys.stderr)

        render = render_citation_list_markdown if args.format == "markdown" else render_citation_list_terminal
        content = render(result)
        if args.output is not None:
            args.output.write_text(content, encoding="utf-8")
        else:
            print(content, end="" if content.endswith("\n") else "\n")
    except (OSError, UnicodeError, ValueError) as error:
        print(f"evidence-graph: {error}", file=sys.stderr)
        return 2
    return 1 if any(item.severity == "error" for item in graph.diagnostics) else 0


def add_source_relation_comparison_arguments(parser: argparse.ArgumentParser) -> None:
    """Add arguments for comparing relations cited by two selected sources."""
    parser.add_argument("concept_query", metavar="概念", help="要比较其直接关系的实体 ID、名称或别名")
    parser.add_argument("first_source_query", metavar="第一来源", help="第一来源的完整 ID 或标题片段")
    parser.add_argument("second_source_query", metavar="第二来源", help="第二来源的完整 ID 或标题片段")
    parser.add_argument("input", nargs="?", help="JSONL 文件路径；使用 - 从标准输入读取；默认为内置医学图谱")
    parser.add_argument("--input", "-i", dest="input_option", help="JSONL 文件路径；使用 - 从标准输入读取")
    parser.add_argument("--first-source-version", help="明确选择第一来源版本")
    parser.add_argument("--second-source-version", help="明确选择第二来源版本")
    parser.add_argument("--format", choices=("json", "markdown"), default="json", help="输出格式（默认：json）")
    parser.add_argument("--output", "-o", type=Path, help="将内容写入文件（默认输出到终端）")
    parser.add_argument("--max-records", type=int, default=10_000, help="最多读取的记录数")
    parser.add_argument("--max-record-bytes", type=int, default=64_000, help="单条记录的最大字节数")
    parser.add_argument("--max-text-chars", type=int, default=16_000, help="文本字段的最大字符数")


def _validated_source_ids(source_ids: list[str] | None, parser: argparse.ArgumentParser) -> tuple[str, ...] | None:
    if source_ids is None:
        return None
    if any(not source_id.strip() for source_id in source_ids):
        parser.error("来源 ID 不能为空")
    return tuple(dict.fromkeys(source_id.strip() for source_id in source_ids))


def _scope_graph_to_sources(graph: EvidenceGraph, source_ids: tuple[str, ...]) -> EvidenceGraph:
    selected = set(source_ids)
    known = {source.id for source in graph.sources}
    known.update(span.source_id for claim in graph.claims for span in claim.provenance)
    unknown = tuple(sorted(selected - known))
    if unknown:
        raise ValueError(f"未找到指定来源 ID：{'、'.join(unknown)}。未执行全库查询；请检查来源 ID 后重试。")

    claims = []
    for claim in graph.claims:
        provenance = tuple(span for span in claim.provenance if span.source_id in selected)
        if provenance:
            claims.append(claim.model_copy(update={"provenance": provenance}))
    return graph.model_copy(
        update={
            "sources": tuple(source for source in graph.sources if source.id in selected),
            "claims": tuple(claims),
        }
    )


def run_comparison_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Compare two entity queries and emit the comparison as Markdown."""
    from evidence_graph.relationships import compare_entities, render_comparison_markdown

    if args.input is not None and args.input_option is not None:
        parser.error("输入路径只能通过位置参数或 --input 指定一次")
    if min(args.max_records, args.max_record_bytes, args.max_text_chars) <= 0:
        parser.error("所有限制值都必须为正数")
    if not args.left_id.strip() or not args.right_id.strip():
        parser.error("左右实体查询不能为空")

    input_path = args.input_option if args.input_option is not None else args.input
    limits = IngestionLimits(args.max_records, args.max_record_bytes, args.max_text_chars)
    try:
        if input_path is None:
            from medgraph_agent.evidence_graph import build_builtin_graph

            graph = build_builtin_graph()
        elif input_path == "-":
            graph = ingest_records(_read_jsonl(iter(sys.stdin)), limits)
        else:
            with open(input_path, encoding="utf-8") as stream:
                graph = ingest_records(_read_jsonl(iter(stream)), limits)

        from evidence_graph.concept_paths import _match_entities

        resolved_queries = []
        for side, query in (("左侧", args.left_id.strip()), ("右侧", args.right_id.strip())):
            matched_ids = _match_entities(graph, query)
            if not matched_ids:
                raise ValueError(
                    f"{side}查询“{query}”未匹配到图谱实体。请检查 ID、精确名称或别名；"
                    "也可运行 `medgraph evidence-graph --entity '实体名称' --format markdown` 查看匹配实体。"
                )
            if len(matched_ids) > 1:
                candidates = "、".join(f"`{entity_id}`" for entity_id in matched_ids)
                raise ValueError(
                    f"{side}查询“{query}”存在歧义，匹配到多个实体：{candidates}。"
                    "请改用其中一个明确实体 ID 后重试。"
                )
            resolved_queries.append(query)

        result = compare_entities(graph, *resolved_queries)
        content = render_comparison_markdown(result)
        if args.output is not None:
            args.output.write_text(content, encoding="utf-8")
        else:
            print(content, end="" if content.endswith("\n") else "\n")
    except (OSError, UnicodeError, ValueError) as error:
        print(f"evidence-graph: {error}", file=sys.stderr)
        return 2
    return 1 if any(item.severity == "error" for item in graph.diagnostics) else 0


def run_relation_source_comparison_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Compare the sources attached to an explicit relation and emit Markdown."""
    from evidence_graph.relationships import (
        compare_relation_sources,
        render_relation_source_comparison_markdown,
    )

    if args.input is not None and args.input_option is not None:
        parser.error("输入路径只能通过位置参数或 --input 指定一次")
    if min(args.max_records, args.max_record_bytes, args.max_text_chars) <= 0:
        parser.error("所有限制值都必须为正数")
    if not args.subject_id.strip() or not args.predicate.strip() or not args.object_id.strip():
        parser.error("主语实体 ID、关系谓词和宾语实体 ID 均不能为空")

    subject_id = args.subject_id.strip()
    predicate = args.predicate.strip()
    object_id = args.object_id.strip()
    input_path = args.input_option if args.input_option is not None else args.input
    limits = IngestionLimits(args.max_records, args.max_record_bytes, args.max_text_chars)
    try:
        if input_path is None:
            from medgraph_agent.evidence_graph import build_builtin_graph

            graph = build_builtin_graph()
        elif input_path == "-":
            graph = ingest_records(_read_jsonl(iter(sys.stdin)), limits)
        else:
            with open(input_path, encoding="utf-8") as stream:
                graph = ingest_records(_read_jsonl(iter(stream)), limits)

        entity_ids = {entity.id for entity in graph.entities}
        missing_ids = [entity_id for entity_id in (subject_id, object_id) if entity_id not in entity_ids]
        if missing_ids:
            missing = "、".join(f"“{entity_id}”" for entity_id in missing_ids)
            raise ValueError(
                f"关系参数必须使用图谱中已收录的明确实体 ID；未找到：{missing}。"
                "请先运行 `medgraph evidence-graph [--input JSONL] --entity '实体名称' "
                "--format markdown` 查看“匹配实体”及 ID，再选定 ID 重试。"
            )

        result = compare_relation_sources(graph, subject_id, predicate, object_id)
        content = render_relation_source_comparison_markdown(result)
        if args.output is not None:
            args.output.write_text(content, encoding="utf-8")
        else:
            print(content, end="" if content.endswith("\n") else "\n")
    except (OSError, UnicodeError, ValueError) as error:
        print(f"evidence-graph: {error}", file=sys.stderr)
        return 2
    return 1 if any(item.severity == "error" for item in graph.diagnostics) else 0


def run_concept_path_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Find a directed, cited concept path and emit the requested format."""
    from evidence_graph.concept_paths import (
        find_concept_paths,
        render_concept_path_json,
        render_concept_path_markdown,
    )

    if args.input is not None and args.input_option is not None:
        parser.error("输入路径只能通过位置参数或 --input 指定一次")
    if min(args.max_records, args.max_record_bytes, args.max_text_chars) <= 0:
        parser.error("所有限制值都必须为正数")
    if args.max_hops <= 0:
        parser.error("--max-hops 必须为正整数")
    if not args.start_query.strip() or not args.end_query.strip():
        parser.error("起点查询和终点查询均不能为空")
    source_ids = _validated_source_ids(args.source_ids, parser)

    input_path = args.input_option if args.input_option is not None else args.input
    limits = IngestionLimits(args.max_records, args.max_record_bytes, args.max_text_chars)
    try:
        if input_path is None:
            from medgraph_agent.evidence_graph import build_builtin_graph

            graph = build_builtin_graph()
        elif input_path == "-":
            graph = ingest_records(_read_jsonl(iter(sys.stdin)), limits)
        else:
            input_file = Path(input_path)
            if args.output is not None and (
                args.output.resolve() == input_file.resolve()
                or (args.output.exists() and input_file.exists() and args.output.samefile(input_file))
            ):
                raise ValueError("输出路径不能与输入 JSONL 文件相同")
            with input_file.open(encoding="utf-8") as stream:
                graph = ingest_records(_read_jsonl(iter(stream)), limits)

        result = find_concept_paths(
            graph,
            args.start_query,
            args.end_query,
            max_hops=args.max_hops,
            source_ids=source_ids,
        )
        if result.status != "ok":
            print(result.message, file=sys.stderr)

        if args.format == "markdown":
            content = render_concept_path_markdown(result)
        elif args.format == "terminal":
            content = _render_concept_path_terminal(result)
        else:
            content = render_concept_path_json(result)
        if args.output is not None:
            args.output.write_text(content, encoding="utf-8")
        else:
            print(content, end="" if content.endswith("\n") else "\n")
    except (OSError, UnicodeError, ValueError) as error:
        print(f"evidence-graph: {error}", file=sys.stderr)
        return 2
    return 1 if any(item.severity == "error" for item in graph.diagnostics) else 0


def _render_concept_path_terminal(result: object) -> str:
    """Render concept paths as a concise, hop-by-hop terminal report."""
    lines = [
        "有向概念路径证据",
        (
            f"说明：{result.disclaimer} 最短仅按关系跳数衡量；各跳可引用不同来源，"
            "整条路径不是单一来源结论，也不表示因果关系或诊疗建议。"
        ),
        f"起点查询：{result.start_query}",
        f"终点查询：{result.end_query}",
        f"最大跳数：{result.max_hops if result.max_hops is not None else '无效'}",
        (
            "来源范围：全部来源"
            if result.source_ids is None
            else f"来源范围：{'、'.join(result.source_ids) or '全部来源'}"
        ),
        f"状态：{result.status}",
        f"说明：{result.message or result.status}",
    ]
    if result.start_candidates:
        lines.append(f"起点候选 ID：{'、'.join(result.start_candidates)}")
    if result.end_candidates:
        lines.append(f"终点候选 ID：{'、'.join(result.end_candidates)}")
    if result.unknown_source_ids:
        lines.append(f"未知来源 ID：{'、'.join(result.unknown_source_ids)}")
    if not result.paths:
        lines.append("当前范围内没有可列出的路径。")
        return "\n".join(lines) + "\n"

    for path_index, path in enumerate(result.paths, start=1):
        lines.extend(("", f"路径 {path_index}（{path.hops} 跳）"))
        lines.append(" → ".join(f"{node.label} ({node.id})" for node in path.nodes))
        for edge_index, edge in enumerate(path.edges, start=1):
            subject = path.nodes[edge_index - 1]
            obj = path.nodes[edge_index]
            lines.append(
                f"  第 {edge_index} 跳：{subject.label} --[{edge.predicate}]--> {obj.label}"
            )
            lines.extend((
                f"    Claim ID：{edge.id}",
                f"    极性：{edge.polarity}",
                f"    置信度：{edge.confidence:g}",
            ))
            if not edge.provenance:
                lines.append("    出处：未提供")
                continue
            for evidence_index, reference in enumerate(edge.provenance, start=1):
                resolution = {
                    "resolved": "已匹配来源",
                    "missing": "未匹配到来源记录",
                    "ambiguous": "同一来源标识对应多个版本，无法确定",
                }[reference.resolution]
                lines.extend((
                    f"    出处 {evidence_index}：",
                    f"      来源 ID：{reference.source_id or '未提供'}",
                    f"      来源解析：{resolution}",
                    f"      来源版本：{reference.source_version or '版本未确定'}",
                    f"      定位：{reference.locator or '未提供'}",
                    f"      字符范围：[{reference.start}, {reference.end})",
                ))
                if reference.text:
                    lines.append("      原文片段：")
                    lines.extend(f"        {line}" for line in reference.text.splitlines())
                else:
                    lines.append("      原文片段：未收录")
    return "\n".join(lines) + "\n"


def run_relation_paths_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Find directed paths from one concept query and emit the requested format."""
    from evidence_graph.relationships import find_relation_paths

    if args.input is not None and args.input_option is not None:
        parser.error("输入路径只能通过位置参数或 --input 指定一次")
    if min(args.max_records, args.max_record_bytes, args.max_text_chars) <= 0:
        parser.error("所有限制值都必须为正数")
    if args.max_hops <= 0:
        parser.error("--max-hops 必须为正整数")
    if not args.start_query.strip():
        parser.error("起点查询不能为空")
    source_ids = _validated_source_ids(args.source_ids, parser)

    input_path = args.input_option if args.input_option is not None else args.input
    limits = IngestionLimits(args.max_records, args.max_record_bytes, args.max_text_chars)
    try:
        if input_path is None:
            from medgraph_agent.evidence_graph import build_builtin_graph

            graph = build_builtin_graph()
        elif input_path == "-":
            graph = ingest_records(_read_jsonl(iter(sys.stdin)), limits)
        else:
            input_file = Path(input_path)
            if args.output is not None and (
                args.output.resolve() == input_file.resolve()
                or (args.output.exists() and input_file.exists() and args.output.samefile(input_file))
            ):
                raise ValueError("输出路径不能与输入 JSONL 文件相同")
            with input_file.open(encoding="utf-8") as stream:
                graph = ingest_records(_read_jsonl(iter(stream)), limits)

        result = find_relation_paths(
            graph,
            args.start_query,
            max_hops=args.max_hops,
            source_ids=source_ids,
        )
        if result.status != "ok":
            print(result.message, file=sys.stderr)

        if args.format == "markdown":
            content = _render_relation_paths_markdown(result)
        elif args.format == "json":
            content = result.stable_json()
        else:
            content = _render_relation_paths_terminal(result)
        if args.output is not None:
            args.output.write_text(content, encoding="utf-8")
        else:
            print(content, end="" if content.endswith("\n") else "\n")
    except (OSError, UnicodeError, ValueError) as error:
        print(f"evidence-graph: {error}", file=sys.stderr)
        return 2
    return 1 if any(item.severity == "error" for item in graph.diagnostics) else 0


def _render_relation_paths_terminal(result: object) -> str:
    """Render a relation-path result with its retained evidence for terminal reading."""
    lines = [
        "从起点出发的有向关系路径",
        f"起点查询：{result.start_query}",
        f"最大跳数：{result.max_hops if result.max_hops is not None else '无效'}",
        (
            "来源范围：全部来源"
            if result.source_ids is None
            else f"来源范围：{'、'.join(result.source_ids) or '全部来源'}"
        ),
        f"状态：{result.status}",
        f"说明：{result.message or result.status}",
    ]
    if result.matched_entity_ids:
        lines.append(f"起点匹配 ID：{'、'.join(result.matched_entity_ids)}")
    if result.unknown_source_ids:
        lines.append(f"未知来源 ID：{'、'.join(result.unknown_source_ids)}")
    if not result.paths:
        lines.append("当前范围内没有可列出的路径。")
        return "\n".join(lines) + "\n"

    for path_index, path in enumerate(result.paths, start=1):
        lines.extend(("", f"路径 {path_index}（{path.hops} 跳）"))
        lines.append(" → ".join(f"{node.label} ({node.id})" for node in path.nodes))
        for edge_index, edge in enumerate(path.edges, start=1):
            subject = path.nodes[edge_index - 1]
            obj = path.nodes[edge_index]
            lines.extend((
                (
                    f"  关系 {edge_index}：{subject.label} ({subject.id}) → {edge.predicate} → "
                    f"{obj.label} ({obj.id})"
                ),
                f"    关系 ID：{edge.id}；极性：{edge.polarity}；置信度：{edge.confidence:g}",
            ))
            for evidence_index, reference in enumerate(edge.provenance, start=1):
                version = reference.source_version or "版本未确定"
                lines.extend((
                    (
                        f"    出处 {evidence_index}：{reference.source_id} @ {version} "
                        f"（{reference.resolution}）"
                    ),
                    f"      定位：{reference.locator or '未提供'}",
                    f"      字符范围：[{reference.start}, {reference.end})",
                ))
                if reference.metadata:
                    metadata = "；".join(f"{key}：{value}" for key, value in sorted(reference.metadata.items()))
                    lines.append(f"      来源元数据：{metadata}")
                if reference.text:
                    lines.append("      原文片段：")
                    lines.extend(f"        {line}" for line in reference.text.splitlines())
                else:
                    lines.append("      原文片段：未提供。")
    return "\n".join(lines) + "\n"


def _render_relation_paths_markdown(result: object) -> str:
    """Render a relation-path result as a cited Markdown report."""
    from evidence_graph.relationships import _append_comparison_claim, _markdown_code

    lines = [
        "# 有向关系路径证据",
        "",
        f"> {result.disclaimer} 本报告仅整理当前数据集已记录内容，不自动联网补充。",
        "",
        f"- 起点查询：{_markdown_code(result.start_query)}",
        f"- 最大跳数：{result.max_hops if result.max_hops is not None else '无效'}",
        (
            "- 来源范围：全部来源"
            if result.source_ids is None
            else f"- 来源范围：{', '.join(_markdown_code(item) for item in result.source_ids)}"
        ),
        f"- 状态：{result.status}",
        f"- 起点匹配 ID：{', '.join(_markdown_code(item) for item in result.matched_entity_ids) or '无'}",
        f"- 说明：{result.message or result.status}",
        "",
        "## 路径",
        "",
    ]
    if not result.paths:
        lines.append(result.message or result.status)
        return "\n".join(lines).rstrip() + "\n"

    for path_index, path in enumerate(result.paths, start=1):
        lines.extend((f"### 路径 {path_index}（{path.hops} 跳）", ""))
        lines.append(
            " → ".join(f"{_markdown_code(node.label)} ({_markdown_code(node.id)})" for node in path.nodes)
        )
        lines.extend(("", "关系与出处：", ""))
        entity_by_id = {node.id: node for node in path.nodes}
        for edge_index, edge in enumerate(path.edges, start=1):
            lines.extend((f"#### 关系 {edge_index}", ""))
            _append_comparison_claim(lines, edge, entity_by_id)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def run_source_relations_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Look up cited relationships from one unambiguously selected source."""
    from evidence_graph.source_relations import (
        find_source_relations,
        render_source_relations_json,
        render_source_relations_markdown,
    )

    if args.input is not None and args.input_option is not None:
        parser.error("输入路径只能通过位置参数或 --input 指定一次")
    if min(args.max_records, args.max_record_bytes, args.max_text_chars) <= 0:
        parser.error("所有限制值都必须为正数")
    if not args.source_query.strip():
        parser.error("来源查询不能为空")

    input_path = args.input_option if args.input_option is not None else args.input
    limits = IngestionLimits(args.max_records, args.max_record_bytes, args.max_text_chars)
    try:
        if input_path is None:
            from medgraph_agent.evidence_graph import build_builtin_graph

            graph = build_builtin_graph()
        elif input_path == "-":
            graph = ingest_records(_read_jsonl(iter(sys.stdin)), limits)
        else:
            input_file = Path(input_path)
            if args.output is not None and (
                args.output.resolve() == input_file.resolve()
                or (args.output.exists() and input_file.exists() and args.output.samefile(input_file))
            ):
                raise ValueError("输出路径不能与输入 JSONL 文件相同")
            with input_file.open(encoding="utf-8") as stream:
                graph = ingest_records(_read_jsonl(iter(stream)), limits)

        result = find_source_relations(graph, args.source_query, source_version=args.source_version)
        if result.status != "ok":
            print(result.message, file=sys.stderr)

        render = render_source_relations_markdown if args.format == "markdown" else render_source_relations_json
        content = render(result)
        if args.output is not None:
            args.output.write_text(content, encoding="utf-8")
        else:
            print(content, end="" if content.endswith("\n") else "\n")
    except (OSError, UnicodeError, ValueError) as error:
        print(f"evidence-graph: {error}", file=sys.stderr)
        return 2
    return 1 if any(item.severity == "error" for item in graph.diagnostics) else 0


def run_source_relation_comparison_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Compare direct relations cited by two independently selected sources."""
    from evidence_graph.source_relation_comparison import (
        compare_source_relations,
        render_source_relation_comparison_markdown,
    )

    if args.input is not None and args.input_option is not None:
        parser.error("输入路径只能通过位置参数或 --input 指定一次")
    if min(args.max_records, args.max_record_bytes, args.max_text_chars) <= 0:
        parser.error("所有限制值都必须为正数")
    if not args.concept_query.strip():
        parser.error("概念查询不能为空")
    if not args.first_source_query.strip() or not args.second_source_query.strip():
        parser.error("两个来源查询均不能为空")

    input_path = args.input_option if args.input_option is not None else args.input
    limits = IngestionLimits(args.max_records, args.max_record_bytes, args.max_text_chars)
    try:
        if input_path is None:
            from medgraph_agent.evidence_graph import build_builtin_graph

            graph = build_builtin_graph()
        elif input_path == "-":
            graph = ingest_records(_read_jsonl(iter(sys.stdin)), limits)
        else:
            input_file = Path(input_path)
            if args.output is not None and (
                args.output.resolve() == input_file.resolve()
                or (args.output.exists() and input_file.exists() and args.output.samefile(input_file))
            ):
                raise ValueError("输出路径不能与输入 JSONL 文件相同")
            with input_file.open(encoding="utf-8") as stream:
                graph = ingest_records(_read_jsonl(iter(stream)), limits)

        result = compare_source_relations(
            graph,
            args.concept_query,
            args.first_source_query,
            args.second_source_query,
            first_source_version=args.first_source_version,
            second_source_version=args.second_source_version,
        )
        if result.status in ("ambiguous_source", "no_match_source", "same_source"):
            print(result.message, file=sys.stderr)
            return 2
        if result.status == "no_match_concept":
            print(result.message, file=sys.stderr)

        content = (
            render_source_relation_comparison_markdown(result)
            if args.format == "markdown"
            else result.stable_json()
        )
        if args.output is not None:
            args.output.write_text(content, encoding="utf-8")
        else:
            print(content, end="" if content.endswith("\n") else "\n")
    except (OSError, UnicodeError, ValueError) as error:
        print(f"evidence-graph: {error}", file=sys.stderr)
        return 2
    return 1 if any(item.severity == "error" for item in graph.diagnostics) else 0


def run_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Execute a parsed evidence graph command without changing stdout contracts."""
    from evidence_graph.relationships import (
        expand_relationships,
        render_graphml,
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
    source_ids = _validated_source_ids(args.source_ids, parser)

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

        if source_ids is not None:
            graph = _scope_graph_to_sources(graph, source_ids)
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
            "graphml": render_graphml,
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
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "citation-list":
        parser = _ChineseArgumentParser(
            prog="evidence-graph citation-list",
            description="按实体查询关系引文，保留每条出处记录中的来源、定位与原文。",
        )
        add_citation_list_arguments(parser)
        args = parser.parse_args(argv[1:])
        return run_citation_list_command(args, parser)
    if argv and argv[0] == "source-relations":
        parser = _ChineseArgumentParser(
            prog="evidence-graph source-relations",
            description="按来源 ID 或标题查询该来源记录的关系，并保留定位与原文片段。",
        )
        add_source_relations_arguments(parser)
        args = parser.parse_args(argv[1:])
        return run_source_relations_command(args, parser)
    if argv and argv[0] == "compare-source-relations":
        parser = _ChineseArgumentParser(
            prog="evidence-graph compare-source-relations",
            description="分别解析两个来源并比较其记录的概念直接关系。",
        )
        add_source_relation_comparison_arguments(parser)
        args = parser.parse_args(argv[1:])
        return run_source_relation_comparison_command(args, parser)
    if argv and argv[0] == "compare-relation-sources":
        parser = _ChineseArgumentParser(
            prog="evidence-graph compare-relation-sources",
            description="比较一条明确关系的不同出处，并输出 Markdown 报告。",
        )
        add_relation_source_comparison_arguments(parser)
        args = parser.parse_args(argv[1:])
        return run_relation_source_comparison_command(args, parser)
    if argv and argv[0] == "compare-entities":
        parser = _ChineseArgumentParser(
            prog="evidence-graph compare-entities",
            description="比较两个实体的一跳共享关联，逐项显示两侧关系类型、方向和已有来源依据。",
        )
        add_comparison_arguments(parser)
        args = parser.parse_args(argv[1:])
        return run_comparison_command(args, parser)
    if argv and argv[0] == "concept-path":
        parser = _ChineseArgumentParser(
            prog="evidence-graph concept-path",
            description="查询两个概念之间的有向证据路径，并保留每一跳的出处。",
        )
        add_concept_path_arguments(parser)
        args = parser.parse_args(argv[1:])
        return run_concept_path_command(args, parser)
    if argv and argv[0] == "relation-paths":
        parser = _ChineseArgumentParser(
            prog="evidence-graph relation-paths",
            description="列出一个起点可达的有向关系路径，并保留每一跳的出处。",
        )
        add_relation_paths_arguments(parser)
        args = parser.parse_args(argv[1:])
        return run_relation_paths_command(args, parser)

    parser = _ChineseArgumentParser(
        prog="evidence-graph",
        description="查询内置实体或导入证据 JSONL，展开关系并导出带出处的图谱或 Markdown 资料。",
    )
    add_arguments(parser)
    args = parser.parse_args(argv)
    return run_command(args, parser)


if __name__ == "__main__":
    raise SystemExit(main())
