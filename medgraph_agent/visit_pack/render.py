"""Render a selected personal visit pack as a printable Chinese HTML page."""

from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import Any
from urllib.parse import urlparse


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _html(value: Any) -> str:
    return escape(_text(value)).replace("\n", "<br>")


def _safe_detail_url(value: Any) -> str:
    """Only expose local application links supplied by the route layer."""
    url = _text(value)
    parsed = urlparse(url)
    if parsed.scheme or parsed.netloc or not url.startswith("/") or url.startswith("//"):
        return ""
    return escape(url, quote=True)


def _detail_link(value: Any, label: str = "查看原始记录") -> str:
    url = _safe_detail_url(value)
    return f'<a class="detail-link" href="{url}">{escape(label)}</a>' if url else ""


def _item_controls() -> str:
    return '<label class="include-control"><input type="checkbox" checked><span>纳入资料</span></label>'


def _render_visit(item: Mapping[str, Any]) -> str:
    title = _text(item.get("title")) or "未命名记录"
    kind = {"visit": "就诊", "exam": "检查", "treatment": "治疗"}.get(
        _text(item.get("kind")), _text(item.get("kind")) or "记录"
    )
    details = [
        ("机构", item.get("institution")),
        ("科室", item.get("department")),
        ("记录摘要", item.get("summary")),
        ("个人备注", item.get("notes")),
    ]
    body = "".join(
        f'<p><strong>{escape(label)}：</strong>{_html(value)}</p>'
        for label, value in details
        if _text(value)
    )
    return (
        f'<article class="pack-item"><div class="item-actions">{_item_controls()} '
        f'{_detail_link(item.get("detail_url"))}</div>'
        f'<h3>{_html(item.get("date") or "日期未记录")} · {escape(kind)} · {_html(title)}</h3>'
        f'<div class="item-body">{body or "<p>此记录未填写补充内容。</p>"}</div></article>'
    )


def _render_medication(item: Mapping[str, Any]) -> str:
    title = _text(item.get("medication_name")) or "未命名用药"
    details = [
        ("剂量", item.get("dose")),
        ("频次", item.get("frequency")),
        ("开始日期", item.get("start_date")),
        ("结束日期", item.get("end_date")),
        ("个人备注", item.get("notes")),
    ]
    body = "".join(
        f'<p><strong>{escape(label)}：</strong>{_html(value)}</p>'
        for label, value in details
        if _text(value)
    )
    return (
        f'<article class="pack-item"><div class="item-actions">{_item_controls()} '
        f'{_detail_link(item.get("detail_url"))}</div>'
        f'<h3>{_html(title)}</h3><div class="item-body">{body or "<p>未记录剂量、频次或备注。</p>"}</div></article>'
    )


def _render_question(item: Mapping[str, Any]) -> str:
    title = _text(item.get("text")) or "未命名问题"
    topic = _text(item.get("topic"))
    meta = " · ".join(part for part in (_text(item.get("visit_date")), topic) if part)
    meta_html = f'<p class="item-meta">{_html(meta)}</p>' if meta else ""
    answer = _text(item.get("answer"))
    body = f'<p><strong>本人记录的答复：</strong>{_html(answer)}</p>' if answer else ""
    important = '<span class="badge">重点</span>' if item.get("important") else ""
    return (
        f'<article class="pack-item"><div class="item-actions">{_item_controls()} '
        f'{_detail_link(item.get("detail_url"), "查看问题清单")}</div>'
        f'<h3>{_html(title)} {important}</h3>'
        f'{meta_html}'
        f'<div class="item-body">{body}</div></article>'
    )


def _section(title: str, items: Any, render_item: Any, empty_text: str) -> str:
    cards = [render_item(item) for item in items if isinstance(item, Mapping)]
    body = "".join(cards) if cards else f'<p class="empty">{escape(empty_text)}</p>'
    return (
        f'<section class="pack-section"><h2>{escape(title)} <span class="section-count">{len(cards)}</span></h2>'
        f'<div class="items">{body}</div></section>'
    )


def render_visit_pack_html(pack: Mapping[str, Any]) -> str:
    """Render a core visit-pack mapping; all record text is escaped as user data."""
    patient_name = _text(pack.get("patient_name")) or "患者"
    generated_on = _text(pack.get("generated_on")) or "日期未记录"
    start_date = _text(pack.get("start_date"))
    end_date = _text(pack.get("end_date"))
    date_range = "至".join(value for value in (start_date, end_date) if value) or "全部日期"
    visits = pack.get("visits", [])
    medications = pack.get("medications", [])
    questions = pack.get("questions", [])
    if not isinstance(visits, list):
        visits = []
    if not isinstance(medications, list):
        medications = []
    if not isinstance(questions, list):
        questions = []
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{escape(patient_name)}的就诊资料</title><style>'
        "*{box-sizing:border-box}body{font-family:Arial,'Noto Sans CJK SC',sans-serif;color:#202a35;max-width:900px;margin:28px auto;padding:0 22px;line-height:1.55}"
        "h1{font-size:26px;margin:0 0 4px}.subtitle,.meta,.item-meta{color:#596879}.toolbar{display:flex;gap:8px;align-items:center;margin:18px 0}.toolbar button{font:inherit;padding:8px 14px;border:1px solid #8b9bad;border-radius:6px;background:#f4f7fa;color:#202a35;cursor:pointer}.toolbar .hint{font-size:13px;color:#596879}.pack-section{margin:22px 0 0}.pack-section h2{font-size:18px;border-bottom:2px solid #d5e1ea;padding-bottom:7px;margin-bottom:10px}.section-count{font-size:12px;color:#596879;font-weight:normal}.items{display:grid;gap:10px}.pack-item{border:1px solid #d5dde6;border-radius:8px;padding:12px 14px;break-inside:avoid}.pack-item h3{font-size:15px;margin:8px 0 5px}.item-body p{margin:4px 0;white-space:pre-wrap}.item-actions{display:flex;justify-content:space-between;align-items:center;font-size:12px}.include-control{display:flex;gap:6px;align-items:center;color:#596879}.include-control input{margin:0}.detail-link{color:#225c91}.empty{color:#778493;font-size:14px}.badge{display:inline-block;border-radius:10px;background:#fff2d8;color:#815c12;padding:1px 7px;font-size:11px;vertical-align:middle}"
        ".pack-item.excluded{display:none}.notice{margin-top:20px;font-size:12px;color:#596879}"
        "@media print{body{max-width:none;margin:0;padding:0 6mm;font-size:11pt}.toolbar,.include-control{display:none!important}.pack-section{margin-top:15px}.pack-item{border-color:#aeb8c2;padding:8px 10px}.detail-link{color:inherit;text-decoration:none}.pack-item.excluded{display:none!important}}"
        "</style></head><body>"
        f"<h1>{escape(patient_name)}的就诊资料</h1><p class=\"subtitle\">资料生成日期：{escape(generated_on)}</p>"
        f'<p class="meta">近期记录范围：{escape(date_range)}</p>'
        '<div class="toolbar"><button type="button" id="printButton" onclick="window.print()">打印资料</button>'
        '<button type="button" id="selectAll">恢复全部条目</button><span class="hint">取消勾选即可从打印资料中移除此项</span></div>'
        + _section("近期记录", visits, _render_visit, "所选日期范围内没有记录。")
        + _section("当前用药", medications, _render_medication, "没有已选择的当前用药记录。")
        + _section("问题清单", questions, _render_question, "没有已选择的待问问题。")
        + '<p class="notice">本资料仅整理个人已保存的信息，供就诊时查阅。</p>'
        + '<script>function updateSectionCount(section){var count=section.querySelector(".section-count");count.textContent=section.querySelectorAll(".pack-item:not(.excluded)").length;}document.querySelectorAll(".include-control input").forEach(function(input){input.addEventListener("change",function(){var item=input.closest(".pack-item");item.classList.toggle("excluded",!input.checked);updateSectionCount(item.closest(".pack-section"));});});document.getElementById("selectAll").addEventListener("click",function(){document.querySelectorAll(".include-control input").forEach(function(input){input.checked=true;input.closest(".pack-item").classList.remove("excluded");});document.querySelectorAll(".pack-section").forEach(updateSectionCount);});</script>'
        + "</body></html>"
    )
