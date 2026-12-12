#!/usr/bin/env python3
"""启动真实工作台，核对就诊问题新增、编辑、打印和重启恢复。"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
PATIENT_ID = "demo-linlan"


def request(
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
    try:
        with urlopen(Request(base_url + path, data=body, headers=headers, method=method), timeout=10) as response:
            return response.status, response.headers.get_content_type(), response.read()
    except HTTPError as error:
        return error.code, error.headers.get_content_type(), error.read()
    except URLError as error:
        raise AssertionError(f"请求 {method} {path} 失败：{error}") from error


def json_request(base_url: str, path: str, *, method: str = "GET", payload: dict | None = None) -> dict:
    status, content_type, body = request(base_url, path, method=method, payload=payload)
    assert status == 200, f"请求 {method} {path} 返回 HTTP {status}：{body.decode('utf-8', errors='replace')}"
    assert "json" in content_type, f"请求 {path} 未返回 JSON：{content_type}"
    return json.loads(body.decode("utf-8"))


def start_server(environment: dict[str, str], port: int, log_path: Path) -> subprocess.Popen[bytes]:
    log_file = log_path.open("w", encoding="utf-8")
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
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    process._smoke_log_file = log_file  # type: ignore[attr-defined]
    return process


def wait_for_server(base_url: str, process: subprocess.Popen[bytes], log_path: Path) -> None:
    deadline = time.monotonic() + 90
    last_error = ""
    while time.monotonic() < deadline:
        if process.poll() is not None:
            log = "\n".join(log_path.read_text(encoding="utf-8").splitlines()[-40:])
            raise AssertionError(f"工作台提前退出（{process.returncode}）：\n{log}")
        try:
            status, _, body = request(base_url, "/api/health")
            if status == 200 and json.loads(body.decode("utf-8")).get("status") == "ok":
                return
        except (AssertionError, OSError, json.JSONDecodeError) as error:
            last_error = str(error)
        time.sleep(0.2)
    log = "\n".join(log_path.read_text(encoding="utf-8").splitlines()[-40:])
    raise AssertionError(f"工作台未能在 90 秒内启动（最近错误：{last_error}）：\n{log}")


def stop_server(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    log_file = getattr(process, "_smoke_log_file", None)
    if log_file:
        log_file.close()


def main() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix=".appointment-questions-smoke-", dir=ROOT) as temporary_directory:
        scratch = Path(temporary_directory)
        environment = os.environ.copy()
        environment.update(
            {
                "XDG_DATA_HOME": str(scratch / "data"),
                "MEDGRAPH_VISIT_QUESTION_LISTS_PATH": str(scratch / "appointment-questions.json"),
                "MEDGRAPH_BLOOD_PRESSURE_DB": str(scratch / "blood-pressure.sqlite3"),
                "MEDGRAPH_SYMPTOM_DIARY_DB": str(scratch / "symptom-diary.sqlite3"),
                "MEDGRAPH_MEDICATION_LIST_DB": str(scratch / "medication-list.sqlite3"),
            }
        )
        base_url = f"http://127.0.0.1:{port}"
        log_path = scratch / "workbench.log"
        process = start_server(environment, port, log_path)
        try:
            wait_for_server(base_url, process, log_path)
            status, content_type, page = request(base_url, "/")
            assert status == 200 and "html" in content_type and b"visitQuestionListPanel" in page

            blood_pressure_entry = json_request(
                base_url,
                "/api/blood-pressure/entries",
                method="POST",
                payload={
                    "patient_id": PATIENT_ID,
                    "recorded_at": "2026-12-11T08:10:00Z",
                    "systolic": 128,
                    "diastolic": 82,
                    "pulse": 68,
                    "notes": "就诊准备引用的家庭血压记录",
                },
            )["entry"]
            medication_entry = json_request(
                base_url,
                "/api/medication-list",
                method="POST",
                payload={
                    "patient_id": PATIENT_ID,
                    "medication_name": "演示用药甲",
                    "dose": "每次 1 片",
                    "frequency": "每日 1 次",
                    "active": False,
                    "notes": "就诊准备引用的用药记录",
                },
            )["entry"]

            created = json_request(
                base_url,
                "/api/visit-question-lists",
                method="POST",
                payload={"patient_id": PATIENT_ID, "visit_date": "2026-12-12", "topic": "复诊准备"},
            )["list"]
            list_id = created["id"]
            first = json_request(
                base_url,
                f"/api/visit-question-lists/{list_id}/questions",
                method="POST",
                payload={
                    "patient_id": PATIENT_ID,
                    "text": "最近的家庭血压记录需要如何向医生说明？",
                    "topic": "乙主题",
                    "source_kind": "blood_pressure",
                    "source_record_id": blood_pressure_entry["id"],
                },
            )["list"]["questions"][0]
            json_request(
                base_url,
                f"/api/visit-question-lists/{list_id}/questions",
                method="POST",
                payload={
                    "patient_id": PATIENT_ID,
                    "text": "这个用药的剂量是否需要调整？",
                    "topic": "甲主题",
                    "source_kind": "medication",
                    "source_record_id": medication_entry["id"],
                },
            )
            removable = json_request(
                base_url,
                f"/api/visit-question-lists/{list_id}/questions",
                method="POST",
                payload={"patient_id": PATIENT_ID, "text": "临时问题", "topic": "丙主题"},
            )["list"]["questions"][2]
            updated = json_request(
                base_url,
                f"/api/visit-question-lists/{list_id}/questions/{first['id']}?{urlencode({'patient_id': PATIENT_ID})}",
                method="PATCH",
                payload={"text": "已修改的问题内容", "communicated": True, "carried": True},
            )["list"]
            assert any(
                q["text"] == "已修改的问题内容"
                and q["communicated"] is True
                and q["carried"] is True
                for q in updated["questions"]
            )
            json_request(
                base_url,
                f"/api/visit-question-lists/{list_id}/questions/{removable['id']}?{urlencode({'patient_id': PATIENT_ID})}",
                method="DELETE",
            )
            query = urlencode({"patient_id": PATIENT_ID})
            status, content_type, printed_page = request(
                base_url, f"/api/visit-question-lists/{list_id}/print?{query}"
            )
            printed = printed_page.decode("utf-8")
            assert status == 200 and "html" in content_type
            printed_topics = re.findall(r'<h2 class="topic">([^<]+)</h2>', printed)
            assert printed_topics == ["乙主题", "甲主题"]
            assert printed.index('<h2 class="topic">乙主题</h2>') < printed.index("已修改的问题内容")
            assert printed.index("已修改的问题内容") < printed.index('<h2 class="topic">甲主题</h2>')
            assert printed.index('<h2 class="topic">甲主题</h2>') < printed.index(
                "这个用药的剂量是否需要调整？"
            )
            assert "已修改的问题内容" in printed and "已沟通" in printed and "待沟通" in printed
            assert "已携带" in printed and "待携带" in printed
            assert "就诊准备引用的家庭血压记录" in printed
            assert "演示用药甲" in printed and "每次 1 片" in printed
            assert "用药状态：已停用" in printed
            assert "原始问题内容" not in printed and "临时问题" not in printed
            assert "window.print()" in printed and "@media print" in printed
        finally:
            stop_server(process)

        process = start_server(environment, port, log_path)
        try:
            wait_for_server(base_url, process, log_path)
            restored = json_request(
                base_url,
                f"/api/visit-question-lists/{list_id}?{urlencode({'patient_id': PATIENT_ID})}",
            )["list"]
            questions = restored["questions"]
            assert len(questions) == 2
            saved = next(question for question in questions if question["id"] == first["id"])
            assert saved["text"] == "已修改的问题内容"
            assert saved["topic"] == "乙主题"
            assert saved["communicated"] is True and saved["carried"] is True
            assert saved["source"]["record_id"] == blood_pressure_entry["id"]
            medication_question = next(question for question in questions if question["topic"] == "甲主题")
            assert medication_question["source"]["record_id"] == medication_entry["id"]
            assert medication_question["communicated"] is False
            assert medication_question["carried"] is False
            status, content_type, restored_page = request(
                base_url,
                f"/api/visit-question-lists/{list_id}/print?{urlencode({'patient_id': PATIENT_ID})}",
            )
            assert status == 200 and "html" in content_type
            assert "就诊准备引用的家庭血压记录" in restored_page.decode("utf-8")
            assert "演示用药甲" in restored_page.decode("utf-8")
            assert "每次 1 片" in restored_page.decode("utf-8")
            assert "用药状态：已停用" in restored_page.decode("utf-8")
        finally:
            stop_server(process)

    print("就诊问题清单冒烟验证通过：已通过真实工作台完成患者关联、问题编辑/删除、分主题打印和重启恢复。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
