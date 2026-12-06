#!/usr/bin/env python3
"""启动真实工作台并核对虚构患者的用药时间线全流程。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _request(
    base_url: str, path: str, *, method: str = "GET", payload: dict | None = None
) -> tuple[int, str, bytes]:
    url = urljoin(base_url, path)
    body = None
    headers = {"Accept": "application/json, text/plain, */*"}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, response.headers.get_content_type(), response.read()
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise AssertionError(f"请求 {method} {path} 失败（HTTP {error.code}）：{detail}") from error
    except URLError as error:
        raise AssertionError(f"请求 {method} {path} 失败：{error}") from error


def _json(base_url: str, path: str, *, method: str = "GET", payload: dict | None = None) -> dict:
    status, content_type, body = _request(base_url, path, method=method, payload=payload)
    assert status == 200, f"请求 {path} 未返回 200：{status}"
    try:
        value = json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as error:
        raise AssertionError(f"请求 {path} 未返回 JSON（{content_type}）") from error
    assert isinstance(value, dict), f"请求 {path} 返回格式不是对象"
    return value


def _source_path(source_url: str, base_url: str) -> str:
    parsed = urlparse(source_url)
    if parsed.scheme in {"http", "https"}:
        return source_url
    return urljoin(base_url, source_url)


def _wait_until_ready(base_url: str, process: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 30
    last_error = ""
    while time.monotonic() < deadline:
        if process.poll() is not None:
            output = (process.stdout.read() if process.stdout else "") + (
                process.stderr.read() if process.stderr else ""
            )
            raise AssertionError(f"工作台进程提前退出（{process.returncode}）：{output}")
        try:
            status, _, body = _request(base_url, "/api/health")
            if status == 200 and json.loads(body.decode("utf-8")).get("status") == "ok":
                return
        except (AssertionError, OSError, json.JSONDecodeError) as error:
            last_error = str(error)
        time.sleep(0.25)
    raise AssertionError(f"工作台在 30 秒内未就绪：{last_error}")


def _export_text(base_url: str, path: str) -> str:
    status, content_type, body = _request(base_url, path)
    assert status == 200, f"导出请求未返回 200：{status}"
    text = body.decode("utf-8")
    if "json" in content_type:
        exported = json.loads(text)
        assert isinstance(exported, dict), "导出 JSON 格式错误"
        text = str(exported.get("markdown") or exported.get("csv") or exported.get("content") or "")
    assert text.strip(), "导出内容为空"
    return text


def main() -> int:
    port = _free_port()
    with tempfile.TemporaryDirectory(prefix=".medication-timeline-smoke-", dir=ROOT) as temporary_directory:
        store_path = Path(temporary_directory) / "medication-notes.json"
        environment = os.environ.copy()
        environment["MEDGRAPH_MEDICATION_TIMELINE_NOTES"] = str(store_path)
        environment["MEDGRAPH_SYMPTOM_DIARY_DB"] = str(Path(temporary_directory) / "symptom-diary.sqlite3")

        def start_server() -> subprocess.Popen[str]:
            return subprocess.Popen(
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
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

        def stop_server(server: subprocess.Popen[str]) -> None:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)

        process = start_server()
        base_url = f"http://127.0.0.1:{port}"
        try:
            _wait_until_ready(base_url, process)

            workbench_status, _, page = _request(base_url, "/")
            assert workbench_status == 200, "患者详情工作台未正常打开"
            required_controls = (
                b"medicationTimelinePanel",
                b"medicationPatientSelect",
                b"medicationStartDate",
                b"medicationEndDate",
                b"medicationNameFilter",
                b"loadMedicationTimelineBtn",
                b"medicationTimelineList",
            )
            assert all(control in page for control in required_controls), "患者详情缺少用药时间线控件"
            script_status, _, app_script = _request(base_url, "/static/app.js")
            assert script_status == 200 and b"initMedicationTimeline" in app_script, (
                "工作台未提供用药时间线交互脚本"
            )

            patients = _json(base_url, "/api/medication-timeline/patients").get("patients", [])
            assert patients, "没有可选择的虚构患者"
            patient = patients[0]
            patient_id = patient.get("patient_id")
            assert patient_id, "患者条目缺少 id"

            query = {
                "patient_id": patient_id,
                "start_date": "2024-01-01",
                "end_date": "2024-12-31",
            }
            query_path = f"/api/medication-timeline?{urlencode(query)}"
            timeline = _json(base_url, query_path)
            records = timeline.get("records", [])
            assert records, "日期范围内没有用药记录"
            february_query = urlencode(
                {"patient_id": patient_id, "start_date": "2024-02-01", "end_date": "2024-02-29"}
            )
            february_records = _json(base_url, f"/api/medication-timeline?{february_query}").get(
                "records", []
            )
            assert [item["id"] for item in february_records] == ["demo-med-003"], "日期范围未排除范围外记录"

            # 通过第一条记录的药名执行筛选，证明界面使用同一筛选语义。
            medication = str(records[0].get("medication_name") or "").strip()
            assert medication, "记录缺少药名"
            filtered_query = {**query, "medication_name": medication}
            filtered = _json(base_url, f"/api/medication-timeline?{urlencode(filtered_query)}").get(
                "records", []
            )
            assert filtered, f"按药名“{medication}”筛选后没有记录"
            assert all(
                medication.casefold() in str(item.get("medication_name") or "").casefold()
                for item in filtered
            ), "药名筛选返回了不匹配的记录"

            target = filtered[0]
            record_id = target.get("id")
            assert record_id, "记录缺少 id"
            missing_stop = [
                item
                for item in records
                if item.get("stop_date") in (None, "", "未记录", "Unknown", "unknown")
            ]
            assert missing_stop, "示例记录的缺失停止日期被自动补全"
            aspirin = next((item for item in records if item.get("id") == "demo-med-001"), None)
            assert aspirin and aspirin.get("stop_date") == "未记录", "虚构阿司匹林记录的停止日期不应被补全"

            source_url = str(target.get("source_url") or "").strip()
            assert source_url, "记录缺少原文 source_url"
            source_status, source_type, source_body = _request(_source_path(source_url, base_url), "")
            assert source_status == 200, f"原文链接不可访问：{source_url}"
            source_text = source_body.decode("utf-8", errors="replace")
            if "json" in source_type:
                source_text += json.dumps(json.loads(source_text), ensure_ascii=False)
            quote = str(target.get("source_quote") or target.get("quote") or "").strip()
            if quote:
                assert quote in source_text, "原文链接未返回记录引用"

            note = "人工核对：与 2024-02-03 门诊原文逐条核对。"
            _json(
                base_url,
                "/api/medication-timeline/notes",
                method="POST",
                payload={"patient_id": patient_id, "record_id": record_id, "note": note},
            )
            stop_server(process)
            process = start_server()
            _wait_until_ready(base_url, process)
            reopened = _json(base_url, query_path).get("records", [])
            reopened_target = next((item for item in reopened if item.get("id") == record_id), None)
            assert reopened_target and reopened_target.get("verification_note") == note, (
                "重新打开后未保留人工核对备注"
            )

            export_query = urlencode({**filtered_query, "format": "markdown"})
            exported = _export_text(base_url, f"/api/medication-timeline/export?{export_query}")
            assert medication in exported, "导出清单缺少药名"
            assert source_url in exported, "导出清单缺少来源链接"
            assert target["source_quote"] in exported, "导出清单中的来源摘录与原记录不一致"
            assert note in exported, "导出清单缺少单独保存的核对备注"

            print(
                "用药时间线冒烟验证通过：患者选择、日期筛选、药名筛选、原文跳转、备注保存、重新打开和导出均正常。"
            )
            print(
                f"患者：{patient.get('name') or patient_id}；记录数：{len(records)}；筛选药名：{medication}"
            )
            print("缺失停止日期仍显示为未记录，未进行停药时间推断。")
            return 0
        finally:
            stop_server(process)


if __name__ == "__main__":
    raise SystemExit(main())
