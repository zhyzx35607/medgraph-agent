#!/usr/bin/env python3
"""Smoke-test filtered evidence retrieval and selected-result RIS export."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
QUERY = "脱敏示例：右眼突发剧痛、虹视、角膜水肿与瞳孔散大固定。"
FILTERS = ("--year-from", "2024", "--year-to", "2024", "--study-type", "guideline")
FILTERED_IDS = ["GL-2024-AACG", "GL-2024-POAG", "GL-2024-RRD", "GL-2024-DR"]
SELECTED_IDS = ("GL-2024-AACG", "GL-2024-POAG")
UNSELECTED_IDS = ("GL-2024-RRD", "GL-2024-DR")
TITLES = {
    "GL-2024-AACG": "原发性闭角型青光眼急症识别与房角管理临床实践指南要点",
    "GL-2024-POAG": "原发性开角型青光眼早期视盘与视野结构功能联合评估指南",
    "GL-2024-RRD": "玻璃体后脱离、视网膜裂孔与孔源性视网膜脱离诊疗指南",
    "GL-2024-DR": "糖尿病视网膜病变分级筛查与全视网膜光凝/抗VEGF临床指南",
}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(command: str, *arguments: str) -> str:
    environment = os.environ.copy()
    python_paths = [str(ROOT), str(ROOT / "src")]
    if environment.get("PYTHONPATH"):
        python_paths.append(environment["PYTHONPATH"])
    environment["PYTHONPATH"] = os.pathsep.join(python_paths)
    environment["PYTHONHASHSEED"] = "0"
    result = subprocess.run(
        [sys.executable, "-m", "medgraph_agent.cli", command, *arguments],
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
        f"{command} 退出码为 {result.returncode}："
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    return result.stdout


def _read_ris(text: str) -> list[dict[str, list[str]]]:
    """Read RIS records without importing the application's RIS serializer."""
    records: list[dict[str, list[str]]] = []
    record: dict[str, list[str]] | None = None
    last_tag: str | None = None

    for line_number, line in enumerate(text.splitlines(), 1):
        if line_number == 1:
            line = line.removeprefix("\ufeff")
        if not line.strip():
            continue
        if line.startswith("      "):
            _require(record is not None and last_tag is not None,
                     f"RIS 第 {line_number} 行出现无字段承接的续行")
            record[last_tag][-1] += " " + line.strip()
            continue

        match = re.fullmatch(r"([A-Z0-9]{2})  -(?: ?)(.*)", line)
        _require(match is not None, f"RIS 第 {line_number} 行格式错误：{line!r}")
        tag, value = match.groups()
        if tag == "ER":
            _require(record is not None, f"RIS 第 {line_number} 行有多余记录结束标记")
            _require(not value.strip(), f"RIS 第 {line_number} 行结束标记带有值")
            _require("TY" in record, f"RIS 第 {line_number} 行结束了缺少 TY 的记录")
            records.append(record)
            record = None
            last_tag = None
            continue

        if record is None:
            record = {}
        record.setdefault(tag, []).append(value)
        last_tag = tag

    _require(record is None, "RIS 最后一条记录缺少 ER 结束标记")
    return records


def _record_title(record: dict[str, list[str]]) -> str:
    titles = record.get("TI") or record.get("T1") or []
    _require(len(titles) == 1, f"RIS 记录应有一个题名字段，实际为 {titles}")
    return titles[0]


def _assert_source_url_round_trip() -> None:
    from medgraph_agent.evidence_ris import render_selected_evidence_ris
    from medgraph_agent.schemas import EvidenceCard, Stage4EvidenceResult

    source_url = "https://guidelines.example/GL-SMOKE-001?edition=2024&source=public"
    card = EvidenceCard(
        guideline_id="GL-SMOKE-001",
        title="合成来源链接验证指南",
        source="示例专业学会指南",
        source_url=source_url,
        year=2024,
        evidence_level="Level I",
        grade="High (A)",
        bm25_score=1.0,
        entity_boost=0.0,
        total_score=1.0,
        matched_diseases=[],
        matched_phenotypes=[],
        key_points="合成来源链接往返验证。",
        differential_pearls="",
    )
    records = _read_ris(render_selected_evidence_ris(Stage4EvidenceResult(evidence_cards=[card])))
    _require(len(records) == 1, f"带来源链接的 RIS 记录数错误：{len(records)}")
    _require(
        records[0].get("UR") == [source_url],
        f"RIS 未保留来源 URL：{records[0].get('UR')}",
    )
    _require("DO" not in records[0], "RIS 合成样例错误地生成了 DOI 字段")


def main() -> int:
    try:
        filtered_search = _run_cli("evidence-brief", "--query", QUERY, *FILTERS)
        filtered_ids = re.findall(r"^- 证据标识：(.+)$", filtered_search, flags=re.MULTILINE)
        _require(filtered_ids == FILTERED_IDS,
                 f"年份与研究类型筛选结果不符：{filtered_ids}，预期 {FILTERED_IDS}")
        _require(QUERY in filtered_search, "筛选后的检索摘要缺少脱敏查询")

        with tempfile.TemporaryDirectory(prefix="medgraph-selected-evidence-ris-") as temporary:
            output = Path(temporary) / "selected-evidence.ris"
            notice = _run_cli(
                "evidence-ris",
                "--query",
                QUERY,
                *(argument for evidence_id in SELECTED_IDS for argument in ("--select", evidence_id)),
                *FILTERS,
                "--output",
                str(output),
            )
            _require(output.is_file(), "RIS 导出命令未生成输出文件")
            _require(output.stat().st_size > 0, "RIS 文件为空")
            exported = output.read_text(encoding="utf-8")
            _require("已导出" in notice, "RIS 导出命令缺少成功提示")
            _require("\ufffd" not in exported, "RIS 文件包含 Unicode 替换字符")

        records = _read_ris(exported)
        _require(len(records) == len(SELECTED_IDS),
                 f"RIS 记录数为 {len(records)}，预期 {len(SELECTED_IDS)}")
        titles = [_record_title(record) for record in records]
        selected_titles = {TITLES[evidence_id] for evidence_id in SELECTED_IDS}
        unselected_titles = {TITLES[evidence_id] for evidence_id in UNSELECTED_IDS}
        _require(set(titles) == selected_titles,
                 f"RIS 题名与选择的证据不符：{titles}，预期 {sorted(selected_titles)}")
        _require(not (set(titles) & unselected_titles),
                 f"RIS 导出了未选择的证据：{set(titles) & unselected_titles}")

        for record in records:
            years = record.get("PY", [])
            _require(years == ["2024"], f"RIS 年份字段错误：{years}")
            _require(
                not record.get("UR"),
                f"无来源链接的目录样例被生成了 UR 字段：{record.get('UR')}",
            )
            _require(not any(value.strip() for value in record.get("DO", [])),
                     "来源没有 DOI 的证据被导出了 DOI 字段")
        for title in selected_titles:
            _require(title in exported, f"RIS 原文未保留中文题名：{title}")
        _assert_source_url_round_trip()
    except (
        AssertionError,
        ImportError,
        OSError,
        subprocess.SubprocessError,
        TypeError,
        UnicodeError,
        ValueError,
    ) as error:
        print(f"MedGraph 所选循证 RIS 冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print(
        "MedGraph 所选循证 RIS 冒烟验证通过：真实检索筛选、所选记录、RIS 数量、"
        "缺失来源 URL 与 DOI 时省略字段、合成 URL 往返保真及中文编码。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
