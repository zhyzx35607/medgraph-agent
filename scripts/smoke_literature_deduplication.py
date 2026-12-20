"""Smoke-test cross-source literature deduplication through the PubMed CLI."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DOI = "10.5555/cross.source.dedup.2026"
DOI_ID = f"DOI:{DOI}"
DOI_SOURCE_ORIGINAL = "10.5555/Cross.Source.Dedup.2026"
PMID = "87654321"
PMID_ID = f"PMID:{PMID}"
DOI_TITLE = "Synthetic DOI canonical title"
DOI_ALTERNATE_TITLE = "Synthetic DOI alternate source title"
PMID_TITLE = "Synthetic PMID canonical title"
PMID_ALTERNATE_TITLE = "Synthetic PMID alternate source title"
LOCAL_TITLE = "Synthetic local-only protocol—study!"
LOCAL_ALTERNATE_TITLE = "synthetic local only protocol study"

SOURCES = {
    "source-a.nbib": f"""TI  - {DOI_TITLE}
AU  - DOI Source Alpha
DP  - 2024 Jan
AID - 10.5555/Cross.Source.Dedup.2026 [doi]

PMID- {PMID}
TI  - {PMID_TITLE}
AU  - PMID Source Alpha
DP  - 2023 Feb

TI  - {LOCAL_TITLE}
AU  - Local Source Alpha
DP  - 2022 Mar
""",
    "source-b.nbib": f"""DO  - https://doi.org/10.5555/CROSS.SOURCE.DEDUP.2026
TI  - {DOI_ALTERNATE_TITLE}
AU  - DOI Source Beta
DP  - 2025 Apr

PMID- {PMID}
TI  - {PMID_ALTERNATE_TITLE}
AU  - PMID Source Beta
DP  - 2026 May

TI  - {LOCAL_ALTERNATE_TITLE}
AU  - Local Source Beta
DP  - 2023 Jun
""",
}

EXPECTED_SOURCE_ROWS = {
    DOI_ID: (
        ("source-a.nbib", 1, DOI_TITLE, "DOI Source Alpha"),
        ("source-b.nbib", 1, DOI_ALTERNATE_TITLE, "DOI Source Beta"),
    ),
    PMID_ID: (
        ("source-a.nbib", 6, PMID_TITLE, "PMID Source Alpha"),
        ("source-b.nbib", 6, PMID_ALTERNATE_TITLE, "PMID Source Beta"),
    ),
}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(store: Path, *arguments: str) -> str:
    command = [
        sys.executable,
        "-m",
        "medgraph_agent.cli",
        "pubmed",
        "--store",
        str(store),
        *arguments,
    ]
    environment = os.environ.copy()
    python_paths = [str(ROOT), str(ROOT / "src")]
    if environment.get("PYTHONPATH"):
        python_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(python_paths)
    environment["PYTHONHASHSEED"] = "0"
    environment["MEDGRAPH_PUBMED_DB"] = str(store)

    print(f"\n$ {shlex.join(command)}", flush=True)
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    print(f"[exit {result.returncode}]", flush=True)
    print("[stdout]", flush=True)
    print(result.stdout.rstrip() or "<empty>", flush=True)
    print("[stderr]", flush=True)
    print(result.stderr.rstrip() or "<empty>", flush=True)
    _require(
        result.returncode == 0,
        f"PubMed CLI 命令失败：{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout


def _validate_import(output: str, source_name: str, inserted: int, skipped: int) -> None:
    expected = f"导入完成：新增 {inserted} 条，跳过 {skipped} 条重复记录。"
    _require(expected in output, f"{source_name} 导入汇总不符，预期 {expected!r}")


def _validate_records(store: Path):
    from medgraph_agent.pubmed_nbib import EvidenceLibrary

    records = EvidenceLibrary(store).list_records()
    _require(len(records) == 3, f"证据库应有 3 条唯一记录，实际为 {len(records)} 条")
    by_id = {record.record_id: record for record in records}
    _require(DOI_ID in by_id, "规范化 DOI 未合并为唯一 DOI 记录")
    _require(PMID_ID in by_id, "相同 PMID 未合并为唯一 PMID 记录")

    doi_record = by_id[DOI_ID]
    _require(
        doi_record.doi == DOI_SOURCE_ORIGINAL,
        "DOI 主记录未保留首个来源中的原始 DOI",
    )
    _require(doi_record.title == DOI_TITLE, "DOI 合并覆盖了首个来源标题")

    pmid_record = by_id[PMID_ID]
    _require(pmid_record.pmid == PMID, "PMID canonical 记录未保存 PMID")
    _require(pmid_record.title == PMID_TITLE, "PMID 合并覆盖了首个来源标题")

    local_records = [record for record in records if record.record_id.startswith("LOCAL:")]
    _require(len(local_records) == 1, "无标识规范化标题未合并为唯一 LOCAL 记录")
    local_record = local_records[0]
    _require(local_record.title == LOCAL_TITLE, "LOCAL 合并未保留首个来源标题")
    _require(local_record.pmid is None and local_record.doi is None, "LOCAL 记录不应获得 PMID 或 DOI")
    _require(
        local_record.sources[0].record_id != local_record.sources[1].record_id,
        "LOCAL 输入的大小写/标点变化未产生可区分的原始记录 ID",
    )

    for record in records:
        _require(len(record.sources) == 2, f"{record.record_id} 未保留两条原始来源记录")
    return records


def _validate_list(store: Path, records) -> None:
    output = _run_cli(store, "list")
    lines = [line for line in output.splitlines() if " | 来源记录：" in line]
    _require(len(lines) == 3, f"pubmed list 应只列出 3 条唯一文献，实际为 {len(lines)} 条")
    for record in records:
        matching_lines = [line for line in lines if line.startswith(f"{record.record_id} |")]
        _require(len(matching_lines) == 1, f"pubmed list 未恰好列出 {record.record_id} 一次")
        _require("来源记录：2 条" in matching_lines[0], f"list 未报告 {record.record_id} 的两条来源")


def _validate_detail(store: Path, record) -> None:
    output = _run_cli(store, "detail", record.record_id)
    _require(f"文献 ID：{record.record_id}" in output, f"detail 无法按 ID 查询 {record.record_id}")
    _require(
        f"来源记录（{len(record.sources)} 条）" in output,
        f"detail 未显示 {record.record_id} 的全部来源记录",
    )
    for source in record.sources:
        _require(
            f"{source.source_name}（第 {source.source_line} 行）" in output,
            f"detail 缺少来源位置：{source.source_name} 第 {source.source_line} 行",
        )
        _require(
            f"原始记录 ID：{source.record_id}" in output,
            f"detail 缺少原始记录 ID：{source.record_id}",
        )
        _require(f"原始标题：{source.title}" in output, f"detail 缺少原始标题：{source.title}")
        for author in source.authors:
            _require(author in output, f"detail 缺少来源作者：{author}")
        if source.pmid:
            _require(f"PMID：{source.pmid}" in output, f"detail 缺少来源 PMID：{source.pmid}")
        if source.doi:
            _require(f"DOI：{source.doi}" in output, f"detail 缺少来源 DOI：{source.doi}")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-literature-deduplication-") as temporary:
            directory = Path(temporary)
            store = directory / "evidence.sqlite3"
            input_paths = []
            for source_name, contents in SOURCES.items():
                input_path = directory / source_name
                input_path.write_text(contents, encoding="utf-8")
                input_paths.append(input_path)

            first_import = _run_cli(store, "import-nbib", str(input_paths[0]))
            _validate_import(first_import, input_paths[0].name, inserted=3, skipped=0)
            second_import = _run_cli(store, "import-nbib", str(input_paths[1]))
            _validate_import(second_import, input_paths[1].name, inserted=0, skipped=3)

            records = _validate_records(store)
            for record_id, expected_rows in EXPECTED_SOURCE_ROWS.items():
                record = next(item for item in records if item.record_id == record_id)
                observed_rows = tuple(
                    (source.source_name, source.source_line, source.title, source.authors[0])
                    for source in record.sources
                )
                _require(
                    observed_rows == expected_rows,
                    f"{record_id} 的来源记录与两个 NBIB 文件不符：{observed_rows!r}",
                )

            _validate_list(store, records)
            for record in records:
                _validate_detail(store, record)
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"跨来源文献去重冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "跨来源文献去重冒烟验证通过：DOI、PMID、无标识规范化标题合并及全部来源追溯。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
