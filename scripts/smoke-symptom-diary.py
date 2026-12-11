#!/usr/bin/env python3
"""真实 HTTP 服务冒烟：症状日记录入、筛选、重启、打印与 CSV 导出。"""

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
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
PATIENT = "demo-linlan"
OTHER_PATIENT = "demo-zhoucen"
START_DATE = "2026-04-01"
END_DATE = "2026-04-03"


def request(base_url: str, path: str, method: str = "GET", body: dict | None = None) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = Request(
        f"{base_url}{path}", data=data, method=method,
        headers={"Content-Type": "application/json; charset=utf-8"} if data is not None else {},
    )
    try:
        with urlopen(req, timeout=10) as response:
            payload = response.read()
    except (HTTPError, URLError) as exc:
        detail = exc.read().decode("utf-8", errors="replace") if isinstance(exc, HTTPError) else str(exc)
        raise AssertionError(f"{method} {path}: {detail}") from exc
    return json.loads(payload) if payload else {}


def fetch(base_url: str, path: str) -> tuple[bytes, dict[str, str]]:
    with urlopen(f"{base_url}{path}", timeout=10) as response:
        return response.read(), {key.lower(): value for key, value in response.headers.items()}


def boot(db_path: Path, port: int) -> subprocess.Popen:
    environment = os.environ.copy()
    environment["MEDGRAPH_SYMPTOM_DIARY_DB"] = str(db_path)
    return subprocess.Popen(
        [sys.executable, "-m", "medgraph_agent.cli", "serve", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )


def wait_until_ready(process: subprocess.Popen, base_url: str) -> None:
    for _ in range(240):
        if process.poll() is not None:
            raise AssertionError(f"MedGraph 服务退出，状态码：{process.returncode}")
        try:
            if request(base_url, "/api/health").get("status") == "ok":
                return
        except AssertionError:
            pass
        time.sleep(0.25)
    raise AssertionError("MedGraph 服务未能启动")


def stop(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def main() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    date_query = urlencode({"patient_id": PATIENT, "start_date": START_DATE, "end_date": END_DATE})

    with tempfile.TemporaryDirectory(prefix="medgraph-symptom-diary-") as temporary:
        db_path = Path(temporary) / "symptom-diary.sqlite3"
        server = boot(db_path, port)
        try:
            wait_until_ready(server, base_url)
            page, _ = fetch(base_url, "/")
            app_js, _ = fetch(base_url, "/static/app.js")
            page_text = page.decode("utf-8")
            js_text = app_js.decode("utf-8")
            assert 'lang="zh-CN"' in page_text
            assert "用户自述" in page_text and "程度参考：0 无影响；1–3 轻微" in page_text
            assert "printDiaryBtn" in page_text and "printDiaryVisitBtn" in page_text and "exportDiaryCsvBtn" in page_text
            assert "/api/symptom-diary/export?" in js_text
            patients = request(base_url, "/api/symptom-diary/patients")["patients"]
            assert {patient["patient_id"] for patient in patients} == {PATIENT, OTHER_PATIENT}

            def create(patient_id: str, symptom: str, occurred_at: str, severity: int,
                       duration_minutes: int, notes: str) -> dict:
                return request(base_url, "/api/symptom-diary/entries", "POST", {
                    "patient_id": patient_id,
                    "symptom": symptom,
                    "occurred_at": occurred_at,
                    "severity": severity,
                    "duration_minutes": duration_minutes,
                    "notes": notes,
                })["entry"]

            first = create(PATIENT, "头痛", "2026-04-01T08:30:00Z", 3, 30, "视频会议后额头发胀。")
            repeat = create(PATIENT, "头痛", "2026-04-01T20:45:00Z", 5, 45, "晚上又发作一次。")
            dizzy = create(PATIENT, "眩晕", "2026-04-02T11:00:00Z", 4, 10, "起身时短暂发晕。")
            edited = create(PATIENT, "头痛", "2026-04-03T15:00:00Z", 7, 50, "午后头痛，原先记为七分。")
            last_dizzy = create(PATIENT, "眩晕", "2026-04-03T15:15:00Z", 2, 5, "休息后减轻。")
            deleted = create(PATIENT, "咳嗽", "2026-04-02T13:00:00Z", 1, 2, "随后删除的虚构记录。")
            another_patient = create(OTHER_PATIENT, "头痛", "2026-04-02T09:00:00Z", 9, 90, "另一位虚构患者的记录。")
            request(
                base_url,
                f"/api/symptom-diary/entries/{deleted['id']}?patient_id={PATIENT}",
                "DELETE",
            )

            revised = request(
                base_url,
                f"/api/symptom-diary/entries/{edited['id']}?patient_id={PATIENT}",
                "PATCH",
                {"severity": 6, "notes": "午后头痛，修改为六分。"},
            )["entry"]
            assert revised["severity"] == 6 and revised["notes"] == "午后头痛，修改为六分。"

            scoped = request(base_url, f"/api/symptom-diary/entries?{date_query}")
            rows = {row["id"]: row for row in scoped["entries"]}
            assert set(rows) == {first["id"], repeat["id"], dizzy["id"], edited["id"], last_dizzy["id"]}
            assert another_patient["id"] not in rows
            headache_only = request(
                base_url,
                f"/api/symptom-diary/entries?{date_query}&symptom={urlencode({'symptom': '头痛'}).split('=')[1]}",
            )
            assert {row["id"] for row in headache_only["entries"]} == {first["id"], repeat["id"], edited["id"]}
            trend = next(item for item in headache_only["trends"] if item["symptom"] == "头痛")
            assert [(point["entry_id"], point["severity"]) for point in trend["points"]] == [
                (first["id"], 3), (repeat["id"], 5), (edited["id"], 6),
            ]

            printed, print_headers = fetch(
                base_url,
                f"/api/symptom-diary/export?{date_query}&format=html",
            )
            print_html = printed.decode("utf-8")
            assert "text/html" in print_headers.get("content-type", "")
            assert "@media print" in print_html and "症状日记原始记录（用户自述）" in print_html
            assert "以下内容为患者本人记录" in print_html and "<table>" in print_html
            assert "午后头痛，修改为六分。" in print_html and "视频会议后额头发胀。" in print_html
            assert "另一位虚构患者的记录" not in print_html and "诊断" not in print_html

            visit_query = urlencode({
                "patient_id": PATIENT, "start_date": START_DATE, "end_date": END_DATE,
                "symptom": "头痛", "format": "visit",
            })
            visit_page, visit_headers = fetch(
                base_url, f"/api/symptom-diary/export?{visit_query}",
            )
            visit_html = visit_page.decode("utf-8")
            assert "text/html" in visit_headers.get("content-type", "")
            assert "症状日记就诊携带页" in visit_html and "症状变化时间线" in visit_html
            assert "按症状概览" in visit_html and "记录次数" in visit_html and "@media print" in visit_html
            assert "不构成诊断结论或医疗建议" in visit_html and "打印或另存为 PDF" in visit_html
            assert "午后头痛，修改为六分。" in visit_html and "视频会议后额头发胀。" in visit_html
            assert "眩晕" not in visit_html and "另一位虚构患者的记录" not in visit_html

            csv_bytes, csv_headers = fetch(
                base_url,
                f"/api/symptom-diary/export?{date_query}&format=csv",
            )
            csv_text = csv_bytes.decode("utf-8-sig")
            assert csv_bytes.startswith(b"\xef\xbb\xbf") and "text/csv" in csv_headers.get("content-type", "")
            assert "用户自述" in csv_text and "记录时间" in csv_text and "主观影响程度" in csv_text
            assert "午后头痛，修改为六分。" in csv_text and "2026-04-03T15:00:00+00:00" in csv_text
            assert "另一位虚构患者的记录" not in csv_text

            stop(server)
            server = boot(db_path, port)
            wait_until_ready(server, base_url)
            restored = request(base_url, f"/api/symptom-diary/entries?{date_query}")
            restored_rows = {row["id"]: row for row in restored["entries"]}
            assert restored_rows[edited["id"]]["severity"] == 6
            assert restored_rows[edited["id"]]["notes"] == "午后头痛，修改为六分。"
            reopened_html, _ = fetch(base_url, f"/api/symptom-diary/export?{date_query}&format=html")
            assert "午后头痛，修改为六分。" in reopened_html.decode("utf-8")
            print("症状日记冒烟通过：真实服务页面文案、跨日多症状记录、编辑筛选、趋势一致、患者隔离、重启、原始记录/就诊携带页打印和 CSV。")
        finally:
            if server.poll() is None:
                stop(server)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
