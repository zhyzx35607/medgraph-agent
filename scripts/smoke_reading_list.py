"""Smoke-test PubMed reading-list selection and persistence through real CLI processes."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRST_ID = "PMID:41000001"
SECOND_ID = "PMID:41000002"
OLD_ID = "PMID:41000003"
UNRELATED_ID = "PMID:41000004"
FIRST_TITLE = "Synthetic Cardiology Reading List Study A"
SECOND_TITLE = "Synthetic Cardiology Reading List Study B"
OLD_TITLE = "Synthetic Cardiology Older Control"
UNRELATED_TITLE = "Synthetic Neurology Reading List Control"
QUERY = "cardiology"
NBIB = f"""PMID- 41000001
TI  - {FIRST_TITLE}
AU  - Reading List Smoke Tester
DP  - 2024 Jan
JT  - Synthetic Reading List Journal

PMID- 41000002
TI  - {SECOND_TITLE}
AU  - Reading List Smoke Tester
DP  - 2025 Feb
JT  - Synthetic Reading List Journal

PMID- 41000003
TI  - {OLD_TITLE}
AU  - Reading List Smoke Tester
DP  - 2022 Mar
JT  - Synthetic Reading List Journal

PMID- 41000004
TI  - {UNRELATED_TITLE}
AU  - Reading List Smoke Tester
DP  - 2024 Apr
JT  - Synthetic Reading List Journal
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


def _require_listed(output: str, record_id: str, title: str, message: str) -> None:
    _require(record_id in output, f"{message}：缺少文献标识 {record_id}")
    _require(title in output, f"{message}：缺少文献标题 {title}")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-reading-list-") as temporary:
            directory = Path(temporary)
            store = directory / "evidence.sqlite3"
            empty_store = directory / "empty-evidence.sqlite3"
            input_path = directory / "synthetic-reading-list.nbib"
            input_path.write_text(NBIB, encoding="utf-8")

            empty_listing, _ = _run_cli(empty_store, "reading-list", "list")
            _require(
                "阅读清单为空。" in empty_listing,
                "新建存储的阅读清单未显示为空清单提示",
            )

            imported, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("新增 4 条" in imported, "NBIB 导入未报告新增四条合成记录")
            for title in (FIRST_TITLE, SECOND_TITLE, OLD_TITLE, UNRELATED_TITLE):
                _require(title in imported, f"NBIB 导入预览缺少合成标题：{title}")

            added, _ = _run_cli(
                store,
                "reading-list",
                "add",
                "--query",
                QUERY,
                "--year-from",
                "2023",
                "--year-to",
                "2025",
            )
            _require(
                "匹配 2 篇，新增 2 篇" in added,
                "关键词和年份筛选未添加恰好两条匹配文献",
            )
            _require(
                FIRST_ID in added and SECOND_ID in added,
                "添加结果未列出匹配的文献 ID",
            )

            repeated_add, _ = _run_cli(
                store,
                "reading-list",
                "add",
                "--query",
                QUERY,
                "--year-from",
                "2023",
                "--year-to",
                "2025",
            )
            _require(
                "匹配 2 篇，新增 0 篇" in repeated_add,
                "重复添加未保持幂等（应匹配两条但不新增）",
            )
            _require(
                "重复添加未产生新增条目" in repeated_add,
                "重复添加结果未明确说明没有新增条目",
            )

            pending_before, _ = _run_cli(
                store, "reading-list", "list", "--status", "待读"
            )
            _require_listed(pending_before, FIRST_ID, FIRST_TITLE, "待读清单")
            _require_listed(pending_before, SECOND_ID, SECOND_TITLE, "待读清单")
            _require(OLD_ID not in pending_before, "待读清单混入年份范围外文献")
            _require(UNRELATED_ID not in pending_before, "待读清单混入关键词不匹配文献")
            _require(
                pending_before.count(FIRST_ID) == 1 and pending_before.count(SECOND_ID) == 1,
                "重复添加后待读清单产生重复条目",
            )

            completed, _ = _run_cli(store, "reading-list", "complete", FIRST_ID)
            _require(FIRST_ID in completed, "完成操作未确认目标文献标识")
            _require("已完成" in completed, "完成操作未确认清单状态已更新")

            pending_after, _ = _run_cli(
                store, "reading-list", "list", "--status", "待读"
            )
            _require_listed(pending_after, SECOND_ID, SECOND_TITLE, "完成操作后的待读清单")
            _require(FIRST_ID not in pending_after, "已完成文献仍出现在待读清单")

            completed_list, _ = _run_cli(
                store, "reading-list", "list", "--status", "已完成"
            )
            _require_listed(completed_list, FIRST_ID, FIRST_TITLE, "已完成清单")
            _require(SECOND_ID not in completed_list, "待读文献错误地出现在已完成清单")

            all_items, _ = _run_cli(store, "reading-list", "list", "--status", "全部")
            _require_listed(all_items, FIRST_ID, FIRST_TITLE, "全部清单")
            _require_listed(all_items, SECOND_ID, SECOND_TITLE, "全部清单")
            _require("待读" in all_items and "已完成" in all_items, "全部清单未显示持久化状态")

            empty_add, _ = _run_cli(
                store,
                "reading-list",
                "add",
                "--query",
                "no-such-reading-list-match",
                "--year-from",
                "2023",
                "--year-to",
                "2025",
            )
            empty_add_text = empty_add.strip()
            _require(
                any(
                    phrase in empty_add_text
                    for phrase in ("没有符合", "没有匹配", "未找到", "结果为空", "无匹配")
                ),
                "空关键词/年份筛选未显示明确的无结果提示",
            )
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"待读清单冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "待读清单冒烟验证通过：真实 CLI NBIB 导入、关键词与年份选择、重复添加幂等性、"
        "待读/已完成筛选、跨进程状态持久化、空清单及空筛选提示。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
