#!/usr/bin/env python3
"""Smoke-test Markdown evidence briefs with anonymized deterministic examples."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from medgraph_agent.evidence_brief import render_evidence_brief
from medgraph_agent.schemas import EvidenceCard, Stage4EvidenceResult

ROOT = Path(__file__).resolve().parents[1]
QUERY = "脱敏示例：右眼突发剧痛、虹视、角膜水肿与瞳孔散大固定。"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _run_cli(output: Path) -> str:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "medgraph_agent.cli",
            "evidence-brief",
            "--query",
            QUERY,
            "--output",
            str(output),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    _require(
        result.returncode == 0,
        f"证据摘要 CLI 退出码为 {result.returncode}："
        f"{result.stderr.strip() or result.stdout.strip() or '无诊断信息'}",
    )
    _require(output.is_file(), "证据摘要 CLI 未创建 Markdown 文件")
    return output.read_text(encoding="utf-8")


def _missing_source_brief() -> str:
    card = EvidenceCard(
        guideline_id="GL-SYNTHETIC-MISSING-SOURCE",
        title="脱敏示例：来源缺失指南",
        source="",
        year=2026,
        evidence_level="Level IV",
        grade="Low (D)",
        bm25_score=0.0,
        entity_boost=0.0,
        total_score=0.0,
        key_points="脱敏示例结果要点。",
        differential_pearls="脱敏示例鉴别提示。",
    )
    return render_evidence_brief(
        Stage4EvidenceResult(evidence_cards=[card]),
        query="脱敏示例：来源缺失检索问题。",
    )


def main() -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="evidence-brief-smoke-") as temporary:
            directory = Path(temporary)
            cli_output = directory / "cli-evidence-brief.md"
            markdown = _run_cli(cli_output)
            for marker in (
                "## 检索问题",
                QUERY,
                "证据标识：GL-2024-AACG",
                "关键要点：",
                "AAO Preferred Practice Pattern",
            ):
                _require(marker in markdown, f"CLI 摘要缺少内容：{marker}")

            empty_output = directory / "empty-evidence-brief.md"
            empty_markdown = render_evidence_brief(
                Stage4EvidenceResult(), query="脱敏示例：没有匹配指南的检索问题。"
            )
            empty_output.write_text(empty_markdown, encoding="utf-8")
            _require(empty_output.is_file(), "无结果摘要文件未创建")
            _require("未检索到可核对的指南证据" in empty_markdown, "无结果摘要缺少适当提示")

            missing_output = directory / "missing-source-evidence-brief.md"
            missing_markdown = _missing_source_brief()
            missing_output.write_text(missing_markdown, encoding="utf-8")
            _require(missing_output.is_file(), "缺少来源摘要文件未创建")
            _require("来源信息缺失" in missing_markdown, "缺少来源摘要缺少适当提示")
    except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError) as error:
        print(f"证据摘要冒烟验证失败：{error}", file=sys.stderr)
        return 1

    print("证据摘要冒烟验证通过：检索问题、结果要点、来源及边界提示均已核对。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
