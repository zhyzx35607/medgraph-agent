#!/usr/bin/env python3
"""通过正式 CLI 冒烟验证 NBIB 导入、筛选和 RIS 导出。"""

from __future__ import annotations

import os
import shlex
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


def _run_cli(store: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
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


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-python-matrix-recovery-") as temporary:
            directory = Path(temporary)
            store = directory / "evidence.sqlite3"
            input_path = directory / "synthetic.nbib"
            output_path = directory / "filtered.ris"
            input_path.write_text(NBIB, encoding="utf-8")

            imported = _run_cli(store, "import-nbib", str(input_path))
            if imported.returncode != 0:
                return imported.returncode
            _require("导入完成：新增 3 条" in imported.stdout, "CLI 未将三条合成 NBIB 记录导入本地库")

            filtered = _run_cli(
                store,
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
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"Python 矩阵 CI 恢复冒烟检查失败：{error}", file=sys.stderr)
        return 1

    print("Python 矩阵 CI 恢复冒烟检查通过：NBIB 导入、关键词与年份筛选及 RIS 字段核验均成功。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
