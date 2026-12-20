"""通过已安装的 medgraph 命令验证 DOI 人工复核，并保留真实日志与 CSV。"""

from __future__ import annotations

import argparse
import csv
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from io import StringIO
from pathlib import Path

REVIEW_HEADER = [
    "审阅状态", "规范化 DOI", "文献 ID", "题名", "PMID", "原始 DOI", "年份",
    "来源文件", "来源行号", "来源记录 ID",
]
SCREENING_HEADER = [
    "文献 ID", "题名", "作者", "年份", "期刊", "PMID", "DOI", "摘要", "检索来源",
    "是否纳入", "排除理由",
]
PRIMARY_ID = "PMID:98100401"
DISTINCT_ID = "PMID:98100402"
NORMALIZED_DOI = "10.5555/doi-review.smoke"
DISTINCT_DOI = "10.5555/doi-review.distinct"
MISSING_DOI_STATUS = "缺少有效 DOI"
SAME_TITLE = '合成 DOI 人工复核："相同题名", 不同来源'
NOTE = '人工备注：保留中文、"引号", 逗号与\n第二行。'
DECISIONS = {
    PRIMARY_ID: ("是", ""),
    DISTINCT_ID: ("否", '人工排除：研究对象不符, 保留"原始结论"。\n第二行中文理由。'),
    "PMID:98100406": ("是", ""),
    "PMID:98100407": ("否", "缺少 DOI，仍需人工核对而非自动删除。"),
}


@dataclass(frozen=True)
class FixtureRecord:
    pmid: str
    title: str
    doi: str | None
    year: int
    canonical_id: str


PRIMARY_RECORDS = (
    FixtureRecord("98100401", SAME_TITLE, NORMALIZED_DOI, 2020, PRIMARY_ID),
    FixtureRecord("98100402", SAME_TITLE, DISTINCT_DOI, 2021, DISTINCT_ID),
)
VARIANT_RECORDS = (
    FixtureRecord(
        "98100403", '合成来源乙："DOI URL", 中文题名',
        "https://doi.org/10.5555/DOI-Review.Smoke", 2022, PRIMARY_ID,
    ),
    FixtureRecord(
        "98100404", "合成来源丙：大小写和末尾句点",
        "10.5555/DoI-Review.Smoke.", 2023, PRIMARY_ID,
    ),
    FixtureRecord(
        "98100405", "合成来源丁：URL 和末尾分号",
        "https://doi.org/10.5555/doi-review.smoke;", 2024, PRIMARY_ID,
    ),
    FixtureRecord("98100406", SAME_TITLE, None, 2025, "PMID:98100406"),
    FixtureRecord("98100407", SAME_TITLE, None, 2026, "PMID:98100407"),
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _log(directory: Path, message: str) -> None:
    print(message, flush=True)
    with (directory / "smoke.log").open("a", encoding="utf-8") as output:
        output.write(message + "\n")


def _run_cli(executable: Path, store: Path, directory: Path, *arguments: str) -> str:
    command = [str(executable), "pubmed", "--store", str(store), *arguments]
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["MEDGRAPH_PUBMED_DB"] = str(store)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["TMPDIR"] = str(directory)
    environment["TMP"] = str(directory)
    environment["TEMP"] = str(directory)
    _log(directory, f"\n[工作目录] {directory}\n$ {shlex.join(command)}")
    try:
        result = subprocess.run(
            command, cwd=directory, env=environment, capture_output=True,
            text=True, encoding="utf-8", timeout=60, check=False,
        )
    except subprocess.TimeoutExpired as error:
        for label, content in (("标准输出", error.stdout), ("标准错误", error.stderr)):
            if isinstance(content, bytes):
                content = content.decode("utf-8", errors="replace")
            _log(directory, f"[{label}]\n{content or '<空>'}")
        _log(directory, "[退出状态] 超时（60 秒）")
        raise
    _log(directory, f"[标准输出]\n{result.stdout or '<空>'}")
    _log(directory, f"[标准错误]\n{result.stderr or '<空>'}")
    _log(directory, f"[退出码] {result.returncode}")
    _require(result.returncode == 0, f"正式 CLI 执行失败：{shlex.join(command)}")
    return result.stdout


def _write_nbib(path: Path, records: tuple[FixtureRecord, ...]) -> list[dict[str, str]]:
    lines: list[str] = []
    expected: list[dict[str, str]] = []
    for record in records:
        source_line = len(lines) + 1
        lines.extend([
            f"PMID- {record.pmid}", f"TI  - {record.title}", "AU  - 张明",
            f"DP  - {record.year}", 'JT  - 合成期刊, "复核"',
        ])
        if record.doi is not None:
            lines.append(f"AID - {record.doi} [doi]")
        lines.extend(["AB  - 合成摘要：仅供本地 CLI 冒烟，不涉及真实患者。", ""])
        expected.append({
            "审阅状态": "重复候选" if record.doi else MISSING_DOI_STATUS,
            "规范化 DOI": (
                NORMALIZED_DOI if record.canonical_id == PRIMARY_ID else DISTINCT_DOI
            ) if record.doi else "",
            "文献 ID": record.canonical_id,
            "题名": record.title,
            "PMID": record.pmid,
            "原始 DOI": record.doi or "",
            "年份": str(record.year),
            "来源文件": path.name,
            "来源行号": str(source_line),
            "来源记录 ID": f"PMID:{record.pmid}",
        })
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return expected


def _read_csv(path: Path, header: list[str]) -> list[dict[str, str]]:
    _require(path.is_file(), f"未生成 CSV：{path}")
    raw = path.read_bytes()
    if header == SCREENING_HEADER:
        _require(raw.startswith(b"\xef\xbb\xbf"), "筛选表缺少 UTF-8 BOM")
    text = raw.decode("utf-8-sig", errors="strict")
    _require("\ufffd" not in text, f"CSV 含有 Unicode 替换字符：{path}")
    reader = csv.DictReader(StringIO(text, newline=""), strict=True)
    _require(reader.fieldnames == header, f"CSV 表头不正确：{reader.fieldnames!r}")
    rows = list(reader)
    _require(all(set(row) == set(header) for row in rows), f"CSV 存在多余字段：{path}")
    return rows


def _write_screening_decisions(template: Path, reviewed: Path) -> None:
    rows = _read_csv(template, SCREENING_HEADER)
    _require(len(rows) == 4, f"自动归并后应保留 4 条文献，实际为 {len(rows)}")
    rows_by_id = {row["文献 ID"]: row for row in rows}
    _require(set(rows_by_id) == set(DECISIONS), f"文献 ID 不正确：{rows_by_id!r}")
    _require(rows_by_id[PRIMARY_ID]["DOI"].casefold() == NORMALIZED_DOI, "主记录 DOI 被修改")
    _require(rows_by_id[DISTINCT_ID]["DOI"] == DISTINCT_DOI, "同题名不同 DOI 的记录被误归并")
    _require(
        rows_by_id[PRIMARY_ID]["检索来源"].count("记录 ID：") == 4,
        "自动归并的主记录未保留四条导入来源",
    )
    for row in rows:
        _require(row["是否纳入"] == row["排除理由"] == "", "筛选模板意外填入人工结论")
        row["是否纳入"], row["排除理由"] = DECISIONS[row["文献 ID"]]
    with reviewed.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=SCREENING_HEADER, lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)
    _require(_read_csv(reviewed, SCREENING_HEADER) == rows, "人工筛选结论或 CSV 转义未往返保留")


def _assert_unchanged(snapshots: dict[Path, bytes], store: Path) -> None:
    for path, content in snapshots.items():
        _require(path.is_file() and path.read_bytes() == content, f"只读审阅修改了文件：{path}")
    actual_store_files = set(store.parent.glob(store.name + "*"))
    expected_store_files = {path for path in snapshots if path.name.startswith(store.name)}
    _require(actual_store_files == expected_store_files, "只读审阅新增或删除了 SQLite 文件")


def _review(executable: Path, directory: Path) -> None:
    store = directory / "literature.sqlite3"
    primary = directory / 'doi-primary, "甲".nbib'
    variants = directory / 'doi-variants, "乙".nbib'
    screening = directory / "screening-template.csv"
    reviewed = directory / "screening-reviewed.csv"
    empty_review = directory / "review-no-duplicates.csv"
    review_csv = directory / "doi-duplicate-review.csv"
    expected = _write_nbib(primary, PRIMARY_RECORDS)
    expected.extend(_write_nbib(variants, VARIANT_RECORDS))
    input_snapshots = {path: path.read_bytes() for path in (primary, variants)}

    imported = _run_cli(executable, store, directory, "import-nbib", str(primary))
    _require("新增 2 条，跳过 0 条" in imported, "首次导入统计不正确")
    initial_snapshot = {path: path.read_bytes() for path in directory.glob(store.name + "*")}
    _run_cli(executable, store, directory, "doi-duplicate-review")
    _assert_unchanged(initial_snapshot, store)
    _run_cli(executable, store, directory, "doi-duplicate-review", "--export-csv", str(empty_review))
    _require(_read_csv(empty_review, REVIEW_HEADER) == [], "同题名不同 DOI 不应成为候选")
    _require(
        empty_review.read_text(encoding="utf-8-sig").splitlines() == [",".join(REVIEW_HEADER)],
        "无候选时 CSV 应只包含表头",
    )
    _assert_unchanged(initial_snapshot, store)

    imported = _run_cli(executable, store, directory, "import-nbib", str(variants))
    _require("新增 2 条，跳过 3 条" in imported, "DOI 变体应自动归并且保留导入来源")
    _run_cli(executable, store, directory, "list", "--export-screening-csv", str(screening))
    _write_screening_decisions(screening, reviewed)
    _run_cli(executable, store, directory, "note", PRIMARY_ID, "--text", NOTE)
    _run_cli(executable, store, directory, "reading-status", PRIMARY_ID, "--status", "已读")
    detail_before = _run_cli(executable, store, directory, "detail", PRIMARY_ID)
    _require(NOTE in detail_before and "已读" in detail_before, "个人备注或阅读状态未写入")
    for path, content in input_snapshots.items():
        _require(path.read_bytes() == content, f"导入过程修改了 NBIB：{path}")
    protected_paths = [primary, variants, screening, reviewed, *directory.glob(store.name + "*")]
    snapshots = {path: path.read_bytes() for path in protected_paths}

    terminal = _run_cli(executable, store, directory, "doi-duplicate-review")
    _require(NORMALIZED_DOI in terminal, "终端未显示规范化 DOI 候选")
    for row in expected:
        if row["文献 ID"] == PRIMARY_ID:
            _require(row["原始 DOI"] in terminal, f"终端丢失原始 DOI：{row!r}")
    _assert_unchanged(snapshots, store)
    _run_cli(executable, store, directory, "doi-duplicate-review", "--export-csv", str(review_csv))
    rows = _read_csv(review_csv, REVIEW_HEADER)
    expected_rows = [row for row in expected if row["文献 ID"] != DISTINCT_ID]
    rows_by_source = {row["来源记录 ID"]: row for row in rows}
    expected_by_source = {row["来源记录 ID"]: row for row in expected_rows}
    _require(len(rows) == 6, f"应导出四条候选来源与两条独立缺 DOI 记录：{rows!r}")
    _require(rows_by_source == expected_by_source, f"审阅 CSV 来源或原始字段不正确：{rows!r}")
    _require(
        sum(row["审阅状态"] == MISSING_DOI_STATUS and not row["规范化 DOI"] for row in rows) == 2,
        "缺少 DOI 的同题名记录必须单独列出，不能组成候选组",
    )
    _assert_unchanged(snapshots, store)
    detail_after = _run_cli(executable, store, directory, "detail", PRIMARY_ID)
    _require(detail_after == detail_before, "只读审阅修改了文献信息、备注或阅读状态")
    _assert_unchanged(snapshots, store)
    _write_screening_decisions(screening, directory / "screening-rechecked.csv")
    _require(
        reviewed.read_bytes() == (directory / "screening-rechecked.csv").read_bytes(),
        "审阅前后的人工筛选字段不一致",
    )

    missing_store = directory / "not-created.sqlite3"
    _run_cli(executable, missing_store, directory, "doi-duplicate-review")
    missing_csv = directory / "review-missing-library.csv"
    _run_cli(executable, missing_store, directory, "doi-duplicate-review", "--export-csv", str(missing_csv))
    _require(_read_csv(missing_csv, REVIEW_HEADER) == [], "不存在的文献库应导出空表")
    _require(not list(directory.glob(missing_store.name + "*")), "审阅不应创建不存在的 SQLite 库")
    _assert_unchanged(snapshots, store)
    _log(directory, "\n核验通过：四条 DOI 来源候选、两条独立缺 DOI、同题名不同 DOI 均符合预期。")
    _log(directory, "核验通过：NBIB、SQLite、原筛选表、人工筛选结论、个人备注和阅读状态均未改变。")
    _log(directory, f"[人工审阅 CSV] {review_csv}\n[人工筛选副本] {reviewed}")


def _resolve_cli(argument: str | None) -> Path | None:
    if argument:
        candidate = Path(argument).expanduser()
        if candidate.is_file():
            return candidate.resolve()
        resolved = shutil.which(argument)
        return Path(resolved).resolve() if resolved else None

    environment_cli = Path(sys.executable).parent / "medgraph"
    if environment_cli.is_file() and os.access(environment_cli, os.X_OK):
        return environment_cli
    resolved = shutil.which("medgraph")
    return Path(resolved).resolve() if resolved else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cli",
        help="已安装的 medgraph 命令路径；默认优先使用当前 Python 环境，再从 PATH 查找",
    )
    arguments = parser.parse_args()
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    temp_root.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="medgraph-doi-duplicate-review-", dir=temp_root))
    _log(directory, f"[启动命令] {shlex.join([sys.executable, *sys.argv])}")
    _log(directory, f"[保留的工作目录] {directory}")
    _log(directory, "[隔离环境] 清除 PYTHONPATH/PYTHONHOME；所有 CLI 均在仓库外的工作目录运行。")
    try:
        executable = _resolve_cli(arguments.cli)
        _require(
            executable is not None,
            "找不到已安装的 medgraph；请先在当前 Python 环境安装项目或传入 --cli PATH",
        )
        _log(directory, f"[正式 CLI] {executable}")
        _review(executable, directory)
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError) as error:
        _log(directory, f"\nFAIL：{type(error).__name__}: {error}")
        _log(directory, f"[完整日志及保留的验证材料] {directory}")
        return 1
    _log(directory, f"\nPASS：DOI 重复候选只读审阅冒烟通过。\n[完整日志] {directory / 'smoke.log'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
