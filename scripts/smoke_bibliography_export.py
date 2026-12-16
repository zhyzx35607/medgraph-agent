"""Smoke-test filtered PubMed BibTeX export through the real CLI."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPLETE_TITLE = "Synthetic BibTeX Export Complete Record"
SPARSE_TITLE = "Synthetic BibTeX Export Sparse Record"
OUT_OF_RANGE_TITLE = "Synthetic BibTeX Export Out-of-Range Record"
DISTRACTOR_TITLE = "Unrelated Synthetic Study"
COMPLETE_DOI = "10.5555/bibtex-smoke.2024"
NBIB = f"""PMID- 31415926
TI  - {COMPLETE_TITLE}
AU  - Alex Example
AU  - Blair Sample
DP  - 2024 Apr 12
JT  - Journal of Synthetic Medicine
AID - {COMPLETE_DOI} [doi]

PMID- 27182818
TI  - {SPARSE_TITLE}

PMID- 16180339
TI  - {OUT_OF_RANGE_TITLE}
AU  - Casey Example
DP  - 2022 Oct
JT  - Journal of Synthetic Medicine
AID - 10.5555/bibtex-smoke.2022 [doi]

PMID- 14142135
TI  - {DISTRACTOR_TITLE}
AU  - Drew Example
DP  - 2024 May
JT  - Journal of Unrelated Medicine
AID - 10.5555/unrelated-smoke.2024 [doi]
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
    observation = next(
        (line.strip() for line in result.stdout.splitlines() if line.strip()),
        "命令成功（无标准输出）",
    )
    print(f"成功：{arguments[0]} — {observation}")
    return result.stdout, result.stderr


def _query_titles(listing: str) -> dict[str, str]:
    records: dict[str, str] = {}
    for line in listing.splitlines():
        record_id, separator, fields = line.partition(" | ")
        if not separator:
            continue
        title, title_separator, _ = fields.partition(" | ")
        if title_separator:
            records[record_id] = title
    return records


def _parse_bibtex(text: str) -> list[dict[str, str]]:
    """Read generated BibTeX text without using the application's renderer."""
    records: list[dict[str, str]] = []
    lines = text.splitlines()
    line_number = 0

    while line_number < len(lines):
        line = lines[line_number].strip()
        line_number += 1
        if not line:
            continue
        header = re.fullmatch(r"@([A-Za-z]+)\{([^,\s]+),", line)
        _require(header is not None, f"BibTeX 第 {line_number} 行条目开头无效：{line!r}")
        entry_type, citation_key = header.groups()
        record = {"entry_type": entry_type.casefold(), "citation_key": citation_key}

        while line_number < len(lines):
            field_line = lines[line_number].strip()
            line_number += 1
            if not field_line:
                continue
            if field_line == "}":
                break
            field = re.fullmatch(r"([A-Za-z][A-Za-z0-9_-]*)\s*=\s*\{(.*)\},?", field_line)
            _require(
                field is not None,
                f"BibTeX 第 {line_number} 行字段格式无效：{field_line!r}",
            )
            name, value = field.groups()
            name = name.casefold()
            _require(name not in record, f"BibTeX 字段重复：{name}")
            record[name] = value
        else:
            raise AssertionError(f"BibTeX 条目 {citation_key} 缺少结束大括号")

        records.append(record)

    return records


def _read_export(path: Path, listing: str, expected_titles: set[str]) -> dict[str, dict[str, str]]:
    query_records = _query_titles(listing)
    _require(
        set(query_records.values()) == expected_titles,
        f"CLI 查询标题不符：{set(query_records.values())!r}，预期 {expected_titles!r}",
    )
    _require(len(query_records) == len(expected_titles), "CLI 查询条目数不符")
    _require(path.is_file(), "CLI 未生成 BibTeX 文件")
    bibtex_text = path.read_text(encoding="utf-8")
    _require(bibtex_text.strip(), "BibTeX 文件为空")
    _require("\ufffd" not in bibtex_text, "BibTeX 文件包含 Unicode 替换字符")
    entries = _parse_bibtex(bibtex_text)
    _require(len(entries) == len(query_records), "BibTeX 条目数与 CLI 查询结果数量不一致")
    _require(
        {entry.get("title") for entry in entries} == set(query_records.values()),
        "BibTeX 标题与 CLI 查询结果不一致",
    )
    print(f"核对：{path.name} — {len(entries)} 条可读书目，标题与 CLI 查询一致")
    return {entry["title"]: entry for entry in entries}


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-bibtex-export-") as temporary:
            directory = Path(temporary)
            store = directory / "evidence.sqlite3"
            input_path = directory / "synthetic.nbib"
            output_path = directory / "text-filtered.bib"
            input_path.write_text(NBIB, encoding="utf-8")

            imported, _ = _run_cli(store, "import-nbib", str(input_path))
            _require("新增 4 条" in imported, "真实 CLI 未报告导入四条合成文献")
            _require(
                all(
                    title in imported
                    for title in (COMPLETE_TITLE, SPARSE_TITLE, OUT_OF_RANGE_TITLE, DISTRACTOR_TITLE)
                ),
                "NBIB 导入预览缺少合成标题",
            )

            listing, _ = _run_cli(
                store,
                "list",
                "--query",
                "Synthetic BibTeX Export",
                "--export-bibtex",
                str(output_path),
            )
            query_records = _query_titles(listing)
            by_title = _read_export(
                output_path,
                listing,
                {COMPLETE_TITLE, SPARSE_TITLE, OUT_OF_RANGE_TITLE},
            )
            complete = by_title[COMPLETE_TITLE]
            _require(complete.get("entry_type") == "article", "完整文献 BibTeX 类型不是 article")
            _require(
                complete.get("author") == "Alex Example and Blair Sample",
                f"作者字段错误：{complete.get('author')!r}",
            )
            _require(complete.get("year") == "2024", "完整文献年份字段错误")
            _require(complete.get("doi") == COMPLETE_DOI, "完整文献 DOI 字段错误")

            sparse_id = next(
                record_id for record_id, title in query_records.items() if title == SPARSE_TITLE
            )
            sparse = by_title[SPARSE_TITLE]
            _require(sparse.get("pmid") == "27182818", "缺字段文献 PMID 标识未保留")
            _require(
                not {"author", "year", "doi"}.intersection(sparse),
                f"缺字段文献不应生成作者、年份或 DOI 字段：{sparse}",
            )
            warnings = [
                line for line in listing.splitlines()
                if "导出提示：" in line and sparse_id in line
            ]
            _require(len(warnings) == 1, "CLI 未对缺字段文献提供唯一的导出提示")
            _require(
                all(label in warnings[0] for label in ("DOI", "作者", "年份")),
                f"导出提示未明确列出缺失 DOI、作者和年份：{warnings[0]!r}",
            )
            complete_id = next(
                record_id for record_id, title in query_records.items() if title == COMPLETE_TITLE
            )
            _require(
                not any("导出提示：" in line and complete_id in line for line in listing.splitlines()),
                "完整书目记录不应显示缺字段提示",
            )

            year_output_path = directory / "year-filtered.bib"
            year_listing, _ = _run_cli(
                store,
                "list",
                "--query",
                "Synthetic BibTeX Export",
                "--year-from",
                "2024",
                "--year-to",
                "2024",
                "--export-bibtex",
                str(year_output_path),
            )
            _read_export(year_output_path, year_listing, {COMPLETE_TITLE})
            _require(
                SPARSE_TITLE not in year_listing and OUT_OF_RANGE_TITLE not in year_listing,
                "年份筛选不应包含缺年份或范围外的文献",
            )

            empty_output_path = directory / "empty-filtered.bib"
            empty_listing, _ = _run_cli(
                store,
                "list",
                "--query",
                "No Matching Bibliography Record",
                "--export-bibtex",
                str(empty_output_path),
            )
            _require(not _query_titles(empty_listing), "空筛选不应列出文献")
            _require(empty_output_path.is_file(), "空筛选未生成 BibTeX 文件")
            empty_text = empty_output_path.read_text(encoding="utf-8")
            _require(empty_text.strip(), "空筛选导出文件应包含可读注释")
            _require("\ufffd" not in empty_text, "空筛选文件包含 Unicode 替换字符")
            _require(
                all(line.lstrip().startswith("%") for line in empty_text.splitlines() if line.strip()),
                "空筛选导出文件应仅包含 BibTeX 注释",
            )
            _require("@article" not in empty_text.casefold(), "空筛选不应生成 BibTeX 条目")
            _require(
                "没有匹配记录" in empty_listing and "空结果" in empty_listing,
                "空筛选未显示明确的中文空结果提示",
            )
            print(f"核对：{empty_output_path.name} — 可读注释、无条目及中文空结果提示")
    except (
        AssertionError,
        OSError,
        StopIteration,
        subprocess.SubprocessError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"BibTeX 导出冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("BibTeX 冒烟验证通过：真实 CLI 导入、查询筛选、条目数量/标题及缺字段提示。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
