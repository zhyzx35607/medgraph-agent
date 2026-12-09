"""患者自行填写的用药计划与每日清单。"""

from __future__ import annotations

import html
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any

from medgraph_agent.medication_checklist.core import MedicationChecklistStore, _parse_date


class MedicationScheduleStore(MedicationChecklistStore):
    """扩展服药清单存储，支持停用计划并保留停用前的清单记录。

    每个计划沿用 ``MedicationChecklistStore`` 的 SQLite 表与 API；
    停用时记录最后生效日期，查询该日期之后的清单不会再生成计划项目。
    """

    def __init__(self, db_path: str | Path):
        super().__init__(db_path)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS medication_schedule_deactivations (
                    plan_id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL,
                    active_through TEXT NOT NULL,
                    deactivated_at TEXT NOT NULL
                )"""
            )

    def _deactivation(self, plan_id: str, patient_id: str) -> dict[str, str] | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT active_through, deactivated_at FROM medication_schedule_deactivations "
                "WHERE plan_id = ? AND patient_id = ?",
                (plan_id, patient_id),
            ).fetchone()
        return dict(row) if row else None

    def _get_plan(self, plan_id: str, patient_id: str) -> dict[str, Any] | None:
        plan = super()._get_plan(plan_id, patient_id)
        if plan is not None:
            deactivation = self._deactivation(plan_id, patient_id)
            plan["is_active"] = deactivation is None
            plan["active_through"] = deactivation["active_through"] if deactivation else None
            plan["deactivated_at"] = deactivation["deactivated_at"] if deactivation else None
        return plan

    def list_plans(self, patient_id: str) -> list[dict[str, Any]]:
        plans = super().list_plans(patient_id)
        for plan in plans:
            deactivation = self._deactivation(plan["id"], patient_id)
            plan["is_active"] = deactivation is None
            plan["active_through"] = deactivation["active_through"] if deactivation else None
            plan["deactivated_at"] = deactivation["deactivated_at"] if deactivation else None
        return plans

    def deactivate_plan(
        self,
        plan_id: str,
        patient_id: str,
        active_through: str | date | datetime | None = None,
    ) -> dict[str, Any] | None:
        """停用计划；默认保留今天，计划从次日开始不再出现在每日清单。"""
        plan = super()._get_plan(plan_id, patient_id)
        if plan is None:
            return None
        if active_through is None:
            last_active = date.today().isoformat()
        elif isinstance(active_through, datetime):
            last_active = active_through.date().isoformat()
        elif isinstance(active_through, date):
            last_active = active_through.isoformat()
        else:
            try:
                last_active = date.fromisoformat(str(active_through).strip()).isoformat()
            except ValueError as exc:
                raise ValueError("active_through must be an ISO date") from exc
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """INSERT INTO medication_schedule_deactivations
                   (plan_id, patient_id, active_through, deactivated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(plan_id) DO UPDATE SET
                     patient_id = excluded.patient_id,
                     active_through = excluded.active_through,
                     deactivated_at = excluded.deactivated_at""",
                (plan_id, patient_id, last_active, now),
            )
        return self._get_plan(plan_id, patient_id)

    def reactivate_plan(self, plan_id: str, patient_id: str) -> dict[str, Any] | None:
        """恢复计划，重新按原定周期生成清单。"""
        plan = super()._get_plan(plan_id, patient_id)
        if plan is None:
            return None
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "DELETE FROM medication_schedule_deactivations WHERE plan_id = ? AND patient_id = ?",
                (plan_id, patient_id),
            )
        return self._get_plan(plan_id, patient_id)

    def _items_for_date(self, patient_id: str, day: str) -> list[dict[str, Any]]:
        items = super()._items_for_date(patient_id, day)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT plan_id, active_through FROM medication_schedule_deactivations WHERE patient_id = ?",
                (patient_id,),
            ).fetchall()
        active_through_by_plan = {row["plan_id"]: row["active_through"] for row in rows}
        return [
            item
            for item in items
            if item["plan_id"] not in active_through_by_plan
            or day <= active_through_by_plan[item["plan_id"]]
        ]

    def record_status(
        self,
        patient_id: str,
        plan_id: str,
        scheduled_date: str | date,
        scheduled_time: str,
        status: str,
        taken_at: str | datetime | None = None,
        notes: str = "",
    ) -> dict[str, Any] | None:
        """停用后保留最后生效日之前的记录写入能力。"""
        plan = super()._get_plan(plan_id, patient_id)
        if plan is None:
            return None
        deactivation = self._deactivation(plan_id, patient_id)
        if deactivation is not None:
            day = _parse_date(scheduled_date, "scheduled_date")
            if day > deactivation["active_through"]:
                raise ValueError("scheduled date is after the plan's active-through date")
        return super().record_status(
            patient_id,
            plan_id,
            scheduled_date,
            scheduled_time,
            status,
            taken_at=taken_at,
            notes=notes,
        )


def render_day_html(day: dict[str, Any]) -> str:
    """生成单日打印页；展示记录状态，不解释或评价用药行为。"""
    day_label = html.escape(str(day["date"]))
    patient_id = html.escape(str(day.get("patient_id", "")))
    rows: list[str] = []
    for item in day.get("items", []):
        status = {"taken": "已服", "skipped": "跳过", "unrecorded": "未记录"}.get(
            item.get("status"), "未记录"
        )
        actual = item.get("taken_at") or "—"
        cells = (
            item.get("scheduled_time", ""),
            item.get("medication_name", ""),
            item.get("dose_text", ""),
            status,
            actual,
            item.get("notes", "") or "—",
        )
        rows.append("<tr>" + "".join(f"<td>{html.escape(str(value))}</td>" for value in cells) + "</tr>")
    content = "".join(rows) or '<tr><td colspan="6">当日无生效计划</td></tr>'
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{day_label} 服药清单</title>
<style>body{{font-family:system-ui,sans-serif;color:#17212b;margin:24px}}h1{{font-size:22px}}p{{line-height:1.5}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{border:1px solid #9aa4ad;padding:8px;text-align:left;vertical-align:top}}th{{background:#eef2f5}}@media print{{body{{margin:12mm}}}}</style>
</head><body><h1>每日服药清单</h1><p>日期：{day_label}</p><p>患者编号：{patient_id or "未指定"}</p>
<p>本清单仅记录用户输入的信息，不提供诊断或用药建议。“未记录”表示尚未填写该次状态。</p>
<table><thead><tr><th>计划时间</th><th>药品名称</th><th>剂量记录</th><th>完成状态</th><th>实际服用时间</th><th>备注</th></tr></thead><tbody>{content}</tbody></table>
<script>window.addEventListener('load', () => window.print());</script></body></html>"""
