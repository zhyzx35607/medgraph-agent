#!/usr/bin/env python3
"""启动真实工作台并实跑服药计划、每日清单、完成标记和打印页。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
) -> tuple[int, str, bytes]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json, text/html, */*"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(urljoin(base_url, path), data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, response.headers.get_content_type(), response.read()
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"请求 {method} {path} 失败（HTTP {error.code}）：{detail}") from error
    except URLError as error:
        raise AssertionError(f"请求 {method} {path} 失败：{error.reason}") from error


def _json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
) -> dict:
    status, content_type, body = _request(base_url, path, method=method, payload=payload)
    assert status == 200 and "json" in content_type, f"{path} 返回异常：HTTP {status} {content_type}"
    result = json.loads(body.decode("utf-8"))
    assert isinstance(result, dict), f"{path} 返回格式不是对象"
    return result


def _wait_until_ready(base_url: str, process: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + 90
    last_error = "尚未响应"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            details = process.stderr.read().decode("utf-8", errors="replace") if process.stderr else ""
            raise AssertionError(f"工作台提前退出（{process.returncode}）：{details[-2000:]}")
        try:
            status, _, body = _request(base_url, "/api/health")
            if status == 200 and json.loads(body.decode("utf-8")).get("status") == "ok":
                return
        except (AssertionError, OSError, json.JSONDecodeError) as error:
            last_error = str(error)
        time.sleep(0.2)
    raise AssertionError(f"工作台在 90 秒内未就绪：{last_error}")


def _stop_server(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    if process.stderr:
        process.stderr.close()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix=".medication-checklist-smoke-", dir=ROOT) as temporary:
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
        base_url = f"http://127.0.0.1:{_free_port()}"
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "medgraph_agent.web.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                base_url.rsplit(":", 1)[1],
            ],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        today = date.today()
        previous_day = today - timedelta(days=1)
        next_day = today + timedelta(days=1)
        patient_id = ""
        try:
            _wait_until_ready(base_url, process)
            status, _, homepage = _request(base_url, "/")
            page = homepage.decode("utf-8")
            assert status == 200 and 'id="medicationChecklistPanel"' in page, "患者工作台未显示服药清单入口"
            assert 'id="personalMedicationCreateChecklistPlanBtn"' in page, "个人用药记录未显示新建服药计划入口"

            patients = _json(base_url, "/api/medication-timeline/patients").get("patients", [])
            patient_id = next((patient["patient_id"] for patient in patients if patient.get("patient_id")), "")
            assert patient_id, "工作台没有可用于演示的虚构患者"

            day = today.isoformat()
            plan_payload = {
                "patient_id": patient_id,
                "medication_name": "冒烟虚构药品",
                "dose_text": "每次 1 片（虚构记录）",
                "daily_times": ["08:15"],
                "start_date": day,
                "end_date": next_day.isoformat(),
            }
            plan = _json(
                base_url,
                "/api/medication-checklist/plans",
                method="POST",
                payload=plan_payload,
            )["plan"]
            assert plan["medication_name"] == plan_payload["medication_name"]

            query = urlencode({"patient_id": patient_id, "on_date": day})
            initial_items = _json(base_url, f"/api/medication-checklist?{query}")["items"]
            item = next((entry for entry in initial_items if entry.get("plan_id") == plan["id"]), None)
            assert item and item["scheduled_date"] == day and item["scheduled_time"] == "08:15"
            assert item["status"] in {"unrecorded", "未记录"}, "新建安排应为未记录状态"

            next_query = urlencode({"patient_id": patient_id, "on_date": next_day.isoformat()})
            next_items = _json(base_url, f"/api/medication-checklist?{next_query}")["items"]
            assert any(entry.get("plan_id") == plan["id"] for entry in next_items), "计划周期未包含次日"

            previous_query = urlencode(
                {"patient_id": patient_id, "on_date": previous_day.isoformat()}
            )
            previous_items = _json(
                base_url, f"/api/medication-checklist?{previous_query}"
            )["items"]
            assert all(entry.get("plan_id") != plan["id"] for entry in previous_items), "日期筛选混入了计划外日期"

            recorded = _json(
                base_url,
                "/api/medication-checklist/records",
                method="POST",
                payload={
                    "patient_id": patient_id,
                    "plan_id": plan["id"],
                    "scheduled_date": day,
                    "scheduled_time": "08:15",
                    "status": "taken",
                    "notes": "冒烟验证：已标记完成",
                },
            )["item"]
            assert recorded["status"] in {"taken", "已服"}, "完成状态未保存"
            refreshed = _json(base_url, f"/api/medication-checklist?{query}")["items"]
            saved = next((entry for entry in refreshed if entry.get("plan_id") == plan["id"]), None)
            assert saved and saved["status"] in {"taken", "已服"}, "重新读取未保留完成状态"

            print_query = urlencode({"patient_id": patient_id, "on_date": day})
            status, content_type, printable = _request(
                base_url, f"/api/medication-checklist/print-day?{print_query}"
            )
            report = printable.decode("utf-8")
            assert status == 200 and "html" in content_type, "当天清单没有返回 HTML 打印页"
            assert "@media print" in report and day in report, "打印页缺少打印样式或目标日期"
            assert "冒烟虚构药品" in report and "已服" in report, "打印页没有呈现计划和完成状态"
            assert "本清单仅记录用户输入的信息，不提供诊断或用药建议。" in report
            assert "建议服用" not in report, "清单不应输出具体用药建议"

            edited = _json(
                base_url,
                f"/api/medication-checklist/plans/{plan['id']}?patient_id={patient_id}",
                method="PATCH",
                payload={"dose_text": "每次 2 片（虚构编辑）"},
            )["plan"]
            assert edited["dose_text"] == "每次 2 片（虚构编辑）", "计划编辑未保存"
            deactivated = _json(
                base_url,
                f"/api/medication-checklist/plans/{plan['id']}/deactivate?patient_id={patient_id}",
                method="POST",
            )["plan"]
            assert deactivated["is_active"] is False, "计划未停用"
            after_deactivation = _json(
                base_url, f"/api/medication-checklist?{next_query}"
            )["items"]
            assert all(entry.get("plan_id") != plan["id"] for entry in after_deactivation), "停用后的计划仍出现在次日清单"
        finally:
            _stop_server(process)

    print("服药清单实跑冒烟通过：真实工作台已完成计划记录、日期筛选、完成标记、计划编辑/停用和当天打印页检查。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
