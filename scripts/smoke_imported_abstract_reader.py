"""Smoke-test reading imported PubMed abstracts through the CLI."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ABSTRACT_ID = "PMID:31415926"
MISSING_ABSTRACT_ID = "PMID:27182818"
LOCAL_TITLE = "合成无来源标识记录"
LOCAL_AUTHOR = "本地合成作者"
LOCAL_YEAR = 2024
ABSTRACT_TITLE = "合成中文摘要多行导入测试"
MISSING_ABSTRACT_TITLE = "合成缺失摘要记录"
DOI = "10.5555/abstract-reader.2026"
MISSING_DOI = "10.5555/abstract-reader.2025"
PUBMED_URL = "https://pubmed.ncbi.nlm.nih.gov/31415926/"
DOI_URL = f"https://doi.org/{DOI}"
MISSING_PUBMED_URL = "https://pubmed.ncbi.nlm.nih.gov/27182818/"
MISSING_DOI_URL = f"https://doi.org/{MISSING_DOI}"
NOTE = "抽查备注：摘要导入后仍应保留。"
ABSTRACT_LINES = (
    "背景：这是一段用于冒烟测试的合成中文摘要。",
    "研究方法：第二行验证续行完整保留。",
    "研究结果：第三行保留关键术语和数值 42。",
    "结论：第四行应在详情视图中完整显示。",
)
ABSTRACT_TEXT = "\n".join(ABSTRACT_LINES[:2]) + "\n\n" + "\n".join(ABSTRACT_LINES[2:])
NBIB = f"""PMID- 31415926
TI  - {ABSTRACT_TITLE}
AU  - 测试作者甲
DP  - 2026 Mar
JT  - 合成医学测试期刊
AID - {DOI} [doi]
AB  - {ABSTRACT_LINES[0]}
      {ABSTRACT_LINES[1]}

      {ABSTRACT_LINES[2]}
      {ABSTRACT_LINES[3]}

PMID- 27182818
TI  - {MISSING_ABSTRACT_TITLE}
AU  - 测试作者乙
DP  - 2025 Nov
JT  - 合成医学测试期刊
AID - {MISSING_DOI} [doi]

TI  - {LOCAL_TITLE}
AU  - {LOCAL_AUTHOR}
DP  - {LOCAL_YEAR} Jun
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
    print(f"[退出码 {result.returncode}]", flush=True)
    print("[标准输出]", flush=True)
    print(result.stdout.rstrip() or "（空）", flush=True)
    print("[标准错误]", flush=True)
    print(result.stderr.rstrip() or "（空）", flush=True)
    _require(
        result.returncode == 0,
        f"CLI 命令失败（退出码 {result.returncode}）："
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout, result.stderr


def _validate_abstract_detail(text: str) -> None:
    _require(ABSTRACT_ID in text, "详情缺少完整 PMID 来源 ID")
    _require(ABSTRACT_TITLE in text, "详情缺少完整标题")
    _require("作者：测试作者甲" in text and "年份：2026" in text, "详情缺少作者或年份")
    _require("31415926" in text and DOI in text, "详情缺少 PMID 或 DOI 来源标识")
    _require(PUBMED_URL in text, "详情缺少正确的 PubMed 来源链接")
    _require(DOI_URL in text, "详情缺少正确的 DOI 来源链接")
    _require(ABSTRACT_TEXT in text, "详情未完整保留中文摘要、行序或段落空行")


def _local_record_id_from_listing(text: str) -> str:
    matching_ids = []
    for line in text.splitlines():
        record_id, separator, fields = line.partition(" | ")
        if separator and fields.startswith(f"{LOCAL_TITLE} |"):
            matching_ids.append(record_id)
    _require(len(matching_ids) == 1, "清单中未找到唯一的无来源标识合成记录")
    record_id = matching_ids[0]
    _require(
        re.fullmatch(r"LOCAL:[0-9a-f]{16}", record_id) is not None,
        "清单中的本地稳定 ID 格式不正确",
    )
    return record_id


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-abstract-reader-") as temporary:
            temporary_path = Path(temporary)
            store = temporary_path / "evidence.sqlite3"
            input_path = temporary_path / "synthetic-abstracts.nbib"
            input_path.write_text(NBIB, encoding="utf-8")
            original_nbib = input_path.read_bytes()

            imported, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("新增 3 条" in imported, "NBIB 导入未报告新增三条记录")
            _require(
                all(title in imported for title in (ABSTRACT_TITLE, MISSING_ABSTRACT_TITLE, LOCAL_TITLE)),
                "NBIB 导入预览缺少合成记录",
            )
            _require(input_path.read_bytes() == original_nbib, "导入后 NBIB 原文件内容发生变化")

            evidence_before_reading = store.read_bytes()
            listing, _ = _run_cli(store, "list")
            _require(
                ABSTRACT_ID in listing and MISSING_ABSTRACT_ID in listing,
                "本地清单未列出两条 PMID 来源 ID",
            )
            _require(DOI in listing, "本地清单未保留 DOI 来源标识")
            local_record_id = _local_record_id_from_listing(listing)

            detail, _ = _run_cli(store, "detail", ABSTRACT_ID)
            _validate_abstract_detail(detail)

            local_detail, _ = _run_cli(store, "detail", local_record_id)
            _require(f"文献 ID：{local_record_id}" in local_detail, "本地记录详情未显示清单中的稳定 ID")
            _require(LOCAL_TITLE in local_detail, "本地记录详情未显示标题")
            _require(LOCAL_AUTHOR in local_detail, "本地记录详情未显示作者")
            _require(f"年份：{LOCAL_YEAR}" in local_detail, "本地记录详情未显示年份")
            _require("PMID：未提供" in local_detail, "本地记录详情未明确说明缺少 PMID")
            _require("DOI：未提供" in local_detail, "本地记录详情未明确说明缺少 DOI")
            _require("未提供摘要。" in local_detail, "本地记录详情未明确说明缺少摘要")
            _require(
                "https://" not in local_detail and "http://" not in local_detail,
                "无来源标识的本地记录详情不应包含来源链接",
            )
            _require(store.read_bytes() == evidence_before_reading, "阅读操作修改了原始证据库")
            _require(input_path.read_bytes() == original_nbib, "阅读操作修改了 NBIB 原文件")

            note_result, _ = _run_cli(store, "note", ABSTRACT_ID, "--text", NOTE)
            _require("已保存人工备注" in note_result, "CLI 未确认人工备注已保存")
            reimported, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("未变更 3 条" in reimported, "重复导入未保持记录内容不变")
            _require(input_path.read_bytes() == original_nbib, "重复导入后 NBIB 原文件内容发生变化")
            evidence_before_reading = store.read_bytes()
            noted_listing, _ = _run_cli(store, "list")
            _require(NOTE in noted_listing, "重复导入后人工备注未保留")
            _require(
                _local_record_id_from_listing(noted_listing) == local_record_id,
                "重复导入后本地记录稳定 ID 发生变化",
            )
            noted_detail, _ = _run_cli(store, "detail", ABSTRACT_ID)
            _validate_abstract_detail(noted_detail)
            _require(NOTE in noted_detail, "详情未保留人工备注")

            missing_detail, _ = _run_cli(store, "detail", MISSING_ABSTRACT_ID)
            _require(MISSING_ABSTRACT_ID in missing_detail, "缺失摘要记录详情未显示其来源 ID")
            _require(
                "未提供摘要。" in missing_detail,
                "缺失摘要详情未明确说明摘要不可用",
            )
            _require(MISSING_PUBMED_URL in missing_detail, "缺失摘要记录的 PubMed 来源链接丢失")
            _require(MISSING_DOI_URL in missing_detail, "缺失摘要记录的 DOI 来源链接丢失")
            _require(
                not any(line in missing_detail for line in ABSTRACT_LINES),
                "缺失摘要详情错误显示了另一篇记录的摘要",
            )
            _require(store.read_bytes() == evidence_before_reading, "阅读操作修改了证据、去重结果或备注")
            _require(input_path.read_bytes() == original_nbib, "阅读操作修改了 NBIB 原文件")
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"导入摘要详情冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "导入摘要详情冒烟验证通过：正式 NBIB 导入、清单与详情查询、完整多行中文摘要及 PMID/DOI "
        "来源链接、缺失摘要处理、LOCAL 稳定 ID、源文件不变及人工备注保留。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
