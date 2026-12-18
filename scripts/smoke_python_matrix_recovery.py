#!/usr/bin/env python3
"""通过正式 CLI 冒烟验证 NBIB 导入、筛选和 RIS 导出。"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

QUERY = "synthetic matrix recovery"
MATCHED_TITLE = "Synthetic Matrix Recovery in Python CI"
WRONG_YEAR_TITLE = "Synthetic Matrix Recovery in Legacy CI"
WRONG_KEYWORD_TITLE = "Synthetic Evidence Graph in Python CI"
EXPECTED_PMID = "99000101"
EXPECTED_AUTHORS = ["Recovery, Alice", "Matrix, Bob"]
EXPECTED_YEAR = "2024"
EXPECTED_JOURNAL = "Synthetic CI Recovery Journal"
EXPECTED_DOI = "10.5555/python-matrix-recovery.2024"

NBIB = f"""PMID- {EXPECTED_PMID}
TI  - {MATCHED_TITLE}
AU  - {EXPECTED_AUTHORS[0]}
AU  - {EXPECTED_AUTHORS[1]}
DP  - 2024 Mar 12
JT  - {EXPECTED_JOURNAL}
AID - {EXPECTED_DOI} [doi]

PMID- 99000102
TI  - {WRONG_YEAR_TITLE}
AU  - Legacy, Casey
DP  - 2022 Nov
JT  - Synthetic CI Recovery Journal
AID - 10.5555/python-matrix-recovery.2022 [doi]

PMID- 99000103
TI  - {WRONG_KEYWORD_TITLE}
AU  - Graph, Dana
DP  - 2024 Jun
JT  - Synthetic Evidence Journal
AID - 10.5555/python-evidence-graph.2024 [doi]
"""


def _run_cli(store: Path, home: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    executable = shutil.which("medgraph")
    if executable is None:
        raise RuntimeError("找不到已安装的 medgraph 正式 CLI；请先安装项目")
    command = [
        executable,
        "pubmed",
        "--store",
        str(store),
        *arguments,
    ]
    environment = os.environ.copy()
    environment["HOME"] = str(home)
    environment["XDG_CONFIG_HOME"] = str(home / ".config")
    environment["XDG_DATA_HOME"] = str(home / ".local" / "share")
    environment["XDG_CACHE_HOME"] = str(home / ".cache")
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
    print(f"[退出码 {result.returncode}]", flush=True)
    print("[标准输出]", flush=True)
    print(result.stdout.rstrip() or "<空>", flush=True)
    print("[标准错误]", flush=True)
    print(result.stderr.rstrip() or "<空>", flush=True)
    return result


def _parse_ris(text: str) -> list[dict[str, list[str]]]:
    records: list[dict[str, list[str]]] = []
    current: dict[str, list[str]] = {}
    for line in text.splitlines():
        if line.startswith("ER  -"):
            if current:
                records.append(current)
                current = {}
            continue
        if len(line) >= 6 and line[2:6] == "  - ":
            tag = line[:2]
            current.setdefault(tag, []).append(line[6:].strip())
    if current:
        records.append(current)
    return records


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _validate_ris(path: Path) -> None:
    _require(path.is_file(), "CLI 没有生成筛选后的 RIS 文件")
    text = path.read_text(encoding="utf-8")
    _require(text.strip(), "RIS 文件为空")

    records = _parse_ris(text)
    _require(len(records) == 1, f"RIS 应包含 1 条记录，实际为 {len(records)} 条")
    record = records[0]
    expected_fields = {
        "AN": [EXPECTED_PMID],
        "AU": EXPECTED_AUTHORS,
        "PY": [EXPECTED_YEAR],
        "JO": [EXPECTED_JOURNAL],
        "DO": [EXPECTED_DOI],
        "TI": [MATCHED_TITLE],
    }
    for tag, expected in expected_fields.items():
        actual = record.get(tag, [])
        _require(actual == expected, f"RIS 字段 {tag} 不符，应为 {expected!r}，实际为 {actual!r}")
    print("[RIS 完整文件正文]", flush=True)
    print(text.rstrip(), flush=True)
    print(
        "[RIS 核验] 1 条记录；PMID、题名、作者、年份、期刊、DOI 均与合成 NBIB 一致。",
        flush=True,
    )


def _probe_child_failure() -> int:
    with tempfile.TemporaryDirectory(prefix="medgraph-cli-failure-probe-") as temporary:
        directory = Path(temporary)
        home = directory / "home"
        home.mkdir()
        store = directory / "probe.sqlite3"
        failed = _run_cli(store, home, "list", "--export-ris", str(directory))
        _require(failed.returncode == 2, f"预期 CLI 写入目录失败并返回 2，实际为 {failed.returncode}")
        print("父烟测验证：CLI 子进程的退出码 2 原样返回。", flush=True)
        return failed.returncode


def _verify_child_failure_propagation() -> None:
    command = [sys.executable, str(Path(__file__).resolve()), "--probe-child-failure"]
    print(f"\n$ {shlex.join(command)}", flush=True)
    probe = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    print(probe.stdout.rstrip() or "<空>", flush=True)
    if probe.stderr:
        print("[标准错误]", flush=True)
        print(probe.stderr.rstrip(), flush=True)
    print(f"[烟测进程退出码 {probe.returncode}]", flush=True)
    _require(probe.returncode == 2, f"烟测进程未原样传递子进程非零码 2：{probe.returncode}")


def main() -> int:
    try:
        if sys.argv[1:] == ["--probe-child-failure"]:
            return _probe_child_failure()

        with tempfile.TemporaryDirectory(prefix="medgraph-python-matrix-recovery-") as temporary:
            directory = Path(temporary)
            home = directory / "home"
            home.mkdir()
            store = directory / "evidence.sqlite3"
            input_path = directory / "synthetic.nbib"
            output_path = directory / "filtered.ris"
            input_path.write_text(NBIB, encoding="utf-8")

            imported = _run_cli(store, home, "import-nbib", str(input_path))
            if imported.returncode != 0:
                return imported.returncode
            _require("导入完成：新增 3 条" in imported.stdout, "CLI 未将三条合成 NBIB 记录导入本地库")

            filtered = _run_cli(
                store,
                home,
                "list",
                "--query",
                QUERY,
                "--year-from",
                EXPECTED_YEAR,
                "--year-to",
                EXPECTED_YEAR,
                "--export-ris",
                str(output_path),
            )
            if filtered.returncode != 0:
                return filtered.returncode
            _require(MATCHED_TITLE in filtered.stdout, "关键词和年份筛选未返回目标记录")
            _require(WRONG_YEAR_TITLE not in filtered.stdout, "筛选结果包含年份不符的记录")
            _require(WRONG_KEYWORD_TITLE not in filtered.stdout, "筛选结果包含关键词不符的记录")
            _validate_ris(output_path)
            _verify_child_failure_propagation()
    except (AssertionError, OSError, RuntimeError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"Python 矩阵 CI 恢复冒烟检查失败：{error}", file=sys.stderr)
        return 1

    print("Python 矩阵 CI 恢复冒烟检查通过：NBIB 导入、关键词与年份筛选及 RIS 字段核验均成功。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
