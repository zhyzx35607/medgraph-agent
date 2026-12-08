"""High-signal checks for patient-entered medication list persistence and exports."""

from medgraph_agent.medication_lists import MedicationListStore, render_csv, render_print_html


def test_medication_list_is_patient_scoped_and_keeps_user_text_after_reload(tmp_path):
    path = tmp_path / "medication-lists.sqlite3"
    store = MedicationListStore(path)
    record = store.create("patient-a", "示例药片", "半片（12.5 mg）", "需要时，一天最多两次", "2026年3月", "晚饭后")

    edited = store.update_for_patient(
        "patient-a", record.id, single_dose="0.5 片（12.5 mg）", notes="复诊时核对"
    )
    assert edited is not None and edited.updated_at >= record.updated_at
    assert store.get_for_patient("patient-b", record.id) is None
    assert store.update_for_patient("patient-b", record.id, medication_name="其他药") is None

    reloaded = MedicationListStore(path)
    saved = reloaded.list_for_patient("patient-a")
    assert len(saved) == 1
    assert saved[0].single_dose == "0.5 片（12.5 mg）"
    assert saved[0].frequency == "需要时，一天最多两次"
    assert saved[0].start_date == "2026年3月"
    assert saved[0].notes == "复诊时核对"
    assert reloaded.list_for_patient("patient-b") == []


def test_discontinuation_groups_print_and_csv_exports_user_entries(tmp_path):
    store = MedicationListStore(tmp_path / "medication-lists.sqlite3")
    current = store.create("demo-patient", "药甲", "1 粒", "每日两次", "2026-01-02")
    old = store.create("demo-patient", "药乙", "2 滴", "睡前", "2025-12")
    other_patient = store.create("another-patient", "不应导出", "1 片", "每日一次")
    stopped = store.discontinue_for_patient("demo-patient", old.id)

    assert stopped is not None and stopped.discontinued_at
    assert stopped.updated_at == stopped.discontinued_at
    assert store.discontinue_for_patient("demo-patient", old.id) == stopped
    records = store.list_for_patient("demo-patient")
    assert [record.id for record in records] == [current.id, old.id]

    document = render_print_html("虚构患者甲", records, max(record.updated_at for record in records))
    assert "由用户记录" in document
    assert "最后更新时间" in document
    assert "请与医生核对" in document
    assert "当前使用" in document and "已停用" in document
    assert "1 粒" in document and "每日两次" in document and "2 滴" in document
    assert "不应导出" not in document

    csv_text = render_csv(records)
    assert "单次用量" in csv_text and "记录更新时间" in csv_text
    assert "1 粒" in csv_text and "睡前" in csv_text and "已停用" in csv_text
    assert "不应导出" not in csv_text
    assert other_patient.patient_id != records[0].patient_id
