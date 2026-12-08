"""CSV and print-friendly exports for user-entered medication lists."""

from __future__ import annotations

import csv
import html
from collections.abc import Iterable
from io import StringIO

from medgraph_agent.medication_lists.core import MedicationListRecord


def render_csv(records: Iterable[MedicationListRecord]) -> str:
    rows = list(records)
    last_updated = max((record.updated_at for record in rows), default="暂无记录")
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("清单来源", "由用户记录"))
    writer.writerow(("最后更新时间", last_updated))
    writer.writerow(("核对提示", "请与医生核对"))
    writer.writerow(())
    writer.writerow(("药名", "单次用量", "频次", "开始日期", "备注", "状态", "停用时间", "记录更新时间"))
    for record in rows:
        writer.writerow(
            (
                record.medication_name,
                record.single_dose,
                record.frequency,
                record.start_date,
                record.notes,
                "已停用" if record.discontinued_at else "当前使用",
                record.discontinued_at,
                record.updated_at,
            )
        )
    return output.getvalue()


def render_print_html(
    patient_name: str,
    records: Iterable[MedicationListRecord],
    last_updated: str,
) -> str:
    rows = list(records)
    current = [record for record in rows if not record.discontinued_at]
    discontinued = [record for record in rows if record.discontinued_at]

    def render_group(title: str, items: list[MedicationListRecord]) -> str:
        if not items:
            return f"<section><h2>{html.escape(title)}</h2><p>暂无记录</p></section>"
        cards = []
        for record in items:
            stop = f"<div><dt>停用时间</dt><dd>{html.escape(record.discontinued_at)}</dd></div>" if record.discontinued_at else ""
            cards.append(
                "<article class=\"record\">"
                f"<h3>{html.escape(record.medication_name)}</h3>"
                "<dl>"
                f"<div><dt>单次用量</dt><dd>{html.escape(record.single_dose)}</dd></div>"
                f"<div><dt>频次</dt><dd>{html.escape(record.frequency)}</dd></div>"
                f"<div><dt>开始日期</dt><dd>{html.escape(record.start_date or '未填写')}</dd></div>"
                f"{stop}"
                f"<div><dt>备注</dt><dd>{html.escape(record.notes or '无')}</dd></div>"
                f"</dl><p class=\"updated\">记录更新时间：{html.escape(record.updated_at)}</p>"
                "</article>"
            )
        return f"<section><h2>{html.escape(title)}</h2>{''.join(cards)}</section>"

    title = html.escape(patient_name)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}的当前用药清单</title>
  <style>
    body {{ color: #17212b; font: 15px/1.55 Arial, sans-serif; margin: 2rem auto; max-width: 52rem; padding: 0 1.25rem; }}
    h1 {{ font-size: 1.6rem; margin-bottom: .3rem; }}
    h2 {{ border-bottom: 1px solid #b7c2cc; font-size: 1.2rem; margin-top: 1.7rem; padding-bottom: .3rem; }}
    .notice, .updated {{ color: #48596a; }}
    .record {{ border: 1px solid #cbd5df; border-radius: 6px; break-inside: avoid; margin: .8rem 0; padding: .7rem 1rem; }}
    .record h3 {{ margin: 0 0 .4rem; }}
    dl {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .45rem 1rem; margin: 0; }}
    dl div {{ min-width: 0; }}
    dt {{ color: #48596a; font-size: .85rem; }}
    dd {{ margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }}
    .updated {{ font-size: .8rem; margin-bottom: 0; }}
    .print-button {{ margin: 1rem 0; padding: .5rem .9rem; }}
    @media print {{ body {{ margin: 0; max-width: none; padding: 0; }} .print-button {{ display: none; }} }}
  </style>
</head>
<body>
  <button class="print-button" type="button" onclick="window.print()">打印清单</button>
  <h1>{title}的当前用药清单</h1>
  <p class="notice">由用户记录。最后更新时间：{html.escape(last_updated or '暂无记录')}。请与医生核对。</p>
  {render_group('当前使用', current)}
  {render_group('已停用', discontinued)}
  <script>window.addEventListener("load", () => window.print());</script>
</body>
</html>
"""
