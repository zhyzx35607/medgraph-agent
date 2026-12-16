"""Smoke-test local PubMed import and multi-record RIS export."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PMID = "13579135"
FULL_TITLE = "Synthetic RIS Export Record with Complete Metadata"
SPARSE_TITLE = "Synthetic RIS Export Record with Sparse Metadata"
NBIB = f"""PMID- {PMID}
TI  - {FULL_TITLE}
AU  - Alex Example
AU  - Blair Sample
DP  - 2023 Apr 12
JT  - Journal of Synthetic Medicine
AID - 10.5555/ris-smoke.2023 [doi]

TI  - {SPARSE_TITLE}
"""
PLACEHOLDERS = {"", "none", "null", "unknown", "n/a", "na", "not provided", "未提供", "未知"}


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
    environment["MEDGRAPH_PUBMED_DB"] = str(store)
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
    _require(
        result.returncode == 0,
        f"CLI 失败：{shlex.join(command)}\n{result.stderr.strip() or result.stdout.strip()}",
    )
    return result.stdout, result.stderr


def _parse_ris(text: str) -> list[dict[str, list[str]]]:
    """Parse the exported RIS syntax independently of the application code."""
    records: list[dict[str, list[str]]] = []
    record: dict[str, list[str]] | None = None

    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        match = re.fullmatch(r"([A-Z0-9]{2})  -(?: ?)(.*)", line)
        _require(match is not None, f"RIS 第 {line_number} 行格式错误：{line!r}")
        tag, value = match.groups()
        if tag == "ER":
            _require(record is not None, f"RIS 第 {line_number} 行有多余 ER")
            _require(not value.strip(), f"RIS 第 {line_number} 行 ER 带值")
            _require(record.get("TY") == ["JOUR"], "RIS 记录类型不是 JOUR")
            records.append(record)
            record = None
            continue

        if record is None:
            _require(tag == "TY", f"RIS 第 {line_number} 行未以 TY 开始记录")
            record = {}
        _require(value.strip(), f"RIS 第 {line_number} 行字段 {tag} 为空")
        _require(
            value.strip().casefold() not in PLACEHOLDERS,
            f"RIS 第 {line_number} 行字段 {tag} 含占位值",
        )
        record.setdefault(tag, []).append(value)

    _require(record is None, "RIS 最后一条记录缺少 ER")
    return records


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-ris-export-") as temporary:
            directory = Path(temporary)
            store = directory / "evidence.sqlite3"
            input_path = directory / "synthetic.nbib"
            output_path = directory / "export.ris"
            input_path.write_text(NBIB, encoding="utf-8")

            imported, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("新增 2 条" in imported, "未通过真实 CLI 导入两条合成文献")

            listing, _ = _run_cli(store, "list")
            sparse_lines = [
                line for line in listing.splitlines() if f" | {SPARSE_TITLE} | " in line
            ]
            _require(len(sparse_lines) == 1, "本地清单中缺少唯一的缺字段文献")
            sparse_id = sparse_lines[0].split(" | ", 1)[0]
            _require(sparse_id.startswith("LOCAL:"), "缺少 PMID 的文献未使用本地标识")

            exported, _ = _run_cli(
                store,
                "export-ris",
                "--select",
                f"PMID:{PMID}",
                "--select",
                sparse_id,
                "--output",
                str(output_path),
            )
            _require("已导出所选文献 RIS" in exported, "CLI 未确认 RIS 导出")
            _require(output_path.is_file(), "RIS 文件未生成")
            text = output_path.read_text(encoding="utf-8")
            _require(text.strip(), "RIS 文件为空")
            _require("\ufffd" not in text, "RIS 文件包含 Unicode 替换字符")

            records = _parse_ris(text)
            _require(len(records) == 2, f"应导出两条完整记录，实际为 {len(records)}")
            by_title = {record.get("TI", [""])[0]: record for record in records}
            _require(set(by_title) == {FULL_TITLE, SPARSE_TITLE}, "RIS 标题或记录不完整")

            complete = by_title[FULL_TITLE]
            expected = {
                "ID": [f"PMID:{PMID}"],
                "AN": [PMID],
                "AU": ["Alex Example", "Blair Sample"],
                "TI": [FULL_TITLE],
                "JO": ["Journal of Synthetic Medicine"],
                "PY": ["2023"],
                "DO": ["10.5555/ris-smoke.2023"],
            }
            for tag, values in expected.items():
                _require(complete.get(tag) == values, f"完整记录字段 {tag} 不符：{complete.get(tag)!r}")

            sparse = by_title[SPARSE_TITLE]
            _require(sparse.get("ID") == [sparse_id], "缺字段记录的本地标识未保留")
            _require(set(sparse) == {"TY", "ID", "TI"}, "缺字段记录含空字段或伪造的书目字段")
            _require(sparse["TI"] == [SPARSE_TITLE], "缺字段记录未保留可读标题")
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"RIS 导出冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("RIS 导出冒烟验证通过：真实 CLI 导入/导出、多篇记录、书目字段保留及缺字段无空值/伪字段。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
