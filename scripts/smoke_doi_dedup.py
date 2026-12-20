"""Smoke-test DOI deduplication and import provenance through the PubMed CLI."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DOI = "10.5555/smoke.dedup.2026"
DOI_ID = f"DOI:{DOI}"
PMID = "11223344"
PMID_ID = f"PMID:{PMID}"
CANONICAL_TITLE = "Original Canonical DOI Title"
DUPLICATE_TITLE = "Different Duplicate DOI Metadata Title"
PMID_TITLE = "PMID Record without DOI"
LOCAL_TITLE = "Local Record without DOI or PMID"
NBIB = f"""TI  - {CANONICAL_TITLE}
AU  - Canonical Author
DP  - 2026 Jan
JT  - Canonical Journal
AID - 10.5555/Smoke.Dedup.2026 [doi]

TI  - {DUPLICATE_TITLE}
AU  - Different Author
DP  - 2025 Feb
JT  - Different Journal
AID - {DOI} [doi]

PMID- {PMID}
TI  - {PMID_TITLE}
AU  - PMID Author
DP  - 2024 Mar

TI  - {LOCAL_TITLE}
AU  - Local Author
DP  - 2023 Apr

TI  - {LOCAL_TITLE}
AU  - Local Author
DP  - 2023 Apr
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(store: Path, *arguments: str) -> tuple[str, str]:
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
        f"CLI 命令失败：{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout, result.stderr


def _validate_import(output: str) -> None:
    _require("导入完成：新增 3 条，跳过 2 条重复记录。" in output,
             "首次导入应新增 3 条记录并跳过两条重复项")
    _require(
        re.search(
            rf"^重复文献标识：.*第\s*7\s*行[）)]\s*{re.escape(DOI_ID)}"
            rf"（本地记录 {re.escape(DOI_ID)}）$",
            output,
            re.MULTILINE,
        )
        is not None,
        "CLI 未报告具有相同规范化 DOI 的第二条记录",
    )
    _require(
        f"重复文献 ID：DOI:{DOI}" in output,
        "CLI 未在重复文献汇总中报告规范化 DOI",
    )


def _validate_library(store: Path) -> str:
    from medgraph_agent.pubmed_nbib import EvidenceLibrary

    records = EvidenceLibrary(store).list_records()
    _require(len(records) == 3, f"应保存 3 条唯一记录，实际为 {len(records)} 条")

    doi_records = [record for record in records if record.doi and record.doi.casefold() == DOI]
    _require(len(doi_records) == 1, f"相同规范化 DOI 应只有一条记录，实际为 {len(doi_records)} 条")
    canonical = doi_records[0]
    _require(canonical.record_id == DOI_ID, "DOI 记录未使用规范化 DOI 作为 canonical ID")
    _require(canonical.title == CANONICAL_TITLE, "DOI canonical 记录未保留首条记录的标题")
    _require(canonical.authors == ["Canonical Author"], "DOI canonical 记录元数据被重复项覆盖")

    pmid_records = [record for record in records if record.pmid == PMID]
    _require(len(pmid_records) == 1, "缺 DOI 但有 PMID 的记录未恰好保存一次")
    pmid_record = pmid_records[0]
    _require(pmid_record.record_id == PMID_ID, "缺 DOI 记录未使用 PMID 标识")
    _require(pmid_record.doi is None, "无 DOI 的 PMID 记录不应产生 DOI")

    local_records = [record for record in records if record.title == LOCAL_TITLE]
    _require(len(local_records) == 1, "无 PMID/DOI 的重复本地记录未恰好保存一次")
    local_record = local_records[0]
    _require(local_record.record_id.startswith("LOCAL:"), "无稳定标识记录未获得 LOCAL ID")
    _require(local_record.pmid is None and local_record.doi is None,
             "无稳定标识记录不应产生 PMID 或 DOI")
    return canonical.record_id


def _validate_source_trace(detail: str, source_name: str) -> None:
    _require("来源记录（2 条）" in detail, "detail 未显示两条合并 DOI 记录的持久来源")
    for source_line, source_title in (
        (1, CANONICAL_TITLE),
        (7, DUPLICATE_TITLE),
    ):
        _require(
            f"{source_name}（第 {source_line} 行）" in detail,
            f"detail 未显示 DOI 来源的原始 NBIB 第 {source_line} 行",
        )
        _require(
            f"原始标题：{source_title}" in detail,
            f"detail 未显示 NBIB 第 {source_line} 行的原始标题",
        )


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-doi-dedup-") as temporary:
            directory = Path(temporary)
            store = directory / "evidence.sqlite3"
            input_path = directory / "synthetic.nbib"
            input_path.write_text(NBIB, encoding="utf-8")

            import_output, _ = _run_cli(store, "import-nbib", str(input_path))
            _validate_import(import_output)
            canonical_id = _validate_library(store)

            canonical_detail, _ = _run_cli(store, "detail", canonical_id)
            _require(CANONICAL_TITLE in canonical_detail, "canonical detail 缺少首条 DOI 标题")
            _validate_source_trace(canonical_detail, input_path.name)

            pmid_detail, _ = _run_cli(store, "detail", PMID_ID)
            _require(PMID_TITLE in pmid_detail, "PMID-only detail 缺少文献标题")
            _require(f"文献 ID：{PMID_ID}" in pmid_detail, "缺 DOI 记录未通过 PMID ID 查询")
            _require("DOI：未提供" in pmid_detail, "PMID-only 记录不应显示 DOI")

            from medgraph_agent.pubmed_nbib import EvidenceLibrary

            local_record = next(
                record
                for record in EvidenceLibrary(store).list_records()
                if record.title == LOCAL_TITLE
            )
            local_detail, _ = _run_cli(store, "detail", local_record.record_id)
            _require(f"文献 ID：{local_record.record_id}" in local_detail,
                     "无 DOI/PMID 记录未通过 LOCAL ID 查询")
            _require("PMID：未提供" in local_detail and "DOI：未提供" in local_detail,
                     "LOCAL 记录不应显示 PMID 或 DOI")
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"DOI 去重冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("DOI 去重冒烟验证通过：规范化 DOI canonical、来源追溯、PMID 与 LOCAL 标识。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
