#!/usr/bin/env python3
"""Exercise the visit follow-up checklist through the real application UI."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BROWSER_SMOKE = ROOT / "scripts" / "smoke_visit_followup_browser.mjs"


def run_browser_smoke(simulate_failure: bool = False) -> subprocess.CompletedProcess[str]:
    node = shutil.which("node")
    if not node:
        raise SystemExit("复诊准备真实浏览器烟测需要 Node.js 22 或更高版本。")
    environment = os.environ.copy()
    environment["PYTHON"] = sys.executable
    command = [node, str(BROWSER_SMOKE)]
    if simulate_failure:
        command.append("--simulate-failure")
    return subprocess.run(command, cwd=ROOT, env=environment, check=False, text=True, capture_output=True)


def verify_failure_diagnostics() -> int:
    artifact_root = Path(
        os.environ.get("MEDGRAPH_SMOKE_ARTIFACT_ROOT")
        or tempfile.mkdtemp(prefix="visit-checklist-recovery-artifacts-")
    ) / "diagnostic-self-test"
    artifact_root.mkdir(parents=True, exist_ok=True)
    previous_root = os.environ.get("MEDGRAPH_SMOKE_ARTIFACT_ROOT")
    os.environ["MEDGRAPH_SMOKE_ARTIFACT_ROOT"] = str(artifact_root)
    try:
        result = run_browser_smoke(simulate_failure=True)
    finally:
        if previous_root is None:
            os.environ.pop("MEDGRAPH_SMOKE_ARTIFACT_ROOT", None)
        else:
            os.environ["MEDGRAPH_SMOKE_ARTIFACT_ROOT"] = previous_root

    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    if result.returncode != 1:
        raise AssertionError(f"受控故障应以状态 1 退出，实际为 {result.returncode}。")
    diagnostics_line = next(
        (line for line in result.stderr.splitlines() if line.startswith("失败诊断：")),
        None,
    )
    if diagnostics_line is None:
        raise AssertionError("受控失败未报告 diagnostics.json 路径。")

    diagnostics_path = Path(diagnostics_line.removeprefix("失败诊断："))
    diagnostics = json.loads(diagnostics_path.read_text(encoding="utf-8"))
    page = next((item for item in diagnostics["pages"] if item.get("screenshot")), None)
    if page is None or page.get("screenshotRedaction") != "页面文字、图片、画布和 SVG 已隐藏":
        raise AssertionError("失败诊断未保存脱敏浏览器截图。")
    screenshot = Path(page["screenshot"])
    if not screenshot.is_file() or screenshot.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError("失败诊断截图不存在或不是有效 PNG。")

    errors = json.loads((diagnostics_path.parent / "browser-errors.json").read_text(encoding="utf-8"))
    if not any(
        "VISIT_CHECKLIST_DIAGNOSTIC_MARKER" in item
        and "Bearer [REDACTED]" in item
        and "[EMAIL]" in item
        and "[烟测内容已脱敏]" in item
        and "token=[REDACTED]" in item
        for item in errors
    ):
        raise AssertionError("浏览器错误未采集或未脱敏。")

    service_log = (diagnostics_path.parent / "service.log").read_text(encoding="utf-8")
    if "Uvicorn running on" not in service_log:
        raise AssertionError("失败诊断未保存工作台服务启动日志。")
    for artifact in (diagnostics_path, diagnostics_path.parent / "browser-errors.json", diagnostics_path.parent / "service.log"):
        contents = artifact.read_text(encoding="utf-8")
        if "smoke-diagnostic-placeholder" in contents or "synthetic@example.invalid" in contents:
            raise AssertionError(f"诊断文本包含未脱敏的自检数据：{artifact.name}")

    print(f"失败诊断自检通过：已保存脱敏截图、浏览器错误与工作台服务日志（{diagnostics_path.parent}）。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify-failure-diagnostics",
        action="store_true",
        help="触发一次受控浏览器失败，并验证脱敏截图、错误与服务日志。",
    )
    arguments = parser.parse_args()
    if arguments.verify_failure_diagnostics:
        return verify_failure_diagnostics()

    result = run_browser_smoke()
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
