#!/usr/bin/env python3
"""HTTP smoke test for symptom diary entry, trend, persistence, and export flows."""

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
START_DATE = "2026-04-01"
END_DATE = "2026-04-06"


def request(base_url: str, path: str, method: str = "GET", body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = Request(
        f"{base_url}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urlopen(req, timeout=8) as response:
            payload = response.read()
    except HTTPError as exc:
        raise AssertionError(f"{method} {path}: HTTP {exc.code}: {exc.read().decode()}") from exc
    except URLError as exc:
        raise AssertionError(f"{method} {path}: {exc}") from exc
    return json.loads(payload) if payload else {}


def read_text(base_url: str, path: str) -> str:
    with urlopen(f"{base_url}{path}", timeout=8) as response:
        return response.read().decode("utf-8")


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
    for _ in range(60):
        if process.poll() is not None:
            raise AssertionError(f"MedGraph server exited with status {process.returncode}")
        try:
            if request(base_url, "/api/health").get("status") == "ok":
                return
        except AssertionError:
            pass
        time.sleep(0.25)
    raise AssertionError("MedGraph server did not become ready")


def stop(process: subprocess.Popen) -> None:
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def assert_safe_patient_report(summary: str) -> None:
    assert "patient-reported" in summary.lower(), "export must label observations as patient-reported"
    prohibited = re.compile(r"\b(diagnos\w*|prescrib\w*|treatment recommendations?)\b", re.IGNORECASE)
    assert not prohibited.search(summary), "deterministic diary export must not add diagnostic or prescribing text"


def main() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"

    with tempfile.TemporaryDirectory(prefix="medgraph-symptom-diary-") as temporary:
        db_path = Path(temporary) / "symptom-diary.sqlite3"
        server = boot(db_path, port)
        try:
            wait_until_ready(server, base_url)
            app_js = read_text(base_url, "/static/app.js")
            assert (
                "/api/symptom-diary/entries" in app_js
                and 'href="#symptom-entry-${escapeText(point.entry_id)}"' in app_js
                and 'id="symptom-entry-${escapeText(entry.id)}"' in app_js
                and "yFor(point.severity)" in app_js
                and "${point.severity}/10" in app_js
                and "new Blob([data.markdown]" in app_js
                and "link.download = `symptom-visit-summary-" in app_js
            ), (
                "the served workbench must plot source-linked severities and download the summary"
            )

            def create(**entry: object) -> dict:
                result = request(base_url, "/api/symptom-diary/entries", "POST", entry)
                return result["entry"]

            first = create(
                symptom="Headache", occurred_at="2026-04-01T08:30:00Z", severity=3,
                duration_minutes=30, notes="After a long video call.",
            )
            corrected = create(
                symptom="Headache", occurred_at="2026-04-03T14:15:00Z", severity=7,
                duration_minutes=60, notes="Initial note: bright light felt uncomfortable.",
            )
            latest = create(
                symptom="Headache", occurred_at="2026-04-06T10:00:00Z", severity=2,
                duration_minutes=20, notes="Brief; I rested afterward.",
            )
            unscored = create(
                symptom="Nausea", occurred_at="2026-04-04T18:20:00Z", severity=None,
                duration_minutes=10, notes="Started during the bus ride home.",
            )
            outside = create(
                symptom="Headache", occurred_at="2026-04-08T09:00:00Z", severity=9,
                duration_minutes=None, notes="Outside the selected period.",
            )
            disposable = create(
                symptom="Cough", occurred_at="2026-04-05T12:00:00Z", severity=1,
                duration_minutes=None, notes="Entry used to verify deletion.",
            )

            patch = {"severity": 6, "notes": "More noticeable in bright light; corrected entry."}
            edited = request(
                base_url, f"/api/symptom-diary/entries/{corrected['id']}", "PATCH", patch
            )["entry"]
            assert edited["severity"] == 6 and edited["notes"] == patch["notes"]
            request(base_url, f"/api/symptom-diary/entries/{disposable['id']}", "DELETE")

            query = urlencode({"start_date": START_DATE, "end_date": END_DATE})
            listed = request(base_url, f"/api/symptom-diary/entries?{query}")
            entries = listed["entries"]
            by_id = {entry["id"]: entry for entry in entries}
            assert set(by_id) == {first["id"], corrected["id"], latest["id"], unscored["id"]}
            assert by_id[corrected["id"]]["severity"] == 6
            assert by_id[corrected["id"]]["notes"] == patch["notes"]
            assert by_id[unscored["id"]]["severity"] is None
            assert disposable["id"] not in by_id and outside["id"] not in by_id

            headache, = [trend for trend in listed["trends"] if trend["symptom"].lower() == "headache"]
            points = headache["points"]
            assert [(point["occurred_at"], point["severity"]) for point in points] == [
                ("2026-04-01T08:30:00+00:00", 3),
                ("2026-04-03T14:15:00+00:00", 6),
                ("2026-04-06T10:00:00+00:00", 2),
            ]
            assert [point["entry_id"] for point in points] == [first["id"], corrected["id"], latest["id"]]
            assert all(point["entry_id"] in by_id for point in points)
            assert all(point["severity"] is not None for trend in listed["trends"] for point in trend["points"])

            summary_request = {
                "start_date": START_DATE,
                "end_date": END_DATE,
                "selected_entry_ids": [first["id"], corrected["id"], unscored["id"]],
            }
            report = request(base_url, "/api/symptom-diary/summary", "POST", summary_request)
            summary = report["markdown"]
            assert request(base_url, "/api/symptom-diary/summary", "POST", summary_request)["markdown"] == summary
            assert_safe_patient_report(summary)
            for expected in (
                "Date range: 2026-04-01 to 2026-04-06", "Total observations: 4",
                "Headache", "Entries: 3", "First observation: 2026-04-01T08:30:00+00:00; severity 3/10",
                "Latest observation: 2026-04-06T10:00:00+00:00; severity 2/10",
                "After a long video call.", patch["notes"],
                "Nausea", "severity not recorded", "Started during the bus ride home.",
            ):
                assert expected in summary, f"export is missing expected observation: {expected}"
            assert "Initial note" not in summary and "Outside the selected period" not in summary
            assert "Brief; I rested afterward." not in summary, "unchecked notes must stay out of the export"

            stop(server)
            server = boot(db_path, port)
            wait_until_ready(server, base_url)
            restored_list = request(base_url, f"/api/symptom-diary/entries?{query}")
            restored = next(entry for entry in restored_list["entries"] if entry["id"] == corrected["id"])
            assert restored["severity"] == 6 and restored["notes"] == patch["notes"]
            assert len(restored_list["entries"]) == 4
            print("Symptom diary smoke passed: create, correction, deletion, dated trends, patient summary, and restart persistence.")
        finally:
            if server.poll() is None:
                stop(server)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
