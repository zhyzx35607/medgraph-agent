#!/usr/bin/env python3
"""启动真实工作台并验证虚构记录的就诊时间线、来源和打印页。"""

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
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
PATIENT_ID = "demo-linlan"


def request(
    base_url: str,
    path: str,
    payload: dict | None = None,
    *,
    expected_status: int = 200,
    method: str | None = None,
) -> tuple[str, bytes]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json, text/html, text/plain, */*"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    url = path if path.startswith(("http://", "https://")) else base_url + path
    try:
        response = urlopen(Request(url, data=body, headers=headers, method=method), timeout=10)
    except HTTPError as error:
        if error.code != expected_status:
            raise AssertionError(f"请求 {url} 返回 HTTP {error.code}，预期 {expected_status}") from error
        return error.headers.get_content_type(), error.read()
    with response:
        if response.status != expected_status:
            raise AssertionError(f"请求 {url} 返回 HTTP {response.status}，预期 {expected_status}")
        return response.headers.get_content_type(), response.read()


def encoded_query(**values: str | list[str]) -> str:
    pairs = [(key, value) for key, value in values.items() for value in (value if isinstance(value, list) else [value])]
    return urlencode(pairs)


def start_workbench(port: int, environment: dict[str, str], log_path: Path) -> subprocess.Popen:
    with log_path.open("a", encoding="utf-8") as log_file:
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
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )


def wait_for_workbench(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 90
    while True:
        if process.poll() is not None:
            output = "\n".join(log_path.read_text(encoding="utf-8").splitlines()[-40:])
            raise AssertionError(f"工作台进程提前退出：{process.returncode}\n{output}")
        try:
            request(base_url, "/api/health")
            return
        except (OSError, URLError):
            if time.monotonic() >= deadline:
                output = "\n".join(log_path.read_text(encoding="utf-8").splitlines()[-40:])
                raise AssertionError(f"工作台未能在 90 秒内启动\n{output}")
            time.sleep(0.2)


def stop_workbench(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def main() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix=".visit-timeline-smoke-", dir=ROOT) as temporary_directory:
        scratch = Path(temporary_directory)
        environment = os.environ.copy()
        environment.update(
            {
                "XDG_DATA_HOME": str(scratch / "data"),
                "MEDGRAPH_REPORT_GLOSSARY_PATH": str(scratch / "report-glossaries.json"),
                "MEDGRAPH_SYMPTOM_DIARY_DB": str(scratch / "symptom-diary.sqlite3"),
                "MEDGRAPH_VISIT_QUESTION_LISTS_PATH": str(scratch / "visit-question-lists.json"),
                "MEDGRAPH_MEDICATION_TIMELINE_NOTES": str(scratch / "medication-notes.json"),
                "MEDGRAPH_MEDICATION_LIST_DB": str(scratch / "medication-list.sqlite3"),
                "MEDGRAPH_MEDICATION_CHECKLIST_DB": str(scratch / "medication-checklist.sqlite3"),
                "MEDGRAPH_LAB_RESULT_TRENDS_PATH": str(scratch / "lab-trends.json"),
                "MEDGRAPH_VISIT_TIMELINE_DB": str(scratch / "visit-timeline.sqlite3"),
            }
        )
        log_path = scratch / "workbench.log"
        base_url = f"http://127.0.0.1:{port}"
        process = start_workbench(port, environment, log_path)

        try:
            wait_for_workbench(process, base_url, log_path)

            _, patients_body = request(base_url, "/api/visit-timeline/patients")
            patient_response = json.loads(patients_body)
            patients = patient_response if isinstance(patient_response, list) else patient_response["patients"]
            patient = next(item for item in patients if item["patient_id"] == PATIENT_ID)
            assert "虚构" in patient["name"]

            _, lab_body = request(
                base_url,
                "/api/lab-result-trends/entries",
                {
                    "patient_id": PATIENT_ID,
                    "date": "2024-03-12",
                    "analyte": "虚构血红蛋白",
                    "value": 13.4,
                    "unit": "g/dL",
                    "institution": "虚构社区医院",
                    "reference_low": 12,
                    "reference_high": 16,
                },
            )
            lab_record = json.loads(lab_body)["record"]
            lab_record_id = f"lab:{lab_record['source_row']}"
            _, symptom_body = request(
                base_url,
                "/api/symptom-diary/entries",
                {
                    "patient_id": PATIENT_ID,
                    "symptom": "虚构头痛",
                    "occurred_at": "2024-03-19T10:30:00",
                    "severity": 3,
                    "duration_minutes": 20,
                    "notes": "仅用于时间线冒烟验证",
                },
            )
            symptom_entry_id = f"symptom:{json.loads(symptom_body)['entry']['id']}"
            request(
                base_url,
                "/api/symptom-diary/entries",
                {
                    "patient_id": PATIENT_ID,
                    "symptom": "范围外记录",
                    "occurred_at": "2024-04-02T08:00:00",
                    "notes": "不应出现在三月筛选中",
                },
            )

            query = encoded_query(
                patient_id=PATIENT_ID,
                start_date="2024-03-01",
                end_date="2024-03-31",
                kind=["lab", "symptom", "medication"],
            )
            _, timeline_body = request(base_url, f"/api/visit-timeline?{query}")
            timeline_response = json.loads(timeline_body)
            records = timeline_response if isinstance(timeline_response, list) else timeline_response["records"]
            by_id = {record["id"]: record for record in records}
            assert lab_record_id in by_id
            assert symptom_entry_id in by_id
            medication_record = next(record for record in records if record["kind"] == "medication")
            assert all("2024-03" in record["date"] for record in records)

            _, medication_list_body = request(
                base_url,
                "/api/medication-list",
                {
                    "patient_id": PATIENT_ID,
                    "medication_name": "烟测个人用药记录",
                    "dose": "虚构剂量不应打印",
                    "frequency": "虚构频次不应打印",
                    "start_date": "2024-03-01",
                    "notes": "烟测用药个人备注",
                },
            )
            medication_entry_id = json.loads(medication_list_body)["entry"]["id"]
            _, question_list_body = request(
                base_url,
                "/api/visit-question-lists",
                {
                    "patient_id": PATIENT_ID,
                    "visit_date": "2024-03-13",
                    "topic": "烟测就诊问题清单",
                },
            )
            question_list_id = json.loads(question_list_body)["list"]["id"]
            _, question_body = request(
                base_url,
                f"/api/visit-question-lists/{question_list_id}/questions",
                {"patient_id": PATIENT_ID, "text": "烟测本人录入的问题"},
            )
            assert "烟测本人录入的问题" in question_body.decode("utf-8")

            personal_records = [
                {
                    "patient_id": PATIENT_ID,
                    "date": "2024-03-11",
                    "kind": "visit",
                    "title": "烟测复诊",
                    "institution": "虚构社区医院",
                    "department": "虚构全科门诊",
                    "summary": "复诊情况稳定",
                    "notes": "记录复诊内容",
                },
                {
                    "patient_id": PATIENT_ID,
                    "date": "2024-03-13",
                    "kind": "exam",
                    "title": "烟测影像检查",
                    "institution": "虚构影像中心",
                    "department": "虚构影像科",
                    "summary": "检查结果待复核",
                    "notes": "检查记录详情",
                    "medication_entry_ids": [medication_entry_id],
                    "visit_question_list_ids": [question_list_id],
                },
                {
                    "patient_id": PATIENT_ID,
                    "date": "2024-03-18",
                    "kind": "treatment",
                    "title": "烟测康复治疗",
                    "institution": "虚构社区医院",
                    "department": "虚构康复科",
                    "summary": "完成一周治疗",
                    "notes": "治疗记录详情",
                },
            ]
            created_entries = []
            for entry in personal_records:
                _, body = request(base_url, "/api/visit-timeline/entries", entry)
                created_entries.append(json.loads(body)["entry"])

            personal_query = encoded_query(
                patient_id=PATIENT_ID,
                start_date="2024-03-01",
                end_date="2024-03-31",
            )
            _, personal_list_body = request(base_url, f"/api/visit-timeline/entries?{personal_query}")
            personal_list = json.loads(personal_list_body)["entries"]
            assert [entry["kind"] for entry in personal_list] == ["visit", "exam", "treatment"]
            patient_query = encoded_query(patient_id=PATIENT_ID)
            exam_query = encoded_query(patient_id=PATIENT_ID, kind="exam")
            _, filtered_personal_body = request(
                base_url, f"/api/visit-timeline/entries?{exam_query}"
            )
            filtered_personal = json.loads(filtered_personal_body)["entries"]
            assert [entry["id"] for entry in filtered_personal] == [created_entries[1]["id"]]
            assert filtered_personal[0]["title"] == "烟测影像检查"

            for entry in created_entries:
                detail_query = encoded_query(patient_id=PATIENT_ID)
                _, detail_body = request(
                    base_url,
                    f"/api/visit-timeline/entries/{entry['id']}?{detail_query}",
                )
                detail = json.loads(detail_body)["entry"]
                assert detail["title"] == entry["title"]
                assert detail["notes"] == entry["notes"]

            _, edit_body = request(
                base_url,
                f"/api/visit-timeline/entries/{created_entries[1]['id']}?{patient_query}",
                {"title": "烟测影像检查已编辑", "notes": "重新打开后仍需保留"},
                expected_status=200,
                method="PATCH",
            )
            edited_entry = json.loads(edit_body)["entry"]
            assert edited_entry["title"] == "烟测影像检查已编辑"
            assert edited_entry["department"] == "虚构影像科"
            assert edited_entry["medication_entry_ids"] == [medication_entry_id]
            assert edited_entry["visit_question_list_ids"] == [question_list_id]
            _, deleted_record_body = request(
                base_url,
                "/api/visit-timeline/entries",
                {
                    "patient_id": PATIENT_ID,
                    "date": "2024-03-20",
                    "kind": "visit",
                    "title": "烟测待删除记录",
                },
            )
            deleted_entry_id = json.loads(deleted_record_body)["entry"]["id"]
            _, _ = request(
                base_url,
                f"/api/visit-timeline/entries/{deleted_entry_id}?{patient_query}",
                expected_status=204,
                method="DELETE",
            )

            lab_only_query = encoded_query(
                patient_id=PATIENT_ID,
                start_date="2024-03-01",
                end_date="2024-03-31",
                kind="lab",
            )
            _, lab_only_body = request(base_url, f"/api/visit-timeline?{lab_only_query}")
            lab_only_response = json.loads(lab_only_body)
            lab_only = lab_only_response if isinstance(lab_only_response, list) else lab_only_response["records"]
            assert [record["id"] for record in lab_only] == [lab_record_id]
            assert lab_only[0]["kind"] == "lab"

            for record_id, expected_text in (
                (lab_record_id, "虚构血红蛋白"),
                (symptom_entry_id, "仅用于时间线冒烟验证"),
                (medication_record["id"], "阿司匹林"),
            ):
                source_url = by_id[record_id]["source_url"]
                _, source_body = request(base_url, source_url)
                assert expected_text in source_body.decode("utf-8")

                if record_id == medication_record["id"]:
                    continue
                parsed_source = urlparse(source_url)
                source_query = parse_qs(parsed_source.query)
                source_query["patient_id"] = ["demo-zhoucen"]
                wrong_patient_url = urlunparse(
                    parsed_source._replace(query=urlencode(source_query, doseq=True))
                )
                _, _ = request(base_url, wrong_patient_url, expected_status=404)

            print_query = encoded_query(
                patient_id=PATIENT_ID,
                start_date="2024-03-01",
                end_date="2024-03-31",
                kind=["lab", "symptom", "medication"],
                record_ids=[lab_record_id, symptom_entry_id],
            )
            content_type, print_body = request(base_url, f"/api/visit-timeline/print?{print_query}")
            print_html = print_body.decode("utf-8")
            assert content_type == "text/html"
            assert patient["name"] in print_html
            assert "2024-03-12" in print_html and "2024-03-19" in print_html
            assert "虚构血红蛋白" in print_html and "虚构头痛" in print_html
            assert "阿司匹林" not in print_html, "打印页不应包含未勾选的用药记录"
            assert "source" in print_html.lower() or "来源" in print_html

            history_query = encoded_query(
                patient_id=PATIENT_ID,
                start_date="2024-03-01",
                end_date="2024-03-31",
            )
            history_type, history_body = request(
                base_url,
                f"/api/visit-timeline/personal-history/print?{history_query}",
            )
            history_html = history_body.decode("utf-8")
            assert history_type == "text/html"
            for expected_text in (
                "烟测复诊",
                "烟测影像检查已编辑",
                "烟测康复治疗",
                "虚构全科门诊",
                "虚构影像科",
                "烟测个人用药记录",
                "烟测用药个人备注",
                "烟测就诊问题清单",
                "烟测本人录入的问题",
            ):
                assert expected_text in history_html, f"个人历史摘要缺少 {expected_text}"
            assert history_html.index("2024-03-11") < history_html.index("2024-03-13")
            assert history_html.index("2024-03-13") < history_html.index("2024-03-18")
            for excluded_text in (
                "烟测待删除记录",
                "虚构血红蛋白",
                "虚构头痛",
                "阿司匹林",
                "虚构剂量不应打印",
                "虚构频次不应打印",
                "诊断建议",
                "剂量建议",
                "治疗建议",
            ):
                assert excluded_text not in history_html, f"个人历史摘要不应包含 {excluded_text}"

            stop_workbench(process)
            process = start_workbench(port, environment, log_path)
            wait_for_workbench(process, base_url, log_path)
            _, reopened_body = request(base_url, f"/api/visit-timeline/entries?{personal_query}")
            reopened_entries = json.loads(reopened_body)["entries"]
            assert [entry["title"] for entry in reopened_entries] == [
                "烟测复诊",
                "烟测影像检查已编辑",
                "烟测康复治疗",
            ]
            assert reopened_entries[1]["notes"] == "重新打开后仍需保留"
            _, reopened_timeline_body = request(
                base_url,
                f"/api/visit-timeline?{encoded_query(patient_id=PATIENT_ID, kind='exam')}",
            )
            reopened_timeline = json.loads(reopened_timeline_body)["records"]
            personal_exam = next(record for record in reopened_timeline if record["kind"] == "exam")
            assert personal_exam["id"] == f"personal:{created_entries[1]['id']}"
            assert personal_exam["title"] == "烟测影像检查已编辑"
            _, page_body = request(base_url, "/")
            assert "我的就诊、检查和治疗记录" in page_body.decode("utf-8")
        except BaseException:
            if log_path.exists():
                output = "\n".join(log_path.read_text(encoding="utf-8").splitlines()[-40:])
                print(output, file=sys.stderr)
            raise
        finally:
            stop_workbench(process)

    print("就诊时间线冒烟验证通过：综合时间线、个人记录增删改查、关联资料、个人历史打印和重启持久化均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
