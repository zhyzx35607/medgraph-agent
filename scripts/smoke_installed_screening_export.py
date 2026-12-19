"""通过已安装的 PubMed CLI 验证文献筛选 CSV 导出。"""

from __future__ import annotations

import csv
import os
import shlex
import subprocess
import sys
import tempfile
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV_HEADER = [
    "文献 ID",
    "题名",
    "作者",
    "年份",
    "期刊",
    "PMID",
    "DOI",
    "摘要",
    "检索来源",
    "是否纳入",
    "排除理由",
]
PMID = "98000301"
RECORD_ID = f"PMID:{PMID}"
TITLE = '合成文献筛选研究："双引号", 逗号和中文'
AUTHOR = 'Chen, "Wei"'
JOURNAL = '合成期刊, "CSV 验证"'
DOI = "10.5555/literature-screening.smoke"
ABSTRACT_FIRST_LINE = '合成摘要第一行, 包含 "双引号"。'
ABSTRACT_SECOND_LINE = "合成摘要第二行：保留换行和中文。"
ABSTRACT = f"{ABSTRACT_FIRST_LINE}\n{ABSTRACT_SECOND_LINE}"
PRIMARY_NBIB = f"""PMID- {PMID}
TI  - {TITLE}
AU  - {AUTHOR}
AU  - 林明
DP  - 2024 Apr 12
JT  - {JOURNAL}
AID - {DOI} [doi]
AB  - {ABSTRACT_FIRST_LINE}
      {ABSTRACT_SECOND_LINE}
"""
SECONDARY_NBIB = f"""PMID- {PMID}
TI  - 第二个检索来源中的同 PMID 合成文献
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _display(value: str, directory: Path) -> str:
    return value.replace(str(directory), "$TMPDIR/<隔离目录>").replace(str(ROOT), "<仓库>")


def _run(
    command: list[str], *, cwd: Path, environment: dict[str, str], directory: Path, timeout: int
) -> subprocess.CompletedProcess[str]:
    printable_command = [_display(argument, directory) for argument in command]
    print(f"\n$ {shlex.join(printable_command)}", flush=True)
    result = subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    print(f"[退出码 {result.returncode}]", flush=True)
    output = _display(result.stdout.rstrip(), directory) or "<空>"
    errors = _display(result.stderr.rstrip(), directory) or "<空>"
    if result.stdout:
        print(f"[标准输出]\n{output}", flush=True)
    if result.stderr:
        print(f"[标准错误]\n{errors}", flush=True)
    _require(
        result.returncode == 0,
        f"命令执行失败：{errors if result.stderr.strip() else output}",
    )
    return result


def _run_cli(executable: Path, store: Path, directory: Path, *arguments: str) -> str:
    command = [str(executable), "pubmed", "--store", str(store), *arguments]
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["MEDGRAPH_PUBMED_DB"] = str(store)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    result = _run(
        command, cwd=directory, environment=environment, directory=directory, timeout=60
    )
    return result.stdout


def _read_csv(path: Path) -> tuple[str, list[dict[str, str]]]:
    _require(path.is_file(), "未生成筛选工作表 CSV")
    raw = path.read_bytes()
    _require(raw.startswith(b"\xef\xbb\xbf"), "筛选工作表 CSV 缺少 UTF-8 BOM")
    text = raw.decode("utf-8-sig", errors="strict")
    _require("\ufffd" not in text, "筛选工作表 CSV 含有 Unicode 替换字符")
    reader = csv.DictReader(StringIO(text, newline=""), strict=True)
    _require(reader.fieldnames == CSV_HEADER, f"筛选工作表列名不正确：{reader.fieldnames!r}")
    return text, list(reader)


def _validate_export(path: Path, primary_input: Path, secondary_input: Path) -> None:
    text, rows = _read_csv(path)
    _require(len(rows) == 1, f"重复 PMID 应合并为一行，实际结果：{rows!r}")
    expected = {
        "文献 ID": RECORD_ID,
        "题名": TITLE,
        "作者": f"{AUTHOR}；林明",
        "年份": "2024",
        "期刊": JOURNAL,
        "PMID": PMID,
        "DOI": DOI,
        "摘要": ABSTRACT,
        "检索来源": (
            f"{primary_input.name}（第 1 行；记录 ID：{RECORD_ID}）；"
            f"{secondary_input.name}（第 1 行；记录 ID：{RECORD_ID}）"
        ),
        "是否纳入": "",
        "排除理由": "",
    }
    _require(rows[0] == expected, f"筛选工作表字段往返核对失败：{rows[0]!r}")
    for field in (TITLE, expected["作者"], JOURNAL, ABSTRACT, expected["检索来源"]):
        escaped = '"' + field.replace('"', '""') + '"'
        _require(escaped in text, f"CSV 未正确引用或转义字段：{field!r}")


def _validate_empty_export(path: Path) -> None:
    text, rows = _read_csv(path)
    _require(rows == [], f"无匹配结果时不应包含文献记录：{rows!r}")
    _require(
        text.splitlines() == [",".join(CSV_HEADER)], "无匹配结果时应只包含工作表表头"
    )


def _validate_inputs_unchanged(originals: dict[Path, bytes]) -> None:
    for input_path, original in originals.items():
        _require(input_path.read_bytes() == original, f"导入流程修改了输入文献：{input_path.name}")


def _installed_cli(directory: Path, environment: dict[str, str]) -> Path:
    virtual_environment = directory / "venv"
    _run(
        [sys.executable, "-m", "venv", str(virtual_environment)],
        cwd=directory,
        environment=environment,
        directory=directory,
        timeout=120,
    )
    executable_directory = virtual_environment / ("Scripts" if os.name == "nt" else "bin")
    python = executable_directory / ("python.exe" if os.name == "nt" else "python")
    _run(
        [str(python), "-m", "pip", "install", "--no-cache-dir", str(ROOT)],
        cwd=directory,
        environment=environment,
        directory=directory,
        timeout=600,
    )
    cli = executable_directory / ("medgraph.exe" if os.name == "nt" else "medgraph")
    _require(cli.is_file(), "项目安装完成，但未生成 medgraph 正式命令")
    print("核验通过：临时虚拟环境已从项目安装生成 medgraph 命令。", flush=True)
    return cli


def main() -> int:
    try:
        temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
        temp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="medgraph-literature-screening-export-", dir=temp_root
        ) as temporary:
            directory = Path(temporary)
            environment = os.environ.copy()
            environment.pop("PYTHONPATH", None)
            environment.pop("PYTHONHOME", None)
            environment["TMPDIR"] = str(directory)
            environment["TMP"] = str(directory)
            environment["TEMP"] = str(directory)
            environment["PIP_NO_CACHE_DIR"] = "1"
            environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
            environment["PIP_NO_INPUT"] = "1"
            cli = _installed_cli(directory, environment)

            store = directory / "literature.sqlite3"
            primary_input = directory / 'screening-primary, "甲".nbib'
            secondary_input = directory / "screening-secondary-乙.nbib"
            primary_input.write_text(PRIMARY_NBIB, encoding="utf-8")
            secondary_input.write_text(SECONDARY_NBIB, encoding="utf-8")
            original_inputs = {
                primary_input: primary_input.read_bytes(),
                secondary_input: secondary_input.read_bytes(),
            }

            imported = _run_cli(cli, store, directory, "import-nbib", str(primary_input))
            _require("导入完成：新增 1 条" in imported, "合成 NBIB 文献未能导入")
            print("核验通过：首份合成 NBIB 已导入。", flush=True)
            duplicated = _run_cli(cli, store, directory, "import-nbib", str(secondary_input))
            _require("新增 0 条，跳过 1 条重复记录" in duplicated, "重复 PMID 未能合并")
            print("核验通过：重复 PMID 合并，两个检索来源均保留。", flush=True)

            csv_output = directory / "exports" / "screening.csv"
            _run_cli(cli, store, directory, "list", "--export-screening-csv", str(csv_output))
            _validate_export(csv_output, primary_input, secondary_input)
            print("核验通过：CSV 含中文题名、来源、双行摘要和人工填写空列。", flush=True)
            print(f"导出样例题名：{TITLE}", flush=True)
            print(f"导出样例来源：{CSV_HEADER[8]}已保留两份 NBIB 来源。", flush=True)
            print("导出样例摘要：合成摘要第一行；合成摘要第二行（换行保留）。", flush=True)

            filtered_csv = directory / "empty-filter.csv"
            _run_cli(
                cli,
                store,
                directory,
                "list",
                "--query",
                "不存在的合成筛选关键词-no-match-98000301",
                "--export-screening-csv",
                str(filtered_csv),
            )
            _validate_empty_export(filtered_csv)
            print("核验通过：筛选无匹配项时只导出表头。", flush=True)

            empty_store = directory / "empty-library.sqlite3"
            empty_csv = directory / "empty-library.csv"
            _run_cli(cli, empty_store, directory, "list", "--export-screening-csv", str(empty_csv))
            _validate_empty_export(empty_csv)
            print("核验通过：空文献库也可导出仅含表头的工作表。", flush=True)
            _validate_inputs_unchanged(original_inputs)
            print("核验通过：两份输入 NBIB 的字节内容均未改变。", flush=True)
    except (
        AssertionError,
        OSError,
        subprocess.SubprocessError,
        UnicodeError,
        csv.Error,
        ValueError,
    ) as error:
        print(f"文献筛选工作表 CSV 冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("文献筛选工作表 CSV 冒烟验证全部通过：隔离安装、正式 CLI、CSV 字段与输入未修改。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
