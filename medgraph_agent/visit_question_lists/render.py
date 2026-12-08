"""离线可读的中文就诊提问单 HTML。"""

from __future__ import annotations

from html import escape
from typing import Any


def render_html(question_list: dict[str, Any], patient_name: str) -> str:
    questions = question_list["questions"]
    title = question_list["topic"] or "就诊提问单"
    if question_list["visit_date"]:
        title = f"{question_list['visit_date']} · {title}" if question_list["topic"] else question_list["visit_date"]
    entries = []
    for index, question in enumerate(questions, start=1):
        source = question.get("source")
        source_html = ""
        if source:
            source_html = (
                "<div class=\"source\"><strong>关联原始记录</strong>"
                f"<p>{escape(source['label'])}</p>"
                f"<p>{escape(source['summary'])}</p>"
                f"<p><a href=\"{escape(source['url'], quote=True)}\">打开来源原文</a></p></div>"
            )
        answer_html = ""
        if question["answer"].strip():
            answer_html = (
                "<div class=\"answer\"><strong>本人记录的医生答复</strong>"
                f"<p>{escape(question['answer']).replace(chr(10), '<br>')}</p>"
                "<small>由本人记录，尚未核实为正式医嘱。</small></div>"
            )
        important_html = (
            ' <strong class="important">重要</strong>' if question["important"] else ""
        )
        status_html = (
            ' <span class="status">已沟通</span>'
            if question["communicated"]
            else ' <span class="status pending">待沟通</span>'
        )
        entries.append(
            f"<article><div class=\"question\"><b>{index}.</b> "
            f"{escape(question['text'])}"
            f"{important_html}{status_html}"
            f"</div>{source_html}{answer_html}</article>"
        )
    questions_html = "".join(entries) or "<p>尚未添加问题。</p>"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} - 就诊提问单</title>
<style>
body{{font-family:"Noto Sans CJK SC","Microsoft YaHei",sans-serif;color:#172033;max-width:780px;margin:36px auto;padding:0 24px;line-height:1.65}}
h1{{font-size:25px;margin-bottom:4px}}.patient,.notice{{color:#526176}}article{{break-inside:avoid;border-top:1px solid #ccd5e1;padding:14px 0}}.question{{font-size:17px;font-weight:600}}.important{{color:#9a3412;border:1px solid #fdba74;border-radius:4px;padding:1px 5px;font-size:12px}}.status{{color:#166534;font-size:12px}}.pending{{color:#64748b}}.source,.answer{{margin:10px 0 0 25px;padding:8px 12px;background:#f4f7fb;border-left:3px solid #8aa0bc}}.source p,.answer p{{margin:4px 0;white-space:pre-wrap}}.source a{{color:#075cab;overflow-wrap:anywhere}}.answer{{border-left-color:#6b8e77}}small{{color:#526176}}.print{{position:fixed;right:20px;top:20px}}@media print{{body{{margin:0 auto;padding:0 10mm;font-size:11pt}}.print{{display:none}}a{{color:inherit;text-decoration:none}}}}
</style></head><body><button class="print" onclick="window.print()">打印</button>
<h1>就诊提问单</h1><p class="patient">{escape(patient_name)} · {escape(title)}</p>
<p class="notice">问题和答复均为本人整理。答复仅作个人记录，请与医生核对，不作为新增医嘱。</p>
{questions_html}<footer><small>打印时间由浏览器记录。请携带原始记录供医生核对。</small></footer></body></html>"""
