"""Cover local evidence-text matching, provenance grouping, and CLI validation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from evidence_graph.ingest import ingest_records
from evidence_graph.models import Claim, Entity, EvidenceGraph, EvidenceSource, ProvenanceSpan
from evidence_graph.text_search import (
    TextSearchResult,
    render_text_search_markdown,
    search_evidence_text,
)

REPOSITORY = Path(__file__).resolve().parents[1]
QUOTE = "这是一段中文关键词检索的合成证据，不构成医疗建议。"
PREFIX = "背景片段中的不可搜索词。"


def _record(
    source_id, version="v1", *, subject="起点甲", obj="中点乙", predicate="关联",
    polarity="supports", confidence=0.7,
):
    return {
        "source_id": source_id,
        "source_version": version,
        "locator": f"documents/{source_id}-{version}.md",
        "metadata": {"title": "仅元数据可见词"},
        "text": PREFIX + QUOTE + "尾部片段。",
        "start": len(PREFIX),
        "end": len(PREFIX) + len(QUOTE),
        "subject": subject,
        "predicate": predicate,
        "object": obj,
        "polarity": polarity,
        "confidence": confidence,
    }


@pytest.fixture
def evidence_records():
    return [
        _record("shared"),
        _record(
            "shared", subject="终点丙", obj="起点甲", predicate="反向关联",
            polarity="uncertain", confidence=0.35,
        ),
        _record("shared", "v2", polarity="refutes"),
        _record("independent", subject="独立丁", obj="独立戊"),
    ]


@pytest.fixture
def graph(evidence_records):
    return ingest_records(evidence_records)


def _graph_with_spans(*spans, sources=None):
    if sources is None:
        sources = (EvidenceSource(id="source", version="v1", locator="documents/source-v1.md"),)
    return EvidenceGraph(
        sources=sources,
        entities=(
            Entity(id="subject", kind="concept", label="起点甲", normalized_label="起点甲"),
            Entity(id="object", kind="concept", label="终点乙", normalized_label="终点乙"),
        ),
        claims=(Claim(
            id="claim", subject_id="subject", predicate="关联", object_id="object",
            polarity="supports", confidence=0.7, provenance=spans,
        ),),
    )


def _run_cli(*arguments, input_text="", module="medgraph_agent.cli"):
    environment = os.environ.copy()
    import_paths = [str(REPOSITORY / "src"), str(REPOSITORY)]
    if environment.get("PYTHONPATH"):
        import_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(import_paths)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-m", module, *map(str, arguments)],
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=REPOSITORY,
        env=environment,
        timeout=30,
        check=False,
    )


def _jsonl(records):
    return "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n"


def test_chinese_literal_search_uses_character_offsets_and_recorded_context(graph):
    query = "中文关键词"
    result = search_evidence_text(graph, query, context_chars=2)
    offset = QUOTE.index(query)
    text_end = offset + len(query)

    assert result.status == "ok"
    assert result.query == query
    assert result.context_chars == 2
    assert len(result.hits) == 3
    for hit in result.hits:
        assert hit.text == QUOTE
        assert (hit.start, hit.end) == (len(PREFIX), len(PREFIX) + len(QUOTE))
        assert hit.position_consistent is True
        assert len(hit.matches) == 1
        match = hit.matches[0]
        assert (match.text_start, match.text_end) == (offset, text_end)
        assert (match.start, match.end) == (len(PREFIX) + offset, len(PREFIX) + text_end)
        assert (match.context_start, match.context_end) == (
            len(PREFIX) + offset - 2, len(PREFIX) + text_end + 2,
        )
        assert match.context == QUOTE[offset - 2:text_end + 2]


def test_shared_quotes_group_claims_but_keep_source_versions_and_direction(graph):
    result = search_evidence_text(graph, "中文关键词")
    hits = {(hit.source_id, hit.source_version): hit for hit in result.hits}
    sources = {(source.id, source.version): source for source in graph.sources}
    labels = {entity.id: entity.label for entity in result.entities}

    assert (result.source_count, result.claim_count, result.evidence_count) == (3, 4, 3)
    assert result.searchable_evidence_count == 3
    assert result.missing_text_evidence_count == 0
    assert result.sources_without_text_count == 0
    assert result.unresolved_text_evidence_count == 0
    assert set(hits) == {("shared", "v1"), ("shared", "v2"), ("independent", "v1")}
    assert {
        (labels[claim.subject_id], claim.predicate, labels[claim.object_id], claim.polarity, claim.confidence)
        for claim in hits[("shared", "v1")].claims
    } == {
        ("起点甲", "关联", "中点乙", "supports", 0.7),
        ("终点丙", "反向关联", "起点甲", "uncertain", 0.35),
    }
    assert [claim.polarity for claim in hits[("shared", "v2")].claims] == ["refutes"]
    assert len(hits[("independent", "v1")].claims) == 1
    for key, hit in hits.items():
        assert hit.resolution == "resolved"
        assert hit.locator == sources[key].locator
        assert hit.metadata == sources[key].metadata
        assert hit.claims == tuple(
            claim for claim in graph.claims
            if any((span.source_id, span.source_version) == key for span in claim.provenance)
        )


def test_grouping_keeps_different_ranges_and_exact_text_but_deduplicates_claims():
    first = ProvenanceSpan(source_id="source", source_version="v1", start=0, end=3, text="同词甲")
    different_range = first.model_copy(update={"start": 10, "end": 13})
    different_text = first.model_copy(update={"text": "同词乙"})
    graph = _graph_with_spans(first, first, different_range, different_text)

    result = search_evidence_text(graph, "同词")

    assert result.evidence_count == 3
    assert {(hit.start, hit.end, hit.text) for hit in result.hits} == {
        (0, 3, "同词甲"), (10, 13, "同词甲"), (0, 3, "同词乙"),
    }
    assert all(hit.claims == graph.claims for hit in result.hits)


@pytest.mark.parametrize("context_chars", [0, 1, 40])
def test_overlapping_occurrences_and_context_stay_within_the_recorded_span(context_chars):
    text = "甲甲甲。"
    span = ProvenanceSpan(source_id="source", source_version="v1", start=12, end=16, text=text)

    result = search_evidence_text(_graph_with_spans(span), "甲甲", context_chars=context_chars)

    assert len(result.hits) == 1
    assert [(match.start, match.end) for match in result.hits[0].matches] == [(12, 14), (13, 15)]
    for offset, match in enumerate(result.hits[0].matches):
        context_start = max(0, offset - context_chars)
        context_end = min(len(text), offset + 2 + context_chars)
        assert (match.text_start, match.text_end) == (offset, offset + 2)
        assert (match.context_start, match.context_end) == (12 + context_start, 12 + context_end)
        assert match.context == text[context_start:context_end]


@pytest.mark.parametrize("query", ["DOSE", "ｄｏｓｅ", ".*", " dose "])
def test_search_does_not_casefold_normalize_interpret_regex_or_trim_queries(query):
    text = "Dose dose"
    span = ProvenanceSpan(source_id="source", source_version="v1", start=0, end=len(text), text=text)

    result = search_evidence_text(_graph_with_spans(span), query)

    assert result.query == query
    assert result.status == "no_match"
    assert result.hits == ()


@pytest.mark.parametrize(
    "query", ["不可搜索词", "尾部片段", "仅元数据可见词", "documents/", "起点甲", "shared"],
)
def test_search_ignores_unrecorded_surroundings_entities_metadata_and_locators(graph, query):
    result = search_evidence_text(graph, query)

    assert result.status == "no_match"
    assert result.searchable_evidence_count == 3
    assert result.hits == ()
    assert result.entities == ()


@pytest.mark.parametrize("text", ["", "   ", "\t\n"])
def test_blank_provenance_is_counted_without_falling_back_to_source_metadata(text):
    span = ProvenanceSpan(
        source_id="source", source_version="v1", start=0, end=max(1, len(text)), text=text,
    )
    sources = (
        EvidenceSource(
            id="source", version="v1", locator="documents/中文关键词.md",
            metadata={"title": "中文关键词", "text": "中文关键词"},
        ),
        EvidenceSource(id="unreferenced", version="v1", metadata={"text": "中文关键词"}),
    )

    result = search_evidence_text(_graph_with_spans(span, sources=sources), "中文关键词")

    assert result.status == "no_match"
    assert result.source_count == 2
    assert result.evidence_count == result.missing_text_evidence_count == 1
    assert result.searchable_evidence_count == result.unresolved_text_evidence_count == 0
    assert result.sources_without_text_count == 2
    assert result.hits == ()
    exported = render_text_search_markdown(result)
    assert "零命中" in exported
    assert "原文未收录" in exported
    assert "不从名称、元数据、定位链接或关联实体补造命中" in exported


def test_empty_graph_has_explicit_no_match_and_zero_counts():
    result = search_evidence_text(EvidenceGraph(), "中文关键词")

    assert result.status == "no_match"
    assert result.hits == result.entities == result.diagnostics == ()
    assert (
        result.source_count, result.claim_count, result.evidence_count,
        result.searchable_evidence_count, result.missing_text_evidence_count,
        result.sources_without_text_count, result.unresolved_text_evidence_count,
    ) == (0, 0, 0, 0, 0, 0, 0)
    assert "不表示完整来源或外部文献中不存在相关内容" in render_text_search_markdown(result)


def test_inconsistent_range_reports_only_exact_text_offsets_not_invented_source_positions():
    text = "背景中文关键词尾段"
    span = ProvenanceSpan(source_id="source", source_version="v1", start=100, end=102, text=text)

    result = search_evidence_text(_graph_with_spans(span), "中文关键词", context_chars=2)

    hit, = result.hits
    match, = hit.matches
    assert hit.position_consistent is False
    assert (hit.start, hit.end, hit.text) == (100, 102, text)
    assert (match.text_start, match.text_end) == (2, 7)
    assert match.start is match.end is match.context_start is match.context_end is None
    assert match.context == text
    exported = render_text_search_markdown(result)
    assert "原文长度与记录范围不一致" in exported
    assert "不推算来源命中位置" in exported
    assert "片段内命中偏移：[2, 7)" in exported
    assert "命中字符位置：" not in exported
    assert "上下文字符范围：" not in exported


def test_legacy_spans_resolve_unique_sources_but_do_not_guess_ambiguous_versions(graph):
    legacy_data = graph.model_dump()
    for claim in legacy_data["claims"]:
        for span in claim["provenance"]:
            span.pop("source_version")

    result = search_evidence_text(EvidenceGraph.model_validate(legacy_data), "中文关键词")

    assert len(result.hits) == result.evidence_count == 2
    assert result.unresolved_text_evidence_count == 1
    assert result.sources_without_text_count == 2
    hits = {hit.source_id: hit for hit in result.hits}
    ambiguous = hits["shared"]
    assert ambiguous.resolution == "ambiguous"
    assert ambiguous.source_version is None
    assert ambiguous.locator == ""
    assert ambiguous.metadata == {}
    assert ambiguous.text == QUOTE
    assert len(ambiguous.claims) == 3
    assert hits["independent"].resolution == "resolved"
    assert hits["independent"].source_version == "v1"
    assert hits["independent"].locator == "documents/independent-v1.md"
    assert "无法确定" in render_text_search_markdown(result)


@pytest.mark.parametrize(
    "versions,expected_evidence_count,legacy_resolution,expected_unresolved_count",
    [
        (("v1",), 1, "resolved", 0),
        (("v1", "v2"), 2, "ambiguous", 1),
        ((), 2, "missing", 2),
    ],
)
def test_mixed_legacy_and_explicit_spans_group_only_after_unambiguous_resolution(
    versions, expected_evidence_count, legacy_resolution, expected_unresolved_count,
):
    span = ProvenanceSpan(
        source_id="source", source_version="v1", start=0, end=5, text="中文关键词",
    )
    graph = _graph_with_spans(
        span, sources=tuple(EvidenceSource(id="source", version=version) for version in versions),
    )
    legacy_claim = graph.claims[0].model_copy(update={
        "id": "claim-legacy",
        "provenance": (span.model_copy(update={"source_version": None}),),
    })
    graph = graph.model_copy(update={"claims": (*graph.claims, legacy_claim)})
    before = graph.stable_json()

    result = search_evidence_text(graph, "中文关键词")

    assert len(result.hits) == result.evidence_count == expected_evidence_count
    assert result.searchable_evidence_count == expected_evidence_count
    assert result.unresolved_text_evidence_count == expected_unresolved_count
    assert result.sources_without_text_count == max(0, len(versions) - 1)
    hits = {hit.source_version: hit for hit in result.hits}
    legacy_hit = hits["v1" if legacy_resolution == "resolved" else None]
    assert legacy_hit.resolution == legacy_resolution
    assert {claim.id for claim in legacy_hit.claims} == (
        {"claim", "claim-legacy"} if legacy_resolution == "resolved" else {"claim-legacy"}
    )
    assert {
        claim.id: claim.provenance[0].source_version
        for hit in result.hits for claim in hit.claims
    } == {"claim": "v1", "claim-legacy": None}
    assert graph.stable_json() == before


def test_missing_explicit_source_version_retains_text_without_borrowing_other_versions(graph):
    graph = graph.model_copy(update={
        "sources": tuple(source for source in graph.sources if (source.id, source.version) != ("shared", "v2")),
    })

    result = search_evidence_text(graph, "中文关键词")

    missing = next(hit for hit in result.hits if (hit.source_id, hit.source_version) == ("shared", "v2"))
    assert missing.resolution == "missing"
    assert missing.locator == ""
    assert missing.metadata == {}
    assert missing.text == QUOTE
    assert result.unresolved_text_evidence_count == 1
    assert result.sources_without_text_count == 0
    assert "未匹配到来源记录" in render_text_search_markdown(result)


def test_search_is_deterministic_preserves_diagnostics_and_does_not_mutate_graph(graph):
    before = graph.stable_json()
    reordered = graph.model_copy(update={
        "sources": tuple(reversed(graph.sources)),
        "entities": tuple(reversed(graph.entities)),
        "claims": tuple(reversed(graph.claims)),
    })

    result = search_evidence_text(graph, "中文关键词")

    assert result.stable_json() == search_evidence_text(reordered, "中文关键词").stable_json()
    assert TextSearchResult.model_validate_json(result.stable_json()) == result
    assert result.diagnostics == graph.diagnostics
    assert graph.stable_json() == before


def test_markdown_preserves_source_details_quotes_and_all_directed_claims(graph):
    result = search_evidence_text(graph, "中文关键词")
    exported = render_text_search_markdown(result)
    labels = {entity.id: entity.label for entity in graph.entities}

    assert exported.startswith("# 证据原文检索\n")
    assert "不构成诊断或治疗建议" in exported
    assert "不自动联网补充" in exported
    assert "关键词：`中文关键词`" in exported
    assert QUOTE in exported
    for hit in result.hits:
        assert f"`{hit.source_id}` @ `{hit.source_version}`" in exported
        assert hit.locator in exported
        assert f"已收录原文范围：[{hit.start}, {hit.end})" in exported
        for value in hit.metadata.values():
            assert value in exported
        for claim in hit.claims:
            assert (
                f"`{labels[claim.subject_id]}` (`{claim.subject_id}`) "
                f"→ `{claim.predicate}` → `{labels[claim.object_id]}` (`{claim.object_id}`)"
            ) in exported
            assert f"关系 ID：`{claim.id}`；极性：{claim.polarity}；置信度：{claim.confidence:g}" in exported


@pytest.mark.parametrize("query", ["", " \t\n", None, 123])
def test_api_rejects_empty_or_non_string_queries(graph, query):
    with pytest.raises(ValueError, match="关键词不能为空"):
        search_evidence_text(graph, query)


@pytest.mark.parametrize("context_chars", [-1, 1.5, True, "2", None])
def test_api_rejects_invalid_context_lengths(graph, context_chars):
    with pytest.raises(ValueError, match="必须为非负整数"):
        search_evidence_text(graph, "中文关键词", context_chars=context_chars)


@pytest.mark.parametrize("module", ["medgraph_agent.cli", "evidence_graph.cli"])
def test_cli_searches_jsonl_stdin_and_outputs_the_complete_json_result(module, evidence_records, graph):
    prefix = ("evidence-graph",) if module == "medgraph_agent.cli" else ()
    result = _run_cli(
        *prefix, "-", "--search-text", "中文关键词", "--format", "json",
        input_text=_jsonl(evidence_records), module=module,
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert json.loads(result.stdout) == json.loads(search_evidence_text(graph, "中文关键词").stable_json())


@pytest.mark.parametrize("module", ["medgraph_agent.cli", "evidence_graph.cli"])
def test_cli_reads_jsonl_and_writes_markdown_without_modifying_input(module, evidence_records, graph, tmp_path):
    source = tmp_path / "证据.jsonl"
    output = tmp_path / "原文搜索.md"
    original = _jsonl(evidence_records)
    source.write_text(original, encoding="utf-8")
    prefix = ("evidence-graph",) if module == "medgraph_agent.cli" else ()

    result = _run_cli(
        *prefix, "--input", source, "--search-text", "中文关键词", "--format", "markdown",
        "--output", output, module=module,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == result.stderr == ""
    assert source.read_text(encoding="utf-8") == original
    assert output.read_text(encoding="utf-8") == render_text_search_markdown(
        search_evidence_text(graph, "中文关键词"),
    )


@pytest.mark.parametrize("output_format", ["json", "markdown"])
@pytest.mark.parametrize("module", ["medgraph_agent.cli", "evidence_graph.cli"])
def test_cli_no_match_is_explicit_and_not_an_execution_error(module, output_format, evidence_records):
    prefix = ("evidence-graph",) if module == "medgraph_agent.cli" else ()

    result = _run_cli(
        *prefix, "-", "--search-text", "起点甲", "--format", output_format,
        input_text=_jsonl(evidence_records), module=module,
    )

    assert result.returncode == 0, result.stderr
    assert "未找到匹配原文" in result.stderr
    assert "不会联网检索" in result.stderr
    if output_format == "json":
        exported = json.loads(result.stdout)
        assert exported["status"] == "no_match"
        assert exported["hits"] == exported["entities"] == []
        assert exported["searchable_evidence_count"] == 3
    else:
        assert "零命中" in result.stdout
        assert "原文未收录" in result.stdout


@pytest.mark.parametrize("module", ["medgraph_agent.cli", "evidence_graph.cli"])
def test_cli_help_describes_recorded_text_search_in_chinese_on_stdout(module):
    prefix = ("evidence-graph",) if module == "medgraph_agent.cli" else ()

    result = _run_cli(*prefix, "--help", module=module)

    assert result.returncode == 0
    assert result.stderr == ""
    assert "--search-text 关键词" in result.stdout
    assert "仅搜索已收录证据原文" in result.stdout
    assert "不读取来源地址或联网" in result.stdout
    assert "与 --entity 互斥" in result.stdout


@pytest.mark.parametrize("query", ["", " \t\n"])
def test_cli_rejects_empty_text_query_before_reading_input(query):
    result = _run_cli("evidence-graph", "--search-text", query)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "关键词不能为空" in result.stderr


@pytest.mark.parametrize("extra", [("--entity", "起点甲"), ("--format", "html"), ("--format", "mermaid")])
def test_cli_rejects_conflicting_or_unsupported_text_search_options(extra):
    result = _run_cli("evidence-graph", "--search-text", "中文关键词", *extra)
    assert result.returncode == 2
    assert result.stdout == ""
    assert result.stderr.strip()
