#!/usr/bin/env python3
"""启动真实工作台并验证个人用药清单的保存、重开与打印流程。"""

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
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _request(
    base_url: str, path: str, *, method: str = "GET", payload: dict | None = None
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
        raise AssertionError(f"请求 {method} {path} 失败：{error}") from error


def _json(base_url: str, path: str, *, method: str = "GET", payload: dict | None = None) -> dict:
    status, content_type, body = _request(base_url, path, method=method, payload=payload)
    assert status == 200, f"请求 {path} 未返回 200：{status}"
    assert "json" in content_type, f"请求 {path} 未返回 JSON：{content_type}"
    result = json.loads(body.decode("utf-8"))
    assert isinstance(result, dict), f"请求 {path} 返回格式不是对象"
    return result


def _wait_until_ready(base_url: str, process: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + 120
    last_error = ""
    while time.monotonic() < deadline:
        if process.poll() is not None:
            error = process.stderr.read().decode("utf-8", errors="replace") if process.stderr else ""
            raise AssertionError(f"工作台进程提前退出（{process.returncode}）：{error}")
        try:
            status, _, body = _request(base_url, "/api/health")
            if status == 200 and json.loads(body.decode("utf-8")).get("status") == "ok":
                return
        except (AssertionError, OSError, json.JSONDecodeError) as error:
            last_error = str(error)
        time.sleep(0.25)
    raise AssertionError(f"工作台在 120 秒内未就绪：{last_error}")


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
    with tempfile.TemporaryDirectory(prefix=".medication-list-smoke-", dir=ROOT) as temporary_directory:
        temporary_path = Path(temporary_directory)
        environment = os.environ.copy()
        environment["XDG_DATA_HOME"] = str(temporary_path / "data")
        environment["MEDGRAPH_MEDICATION_LIST_DB"] = str(temporary_path / "medication-list.sqlite3")
        environment["MEDGRAPH_SYMPTOM_DIARY_DB"] = str(temporary_path / "symptom-diary.sqlite3")
        environment["MEDGRAPH_MEDICATION_TIMELINE_NOTES"] = str(
            temporary_path / "medication-timeline-notes.json"
        )
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"

        def start_server() -> subprocess.Popen[bytes]:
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
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )

        process = start_server()
        try:
            _wait_until_ready(base_url, process)
            status, _, page = _request(base_url, "/")
            assert status == 200 and b"personalMedicationPanel" in page, "个人用药清单未显示在患者工作台"
            script_status, _, script = _request(base_url, "/static/app.js")
            assert script_status == 200 and b"initPersonalMedicationList" in script, "个人用药交互脚本未加载"

            patients = _json(base_url, "/api/medication-timeline/patients").get("patients", [])
            assert patients, "没有可选择的虚构患者"
            patient = patients[0]
            patient_id = patient["patient_id"]
            patient_name = patient["name"]
            sample = {
                "patient_id": patient_id,
                "medication_name": "示例记录用药",
                "dose": "每次 1 片",
                "frequency": "每日 1 次",
                "notes": "示例备注，仅用于就诊核对",
            }
            created = _json(base_url, "/api/medication-list", method="POST", payload=sample)["entry"]
            assert created["medication_name"] == sample["medication_name"]
        finally:
            _stop_server(process)

        process = start_server()
        try:
            _wait_until_ready(base_url, process)
            query = urlencode({"patient_id": patient_id})
            entries = _json(base_url, f"/api/medication-list?{query}")["entries"]
            assert len(entries) == 1 and entries[0]["id"] == created["id"], "重启后未重新读到已保存用药"

            updated = _json(
                base_url,
                f"/api/medication-list/entries/{created['id']}?{query}",
                method="PATCH",
                payload={"dose": "每次 2 片", "notes": "已核对包装"},
            )["entry"]
            assert updated["dose"] == "每次 2 片" and updated["notes"] == "已核对包装"

            status, content_type, page = _request(base_url, f"/api/medication-list/print?{query}")
            printed = page.decode("utf-8")
            assert status == 200 and "html" in content_type, "用药摘要未返回 HTML 打印页"
            for text in (
                "@media print",
                "以下为用户自行录入的信息，供就诊时核对。",
                "信息更新时间",
                patient_name,
                sample["medication_name"],
                "每次 2 片",
                sample["frequency"],
                "已核对包装",
            ):
                assert text in printed, f"打印摘要缺少内容：{text}"
            assert "建议服用" not in printed and "请调整剂量" not in printed, "摘要不应生成用药建议"

            deactivated = _json(
                base_url,
                f"/api/medication-list/entries/{created['id']}/deactivate?{query}",
                method="POST",
            )["entry"]
            assert deactivated["active"] is False, "用药记录未停用"
            all_entries = _json(base_url, f"/api/medication-list?{query}")["entries"]
            active_entries = _json(base_url, f"/api/medication-list?{query}&active_only=true")["entries"]
            assert len(all_entries) == 1 and not all_entries[0]["active"], "停用记录未保留在个人记录中"
            assert not active_entries, "停用记录仍显示为正在使用"
            _, _, inactive_print = _request(base_url, f"/api/medication-list/print?{query}")
            assert sample["medication_name"].encode() not in inactive_print, "打印摘要包含已停用记录"
        finally:
            _stop_server(process)

    print("个人用药清单冒烟验证通过：真实工作台已完成保存、重启读取、编辑、停用与打印摘要核对。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
