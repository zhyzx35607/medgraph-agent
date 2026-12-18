"""Exercise duplicate preservation and read-only audit via real PubMed CLI imports."""

from __future__ import annotations

import csv
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from medgraph_agent.pubmed_nbib import parse_nbib

CSV_FIELDS = ("文献 ID", "题名", "作者", "年份", "期刊", "PMID", "DOI", "摘要", "来源记录")
AUDIT_CSV_FIELDS = ("匹配依据", "匹配值", "标识冲突", "文献 ID", "题名", "PMID", "DOI", "年份", "来源")

RECORDS = (
    {"key": "doi_a", "pmid": "81000001", "doi": "https://doi.org/10.5555/DOI.PAIR", "title": "DOI overlap alpha", "authors": ["A. Researcher"], "year": 2024, "journal": "Smoke Journal", "abstract": "DOI alpha abstract."},
    {"key": "pmid_a", "pmid": "82000001", "title": "PMID-only alpha", "authors": ["B. Researcher"], "year": 2023, "journal": "PMID Journal", "abstract": "PMID alpha abstract."},
    {"key": "bridge_a", "pmid": "83000001", "doi": "10.5555/bridge.left", "title": "Bridge alpha", "authors": ["C. Researcher"], "year": 2020, "journal": "Bridge Journal", "abstract": "Bridge alpha abstract."},
    {"key": "padded", "pmid": "00084000001", "title": "PMID padding leading zero", "authors": ["D. Researcher"], "year": 2022, "journal": "Padding Journal", "abstract": "Leading-zero PMID abstract."},
    {"key": "missing_a", "title": "Identical title without identifiers", "authors": ["Same Author"], "year": 2021, "journal": "Same Journal", "abstract": "Same identifier-free abstract."},
    {"key": "doi_b", "pmid": "81000002", "doi": "10.5555/Doi.Pair", "title": "DOI overlap beta", "authors": ["E. Researcher"], "year": 2025, "journal": "Other Smoke Journal", "abstract": "DOI beta abstract."},
    {"key": "pmid_b", "pmid": "82000001", "title": "PMID-only beta", "authors": ["F. Researcher"], "year": 2023, "journal": "Other PMID Journal", "abstract": "PMID beta abstract."},
    {"key": "bridge_b", "pmid": "83000001", "doi": "10.5555/bridge.right", "title": "Bridge beta", "authors": ["G. Researcher"], "year": 2021, "journal": "Other Bridge Journal", "abstract": "Bridge beta abstract."},
    {"key": "unpadded", "pmid": "84000001", "title": "PMID padding unpadded", "authors": ["H. Researcher"], "year": 2022, "journal": "Unpadded Journal", "abstract": "Unpadded PMID abstract."},
    {"key": "missing_b", "title": "Identical title without identifiers", "authors": ["Same Author"], "year": 2021, "journal": "Same Journal", "abstract": "Same identifier-free abstract."},
    {"key": "bridge_c", "pmid": "83000002", "doi": "http://dx.doi.org/10.5555/BRIDGE.RIGHT", "title": "Bridge gamma", "authors": ["I. Researcher"], "year": 2022, "journal": "Third Bridge Journal", "abstract": "Bridge gamma abstract."},
    {"key": "unique", "pmid": "85000001", "doi": "10.5555/unique.control", "title": "Unique control", "authors": ["J. Researcher"], "year": 2026, "journal": "Unique Journal", "abstract": "Unique control abstract."},
)

FILES = {
    "references-a.nbib": ("doi_a", "pmid_a", "bridge_a", "padded", "missing_a"),
    "references-b.nbib": ("doi_b", "pmid_b", "bridge_b", "unpadded", "missing_b"),
    "references-c.nbib": ("bridge_c", "unique"),
}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _record_by_key() -> dict[str, dict[str, object]]:
    return {str(record["key"]): record for record in RECORDS}


def _write_fixtures(directory: Path) -> tuple[dict[str, Path], dict[tuple[str, str], int], dict[str, str]]:
    records = _record_by_key()
    paths: dict[str, Path] = {}
    source_lines: dict[tuple[str, str], int] = {}
    source_record_ids: dict[str, str] = {}
    for filename, keys in FILES.items():
        blocks = []
        for key in keys:
            record = records[key]
            lines = []
            if record.get("pmid"):
                lines.append(f"PMID- {record['pmid']}")
            lines.append(f"TI  - {record['title']}")
            for author in record["authors"]:
                lines.append(f"AU  - {author}")
            lines.append(f"DP  - {record['year']} Jan")
            lines.append(f"JT  - {record['journal']}")
            if record.get("doi"):
                doi = str(record["doi"])
                value = f"{doi} [doi]" if not doi.startswith("https://") else doi
                lines.append(f"AID - {value}")
            lines.append(f"AB  - {record['abstract']}")
            blocks.append("\n".join(lines))
        text = "\n\n".join(blocks) + "\n"
        path = directory / filename
        path.write_text(text, encoding="utf-8")
        paths[filename] = path
        parsed, issues = parse_nbib(text)
        _require(not issues and len(parsed) == len(keys), f"NBIB 夹具解析异常：{filename}")
        for key, publication in zip(keys, parsed):
            source_lines[(filename, key)] = publication.source_line
            source_record_ids[key] = publication.record_id
    return paths, source_lines, source_record_ids


def _run_cli(store: Path, *arguments: str) -> str:
    command = [sys.executable, "-m", "medgraph_agent.cli", "pubmed", "--store", str(store), *arguments]
    environment = os.environ.copy()
    python_paths = [str(ROOT), str(ROOT / "src")]
    if environment.get("PYTHONPATH"):
        python_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(python_paths)
    environment["PYTHONHASHSEED"] = "0"
    environment["MEDGRAPH_PUBMED_DB"] = str(store)
    environment["HOME"] = str(store.parent / "home")
    environment["XDG_CONFIG_HOME"] = str(store.parent / "xdg-config")
    environment["XDG_CACHE_HOME"] = str(store.parent / "xdg-cache")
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
        f"CLI 命令失败 {' '.join(arguments)}：{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout


def _import_ids(output: str, filename: str, expected_count: int) -> list[str]:
    rows = re.findall(
        rf"^导入来源：{re.escape(filename)}（第 (\d+) 行）→ 本地记录 (.+)$",
        output,
        re.MULTILINE,
    )
    _require(len(rows) == expected_count, f"{filename} 未逐条报告导入来源")
    return [record_id for _, record_id in rows]


def _snapshot(store: Path) -> tuple[bytes, tuple[str, ...]]:
    with sqlite3.connect(f"{store.as_uri()}?mode=ro", uri=True) as connection:
        dump = tuple(connection.iterdump())
    return store.read_bytes(), dump


def _parse_ris(text: str) -> list[dict[str, list[str]]]:
    records: list[dict[str, list[str]]] = []
    current: dict[str, list[str]] | None = None
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line:
            continue
        match = re.fullmatch(r"([A-Z0-9]{2})  -(?: ?)(.*)", line)
        _require(match is not None, f"RIS 第 {line_number} 行格式错误：{line!r}")
        tag, value = match.groups()
        if tag == "ER":
            _require(current is not None and not value, f"RIS 第 {line_number} 行 ER 异常")
            _require(current.get("TY") == ["JOUR"], "RIS 记录类型应为 JOUR")
            records.append(current)
            current = None
        else:
            if current is None:
                current = {}
            current.setdefault(tag, []).append(value)
    _require(current is None, "RIS 最后一条记录缺少 ER")
    return records


def _validate_full_list(csv_path: Path, ris_path: Path, ids: dict[str, str], source_lines: dict[tuple[str, str], int], source_record_ids: dict[str, str]) -> None:
    records = _record_by_key()
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        _require(tuple(reader.fieldnames or ()) == CSV_FIELDS, "文献列表 CSV 列名不符")
        rows = list(reader)
    _require(len(rows) == len(RECORDS), "文献列表 CSV 未包含全部 12 条记录")
    expected_ids = set(ids.values())
    _require({row["文献 ID"] for row in rows} == expected_ids, "文献列表 CSV 记录 ID 不符")
    row_by_id = {row["文献 ID"]: row for row in rows}
    for key, record_id in ids.items():
        record = records[key]
        row = row_by_id[record_id]
        _require(row["题名"] == record["title"], f"CSV 题名丢失：{record_id}")
        _require(row["作者"] == "；".join(record["authors"]), f"CSV 作者丢失：{record_id}")
        _require(row["年份"] == str(record["year"]), f"CSV 年份丢失：{record_id}")
        _require(row["期刊"] == record["journal"], f"CSV 期刊丢失：{record_id}")
        _require(row["PMID"] == record.get("pmid", ""), f"CSV PMID 不符：{record_id}")
        expected_doi = str(record.get("doi", ""))
        expected_doi = re.sub(
            r"^https?://(?:dx\.)?doi\.org/", "", expected_doi, flags=re.IGNORECASE
        ).casefold()
        _require(row["DOI"] == expected_doi, f"CSV 导入后 DOI 规范化结果不符：{record_id}")
        _require(row["摘要"] == record["abstract"], f"CSV 摘要丢失：{record_id}")
        filename = next(name for name, keys in FILES.items() if key in keys)
        expected_source = (
            f"{filename}（第 {source_lines[(filename, key)]} 行；"
            f"记录 ID：{source_record_ids[key]}）"
        )
        _require(row["来源记录"] == expected_source, f"CSV 来源溯源不符：{record_id}")

    ris_records = _parse_ris(ris_path.read_text(encoding="utf-8"))
    _require(len(ris_records) == len(RECORDS), "RIS 未包含全部记录")
    _require({record["ID"][0] for record in ris_records} == expected_ids, "RIS 记录 ID 不符")
    records_by_id = {record_id: records[key] for key, record_id in ids.items()}
    for ris_record in ris_records:
        _require("N1" not in ris_record and " read" not in repr(ris_record), "RIS 不应泄露备注或阅读状态")
        expected_pmid = records_by_id[ris_record["ID"][0]].get("pmid")
        if expected_pmid:
            _require(ris_record.get("AN") == [str(expected_pmid)], "RIS PMID 关联字段不符")
        else:
            _require("AN" not in ris_record, "RIS 为缺失 PMID 的记录生成了 PMID 关联字段")


def _validate_audit_csv(path: Path, ids: dict[str, str], source_lines: dict[tuple[str, str], int], source_record_ids: dict[str, str]) -> None:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        _require(tuple(reader.fieldnames or ()) == AUDIT_CSV_FIELDS, "重复审计 CSV 列名不符")
        rows = list(reader)
    expected = {
        ("DOI", "10.5555/doi.pair"): {"doi_a", "doi_b"},
        ("PMID", "82000001"): {"pmid_a", "pmid_b"},
        ("DOI、PMID", "DOI：10.5555/bridge.right；PMID：83000001"): {"bridge_a", "bridge_b", "bridge_c"},
    }
    actual: dict[tuple[str, str], set[str]] = {}
    for row in rows:
        key = (row["匹配依据"], row["匹配值"])
        actual.setdefault(key, set()).add(row["文献 ID"])
    expected_by_ids = {
        group: {ids[key] for key in members} for group, members in expected.items()
    }
    _require(actual == expected_by_ids, f"审计 CSV 分组或组员不符：{actual!r}")
    _require(len(rows) == 7, "重复审计 CSV 应有 7 个成员行")
    for group, members in expected.items():
        group_ids = {ids[key] for key in members}
        group_rows = [row for row in rows if row["文献 ID"] in group_ids]
        if group[0] == "DOI":
            expected_conflict = "PMID 不一致：81000001、81000002"
        elif group[0] == "PMID":
            expected_conflict = ""
        else:
            expected_conflict = "DOI 不一致：10.5555/bridge.left、10.5555/bridge.right；PMID 不一致：83000001、83000002"
        for row in group_rows:
            _require(row["标识冲突"] == expected_conflict, f"审计 CSV 冲突信息不符：{row!r}")
            matching_key = next(key for key in members if ids[key] == row["文献 ID"])
            filename = next(name for name, keys in FILES.items() if matching_key in keys)
            expected_source = (
                f"{filename}（第 {source_lines[(filename, matching_key)]} 行；"
                f"源记录 ID：{source_record_ids[matching_key]}）"
            )
            _require(row["来源"] == expected_source, f"审计 CSV 来源溯源不符：{row['文献 ID']}")


def _validate_group_output(output: str, count: int, members: set[str], match_text: str) -> None:
    _require("发现 1 组重复项" in output, "筛选审计未找到预期的单个重复组")
    _require(f"重复组中包含 {count} 条文献记录" in output, "筛选审计组员数量不符")
    _require(f"匹配依据：{match_text}" in output, "筛选审计匹配依据不符")
    observed = {
        line.strip().split(" | ", 1)[0]
        for line in output.splitlines()
        if line.startswith("  ") and " | " in line
    }
    _require(observed == members, f"筛选审计组员不符：{observed!r}")


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-duplicate-references-") as temporary:
            directory = Path(temporary)
            paths, source_lines, source_record_ids = _write_fixtures(directory)
            store = directory / "library.sqlite3"
            imported_ids: dict[str, str] = {}
            for filename, path in paths.items():
                output = _run_cli(store, "import-nbib", str(path), "--keep-duplicates")
                expected_count = len(FILES[filename])
                _require(f"新增 {expected_count} 条" in output, f"--keep-duplicates 导入计数不符：{filename}")
                _require("未自动合并记录" in output, f"未明确说明保留而非合并：{filename}")
                imported_ids.update(zip(FILES[filename], _import_ids(output, filename, expected_count)))

            _run_cli(store, "reading-status", imported_ids["doi_a"], "--status", "已读")
            _run_cli(store, "reading-status", imported_ids["doi_b"], "--status", "已读")
            _run_cli(store, "reading-status", imported_ids["pmid_a"], "--status", "阅读中")
            _run_cli(store, "reading-status", imported_ids["pmid_b"], "--status", "阅读中")
            note = "人工核对备注：DOI 原文保留。"
            _run_cli(store, "note", imported_ids["doi_a"], "--text", note)

            default_store = directory / "default-dedup.sqlite3"
            first_import = _run_cli(default_store, "import-nbib", str(paths["references-a.nbib"]))
            second_import = _run_cli(default_store, "import-nbib", str(paths["references-a.nbib"]))
            _require("新增 5 条，跳过 0 条重复记录" in first_import, "默认导入未正常写入首次记录")
            _require("新增 0 条，跳过 5 条重复记录" in second_import, "默认导入没有继续跳过重复记录")
            default_list = _run_cli(default_store, "list")
            _require(len([line for line in default_list.splitlines() if " | " in line]) == 5, "默认导入重复写入了记录")

            csv_path = directory / "all-publications.csv"
            ris_path = directory / "all-publications.ris"
            audit_csv = directory / "duplicate-audit.csv"
            before = _snapshot(store)
            list_output = _run_cli(store, "list", "--export-csv", str(csv_path), "--export-ris", str(ris_path))
            listed_ids = {
                line.split(" | ", 1)[0]
                for line in list_output.splitlines()
                if " | " in line and line.split(" | ", 1)[0] in set(imported_ids.values())
            }
            _require(listed_ids == set(imported_ids.values()), "真实 list 命令未列出全部记录")
            _validate_full_list(csv_path, ris_path, imported_ids, source_lines, source_record_ids)

            audit_output = _run_cli(store, "duplicate-audit", "--export-csv", str(audit_csv))
            _require("发现 3 组重复项" in audit_output and "重复组中包含 7 条文献记录" in audit_output, "全量重复审计结果不符")
            _require("DOI 不一致：10.5555/bridge.left、10.5555/bridge.right" in audit_output, "桥接组未显示 DOI 冲突")
            _require("PMID 不一致：83000001、83000002" in audit_output, "桥接组未显示 PMID 冲突")
            _require("PMID 不一致：81000001、81000002" in audit_output, "DOI 组未显示 PMID 冲突")
            _validate_audit_csv(audit_csv, imported_ids, source_lines, source_record_ids)
            for key, record_id in imported_ids.items():
                detail = _run_cli(store, "detail", record_id)
                filename = next(name for name, keys in FILES.items() if key in keys)
                expected_provenance = (
                    f"{filename}（第 {source_lines[(filename, key)]} 行）"
                    f" | 原始记录 ID：{source_record_ids[key]}"
                )
                _require(expected_provenance in detail, f"detail 未显示 {key} 的完整来源")
                _require(str(_record_by_key()[key]["title"]) in detail, f"detail 未显示 {key} 的题名")
            _require(note in _run_cli(store, "detail", imported_ids["doi_a"]), "detail 未保留人工备注")

            doi_query_list = _run_cli(store, "list", "--query", "DOI OVERLAP")
            _require({line.split(" | ", 1)[0] for line in doi_query_list.splitlines() if " | " in line} == {imported_ids["doi_a"], imported_ids["doi_b"]}, "大小写不敏感查询筛选不符")
            doi_query_audit = _run_cli(store, "duplicate-audit", "--query", "DOI OVERLAP")
            _validate_group_output(doi_query_audit, 2, {imported_ids["doi_a"], imported_ids["doi_b"]}, "DOI")

            year_list = _run_cli(store, "list", "--year-from", "2020", "--year-to", "2022")
            year_ids = {line.split(" | ", 1)[0] for line in year_list.splitlines() if " | " in line}
            expected_year_ids = {imported_ids[key] for key in ("bridge_a", "padded", "missing_a", "bridge_b", "unpadded", "missing_b", "bridge_c")}
            _require(year_ids == expected_year_ids, "年份区间筛选不符")
            year_audit = _run_cli(store, "duplicate-audit", "--year-from", "2020", "--year-to", "2022")
            _validate_group_output(year_audit, 3, {imported_ids[key] for key in ("bridge_a", "bridge_b", "bridge_c")}, "DOI、PMID")

            status_list = _run_cli(store, "list", "--reading-status", "阅读中")
            _require({line.split(" | ", 1)[0] for line in status_list.splitlines() if " | " in line} == {imported_ids["pmid_a"], imported_ids["pmid_b"]}, "阅读状态筛选不符")
            status_audit = _run_cli(store, "duplicate-audit", "--reading-status", "阅读中")
            _validate_group_output(status_audit, 2, {imported_ids["pmid_a"], imported_ids["pmid_b"]}, "PMID")

            combined_list = _run_cli(store, "list", "--query", "DOI overlap", "--year-from", "2025", "--reading-status", "已读")
            _require({line.split(" | ", 1)[0] for line in combined_list.splitlines() if " | " in line} == {imported_ids["doi_b"]}, "组合筛选未返回唯一预期记录")
            combined_audit = _run_cli(store, "duplicate-audit", "--query", "DOI overlap", "--year-from", "2025", "--reading-status", "已读")
            _require("筛选范围内包含 1 条文献，未发现重复记录" in combined_audit, "组合筛选应先过滤再判重")

            padding_list = _run_cli(store, "list", "--query", "PMID padding")
            _require({line.split(" | ", 1)[0] for line in padding_list.splitlines() if " | " in line} == {imported_ids["padded"], imported_ids["unpadded"]}, "前导零 PMID 测试数据缺失")
            padding_audit = _run_cli(store, "duplicate-audit", "--query", "PMID padding")
            _require("筛选范围内包含 2 条文献，未发现重复记录" in padding_audit, "前导零 PMID 不应被合并")
            same_title_list = _run_cli(store, "list", "--query", "Identical title without identifiers")
            _require({line.split(" | ", 1)[0] for line in same_title_list.splitlines() if " | " in line} == {imported_ids["missing_a"], imported_ids["missing_b"]}, "无标识同题名测试数据缺失")
            same_title_audit = _run_cli(store, "duplicate-audit", "--query", "Identical title without identifiers")
            _require("筛选范围内包含 2 条文献，未发现重复记录" in same_title_audit, "无 PMID/DOI 的同题名记录不应成组")
            _require(before == _snapshot(store), "list/detail/duplicate-audit 或导出改动了 SQLite 原始字节或完整内容")

    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError, ValueError) as error:
        print(f"重复文献导入与审计冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("真实 CLI 冒烟验证通过：默认跳过、保留重复导入、DOI/PMID 连通分组、来源溯源、筛选及 CSV/RIS；读取操作未改动 SQLite。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
