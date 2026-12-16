#!/usr/bin/env python3
"""启动真实工作台，验证个人用药记录可生成、编辑并打印一周安排。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

from smoke_medication_checklist import _free_port, _json, _request, _stop_server, _wait_until_ready

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="medication-schedule-smoke-") as temporary:
        data = Path(temporary)
        environment = os.environ.copy()
        environment.update(
            {
                "XDG_DATA_HOME": str(data / "xdg"),
                "MEDGRAPH_MEDICATION_CHECKLIST_DB": str(data / "medication-checklist.sqlite3"),
                "MEDGRAPH_MEDICATION_LIST_DB": str(data / "medication-list.sqlite3"),
                "MEDGRAPH_SYMPTOM_DIARY_DB": str(data / "symptom-diary.sqlite3"),
                "MEDGRAPH_MEDICATION_TIMELINE_NOTES": str(data / "medication-timeline-notes.json"),
                "MEDGRAPH_VISIT_QUESTION_LISTS_PATH": str(data / "visit-question-lists.json"),
            }
        )
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "medgraph_agent.web.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        today = datetime.now().astimezone().date()
        end_day = today + timedelta(days=6)
        try:
            _wait_until_ready(base_url, process)
            _, _, homepage = _request(base_url, "/")
            page = homepage.decode("utf-8")
            assert 'id="personalMedicationCreateChecklistPlanBtn"' in page, "个人用药页面没有建立计划入口"
            assert 'id="printChecklistBtn"' in page, "患者工作台没有一周打印入口"

            patients = _json(base_url, "/api/medication-timeline/patients").get("patients", [])
            patient_id = next((item["patient_id"] for item in patients if item.get("patient_id")), "")
            assert patient_id, "工作台没有可用于演示的虚构患者"

            medication = {
                "patient_id": patient_id,
                "medication_name": "冒烟虚构药品",
                "dose": "每次 1 片（虚构记录）",
                "frequency": "每日四次（原记录）",
                "start_date": today.isoformat(),
                "end_date": end_day.isoformat(),
                "notes": "饭后服用；仅供冒烟核对",
            }
            entry = _json(
                base_url, "/api/medication-list", method="POST", payload=medication
            )["entry"]
            create_payload = {
                "patient_id": patient_id,
                "medication_entry_id": entry["id"],
                "daily_times": ["08:00", "12:00", "18:00", "21:00"],
                "start_date": today.isoformat(),
                "end_date": end_day.isoformat(),
            }
            plan = _json(
                base_url,
                "/api/medication-checklist/plans/from-medication-entry",
                method="POST",
                payload=create_payload,
            )["plan"]
            assert plan["medication_name"] == medication["medication_name"]
            assert plan["dose_text"] == medication["dose"]
            assert plan["daily_times"] == create_payload["daily_times"]

            edited_times = ["08:15", "12:15", "18:15", "21:15"]
            edited = _json(
                base_url,
                f"/api/medication-checklist/plans/{plan['id']}?patient_id={patient_id}",
                method="PATCH",
                payload={"daily_times": edited_times},
            )["plan"]
            assert edited["daily_times"] == edited_times, "编辑每日时间后未保存"

            query = urlencode({"patient_id": patient_id, "on_date": today.isoformat()})
            items = _json(base_url, f"/api/medication-checklist?{query}")["items"]
            scheduled = [item for item in items if item.get("plan_id") == plan["id"]]
            assert [item["scheduled_time"] for item in scheduled] == edited_times
            assert all(item["medication_name"] == medication["medication_name"] for item in scheduled)
            assert all(item["dose_text"] == medication["dose"] for item in scheduled)
            assert all(item["medication_entry_id"] == entry["id"] for item in scheduled)

            stored_entry = _json(
                base_url,
                f"/api/medication-list/entries/{entry['id']}?patient_id={patient_id}",
            )["entry"]
            for field in ("medication_name", "dose", "frequency", "start_date", "end_date", "notes"):
                assert stored_entry[field] == medication[field], f"建立或编辑计划意外更改了原记录字段：{field}"

            print_query = urlencode({"patient_id": patient_id, "end_date": end_day.isoformat()})
            status, content_type, printable = _request(
                base_url, f"/api/medication-checklist/print?{print_query}"
            )
            report = printable.decode("utf-8")
            assert status == 200 and "html" in content_type, "一周计划没有返回 HTML 打印视图"
            for expected in (
                "一周服药时间表",
                "@media print",
                medication["medication_name"],
                medication["dose"],
                medication["frequency"],
                medication["notes"],
            ):
                assert expected in report, f"一周打印视图缺少内容：{expected}"
            for offset in range(7):
                report_day = (today + timedelta(days=offset)).isoformat()
                assert report_day in report, f"一周打印视图缺少日期：{report_day}"
            for scheduled_time in edited_times:
                assert report.count(scheduled_time) == 7, f"打印视图未在七天都显示时段：{scheduled_time}"
            for daypart in ("早晨", "中午", "晚上"):
                assert f"<th colspan=\"9\">{daypart}</th>" in report, f"打印视图缺少时段分组：{daypart}"
        finally:
            _stop_server(process)

    print("个人用药时间表实跑冒烟通过：真实工作台已完成录入、建表、编辑时间、核对原记录及一周打印页检查。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
