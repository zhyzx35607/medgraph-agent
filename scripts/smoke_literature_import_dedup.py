"""Smoke-test NBIB deduplication through the PubMed CLI."""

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

PMID = "12349876"
PMID_ID = f"PMID:{PMID}"
DOI = "10.5555/literature-dedup.2026"
DOI_ID = f"DOI:{DOI}"
IDENTIFIED_TITLE = "Synthetic Literature Deduplication Record"
LOCAL_TITLE = "Synthetic Record without Stable Identifiers"
NBIB = f"""PMID- {PMID}
TI  - {IDENTIFIED_TITLE}
AU  - Smoke Tester
DP  - 2026 Mar
AID - {DOI} [doi]

PMID- {PMID}
TI  - {IDENTIFIED_TITLE}
AU  - Smoke Tester
DP  - 2026 Mar
AID - {DOI} [doi]

TI  - {IDENTIFIED_TITLE}
AU  - Smoke Tester
DP  - 2026 Mar
DO  - {DOI}

TI  - {LOCAL_TITLE}
AU  - Local Smoke Author
DP  - 2025 Oct

PMID- 98765432
AU  - Record without a title
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_import(store: Path, input_path: Path) -> tuple[str, str]:
    command = [
        sys.executable,
        "-m",
        "medgraph_agent.cli",
        "pubmed",
        "--store",
        str(store),
        "import-nbib",
        str(input_path),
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
        f"NBIB CLI 导入失败：{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout, result.stderr


def _validate_import_summary(output: str, inserted: int, skipped: int) -> None:
    expected = f"导入完成：新增 {inserted} 条，跳过 {skipped} 条重复记录。"
    _require(expected in output, f"导入汇总不符，预期 {expected!r}")


def _reported_duplicate_ids(output: str) -> set[str]:
    pattern = re.compile(
        r"^重复文献标识：.+（第 \d+ 行） ((?:PMID|DOI|LOCAL):\S+)（本地记录 "
    )
    identifiers = set()
    for line in output.splitlines():
        match = pattern.match(line)
        if match:
            identifiers.add(match.group(1))
    _require(identifiers, "CLI 未输出可定位的重复文献标识")
    return identifiers


def _reported_duplicate_count(output: str) -> int:
    return sum(line.startswith("重复文献标识：") for line in output.splitlines())


def _validate_library(store: Path) -> None:
    from medgraph_agent.pubmed_nbib import EvidenceLibrary

    records = EvidenceLibrary(store).list_records()
    _require(len(records) == 2, f"证据库应只有两条唯一记录，实际为 {len(records)} 条")

    identified = next((record for record in records if record.record_id == PMID_ID), None)
    _require(identified is not None, "证据库缺少通过 PMID 标识的文献")
    _require(identified.title == IDENTIFIED_TITLE, "PMID 文献标题与输入不符")
    _require(identified.pmid == PMID, "PMID 文献标识与输入不符")
    _require(identified.doi == DOI, "PMID 文献未保留 DOI")

    local_records = [record for record in records if record.title == LOCAL_TITLE]
    _require(len(local_records) == 1, "无 PMID/DOI 的记录未恰好导入一次")
    local = local_records[0]
    _require(local.record_id.startswith("LOCAL:"), "无稳定标识记录未获得本地记录 ID")
    _require(local.pmid is None and local.doi is None, "本地记录不应产生 PMID 或 DOI")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-literature-import-dedup-") as temporary:
            directory = Path(temporary)
            store = directory / "evidence.sqlite3"
            input_path = directory / "synthetic.nbib"
            input_path.write_text(NBIB, encoding="utf-8")

            first_import, first_diagnostics = _run_import(store, input_path)
            _validate_import_summary(first_import, inserted=2, skipped=2)
            _require(
                "缺少标题，记录未导入" in first_diagnostics,
                "CLI 未报告缺标题记录被排除",
            )
            first_duplicate_ids = _reported_duplicate_ids(first_import)
            _require(
                {PMID_ID, DOI_ID}.issubset(first_duplicate_ids),
                f"重复文献 ID 未同时报告重复 PMID 和 DOI：{sorted(first_duplicate_ids)!r}",
            )
            _require(
                not any(identifier.startswith("LOCAL:") for identifier in first_duplicate_ids),
                "无稳定标识记录不应作为同批稳定标识重复项跳过",
            )
            _validate_library(store)

            repeated_import, repeated_diagnostics = _run_import(store, input_path)
            _validate_import_summary(repeated_import, inserted=0, skipped=4)
            _require(
                "缺少标题，记录未导入" in repeated_diagnostics,
                "重复导入时 CLI 未报告缺标题记录被排除",
            )
            repeated_duplicate_ids = _reported_duplicate_ids(repeated_import)
            from medgraph_agent.pubmed_nbib import EvidenceLibrary

            local_id = next(
                record.record_id
                for record in EvidenceLibrary(store).list_records()
                if record.title == LOCAL_TITLE
            )
            _require(
                {PMID_ID, DOI_ID, local_id}.issubset(repeated_duplicate_ids),
                f"重复导入未报告 PMID、DOI 和本地 ID：{sorted(repeated_duplicate_ids)!r}",
            )
            _require(
                _reported_duplicate_count(repeated_import) == 4,
                "重复导入应逐条列出 4 条重复记录的定位信息",
            )
            _validate_library(store)
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"文献导入去重冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "文献导入去重冒烟验证通过：首次导入、重复标识跳过、重复导入及无 PMID/DOI 记录导入。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
