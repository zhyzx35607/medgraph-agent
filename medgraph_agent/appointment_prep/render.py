"""生成适合屏幕预览和打印的就诊准备清单。"""

from __future__ import annotations

from html import escape
from typing import Any


def _escaped_text(value: Any) -> str:
    text = escape(str(value or ""))
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


def _concise_summary(value: Any, limit: int = 240) -> str:
    summary = str(value or "")
    if len(summary) > limit:
        summary = summary[:limit].rstrip() + "…"
    return summary


def render_html(question_list: dict[str, Any], patient_name: str) -> str:
    questions = question_list["questions"]
    list_topic = question_list.get("topic") or ""
    title = list_topic or "就诊准备清单"
    if question_list.get("visit_date"):
        title = f"{question_list['visit_date']} · {title}" if list_topic else question_list["visit_date"]

    grouped: dict[str, list[dict[str, Any]]] = {}
    for question in questions:
        topic = str(question.get("topic") or list_topic or "未分类").strip()
        grouped.setdefault(topic or "未分类", []).append(question)

    entries = []
    index = 0
    for topic in sorted(grouped, key=lambda value: (value.lower(), value)):
        entries.append(f'<h2 class="topic">{escape(topic)}</h2>')
        for question in grouped[topic]:
            if not isinstance(question.get("text"), str):
                continue
            text = question["text"]
            if not text.strip():
                continue
            index += 1
            answer = str(question.get("answer") or "")
            source = question.get("source")
            source_html = ""
            if source:
                source_html = (
                    '<div class="source"><strong>关联原始记录</strong>'
                    f"<p>{escape(source['label'])}</p>"
                    f"<p>{escape(source['summary'])}</p>"
                    f'<p><a href="{escape(source["url"], quote=True)}">打开来源原文</a></p></div>'
                )
            answer_html = ""
            if answer.strip():
                answer_html = (
                    '<div class="answer"><strong>本人记录的医生答复</strong>'
                    f"<p>{_escaped_text(answer)}</p>"
                    "<small>由本人记录，尚未核实为正式医嘱。</small></div>"
                )
            follow_up_html = ""
            follow_up = question.get("follow_up")
            if "resolved" in question or isinstance(follow_up, dict):
                resolved = question.get("resolved", False) is True
                follow_up_html = (
                    '<div class="follow-up"><strong>复诊处理状态：</strong>'
                    f'{"已解决" if resolved else "继续跟进"}'
                )
                if isinstance(follow_up, dict):
                    prior_visit_date = str(follow_up.get("visit_date") or "").strip()
                    prior_answer = _concise_summary(follow_up.get("answer"))
                    prior_answer_date = str(follow_up.get("answer_date") or "").strip()
                    if prior_visit_date:
                        follow_up_html += (
                            "<p><strong>上次就诊日期：</strong>"
                            f"{_escaped_text(prior_visit_date)}</p>"
                        )
                    if prior_answer.strip():
                        answer_date_html = (
                            f"（记录于 {_escaped_text(prior_answer_date)}）"
                            if prior_answer_date
                            else ""
                        )
                        follow_up_html += (
                            "<p><strong>本人答复摘要</strong>"
                            f"{answer_date_html}：{_escaped_text(prior_answer)}</p>"
                        )
                follow_up_html += "</div>"
            important_html = (
                ' <strong class="important">重要</strong>' if question.get("important", False) else ""
            )
            communicated_status = "已沟通" if question.get("communicated", False) else "待沟通"
            carried_status = "已携带" if question.get("carried", False) else "待携带"
            entries.append(
                f'<article><div class="question"><b>{index}.</b> '
                f"{escape(text)}{important_html}</div>"
                f'<div class="statuses"><span class="status">咨询状态：{communicated_status}</span>'
                f'<span class="status">携带状态：{carried_status}</span></div>'
                f"{source_html}{answer_html}{follow_up_html}</article>"
            )

    questions_html = "".join(entries) or "<p>尚未添加问题。</p>"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} - 就诊准备清单</title>
<style>
body{{font-family:"Noto Sans CJK SC","Microsoft YaHei",sans-serif;color:#172033;max-width:780px;margin:36px auto;padding:0 24px;line-height:1.65}}
h1{{font-size:25px;margin-bottom:4px}}h2.topic{{font-size:18px;margin:20px 0 0;padding:6px 0;border-bottom:1px solid #9aa9bc;break-after:avoid}}.patient,.notice{{color:#526176}}article{{break-inside:avoid;border-top:1px solid #ccd5e1;padding:14px 0}}.question{{font-size:17px;font-weight:600}}.important{{color:#9a3412;border:1px solid #fdba74;border-radius:4px;padding:1px 5px;font-size:12px}}.statuses{{display:flex;gap:14px;margin:5px 0 0 25px}}.status{{color:#166534;font-size:12px}}.source,.answer{{margin:10px 0 0 25px;padding:8px 12px;background:#f4f7fb;border-left:3px solid #8aa0bc}}.source p,.answer p{{margin:4px 0;white-space:pre-wrap}}.source a{{color:#075cab;overflow-wrap:anywhere}}.answer{{border-left-color:#6b8e77}}small{{color:#526176}}.print{{position:fixed;right:20px;top:20px}}@media print{{body{{margin:0 auto;padding:0 10mm;font-size:11pt}}.print{{display:none}}a{{color:inherit;text-decoration:none}}}}
.follow-up{{margin:10px 0 0 25px;padding:8px 12px;background:#fbf8f1;border-left:3px solid #b08952}}.follow-up p{{margin:4px 0;white-space:pre-wrap}}
</style></head><body><button class="print" onclick="window.print()">打印</button>
<h1>就诊准备清单</h1><p class="patient">{escape(patient_name)} · {escape(title)}</p>
<p class="notice">问题和答复均为本人整理。答复仅作个人记录，请与医生核对，不作为新增医嘱。</p>
{questions_html}<footer><small>打印时间由浏览器记录。请携带原始记录供医生核对。</small></footer></body></html>"""
