"""验证安装后的 MedGraph 来源间关系比较命令及其来源隔离。"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

COMMAND = "compare-source-relations"
CONCEPT = "补水提醒计划"
SOURCE_IDS = {
    "a": "synthetic-hydration-comparison-source-a",
    "b": "synthetic-hydration-comparison-source-b",
}
THIRD_SOURCE = {
    "id": "synthetic-hydration-comparison-source-c-smoke-only",
    "version": "smoke-v1",
    "locator": "examples/source_relation_compare/source-c-smoke.md#合成观察",
    "metadata": {"title": "纯合成第三来源：仅用于 smoke 隔离测试", "kind": "纯合成软件演示"},
}
NO_MATCH_MARKERS = (
    "未找到",
    "未匹配",
    "没有匹配",
    "无匹配",
    "未收录",
    "没有关系",
    "无关系",
    "无记录",
    "无证据",
    "暂无",
    "no_match",
    "no_relationship",
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def save_result(
    artifacts: Path,
    name: str,
    command: list[str],
    stdout: str,
    stderr: str,
    exit_code: int | str,
) -> None:
    (artifacts / f"{name}.command.txt").write_text(shlex.join(command) + "\n", encoding="utf-8")
    (artifacts / f"{name}.stdout.txt").write_text(stdout, encoding="utf-8")
    (artifacts / f"{name}.stderr.txt").write_text(stderr, encoding="utf-8")
    (artifacts / f"{name}.exit-code.txt").write_text(str(exit_code) + "\n", encoding="utf-8")


def run(
    artifacts: Path,
    name: str,
    command: list[str],
    environment: dict[str, str],
    *,
    timeout: int = 90,
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command,
            cwd=artifacts,
            env=environment,
            capture_output=True,
            check=False,
            encoding="utf-8",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        stdout = error.stdout or b""
        stderr = error.stderr or b""
        save_result(
            artifacts,
            name,
            command,
            stdout.decode("utf-8", errors="replace") if isinstance(stdout, bytes) else stdout,
            stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else stderr,
            "timeout",
        )
        raise RuntimeError(f"命令 {name} 超过 {timeout} 秒；输出已保留") from error
    except OSError as error:
        save_result(artifacts, name, command, "", str(error), "not-started")
        raise
    save_result(artifacts, name, command, result.stdout, result.stderr, result.returncode)
    return result


def load_records(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        value = json.loads(line)
        require(isinstance(value, dict), f"样例第 {line_number} 行不是 JSON 对象")
        records.append(value)
    return records


def make_test_records(repository: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    records = load_records(repository / "examples/source_relation_compare/records.jsonl")
    require(len(records) == 4, "正式样例应仅含甲乙各两条关系（共四条）")
    require(
        all(record.get("source_id") in SOURCE_IDS.values() for record in records),
        "正式样例只能包含来源甲和来源乙；第三来源由 smoke 临时注入",
    )
    by_source: dict[str, list[dict[str, Any]]] = {source_id: [] for source_id in SOURCE_IDS.values()}
    for record in records:
        source_id = record.get("source_id")
        if source_id in by_source:
            by_source[source_id].append(record)
    require(all(len(source_records) == 2 for source_records in by_source.values()), "正式样例应为甲乙各两条关系")

    sources: dict[str, dict[str, Any]] = {}
    for short_name, source_id in SOURCE_IDS.items():
        source_records = by_source[source_id]
        metadata = source_records[0].get("metadata", {})
        require(
            all(record.get("metadata") == metadata for record in source_records),
            f"样例来源 {source_id} 的元数据不一致",
        )
        sources[short_name] = {
            "id": source_id,
            "version": source_records[0]["source_version"],
            "locator": source_records[0]["locator"],
            "metadata": metadata,
        }

    shared = next(
        (
            record
            for record in by_source[SOURCE_IDS["a"]]
            if record["object_identity"] == "outcome:regular-fluid-intake"
        ),
        None,
    )
    require(shared is not None, "样例缺少甲来源共同关系")
    require(
        any(
            record["subject_identity"] == shared["subject_identity"]
            and record["object_identity"] == shared["object_identity"]
            and record["predicate"] == shared["predicate"]
            for record in by_source[SOURCE_IDS["b"]]
        ),
        "甲乙样例缺少共同关系",
    )

    third_shared = dict(shared)
    third_shared.update(
        source_id=THIRD_SOURCE["id"],
        source_version=THIRD_SOURCE["version"],
        locator=THIRD_SOURCE["locator"],
        metadata=THIRD_SOURCE["metadata"],
        text="在纯合成第三来源中，补水提醒计划与饮水更加规律存在关联。",
    )
    records.append(third_shared)
    records.append(
        {
            "source_id": THIRD_SOURCE["id"],
            "source_version": THIRD_SOURCE["version"],
            "locator": THIRD_SOURCE["locator"],
            "metadata": THIRD_SOURCE["metadata"],
            "subject": "第三来源专属关系概念",
            "subject_identity": "smoke:third-source-only-concept",
            "predicate": "仅第三来源记录",
            "object": "第三来源专属结果",
            "object_identity": "smoke:third-source-only-outcome",
            "polarity": "supports",
            "confidence": 0.51,
            "text": "第三来源独有的合成关系，只用于验证来源隔离。",
        }
    )
    return records, sources


def source_titles(sources: dict[str, dict[str, Any]]) -> tuple[str, str]:
    titles = tuple(sources[name]["metadata"].get("title", "") for name in ("a", "b"))
    require(all(titles), "样例的甲乙来源都必须有标题")
    return titles


def verify_import(graph: dict[str, Any], sources: dict[str, dict[str, Any]], record_count: int) -> None:
    require(graph.get("diagnostics") == [], f"正式导入器返回诊断：{graph.get('diagnostics')}")
    require("仅用于知识整理" in graph.get("disclaimer", ""), "正式导入 JSON 缺少用途声明")
    expected_source_ids = {source["id"] for source in sources.values()} | {THIRD_SOURCE["id"]}
    require({source["id"] for source in graph.get("sources", [])} == expected_source_ids, "导入来源集合不符")
    require(len(graph.get("claims", [])) == record_count, "正式导入器未保留全部合成关系记录")


def assert_relation_direction(markdown: str, record: dict[str, Any]) -> None:
    matching_lines = []
    for line in markdown.splitlines():
        subject_at = line.find(record["subject"])
        predicate_at = line.find(record["predicate"])
        object_at = line.find(record["object"])
        if subject_at >= 0 and subject_at < predicate_at < object_at:
            matching_lines.append(line)
    require(
        matching_lines,
        f"比较报告没有按主语 → 谓词 → 宾语方向呈现关系："
        f"{record['subject']} → {record['predicate']} → {record['object']}",
    )


def assert_attribution(markdown: str, record: dict[str, Any]) -> None:
    source_id = record["source_id"]
    quote = record["text"]
    require(quote in markdown, f"报告缺少来源 {source_id} 的原始摘录")
    quote_at = markdown.index(quote)
    nearby = markdown[max(0, quote_at - 600) : quote_at + len(quote) + 600]
    require(source_id in nearby, f"原始摘录附近缺少正确来源标识 {source_id}")


def verify_report(markdown: str, records: list[dict[str, Any]], sources: dict[str, dict[str, Any]]) -> None:
    require("仅用于知识整理" in markdown, "比较报告缺少用途声明")
    require("不构成诊断或治疗建议" in markdown, "比较报告缺少医疗安全免责声明")
    included_records = [record for record in records if record["source_id"] in SOURCE_IDS.values()]
    for record in included_records:
        assert_relation_direction(markdown, record)
        assert_attribution(markdown, record)
    for short_name in ("a", "b"):
        source = sources[short_name]
        for field in (source["id"], source["version"], source["locator"], source["metadata"]["title"]):
            require(field in markdown, f"报告缺少来源 {short_name} 的信息：{field}")
    for field in (
        THIRD_SOURCE["id"],
        THIRD_SOURCE["version"],
        THIRD_SOURCE["locator"],
        THIRD_SOURCE["metadata"]["title"],
        "第三来源独有的合成关系，只用于验证来源隔离。",
    ):
        require(field not in markdown, f"比较报告混入未选择的第三来源内容：{field}")


def report_has_no_match(text: str) -> bool:
    return any(marker in text.casefold() for marker in NO_MATCH_MARKERS)


def write_summary(path: Path, reports: dict[str, str]) -> None:
    summary = {
        name: {
            "bytes": len(content.encode("utf-8")),
            "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            "lines": len(content.splitlines()),
            "preview": "\n".join(content.splitlines()[:12]),
        }
        for name, content in reports.items()
    }
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def verify(artifacts: Path, temporary: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    staged_source = temporary / "source"
    staged_source.mkdir()
    for filename in ("pyproject.toml", "README.md"):
        shutil.copy2(repository / filename, staged_source / filename)
    for package in ("medgraph_agent", "src"):
        shutil.copytree(
            repository / package,
            staged_source / package,
            ignore=shutil.ignore_patterns("__pycache__"),
        )

    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment.update(
        TMPDIR=str(temporary),
        PIP_CACHE_DIR=str(temporary / "pip-cache"),
        PYTHONPYCACHEPREFIX=str(temporary / "pycache"),
        PYTHONIOENCODING="utf-8",
        PYTHONNOUSERSITE="1",
    )
    virtual_environment = temporary / "venv"
    setup = run(
        artifacts,
        "create-venv",
        [sys.executable, "-m", "venv", str(virtual_environment)],
        environment,
    )
    require(setup.returncode == 0, f"创建临时虚拟环境失败：\n{setup.stderr}")
    python = virtual_environment / "bin" / "python"
    install = run(
        artifacts,
        "install",
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-cache-dir",
            str(staged_source),
        ],
        environment,
        timeout=600,
    )
    require(install.returncode == 0, f"安装分发包失败：\n{install.stdout}\n{install.stderr}")
    layout = run(
        artifacts,
        "installed-layout",
        [
            str(python),
            "-I",
            "-c",
            (
                "import evidence_graph, json, medgraph_agent, sys; "
                "print(json.dumps({'prefix': sys.prefix, 'packages': "
                "[evidence_graph.__file__, medgraph_agent.__file__]}))"
            ),
        ],
        environment,
    )
    require(layout.returncode == 0 and not layout.stderr, f"安装位置验证失败：{layout.stderr}")
    installed = json.loads(layout.stdout)
    require(Path(installed["prefix"]) == virtual_environment, "安装位置验证未使用新虚拟环境")
    for package_path in installed["packages"]:
        require(Path(package_path).is_relative_to(virtual_environment), "查询包来自工作区而非安装分发包")

    executables = {name: str(virtual_environment / "bin" / name) for name in ("medgraph", "evidence-graph")}
    for name, executable in executables.items():
        require(Path(executable).is_file(), f"安装后缺少正式命令：{name}")

    records, sources = make_test_records(repository)
    input_path = artifacts / "synthetic-source-relation-compare.jsonl"
    original = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records).encode("utf-8")
    input_path.write_bytes(original)
    original_hash = hashlib.sha256(original).hexdigest()
    (artifacts / "input-sha256-before.txt").write_text(original_hash + "\n", encoding="utf-8")

    imported = run(
        artifacts,
        "formal-jsonl-import",
        [executables["evidence-graph"], "--input", str(input_path), "--format", "json"],
        environment,
    )
    require(imported.returncode == 0 and not imported.stderr, f"正式 JSONL 導入失败：{imported.stderr}")
    imported_graph = json.loads(imported.stdout)
    verify_import(imported_graph, sources, len(records))

    source_a, source_b = source_titles(sources)
    report_texts: dict[str, str] = {}

    def compare(name: str, concept: str, left_source: str, right_source: str, *, executable: str) -> tuple[subprocess.CompletedProcess[str], Path]:
        report_path = artifacts / f"{name}.md"
        result = run(
            artifacts,
            name,
            [
                executables[executable],
                COMMAND,
                concept,
                left_source,
                right_source,
                "--input",
                str(input_path),
                "--format",
                "markdown",
                "--output",
                str(report_path),
                "--first-source-version",
                sources["a"]["version"],
                "--second-source-version",
                sources["b"]["version"],
            ],
            environment,
        )
        return result, report_path

    primary_result, primary_path = compare(
        "compare-medgraph",
        CONCEPT,
        source_a,
        source_b,
        executable="medgraph",
    )
    require(
        primary_result.returncode == 0 and not primary_result.stderr and not primary_result.stdout,
        f"medgraph 正式比较 CLI 失败：{primary_result.stderr or primary_result.stdout}",
    )
    primary_markdown = primary_path.read_text(encoding="utf-8")
    verify_report(primary_markdown, records, sources)
    report_texts["medgraph"] = primary_markdown

    standalone_result, standalone_path = compare(
        "compare-evidence-graph",
        CONCEPT,
        source_a,
        source_b,
        executable="evidence-graph",
    )
    require(
        standalone_result.returncode == 0 and not standalone_result.stderr and not standalone_result.stdout,
        f"evidence-graph 正式比较 CLI 失败：{standalone_result.stderr or standalone_result.stdout}",
    )
    standalone_markdown = standalone_path.read_text(encoding="utf-8")
    verify_report(standalone_markdown, records, sources)
    require(standalone_markdown == primary_markdown, "medgraph 与 evidence-graph 的比较报告不一致")
    report_texts["evidence-graph"] = standalone_markdown

    empty_result, empty_path = compare(
        "compare-empty-result",
        "第三来源专属关系概念",
        source_a,
        source_b,
        executable="medgraph",
    )
    require(
        empty_result.returncode == 0 and not empty_result.stderr and not empty_result.stdout,
        f"空结果比较失败：{empty_result.stderr or empty_result.stdout}",
    )
    empty_markdown = empty_path.read_text(encoding="utf-8")
    require("(no_relationships)" in empty_markdown, "已匹配概念但无所选来源关系时，报告没有明确说明空结果")
    require("仅用于知识整理" in empty_markdown, "空结果报告缺少用途声明")
    for record in records:
        if record["source_id"] in SOURCE_IDS.values():
            require(record["text"] not in empty_markdown, "空结果报告混入甲乙来源关系")
    for field in (THIRD_SOURCE["id"], THIRD_SOURCE["metadata"]["title"]):
        require(field not in empty_markdown, f"空结果报告泄漏第三来源：{field}")
    report_texts["empty-result"] = empty_markdown

    missing_result, missing_path = compare(
        "compare-unmatched-concept",
        "完全未收录的纯合成查询概念",
        source_a,
        source_b,
        executable="medgraph",
    )
    missing_content = ""
    if missing_path.exists():
        missing_content = missing_path.read_text(encoding="utf-8")
        report_texts["unmatched-concept"] = missing_content
    diagnostics = missing_result.stdout + "\n" + missing_result.stderr + "\n" + missing_content
    require(
        missing_result.returncode != 0 or report_has_no_match(diagnostics),
        "未匹配概念未返回错误或明确无匹配报告",
    )
    if missing_result.returncode == 0:
        require(report_has_no_match(missing_content), "未匹配概念报告未说明查询无匹配")
        require("仅用于知识整理" in missing_content, "未匹配概念报告缺少用途声明")
    else:
        require(report_has_no_match(diagnostics), "未匹配概念的错误诊断不明确")

    write_summary(artifacts / "export-summary.json", report_texts)
    current = input_path.read_bytes()
    (artifacts / "input-sha256-after.txt").write_text(
        hashlib.sha256(current).hexdigest() + "\n", encoding="utf-8"
    )
    require(current == original, "正式 CLI 修改了临时 JSONL 输入副本")


def main() -> int:
    temporary_parent = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    temporary_parent.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="medgraph-source-compare-artifacts.", dir=temporary_parent))
    print(f"正式安装、CLI 命令、原始输出、导出报告及摘要保留目录：{artifacts}", flush=True)
    print(
        "验证正式 compare-source-relations CONCEPT SOURCE_A SOURCE_B --input JSONL --format markdown --output FILE。",
        flush=True,
    )
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-source-compare-smoke.", dir=temporary_parent) as directory:
            verify(artifacts, Path(directory))
    except (AssertionError, KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        print(f"来源间关系比较冒烟验证失败：{error}", file=sys.stderr)
        print(f"实际命令和诊断已保留：{artifacts}", file=sys.stderr)
        return 1
    print(
        "来源间关系比较冒烟验证通过：共同/单来源关系、方向、出处隔离、"
        "第三来源隔离、未匹配概念、空结果和安全声明。"
    )
    print(f"medgraph 与 evidence-graph 均使用正式安装 CLI；输入未被修改。证据目录：{artifacts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
