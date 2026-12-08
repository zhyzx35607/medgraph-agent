#!/usr/bin/env python3
"""Start the real workbench and check fictional lab trends, sources, exports, and existing panels."""

from __future__ import annotations

import csv
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from io import StringIO
from pathlib import Path
from urllib.parse import urlencode
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def render_lab_result_table(client_script: bytes, records: list[dict]) -> str | None:
    """Run the UI's table renderer when Node.js is available and return its HTML."""
    node = shutil.which("node")
    if not node:
        return None

    source = client_script.decode("utf-8")
    escape_start = source.index("  const markupEscapes =")
    escape_end = source.index("\n", source.index("  const escapeText =", escape_start))
    table_start = source.index("  function labResultTable(")
    table_end = source.index("\n  function renderLabTrendChart", table_start)
    renderer = source[escape_start:escape_end] + "\n" + source[table_start:table_end]
    program = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const records = input.records;
const context = { records };
vm.runInNewContext(input.renderer + "\nglobalThis.printTable = labResultTable(records, false);", context);
process.stdout.write(context.printTable);
"""
    completed = subprocess.run(
        [node, "-e", program],
        input=json.dumps({"renderer": renderer, "records": records}, ensure_ascii=False),
        capture_output=True,
        check=True,
        text=True,
        encoding="utf-8",
    )
    return completed.stdout


def request(
    base_url: str,
    path: str,
    payload: dict | None = None,
    *,
    method: str | None = None,
) -> tuple[str, bytes]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json, text/plain, text/csv, */*"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    url = path if path.startswith(("http://", "https://")) else base_url + path
    with urlopen(Request(url, data=body, headers=headers, method=method), timeout=10) as response:
        return response.headers.get_content_type(), response.read()


def main() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix="lab-result-trends-smoke-", dir=ROOT) as scratch:
        environment = os.environ.copy()
        environment["MEDGRAPH_MEDICATION_TIMELINE_NOTES"] = str(Path(scratch) / "med-notes.json")
        environment["MEDGRAPH_SYMPTOM_DIARY_DB"] = str(Path(scratch) / "diary.sqlite3")
        environment["MEDGRAPH_LAB_RESULT_TRENDS_PATH"] = str(Path(scratch) / "lab-trends.json")
        log_descriptor, log_name = tempfile.mkstemp(
            prefix="medgraph-lab-trends-", suffix=".log", dir=scratch
        )
        os.close(log_descriptor)
        server_log_path = Path(log_name)
        base_url = f"http://127.0.0.1:{port}"

        def start_workbench() -> subprocess.Popen:
            with server_log_path.open("w", encoding="utf-8") as server_log:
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
                    stdout=server_log,
                    stderr=subprocess.STDOUT,
                )

        def stop_workbench(process: subprocess.Popen) -> None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

        def wait_for_workbench(process: subprocess.Popen) -> None:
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
                    return
                except (OSError, URLError) as error:
                    last_error = str(error)
                    if time.monotonic() >= deadline:
                        log_tail = "\n".join(server_log_path.read_text(encoding="utf-8").splitlines()[-40:])
                        raise AssertionError(
                            f"工作台在 90 秒内未启动：{last_error}；日志文件：{server_log_path}\n{log_tail}"
                        )
                    time.sleep(0.2)

        process = start_workbench()
        try:
            wait_for_workbench(process)

            _, page = request(base_url, "/")
            assert b"labResultTrendPanel" in page and b"/static/app.js" in page
            assert "仅整理原始记录，不生成诊断或用药建议".encode("utf-8") in page
            assert b"printLabTrendBtn" in page and b"saveLabTrendCsvBtn" in page
            _, client_script = request(base_url, "/static/app.js")
            assert b"window.print()" in client_script and b"lab-trend-unit" in client_script
            assert b"record.unit === unit" in client_script
            _, stylesheet = request(base_url, "/static/style.css")
            assert b"@media print" in stylesheet and b"#labResultTrendPanel .lab-trend-table" in stylesheet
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
            assert list(rows[0]) == ["采样日期", "检验指标", "检验结果", "单位", "检验机构", "参考范围", "来源报告", "来源记录"]
            assert [row["检验结果"] for row in rows] == ["0.10", "微量", "", "0.08", "阴性"]

            alias = "白蛋白（模拟录入名称）"
            canonical = "白蛋白"
            manual_payload = {
                "patient_id": patient["patient_id"],
                "date": "2025-02-05",
                "analyte": alias,
                "value": "4.2",
                "unit": "g/dL",
                "institution": "虚构市医学中心",
                "reference_low": 3.5,
                "reference_high": 5.0,
                "reference_text": "3.5–5.0 g/dL",
            }
            _, manual_response = request(
                base_url, "/api/lab-result-trends/entries", manual_payload
            )
            manual = json.loads(manual_response)["record"]
            assert manual["original_analyte"] == alias
            assert manual["reference_display"] == "3.5–5.0 g/dL"
            _, reference_edit_response = request(
                base_url,
                f"/api/lab-result-trends/entries/{manual['record_id']}",
                {
                    "reference_low": 3.6,
                    "reference_high": 4.8,
                    "reference_text": "3.6–4.8 g/dL",
                },
                method="PATCH",
            )
            manual = json.loads(reference_edit_response)["record"]
            assert manual["reference_display"] == "3.6–4.8 g/dL"
            assert (manual["reference_low"], manual["reference_high"]) == (3.6, 4.8)
            _, manual_source = request(base_url, manual["source_url"])
            assert "2025-02-05" in manual_source.decode("utf-8")
            assert "3.6–4.8 g/dL" in manual_source.decode("utf-8")
            assert "虚构市医学中心" in manual_source.decode("utf-8")
            _, canonical_response = request(
                base_url,
                "/api/lab-result-trends/entries",
                {
                    "patient_id": patient["patient_id"],
                    "date": "2025-02-06",
                    "analyte": canonical,
                    "value": "42",
                    "unit": "g/L",
                    "institution": "虚构市医学中心",
                    "reference_low": 35,
                    "reference_high": 50,
                    "reference_text": "35-50 g/L",
                },
            )
            canonical_record = json.loads(canonical_response)["record"]
            assert canonical_record["original_analyte"] == canonical
            assert canonical_record["reference_display"] == "35-50 g/L"

            csv_text = (
                "date,analyte,value,unit,institution,reference_low,reference_high,reference_range,source_row\n"
                "2025-04-03,肌酐,0.90,mg/dL,虚构市医学中心,0.55,1.02,0.55-1.02 mg/dL,FICTIONAL-CREA-003\n"
                "2025-01-10,肌酐,0.82,mg/dL,虚构市医学中心,0.53,0.97,0.53-0.97 mg/dL,FICTIONAL-CREA-001\n"
                "2025-03-01,肌酐,0.86,mg/dL,虚构市医学中心,0.54,1.00,0.54-1.00 mg/dL,FICTIONAL-CREA-002\n"
                "2025-02-12,肌酐,0.84,mg/dL,虚构市医学中心,0.52,0.98,0.52-0.98 mg/dL,FICTIONAL-CREA-004\n"
                "2025-05-06,肌酐,79,µmol/L,虚构市医学中心,44,97,44-97 µmol/L,FICTIONAL-CREA-005\n"
            )
            _, preview_response = request(
                base_url,
                "/api/lab-result-trends/import/preview",
                {
                    "patient_id": patient["patient_id"],
                    "filename": "原创虚构检验记录.csv",
                    "csv_text": csv_text,
                },
            )
            preview = json.loads(preview_response)
            assert len(preview["records"]) == 5
            assert [row["date"] for row in preview["records"]] == [
                "2025-04-03", "2025-01-10", "2025-03-01", "2025-02-12", "2025-05-06"
            ]
            assert preview["records"][0]["value"] == 0.9
            assert preview["records"][0]["institution"] == "虚构市医学中心"
            assert preview["records"][0]["reference_display"] == "0.55-1.02 mg/dL"
            _, save_response = request(
                base_url,
                "/api/lab-result-trends/import/save",
                {"patient_id": patient["patient_id"], "preview_id": preview["preview_id"]},
            )
            imported_records = json.loads(save_response)["records"]
            assert len(imported_records) == 5
            imported = next(
                record for record in imported_records
                if record["original_source_row"] == "FICTIONAL-CREA-001"
            )
            assert imported["reference_display"] == "0.53-0.97 mg/dL"
            assert imported["institution"] == "虚构市医学中心"

            def lab_records(analyte: str) -> list[dict]:
                query = urlencode({"patient_id": patient["patient_id"], "analyte": analyte})
                _, response = request(base_url, f"/api/lab-result-trends?{query}")
                return json.loads(response)["records"]

            creatinine = lab_records("肌酐")
            by_unit = {
                unit: [record for record in creatinine if record["unit"] == unit]
                for unit in {record["unit"] for record in creatinine}
            }
            assert set(by_unit) == {"mg/dL", "µmol/L"}
            assert [record["date"] for record in by_unit["mg/dL"]] == [
                "2025-01-10", "2025-02-12", "2025-03-01", "2025-04-03"
            ]
            assert [record["date"] for record in by_unit["µmol/L"]] == ["2025-05-06"]
            assert [record["reference_display"] for record in by_unit["mg/dL"]] == [
                "0.53-0.97 mg/dL", "0.52-0.98 mg/dL", "0.54-1.00 mg/dL", "0.55-1.02 mg/dL"
            ]
            assert [record["reference_display"] for record in by_unit["µmol/L"]] == [
                "44-97 µmol/L"
            ]

            assert [row["original_analyte"] for row in lab_records(alias)] == [alias]
            assert [row["original_analyte"] for row in lab_records(canonical)] == [canonical]
            _, imported_source = request(base_url, imported["source_url"])
            assert "2025-01-10" in imported_source.decode("utf-8")
            assert "FICTIONAL-CREA-001" in imported_source.decode("utf-8")

            _, merge_response = request(
                base_url,
                "/api/lab-result-trends/synonyms",
                {
                    "patient_id": patient["patient_id"],
                    "source_analyte": alias,
                    "target_analyte": canonical,
                },
            )
            assert json.loads(merge_response)["mapping"]["target_analyte"] == canonical
            merged = lab_records(canonical)
            assert {row["original_analyte"] for row in merged} == {alias, canonical}
            assert {row["unit"] for row in merged} == {"g/dL", "g/L"}
            assert {row["reference_display"] for row in merged} == {
                "3.6–4.8 g/dL", "35-50 g/L"
            }

            _, edit_response = request(
                base_url,
                f"/api/lab-result-trends/entries/{imported['record_id']}",
                {"date": "2024-12-31", "value": "0.80"},
                method="PATCH",
            )
            edited = json.loads(edit_response)["record"]
            assert edited["date"] == "2024-12-31" and edited["value"] == 0.8
            assert edited["reference_display"] == "0.53-0.97 mg/dL"
            assert [record["date"] for record in lab_records("肌酐") if record["unit"] == "mg/dL"] == [
                "2024-12-31", "2025-02-12", "2025-03-01", "2025-04-03"
            ]

            _, merged_export = request(
                base_url,
                "/api/lab-result-trends/export?"
                + urlencode({"patient_id": patient["patient_id"], "analyte": "肌酐"}),
            )
            exported = list(csv.DictReader(StringIO(merged_export.decode("utf-8-sig"))))
            assert len(exported) == 5
            assert {row["单位"] for row in exported} == {"mg/dL", "µmol/L"}
            assert {row["参考范围"] for row in exported} == {
                "0.53-0.97 mg/dL", "0.52-0.98 mg/dL", "0.54-1.00 mg/dL",
                "0.55-1.02 mg/dL", "44-97 µmol/L"
            }
            assert {row["检验机构"] for row in exported} == {"虚构市医学中心"}
            assert {row["检验结果"] for row in exported} == {"0.80", "0.84", "0.86", "0.90", "79"}

            _, printable_styles = request(base_url, "/static/style.css")
            assert b"#labResultTrendPanel .lab-trend-table-section" in printable_styles
            assert b'class="lab-trend-table"' in client_script
            assert "来源报告 / 原始记录".encode("utf-8") in client_script

            stop_workbench(process)
            process = start_workbench()
            wait_for_workbench(process)
            persisted_creatinine = lab_records("肌酐")
            persisted_edited = next(
                record for record in persisted_creatinine
                if record["record_id"] == imported["record_id"]
            )
            assert persisted_edited["date"] == "2024-12-31"
            assert persisted_edited["value"] == 0.8
            assert persisted_edited["result_text"] == "0.80"
            assert persisted_edited["reference_display"] == "0.53-0.97 mg/dL"
            assert {record["original_analyte"] for record in lab_records(canonical)} == {
                alias, canonical
            }
            _, persisted_source = request(base_url, persisted_edited["source_url"])
            assert "2024-12-31" in persisted_source.decode("utf-8")
            assert "FICTIONAL-CREA-001" in persisted_source.decode("utf-8")

            print_records = lab_records("肌酐")
            assert len(print_records) == 5
            assert [record["date"] for record in print_records] == [
                "2024-12-31", "2025-02-12", "2025-03-01", "2025-04-03", "2025-05-06"
            ]
            print_table = render_lab_result_table(client_script, print_records)
            if print_table is not None:
                assert print_table.count("<tr>") == 6
                assert "本次报告参考范围" in print_table
                for record in print_records:
                    for value in (
                        record["date"],
                        record["result_text"],
                        record["unit"],
                        record["institution"],
                        record["reference_display"],
                        record["report_title"],
                        record["source_row"],
                    ):
                        assert value in print_table
                    assert f'href="{record["source_url"]}"' in print_table
                rendered_dates = [
                    print_table.index(f'<td>{record["date"]}</td>')
                    for record in print_records
                ]
                assert rendered_dates == sorted(rendered_dates)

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
            print(
                "工作台趋势、来源跳转、四次同单位与一次异单位导入、日期排序和逐次参考范围、"
                "手动录入、CSV 预览与保存、明确合并、编辑重启持久化、中文导出及"
                + ("实际渲染的打印明细来源核对" if print_table is not None else "打印样式入口核对")
                + "均通过。"
            )
        finally:
            if process.poll() is None:
                stop_workbench(process)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
