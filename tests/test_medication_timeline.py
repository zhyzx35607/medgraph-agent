"""用药时间线的原文解析、备注持久化与来源导出回归。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from medgraph_agent.medication_timeline import (
    MedicationNotesStore,
    MedicationTimelineStore,
    parse_medication_records,
    render_markdown,
)


def test_missing_stop_date_stays_unknown_and_notes_export_separately(tmp_path):
    quote = "2025-02-02 开始服用虚构药乙 5mg，每日一次，停止日期未记录。"
    records = parse_medication_records(quote, source="虚构病历.txt", patient_id="demo-patient")
    record, = records

    assert record.medication_name == "虚构药乙"
    assert record.recorded_date == record.start_date == "2025-02-02"
    assert record.stop_date == "未记录"
    assert record.source_quote == quote
    assert record.source_reference == "虚构病历.txt · 第1行"

    notes_path = tmp_path / "notes.json"
    store = MedicationTimelineStore(records, notes_path=notes_path)
    assert store.records(start_date="2025-02-01", end_date="2025-02-28", medication_name="药乙") == records
    store.notes.save(record.id, "人工核对：原文未注明停药日期。")
    reopened_notes = MedicationNotesStore(notes_path)
    assert reopened_notes.get_text(record.id) == "人工核对：原文未注明停药日期。"

    exported = render_markdown(records, {record.id: reopened_notes.get_text(record.id)})
    assert "未记录" in exported
    assert "虚构病历.txt · 第1行" in exported
    assert "人工核对：原文未注明停药日期。" in exported


def test_concurrent_note_saves_preserve_every_record(tmp_path):
    store_path = tmp_path / "notes.json"
    store = MedicationNotesStore(store_path)
    notes = {f"record-{index}": f"人工核对备注-{index}" for index in range(8)}
    start = Barrier(len(notes))

    def save_note(item):
        record_id, text = item
        start.wait()
        store.save(record_id, text)

    with ThreadPoolExecutor(max_workers=len(notes)) as executor:
        list(executor.map(save_note, notes.items()))

    reopened = MedicationNotesStore(store_path)
    assert {note.record_id: note.text for note in reopened.list()} == notes
