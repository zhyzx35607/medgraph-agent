"""Verify filtered BibTeX export through the real MedGraph CLI."""

from __future__ import annotations

import os
import re
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERY = "BibTeX Export Smoke"
COMPLETE_TITLE = "BibTeX Export Smoke Complete & Safety_Study {Plus} 100%"
ESCAPED_COMPLETE_TITLE = r"BibTeX Export Smoke Complete \& Safety\_Study \{Plus\} 100\%"
SPARSE_TITLE = "BibTeX Export Smoke Sparse Study"
COMPLETE_DOI = "10.5555/bibtex-export-smoke.2024"
NBIB = f"""PMID- 31415926
TI  - {COMPLETE_TITLE}
AU  - Alex Example
AU  - Blair Sample
DP  - 2024 Apr 12
JT  - Journal of Synthetic Medicine
AID - {COMPLETE_DOI} [doi]

PMID- 27182818
TI  - {SPARSE_TITLE}

PMID- 14142135
TI  - Unrelated Control Study
AU  - Drew Example
DP  - 2024 May
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(store: Path, *arguments: str) -> str:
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
        f"CLI 命令失败：{shlex.join(command)}\n"
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    if result.stdout:
        print(result.stdout, end="")
    return result.stdout


def _read_bibtex(path: Path) -> dict[str, dict[str, str]]:
    _require(path.is_file(), f"未生成 BibTeX 文件：{path}")
    text = path.read_text(encoding="utf-8")
    entries = re.findall(r"@article\{([^,]+),\n(.*?)\n\}", text, flags=re.DOTALL)
    records: dict[str, dict[str, str]] = {}
    keys: set[str] = set()
    for key, body in entries:
        key = key.strip()
        _require(key, "BibTeX 条目缺少引用键")
        _require(key not in keys, f"BibTeX 引用键重复：{key}")
        keys.add(key)
        field_matches = re.findall(
            r"^\s+([a-z][a-z0-9_-]*) = \{(.*)\},?$", body, flags=re.MULTILINE
        )
        _require(
            len(field_matches) == len({field_name for field_name, _ in field_matches}),
            f"BibTeX 条目字段重复：{key}",
        )
        fields = dict(
            field_matches
        )
        _require("title" in fields, f"BibTeX 条目缺少题名：{key}")
        _require(fields["title"] not in records, f"BibTeX 题名重复：{fields['title']}")
        records[fields["title"]] = fields
    return records


def _snapshot_store(store: Path) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Capture local evidence rows without importing the application's models."""
    _require(store.is_file(), f"本地证据库不存在：{store}")
    uri = f"{store.resolve().as_uri()}?mode=ro"
    snapshot: dict[str, tuple[tuple[object, ...], ...]] = {}
    with sqlite3.connect(uri, uri=True) as connection:
        for table in ("publications", "publication_sources", "reading_list"):
            rows = connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            snapshot[table] = tuple(tuple(row) for row in rows)
    return snapshot


def _require_store_unchanged(
    store: Path,
    before: dict[str, tuple[tuple[object, ...], ...]],
    operation: str,
) -> None:
    after = _snapshot_store(store)
    _require(after == before, f"{operation}修改了本地文献记录")


def _key_for_title(path: Path, escaped_title: str) -> str | None:
    text = path.read_text(encoding="utf-8")
    for key, body in re.findall(r"@article\{([^,]+),\n(.*?)\n\}", text, flags=re.DOTALL):
        if f"title = {{{escaped_title}}}" in body:
            return key
    return None


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="medgraph-bibtex-smoke-") as temporary:
        directory = Path(temporary)
        store = directory / "evidence.sqlite3"
        input_path = directory / "studies.nbib"
        output_path = directory / "filtered.bib"
        input_path.write_text(NBIB, encoding="utf-8")

        _run_cli(store, "import-nbib", str(input_path))
        before_exports = _snapshot_store(store)
        listing = _run_cli(
            store,
            "list",
            "--query",
            QUERY,
            "--export-bibtex",
            str(output_path),
        )
        expected_ids = {"PMID:31415926", "PMID:27182818"}
        listed_ids = {
            line.partition(" | ")[0]
            for line in listing.splitlines()
            if line.startswith("PMID:")
        }
        _require(listed_ids == expected_ids, f"关键词筛选文献不符：{listed_ids!r}")
        _require_store_unchanged(store, before_exports, "筛选 BibTeX 导出")

        records = _read_bibtex(output_path)
        _require(
            set(records) == {ESCAPED_COMPLETE_TITLE, SPARSE_TITLE},
            "BibTeX 条目与筛选结果不符",
        )
        complete = records[ESCAPED_COMPLETE_TITLE]
        _require(complete.get("author") == "Alex Example and Blair Sample", "BibTeX 作者字段错误")
        _require(complete.get("journal") == "Journal of Synthetic Medicine", "BibTeX 期刊字段错误")
        _require(
            complete.get("title") == ESCAPED_COMPLETE_TITLE,
            "BibTeX 题名中的特殊字符未正确转义",
        )
        _require(complete.get("year") == "2024", "BibTeX 年份字段错误")
        _require(complete.get("doi") == COMPLETE_DOI, "BibTeX DOI 字段错误")
        _require(complete.get("pmid") == "31415926", "BibTeX PMID 字段错误")

        sparse = records[SPARSE_TITLE]
        _require(sparse.get("pmid") == "27182818", "稀疏文献 PMID 字段未保留")
        _require(
            not {"author", "year", "doi"} & sparse.keys(),
            f"稀疏文献不应伪造缺失字段：{sparse!r}",
        )
        _require("缺少DOI、作者、年份" in listing, "缺失书目字段提示不清晰")

        full_library_path = directory / "full-library.bib"
        _run_cli(store, "list", "--export-bibtex", str(full_library_path))
        _require_store_unchanged(store, before_exports, "全库 BibTeX 导出")
        full_records = _read_bibtex(full_library_path)
        _require(
            set(full_records)
            == {ESCAPED_COMPLETE_TITLE, SPARSE_TITLE, "Unrelated Control Study"},
            "未指定筛选条件时应导出完整本地文献库",
        )
        escaped_complete_title = complete["title"]
        filtered_key = _key_for_title(output_path, escaped_complete_title)
        full_key = _key_for_title(full_library_path, escaped_complete_title)
        _require(
            filtered_key is not None and filtered_key == full_key,
            "同一文献在筛选导出与全库导出中的引用键不稳定",
        )

        empty_path = directory / "empty.bib"
        empty_listing = _run_cli(
            store,
            "list",
            "--query",
            "No Matching BibTeX Export Record",
            "--export-bibtex",
            str(empty_path),
        )
        _require_store_unchanged(store, before_exports, "空结果 BibTeX 导出")
        _require("没有匹配记录" in empty_listing, "空结果提示不清晰")
        _require(
            empty_path.read_text(encoding="utf-8") == "% 没有匹配记录；当前筛选结果为空。\n",
            "空结果 BibTeX 文件内容错误",
        )

    print("通过：真实 CLI 筛选与全库导出、字段转义、缺失元数据及空结果均符合预期。")


if __name__ == "__main__":
    main()
