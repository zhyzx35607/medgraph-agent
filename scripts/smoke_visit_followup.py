#!/usr/bin/env python3
"""Run the real-Chromium visit follow-up smoke flow."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    node = shutil.which("node")
    if not node:
        raise SystemExit("运行就诊追问浏览器烟测需要 Node.js。")
    return subprocess.run(
        [node, str(ROOT / "scripts" / "smoke_visit_followup_browser.mjs")],
        cwd=ROOT,
        check=False,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
