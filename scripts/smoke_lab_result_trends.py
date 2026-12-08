#!/usr/bin/env python3
"""Start the real workbench and check fictional lab trends, sources, exports, and existing panels."""

from __future__ import annotations

import csv
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from io import StringIO
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def request(base_url: str, path: str, payload: dict | None = None) -> tuple[str, bytes]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json, text/plain, text/csv, */*"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    url = path if path.startswith(("http://", "https://")) else base_url + path
    with urlopen(Request(url, data=body, headers=headers), timeout=10) as response:
        return response.headers.get_content_type(), response.read()


def main() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix="lab-result-trends-smoke-", dir=ROOT) as scratch:
        environment = os.environ.copy()
        environment["MEDGRAPH_MEDICATION_TIMELINE_NOTES"] = str(Path(scratch) / "med-notes.json")
        environment["MEDGRAPH_SYMPTOM_DIARY_DB"] = str(Path(scratch) / "diary.sqlite3")
        log_descriptor, log_name = tempfile.mkstemp(prefix="medgraph-lab-trends-", suffix=".log", dir="/tmp")
        os.close(log_descriptor)
        server_log_path = Path(log_name)
        server_log = server_log_path.open("w", encoding="utf-8")
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "medgraph_agent.web.app:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT,
            env=environment,
            stdout=server_log,
            stderr=subprocess.STDOUT,
        )
        server_log.close()
        base_url = f"http://127.0.0.1:{port}"
        try:
            deadline = time.monotonic() + 90
            last_error = ""
            while True:
                if process.poll() is not None:
                    log_tail = "\n".join(server_log_path.read_text(encoding="utf-8").splitlines()[-40:])
                    raise AssertionError(
                        f"工作台进程提前退出：{process.returncode}；日志文件：{server_log_path}\n{log_tail}"
                    )
                try:
                    request(base_url, "/api/health")
                    break
                except (OSError, URLError) as error:
                    last_error = str(error)
                    if time.monotonic() >= deadline:
                        log_tail = "\n".join(server_log_path.read_text(encoding="utf-8").splitlines()[-40:])
                        raise AssertionError(
                            f"工作台在 90 秒内未启动：{last_error}；日志文件：{server_log_path}\n{log_tail}"
                        )
                    time.sleep(0.2)

            _, page = request(base_url, "/")
            assert b"labResultTrendPanel" in page and b"/static/app.js" in page
            _, patient_data = request(base_url, "/api/lab-result-trends/patients")
            patient = json.loads(patient_data)["patients"][0]
            assert patient["patient_id"] == "demo-linlan" and "虚构" in patient["name"]
            _, trend_data = request(base_url, f"/api/lab-result-trends?patient_id={patient['patient_id']}")
            records = json.loads(trend_data)["records"]
            assert len(records) == 9
            for record in records:
                _, source = request(base_url, record["source_url"])
                source_text = source.decode("utf-8")
                assert record["source_row"] in source_text and record["date"] in source_text
                if record["result_kind"] == "qualitative":
                    assert record["qualitative_value"] in source_text
                elif record["result_kind"] == "numeric":
                    assert record["source_quote"] in source_text

            hemoglobin = [row for row in records if row["analyte"] == "血红蛋白"]
            assert {row["unit"] for row in hemoglobin} == {"g/dL", "g/L"}
            assert [row["reference_display"] for row in hemoglobin if row["unit"] == "g/dL"] == [
                "12.0–16.0 g/dL", "11.5–15.5 g/dL", "12.0–16.0 g/dL"
            ]
            urine = [row for row in records if row["analyte"] == "尿蛋白"]
            assert [row["result_kind"] for row in urine] == [
                "numeric", "qualitative", "missing", "numeric", "qualitative"
            ]

            _, export = request(
                base_url,
                f"/api/lab-result-trends/export?patient_id={patient['patient_id']}&analyte=%E5%B0%BF%E8%9B%8B%E7%99%BD",
            )
            rows = list(csv.DictReader(StringIO(export.decode("utf-8-sig"))))
            assert list(rows[0]) == ["采样日期", "检验指标", "检验结果", "单位", "参考范围", "来源报告", "来源记录"]
            assert [row["检验结果"] for row in rows] == ["0.10", "微量", "", "0.08", "阴性"]

            _, medication = request(base_url, "/api/medication-timeline?patient_id=demo-linlan")
            assert json.loads(medication)["records"]
            _, fixture = request(base_url, "/api/visit-summary/sample")
            summary = json.loads(fixture)["records"]
            _, summary_data = request(
                base_url,
                "/api/visit-summary",
                {"records": summary, "start_date": "2024-10-10", "end_date": "2024-10-13"},
            )
            assert json.loads(summary_data)["packet"]["sources"]
            print("工作台趋势、9 条来源跳转、单位/缺值/定性记录、中文导出、用药时间线和就诊摘要均通过。")
            print(f"工作台日志：{server_log_path}")
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
