"""个人就诊时间线的持久化与 API 冒烟测试。"""

from urllib.parse import urlparse

from fastapi.testclient import TestClient

from medgraph_agent.web.app import create_app


def test_personal_visit_records_filter_detail_edit_delete_and_reopen(tmp_path):
    database = tmp_path / "visit-timeline.sqlite3"
    patient_id = "demo-linlan"
    entries = [
        {"date": "2026-05-01", "kind": "visit", "title": "烟测复诊", "summary": "复诊摘要"},
        {"date": "2026-05-03", "kind": "exam", "title": "烟测检查", "summary": "检查结果"},
        {"date": "2026-05-02", "kind": "treatment", "title": "烟测治疗", "summary": "治疗经过"},
    ]

    with TestClient(create_app(visit_timeline_path=database)) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert all(
            element_id in page.text
            for element_id in (
                'id="personalVisitRecordForm"',
                'id="personalVisitKindFilter"',
                'id="personalVisitDetailDialog"',
            )
        )

        created = []
        for entry in entries:
            response = client.post(
                "/api/visit-timeline/entries",
                json={"patient_id": patient_id, **entry},
            )
            assert response.status_code == 200
            created.append(response.json()["entry"])

        listing = client.get(
            "/api/visit-timeline/entries", params={"patient_id": patient_id}
        ).json()["entries"]
        assert [entry["kind"] for entry in listing] == ["visit", "treatment", "exam"]
        exam_entries = client.get(
            "/api/visit-timeline/entries",
            params={"patient_id": patient_id, "kind": "exam"},
        ).json()["entries"]
        assert [entry["title"] for entry in exam_entries] == ["烟测检查"]

        filtered = client.get(
            "/api/visit-timeline",
            params=[
                ("patient_id", patient_id),
                ("start_date", "2026-05-01"),
                ("end_date", "2026-05-03"),
                ("kind", "exam"),
            ],
        ).json()["records"]
        assert [entry["title"] for entry in filtered if entry["title"].startswith("烟测")] == [
            "烟测检查"
        ]

        exam = created[1]
        detail = client.get(
            f"/api/visit-timeline/entries/{exam['id']}", params={"patient_id": patient_id}
        )
        assert detail.status_code == 200
        assert detail.json()["entry"]["summary"] == "检查结果"

        timeline_record = next(record for record in filtered if record["title"] == "烟测检查")
        source = urlparse(timeline_record["source_url"])
        source_detail = client.get(source.path + "?" + source.query)
        assert source_detail.status_code == 200
        assert source_detail.json()["entry"]["id"] == exam["id"]

        edited = client.patch(
            f"/api/visit-timeline/entries/{exam['id']}",
            params={"patient_id": patient_id},
            json={"title": "已修改的烟测检查", "notes": "重开后仍应保留"},
        )
        assert edited.status_code == 200
        assert client.delete(
            f"/api/visit-timeline/entries/{created[0]['id']}",
            params={"patient_id": patient_id},
        ).status_code == 204

    with TestClient(create_app(visit_timeline_path=database)) as reopened_client:
        reopened_page = reopened_client.get("/")
        assert reopened_page.status_code == 200
        assert 'id="personalVisitRecords"' in reopened_page.text
        reopened = reopened_client.get(
            "/api/visit-timeline/entries", params={"patient_id": patient_id}
        ).json()["entries"]
        assert [entry["title"] for entry in reopened] == [
            "烟测治疗",
            "已修改的烟测检查",
        ]
        assert reopened[1]["notes"] == "重开后仍应保留"
        assert reopened_client.get("/").status_code == 200
