#!/usr/bin/env python3
"""Exercise evidence-text search through both normally installed CLI entry points."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def entity_id(record: dict[str, Any], role: str) -> str:
    label = record[role]
    identity = record.get(f"{role}_identity")
    if not isinstance(identity, str) or not identity.strip():
        identity = " ".join(unicodedata.normalize("NFKC", label).casefold().split())
    digest = hashlib.sha256(f"concept\x1f{identity}".encode()).hexdigest()[:20]
    return f"entity:{digest}"


def run(
    command: list[str], *, environment: dict[str, str], cwd: Path, timeout: int = 90
) -> subprocess.CompletedProcess[str]:
    print("$ " + shlex.join(command), flush=True)
    result = subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    require(
        result.returncode == 0,
        f"命令退出码 {result.returncode}：\n{result.stderr}\n{result.stdout}",
    )
    return result


def install(repository: Path, temporary: Path, environment: dict[str, str], cwd: Path) -> Path:
    staged = temporary / "source"
    staged.mkdir()
    for name in ("pyproject.toml", "README.md"):
        shutil.copy2(repository / name, staged / name)
    for name in ("medgraph_agent", "src"):
        shutil.copytree(
            repository / name,
            staged / name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"),
        )
    virtual_environment = temporary / "venv"
    run([sys.executable, "-m", "venv", str(virtual_environment)], environment=environment, cwd=cwd)
    run(
        [
            str(virtual_environment / "bin" / "python"),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-cache-dir",
            str(staged),
        ],
        environment=environment,
        cwd=cwd,
        timeout=600,
    )
    for name in ("medgraph", "evidence-graph"):
        require((virtual_environment / "bin" / name).is_file(), f"正式安装缺少入口：{name}")
    return virtual_environment / "bin"


def snapshots(directory: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in directory.rglob("*") if path.is_file()}


def verify_unchanged(before: dict[Path, bytes]) -> None:
    for path, content in before.items():
        require(path.is_file() and path.read_bytes() == content, f"输入文件被修改：{path}")


def evidence_key(record: dict[str, Any]) -> tuple[str, str, int, int, str]:
    start, end = record.get("start", 0), record.get("end", len(record["text"]))
    return record["source_id"], record["source_version"], start, end, record["text"][start:end]


def claim_id(record: dict[str, Any]) -> str:
    source_id, version, start, end, text = evidence_key(record)
    parts = (
        entity_id(record, "subject"), record["predicate"].strip(), entity_id(record, "object"),
        record["polarity"], str(record["confidence"]), source_id, version, str(start), str(end), text,
    )
    return "claim:" + hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:20]


def verify_claim(claim: dict[str, Any], record: dict[str, Any]) -> None:
    require(claim["id"] == claim_id(record), "关系 ID 改变")
    for field in ("subject", "object"):
        require(claim[f"{field}_id"] == entity_id(record, field), f"关系 {field} 方向或实体 ID 错误")
    require(claim["predicate"] == record["predicate"].strip(), "关系类型改变")
    require(claim["polarity"] == record["polarity"], "关系极性改变")
    require(claim["confidence"] == float(record["confidence"]), "关系置信度改变")
    require(len(claim["provenance"]) == 1, "关系出处丢失或混入其他证据")
    reference = claim["provenance"][0]
    require(
        (reference["source_id"], reference["source_version"], reference["start"],
         reference["end"], reference["text"]) == evidence_key(record),
        "关系原始出处、版本或字符范围改变",
    )


def verify_search(result: dict[str, Any], records: list[dict[str, Any]], query: str) -> None:
    groups: dict[tuple[str, str, int, int, str], dict[str, dict[str, Any]]] = {}
    source_records: dict[tuple[str, str], dict[str, Any]] = {}
    labels: dict[str, str] = {}
    for record in records:
        key = evidence_key(record)
        groups.setdefault(key, {})[claim_id(record)] = record
        source_records.setdefault(key[:2], record)
        for role in ("subject", "object"):
            labels.setdefault(entity_id(record, role), record[role])
    expected = {key: claims for key, claims in groups.items() if query in key[-1] and key[-1].strip()}
    require(result["query"] == query and result["status"] == "ok", "中文原文搜索未返回命中")
    require(result["source_count"] == len(source_records), "检索来源版本数错误")
    require(result["claim_count"] == len({claim_id(record) for record in records}), "关系总数错误")
    require(result["evidence_count"] == len(groups), "证据去重计数错误")
    searchable = sum(bool(key[-1].strip()) for key in groups)
    require(result["searchable_evidence_count"] == searchable, "可检索原文片段计数错误")
    require(result["missing_text_evidence_count"] == len(groups) - searchable, "原文缺失片段计数错误")
    require(len(result["hits"]) == len(expected), "证据分组错误或跨来源串线")
    require(any(len(claims) > 1 for claims in expected.values()), "样例缺少同一证据关联多条关系")
    require(len({key[0] for key in expected}) > 1, "样例缺少不同来源命中")
    require(len({record["predicate"] for claims in expected.values() for record in claims.values()}) > 1,
            "样例缺少不同类型关系")
    directed_pairs = {
        (entity_id(record, "subject"), entity_id(record, "object"))
        for claims in expected.values() for record in claims.values()
    }
    require(any((target, source) in directed_pairs for source, target in directed_pairs if source != target),
            "样例缺少反向关系")
    found_entities: set[str] = set()
    seen: set[tuple[str, str, int, int, str]] = set()
    for hit in result["hits"]:
        key = (hit["source_id"], hit["source_version"], hit["start"], hit["end"], hit["text"])
        require(key in expected and key not in seen, "未知或重复的证据命中")
        seen.add(key)
        source = source_records[key[:2]]
        require(hit["locator"] == source.get("locator", ""), "命中定位信息改变")
        require(hit["metadata"] == source.get("metadata", {}), "命中来源元数据改变")
        require(hit["resolution"] == "resolved" and hit["position_consistent"], "合成证据未精确定位")
        require({claim["id"] for claim in hit["claims"]} == set(expected[key]), "关联关系丢失或串线")
        for claim in hit["claims"]:
            verify_claim(claim, expected[key][claim["id"]])
            found_entities.update((claim["subject_id"], claim["object_id"]))
        positions = [offset for offset in range(len(key[-1])) if key[-1].startswith(query, offset)]
        require(len(hit["matches"]) == len(positions), "中文逐字命中数量错误")
        for match, offset in zip(hit["matches"], positions):
            require((match["start"], match["end"]) == (key[2] + offset, key[2] + offset + len(query)),
                    "中文来源字符偏移错误")
            require((match["text_start"], match["text_end"]) == (offset, offset + len(query)),
                    "中文片段内偏移错误")
            begin, end = match["context_start"] - key[2], match["context_end"] - key[2]
            require(0 <= begin <= offset and offset + len(query) <= end <= len(key[-1]),
                    "上下文越过已收录原文范围")
            require(match["context"] == key[-1][begin:end], "上下文不是精确原文")
    require({entity["id"] for entity in result["entities"]} == found_entities, "关联实体缺失或混入其他实体")
    require(all(entity["label"] == labels[entity["id"]] for entity in result["entities"]), "实体名称改变")


def isolated_environment(temporary: Path) -> dict[str, str]:
    environment = os.environ.copy()
    for name in ("PYTHONPATH", "PYTHONHOME"):
        environment.pop(name, None)
    for name, directory in {
        "TMPDIR": "tmp", "TMP": "tmp", "TEMP": "tmp", "HOME": "home",
        "PIP_CACHE_DIR": "pip-cache", "UV_CACHE_DIR": "uv-cache", "XDG_CACHE_HOME": "cache",
        "PYTHONPYCACHEPREFIX": "pycache", "PYTHONUSERBASE": "userbase",
    }.items():
        path = temporary / directory
        path.mkdir(exist_ok=True)
        environment[name] = str(path)
    environment.update({"PYTHONUTF8": "1", "PYTHONNOUSERSITE": "1", "PIP_CONFIG_FILE": os.devnull})
    return environment


def exercise(repository: Path, temporary: Path) -> None:
    cwd = temporary / "outside-repository"
    cwd.mkdir()
    environment = isolated_environment(temporary)
    fixture_source = repository / "examples" / "evidence-text-search"
    require(fixture_source.is_dir(), "缺少共享合成样例 examples/evidence-text-search")
    fixtures = temporary / "fixtures"
    shutil.copytree(fixture_source, fixtures)
    input_path = fixtures / "records.jsonl"
    records = [json.loads(line) for line in input_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    require(records, "共享合成样例为空")
    query = "午后短时步行"
    require(any(query in evidence_key(record)[-1] for record in records), f"共享样例缺少关键词：{query}")
    require(all(query not in record[role] for record in records for role in ("subject", "object")),
            "共享样例正文关键词意外包含在实体名称中")
    absent_query = "只在实体和定位中出现的离线关键词"
    absent_document = fixtures / "not-recorded.txt"
    absent_document.write_text(absent_query + "：这是未收录的外部原文，不得读取或补造命中。\n", encoding="utf-8")
    absent_record = {
        "source_id": "synthetic-missing-original", "source_version": "v1",
        "locator": str(absent_document), "metadata": {"title": absent_query, "text": absent_query},
        "text": " \t\n", "subject": absent_query, "predicate": "关联", "object": "合成终点",
        "polarity": "uncertain", "confidence": 0.5,
    }
    absent_path = fixtures / "missing-original.jsonl"
    absent_path.write_text(json.dumps(absent_record, ensure_ascii=False) + "\n", encoding="utf-8")
    before = snapshots(fixture_source) | snapshots(fixtures)
    try:
        binaries = install(repository, temporary, environment, cwd)
        medgraph = [str(binaries / "medgraph"), "evidence-graph"]
        standalone = [str(binaries / "evidence-graph")]
        arguments = ["--input", str(input_path), "--search-text", query, "--format", "json"]
        found = run([*medgraph, *arguments], environment=environment, cwd=cwd)
        result = json.loads(found.stdout)
        verify_search(result, records, query)
        direct = run([*standalone, *arguments], environment=environment, cwd=cwd)
        require(direct.stdout == found.stdout, "两个正式安装入口的原文搜索输出不一致")

        report = temporary / "search.md"
        exported = run(
            [*medgraph, "--input", str(input_path), "--search-text", query,
             "--format", "markdown", "--output", str(report)], environment=environment, cwd=cwd,
        )
        require(not exported.stdout, "导出模式意外输出正文到终端")
        markdown = report.read_text(encoding="utf-8")
        require("# 证据原文检索" in markdown and "不构成诊断或治疗建议" in markdown, "原文报告缺少标题或用途提示")
        for hit in result["hits"]:
            require(f'`{hit["source_id"]}` @ `{hit["source_version"]}`' in markdown, "原文报告缺少精确来源版本")
            require(hit["locator"] in markdown, "原文报告缺少定位信息")
            for match in hit["matches"]:
                require(match["context"] in markdown, "原文报告缺少真实命中上下文")
            for claim in hit["claims"]:
                require(claim["id"] in markdown and f'→ `{claim["predicate"]}` →' in markdown,
                        "原文报告缺少带方向的类型关系")

        zero = run(
            [*medgraph, "--input", str(input_path), "--search-text", "零命中紫色风筝",
             "--format", "markdown"], environment=environment, cwd=cwd,
        )
        require(all(phrase in zero.stdout for phrase in ("零命中", "当前已收录原文范围", "不表示", "检索范围")),
                "零命中报告未说明已收录范围，或误导为全文不存在")
        require("未找到匹配实体" not in zero.stderr, "原文零命中误报为实体查询失败")
        missing = json.loads(run(
            [*standalone, "--input", str(absent_path), "--search-text", absent_query, "--format", "json"],
            environment=environment, cwd=cwd,
        ).stdout)
        require(missing["status"] == "no_match" and missing["hits"] == [], "原文缺失时从名称、元数据或链接伪造命中")
        require(missing["searchable_evidence_count"] == 0 and missing["missing_text_evidence_count"] == 1,
                "未如实报告原文缺失")
        require(missing["sources_without_text_count"] == 1, "原文缺失来源计数错误")

        center = entity_id(records[0], "subject")
        expected_edges = {
            claim_id(record): record for record in records
            if center in (entity_id(record, "subject"), entity_id(record, "object"))
        }
        old = json.loads(run(
            [*medgraph, "--input", str(input_path), "--entity", center, "--depth", "1", "--format", "json"],
            environment=environment, cwd=cwd,
        ).stdout)
        require(old["status"] == "ok" and old["matched_entity_ids"] == [center], "原有明确实体 ID 查询退化")
        require({edge["id"] for edge in old["edges"]} == set(expected_edges), "原有实体关系展开退化")
        for edge in old["edges"]:
            verify_claim(edge, expected_edges[edge["id"]])
        old_report = temporary / "entity.md"
        run(
            [*standalone, "--input", str(input_path), "--entity", records[0]["subject"],
             "--format", "markdown", "--output", str(old_report)], environment=environment, cwd=cwd,
        )
        old_markdown = old_report.read_text(encoding="utf-8")
        require("# 实体证据报告" in old_markdown, "原有实体名称查询或 Markdown 导出退化")
        for record in expected_edges.values():
            require(evidence_key(record)[-1] in old_markdown, "原有出处导出缺少原文片段")
            require(record["source_id"] in old_markdown and record["source_version"] in old_markdown,
                    "原有出处导出缺少来源版本")
            require(record.get("locator", "") in old_markdown, "原有出处导出缺少定位信息")
        print(json.dumps({
            "query": query, "synthetic_hits": [{
                "source_id": hit["source_id"], "source_version": hit["source_version"],
                "locator": hit["locator"], "text": hit["text"], "start": hit["start"], "end": hit["end"],
                "matches": hit["matches"], "relationships": [
                    {key: claim[key] for key in ("id", "subject_id", "predicate", "object_id", "polarity")}
                    for claim in hit["claims"]
                ],
            } for hit in result["hits"]],
            "missing_original": {key: missing[key] for key in (
                "status", "searchable_evidence_count", "missing_text_evidence_count", "sources_without_text_count"
            )}, "zero_hit_report": zero.stdout.strip(), "existing_entity_export": "已验证",
        }, ensure_ascii=False, indent=2), flush=True)
    finally:
        verify_unchanged(before)
    print("通过：正式安装入口的原文检索、出处导出及合成输入字节不变检查", flush=True)


def main() -> int:
    repository = Path(__file__).resolve().parents[1]
    temporary_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    try:
        require(not temporary_root.is_relative_to(repository), "$TMPDIR 必须在仓库之外")
        temporary_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="medgraph-text-search-", dir=temporary_root) as directory:
            exercise(repository, Path(directory))
    except (AssertionError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        print(f"失败：证据原文检索烟测：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
