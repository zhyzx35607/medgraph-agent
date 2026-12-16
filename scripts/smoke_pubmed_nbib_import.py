"""Smoke-test PubMed NBIB import, notes, querying, and selective RIS export."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRST_ID = "PMID:12345678"
SECOND_ID = "PMID:87654321"
FIRST_TITLE = "A Synthetic PubMed Import Test: Structured Metadata and Continuation"
SECOND_TITLE = "Another Synthetic Record for Selective Export"
NOTE = "Smoke-test note: retain for the review meeting."
NBIB = """PMID- 12345678
TI  - A Synthetic PubMed Import Test: Structured Metadata
      and Continuation
AU  - Tester A
AU  - Reviewer B
DP  - 2024 Jan 15
JT  - Journal of Synthetic Tests
AID - 10.5555/smoke.2024 [doi]

PMID- 87654321
TI  - Another Synthetic Record for Selective Export
AU  - Example C
DP  - 2022 Oct
JT  - Synthetic Research Reports
AID - 10.5555/smoke.2022 [doi]
"""
EDGE_NBIB = """TI  - A Synthetic Record with a
      Continued Title

TI  - Sparse Synthetic Record

PMID- not-a-number
TI  - Synthetic Record with an Invalid PMID

AU  - Synthetic record without a title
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
    _require(
        result.returncode == expected_exit_code,
        f"CLI 命令失败（退出码 {result.returncode}）："
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout, result.stderr


def _parse_ris_independently(text: str) -> list[dict[str, list[str]]]:
    """Parse exported RIS here instead of relying on the app's RIS renderer."""
    records: list[dict[str, list[str]]] = []
    record: dict[str, list[str]] | None = None
    last_tag: str | None = None

    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if line.startswith("      "):
            _require(
                record is not None and last_tag is not None,
                f"RIS 第 {line_number} 行续行前缺少字段",
            )
            record[last_tag][-1] += " " + line.strip()
            continue

        match = re.fullmatch(r"([A-Z0-9]{2})  -(?: ?)(.*)", line)
        _require(match is not None, f"RIS 第 {line_number} 行格式错误：{line!r}")
        tag, value = match.groups()
        if tag == "ER":
            _require(record is not None, f"RIS 第 {line_number} 行有多余 ER")
            _require(not value.strip(), f"RIS 第 {line_number} 行 ER 带有值")
            _require(record.get("TY") == ["JOUR"], "导出的记录类型不是 JOUR")
            records.append(record)
            record = None
            last_tag = None
            continue

        if record is None:
            record = {}
        record.setdefault(tag, []).append(value)
        last_tag = tag

    _require(record is None, "RIS 最后一条记录缺少 ER")
    return records


def _validate_ris(path: Path) -> None:
    _require(path.is_file(), "选择性 RIS 导出没有生成文件")
    text = path.read_text(encoding="utf-8")
    _require(text.strip(), "RIS 导出文件为空")
    _require("\ufffd" not in text, "RIS 文件包含 Unicode 替换字符")
    records = _parse_ris_independently(text)
    _require(len(records) == 1, f"应只导出一条记录，实际为 {len(records)}")

    record = records[0]
    expected_fields = {
        "ID": [FIRST_ID],
        "AN": ["12345678"],
        "AU": ["Tester A", "Reviewer B"],
        "TI": [FIRST_TITLE],
        "JO": ["Journal of Synthetic Tests"],
        "PY": ["2024"],
        "DO": ["10.5555/smoke.2024"],
    }
    for tag, expected_values in expected_fields.items():
        _require(
            record.get(tag) == expected_values,
            f"RIS 字段 {tag} 不符：{record.get(tag)!r}，预期 {expected_values!r}",
        )
    _require("N1" not in record and "N2" not in record, "RIS 不应将人工备注当作书目字段导出")
    _require(
        SECOND_ID not in text and SECOND_TITLE not in text and "10.5555/smoke.2022" not in text,
        "RIS 导出了未选择的第二条文献",
    )


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-pubmed-nbib-") as temporary:
            temporary_path = Path(temporary)
            store = temporary_path / "evidence.sqlite3"
            input_path = temporary_path / "synthetic.nbib"
            output_path = temporary_path / "selected.ris"
            input_path.write_text(NBIB, encoding="utf-8")

            first_import, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("新增 2 条" in first_import, "首次导入未报告新增两条记录")
            _require("补充 0 条" in first_import and "未变更 0 条" in first_import,
                     "首次导入的补充/未变更计数不符")
            _require(FIRST_TITLE in first_import and SECOND_TITLE in first_import,
                     "首次导入预览缺少合成标题")

            duplicate_import, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("新增 0 条" in duplicate_import, "重复导入意外新增了记录")
            _require("补充 0 条" in duplicate_import and "未变更 2 条" in duplicate_import,
                     "重复导入未报告两条记录均未变更")

            listing, _ = _run_cli(store, "list")
            _require(FIRST_ID in listing and SECOND_ID in listing, "查询未列出两条 PMID 记录")
            _require(FIRST_TITLE in listing and SECOND_TITLE in listing, "查询结果缺少文献标题")

            note_result, _ = _run_cli(store, "note", FIRST_ID, "--text", NOTE)
            _require(FIRST_ID in note_result and "已保存人工备注" in note_result,
                     "CLI 未确认人工备注已保存")
            reimport_after_note, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("新增 0 条" in reimport_after_note, "备注保存后重复导入意外新增记录")
            noted_listing, _ = _run_cli(store, "list")
            _require(NOTE in noted_listing, "查询结果未确认人工备注已保存")

            export_result = _run_cli(
                store,
                "export-ris",
                "--select",
                FIRST_ID,
                "--output",
                str(output_path),
            )
            _require("已导出所选文献 RIS" in export_result[0], "CLI 未确认选择性 RIS 导出")
            _validate_ris(output_path)

            edge_store = temporary_path / "edge-evidence.sqlite3"
            edge_input_path = temporary_path / "synthetic-edge-cases.nbib"
            edge_input_path.write_text(EDGE_NBIB, encoding="utf-8")
            edge_import, edge_diagnostics = _run_cli(
                edge_store, "import-nbib", str(edge_input_path)
            )
            _require(
                "A Synthetic Record with a Continued Title" in edge_import,
                "真实 CLI 预览未合并多行标题",
            )
            _require(
                "Sparse Synthetic Record | 作者：未提供 | 年份：未提供 | PMID：未提供 | DOI：未提供"
                in edge_import,
                "真实 CLI 预览未如实呈现缺失书目字段",
            )
            _require("新增 3 条" in edge_import, "无标题记录应跳过且其余三条记录应导入")
            _require(
                "第 3 条记录（源文件第 6 行）：PMID 格式无效：not-a-number"
                in edge_diagnostics,
                "真实 CLI 未报告无效 PMID 所在记录和行号",
            )
            _require(
                "第 4 条记录（源文件第 9 行）：缺少标题，记录未导入" in edge_diagnostics,
                "真实 CLI 未报告缺失标题记录的位置",
            )
            edge_listing, _ = _run_cli(edge_store, "list")
            _require(
                "Sparse Synthetic Record | 作者：未提供 | 年份：未提供 | PMID：未提供 | DOI：未提供"
                in edge_listing,
                "缺失字段记录在本地清单中显示不正确",
            )

            rejected_store = temporary_path / "rejected-evidence.sqlite3"
            rejected_input_path = temporary_path / "no-importable-records.nbib"
            rejected_input_path.write_text(
                "PMID- 11111111\nAU  - Synthetic record without a title\n",
                encoding="utf-8",
            )
            _, rejected_diagnostics = _run_cli(
                rejected_store,
                "import-nbib",
                str(rejected_input_path),
                expected_exit_code=2,
            )
            _require(
                "第 1 条记录（源文件第 1 行）：缺少标题，记录未导入"
                in rejected_diagnostics,
                "全部记录均不可导入时未报告具体记录位置",
            )
            _require(
                "没有可导入的有效文献记录" in rejected_diagnostics,
                "全部记录均不可导入时未返回明确错误",
            )
            _require(
                not rejected_store.exists(),
                "没有有效记录时仍创建了本地证据数据库",
            )
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"PubMed NBIB 导入冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "PubMed NBIB 导入冒烟验证通过：首次导入、重复导入、书目查询、人工备注保存/确认、"
        "选择性 RIS 导出及独立 RIS 内容验收；多行标题、缺失字段、错误行号和无有效记录时的"
        "失败处理验收。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
