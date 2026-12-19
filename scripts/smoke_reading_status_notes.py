"""Smoke-test persisted PubMed reading status and notes through real CLI processes."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

READING_ID = "PMID:31415927"
UNREAD_ID = "PMID:27182819"
MISSING_ID = "PMID:16180339"
READING_TITLE = "Synthetic Reading Status Persistence Record"
UNREAD_TITLE = "Synthetic Default Unread Record"
NOTE = "冒烟备注：复核研究设计与结局数据。"
NBIB = f"""PMID- 31415927
TI  - {READING_TITLE}
AU  - Smoke Tester
DP  - 2026 Dec
JT  - Synthetic Reading Status Journal

PMID- 27182819
TI  - {UNREAD_TITLE}
AU  - Second Smoke Tester
DP  - 2025 Nov
JT  - Synthetic Reading Status Journal
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(
    store: Path, *arguments: str, expected_exit_code: int = 0
) -> tuple[str, str]:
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
    diagnostic = result.stderr.strip() or result.stdout.strip() or "无诊断信息"
    _require(
        result.returncode == expected_exit_code,
        f"CLI 命令退出码为 {result.returncode}，预期 {expected_exit_code}：{diagnostic}",
    )
    return result.stdout, result.stderr


def main() -> int:
    try:
        from medgraph_agent.pubmed_nbib import READING_STATUSES, EvidenceLibrary

        _require(
            READING_STATUSES == ("待读", "阅读中", "已读"),
            f"阅读状态契约不符：{READING_STATUSES!r}",
        )
        with tempfile.TemporaryDirectory(prefix="medgraph-reading-status-notes-") as temporary:
            directory = Path(temporary)
            store = directory / "evidence.sqlite3"
            input_path = directory / "synthetic-reading-status.nbib"
            input_path.write_text(NBIB, encoding="utf-8")

            imported, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("新增 2 条" in imported, "NBIB 导入未报告新增两条合成记录")
            _require(
                READING_TITLE in imported and UNREAD_TITLE in imported,
                "NBIB 导入预览缺少合成记录标题",
            )

            status_result, _ = _run_cli(
                store, "reading-status", READING_ID, "--status", "阅读中"
            )
            _require(
                READING_ID in status_result and "阅读中" in status_result,
                "CLI 未确认文献阅读状态已更新",
            )

            note_result, _ = _run_cli(store, "note", READING_ID, "--text", NOTE)
            _require(
                READING_ID in note_result and "已保存人工备注" in note_result,
                "CLI 未确认人工备注已保存",
            )

            in_progress, _ = _run_cli(store, "list", "--reading-status", "阅读中")
            _require(
                READING_ID in in_progress and READING_TITLE in in_progress,
                "阅读中筛选未列出匹配文献",
            )
            _require(
                UNREAD_ID not in in_progress and UNREAD_TITLE not in in_progress,
                "阅读中筛选错误地包含了待读文献",
            )

            unread, _ = _run_cli(store, "list", "--reading-status", "待读")
            _require(
                UNREAD_ID in unread and UNREAD_TITLE in unread,
                "待读筛选未列出默认状态的文献",
            )
            _require(
                READING_ID not in unread and READING_TITLE not in unread,
                "待读筛选错误地包含了阅读中的文献",
            )

            detail, _ = _run_cli(store, "detail", READING_ID)
            _require(
                "阅读状态：阅读中" in detail,
                "详情未显示已保存的阅读状态",
            )
            _require(f"人工备注：{NOTE}" in detail, "详情未显示已保存的人工备注")

            reopened = EvidenceLibrary(store)
            reading_records = reopened.filter_records(reading_status="阅读中")
            _require(
                [record.record_id for record in reading_records] == [READING_ID],
                "重新打开证据库后阅读状态筛选结果不正确",
            )
            stored = reopened.get_record(READING_ID)
            _require(stored.reading_status == "阅读中", "重新打开证据库后阅读状态未持久化")
            _require(stored.note == NOTE, "重新打开证据库后人工备注未持久化")

            missing_output, missing_error = _run_cli(
                store,
                "reading-status",
                MISSING_ID,
                "--status",
                "已读",
                expected_exit_code=2,
            )
            missing_diagnostic = f"{missing_output}\n{missing_error}"
            _require(
                MISSING_ID in missing_diagnostic and "找不到文献 ID" in missing_diagnostic,
                "缺失文献 ID 未返回清晰的错误诊断",
            )
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"阅读状态与备注冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "阅读状态与备注冒烟验证通过：真实 CLI NBIB 导入、阅读状态更新、备注独立保存、"
        "状态筛选、详情显示、跨进程及 EvidenceLibrary 持久化和缺失 ID 错误处理。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
