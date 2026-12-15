"""Tests for the selected Stage 4 evidence RIS CLI workflow."""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from medgraph_agent import cli


class _Pipeline:
    def __init__(self, evidence_cards: list[SimpleNamespace]) -> None:
        self.evidence_cards = evidence_cards
        self.request = None

    def run_sync(self, request):
        self.request = request
        return SimpleNamespace(stage4_evidence=SimpleNamespace(evidence_cards=self.evidence_cards))


def _install_pipeline(monkeypatch: pytest.MonkeyPatch, evidence_cards: list[SimpleNamespace]) -> _Pipeline:
    pipeline = _Pipeline(evidence_cards)
    monkeypatch.setattr(cli, "MedGraphPipeline", lambda: pipeline)
    return pipeline


def _install_renderer(monkeypatch: pytest.MonkeyPatch, output: str = "TY  - JOUR\nER  -\n") -> list[tuple]:
    calls: list[tuple] = []
    module = ModuleType("medgraph_agent.evidence_ris")

    def render(source, *, selected_ids):
        calls.append((source, selected_ids))
        return output

    module.render_selected_evidence_ris = render
    monkeypatch.setitem(sys.modules, "medgraph_agent.evidence_ris", module)
    return calls


def test_evidence_ris_cli_exports_selected_cards_and_passes_search_filters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    cards = [SimpleNamespace(guideline_id="GL-2024-AACG"), SimpleNamespace(guideline_id="GL-2024-POAG")]
    pipeline = _install_pipeline(monkeypatch, cards)
    renderer_calls = _install_renderer(monkeypatch)
    output = tmp_path / "nested" / "selected.ris"

    exit_code = cli.main(
        [
            "evidence-ris",
            "--query",
            "急性闭角型青光眼",
            "--select",
            "GL-2024-POAG",
            "--select",
            "GL-2024-AACG",
            "--year-from",
            "2020",
            "--year-to",
            "2025",
            "--study-type",
            "指南",
            "--output",
            str(output),
        ]
    )

    assert exit_code == 0
    assert pipeline.request.clinical_text == "急性闭角型青光眼"
    assert pipeline.request.year_from == 2020
    assert pipeline.request.year_to == 2025
    assert pipeline.request.study_types == ["指南"]
    assert renderer_calls[0][0].evidence_cards == cards
    assert renderer_calls[0][1] == ["GL-2024-POAG", "GL-2024-AACG"]
    assert output.read_text(encoding="utf-8") == "TY  - JOUR\nER  -\n"
    assert "已导出选定循证指南 RIS" in capsys.readouterr().out


def test_evidence_ris_cli_requires_a_nonempty_selection(capsys: pytest.CaptureFixture[str]):
    exit_code = cli.main(["evidence-ris", "--query", "检查", "--output", "out.ris"])

    assert exit_code == 2
    assert "请至少通过 --select 指定一个非空证据 ID" in capsys.readouterr().err


def test_evidence_ris_cli_rejects_blank_selection_id(capsys: pytest.CaptureFixture[str]):
    exit_code = cli.main(
        ["evidence-ris", "--query", "检查", "--select", "  ", "--output", "out.ris"]
    )

    assert exit_code == 2
    assert "请至少通过 --select 指定一个非空证据 ID" in capsys.readouterr().err


def test_evidence_ris_cli_reports_no_search_results(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    _install_pipeline(monkeypatch, [])

    exit_code = cli.main(
        ["evidence-ris", "--query", "没有匹配项", "--select", "GL-MISSING", "--output", "out.ris"]
    )

    assert exit_code == 2
    assert "检索未找到符合筛选条件的指南证据" in capsys.readouterr().err


def test_evidence_ris_cli_reports_unknown_selected_id(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    _install_pipeline(monkeypatch, [SimpleNamespace(guideline_id="GL-2024-AACG")])

    exit_code = cli.main(
        ["evidence-ris", "--query", "急性闭角型青光眼", "--select", "GL-MISSING", "--output", "out.ris"]
    )

    assert exit_code == 2
    assert "找不到所选证据 ID：GL-MISSING" in capsys.readouterr().err


def test_evidence_ris_help_contains_copyable_chinese_example(capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["evidence-ris", "--help"])

    assert exc_info.value.code == 0
    help_text = capsys.readouterr().out
    assert "示例（导出两条选定指南）" in help_text
    assert "--select GL-2024-AACG --select GL-2024-POAG" in help_text
