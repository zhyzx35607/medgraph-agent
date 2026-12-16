"""生成适合打印的个人用药摘要。"""

from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any


def _display_updated_at(value: str | None, entries: Sequence[Mapping[str, Any]]) -> str:
    timestamp = value or max((str(entry.get("updated_at", "")) for entry in entries), default="")
    if not timestamp:
        return "暂无记录"
    try:
        return (
            datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
        )
    except ValueError:
        return timestamp


def render_html(
    entries: Sequence[Mapping[str, Any]],
    patient_name: str,
    updated_at: str | None = None,
) -> str:
    """Render active, patient-entered medicines as a one-page Chinese handout."""
    def section(title: str, selected_entries: Sequence[Mapping[str, Any]]) -> str:
        if not selected_entries:
            return f'<h2>{title}</h2><p class="empty">暂无记录</p>'
        rows = "".join(
            "<tr>"
            f"<td>{html.escape(str(entry.get('medication_name') or ''))}</td>"
            f"<td>{html.escape(str(entry.get('dose') or ''))}</td>"
            f"<td>{html.escape(str(entry.get('frequency') or ''))}</td>"
            f"<td>{html.escape(str(entry.get('start_date') or '')) or '—'}</td>"
            f"<td>{html.escape(str(entry.get('end_date') or '')) or '—'}</td>"
            f"<td>{html.escape(str(entry.get('notes') or '')) or '—'}</td>"
            "</tr>"
            for entry in selected_entries
        )
        return (
            f"<h2>{title}</h2>"
            "<table><thead><tr><th>药品名称</th><th>用法</th><th>使用时间 / 频次</th>"
            "<th>开始日期</th><th>停用日期</th><th>备注</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
        )

    active_entries = [entry for entry in entries if entry.get("active", True)]
    history_entries = [entry for entry in entries if not entry.get("active", True)]
    content = section("当前用药", active_entries) + section("历史用药", history_entries)
    name = html.escape(patient_name or "未填写")
    generated_on = datetime.now().astimezone().date().isoformat()
    last_updated = html.escape(_display_updated_at(updated_at, entries))
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{name}的用药摘要</title>
  <style>
    @page {{ size: A4; margin: 16mm; }}
    body {{ color: #20262c; font: 14px/1.55 "Noto Sans CJK SC", "Microsoft YaHei", sans-serif; margin: 2rem auto; max-width: 48rem; padding: 0 1rem; }}
    h1 {{ font-size: 1.7rem; margin: 0 0 .2rem; }}
    .patient {{ color: #44515d; margin: 0 0 1rem; }}
    .notice {{ background: #f1f5f7; border-left: 3px solid #71899a; margin: 1rem 0; padding: .55rem .75rem; }}
    .updated {{ color: #59636d; font-size: .9rem; margin: 1rem 0; }}
    h2 {{ font-size: 1.15rem; margin: 1.25rem 0 .45rem; }}
    table {{ border-collapse: collapse; table-layout: fixed; width: 100%; }}
    th, td {{ border: 1px solid #b8c1c8; overflow-wrap: anywhere; padding: .55rem; text-align: left; vertical-align: top; }}
    th {{ background: #edf1f3; }}
    .empty {{ color: #59636d; padding: .5rem 0; }}
    @media print {{ body {{ margin: 0; max-width: none; padding: 0; }} tr {{ break-inside: avoid; }} }}
  </style>
</head>
<body>
  <h1>个人用药摘要</h1>
  <p class="patient">姓名：{name}</p>
  <p class="notice">以下为用户自行录入的信息，供就诊时核对。</p>
  {content}
  <p class="updated">清单生成日期：{generated_on}　信息更新时间：{last_updated}</p>
</body>
</html>
"""
