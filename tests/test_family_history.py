"""Exercise family-history storage, grouping, and visit handout exports."""

from medgraph_agent.family_history import FamilyHistoryStore, render_html, render_markdown


def test_relationship_grouping_and_family_side_filter(tmp_path):
    history = FamilyHistoryStore(tmp_path / "family.json")
    maternal_aunt = history.add_relative("Aunt", "maternal")
    paternal_aunt = history.add_relative("Aunt", "paternal")
    history.add_relative("Uncle", "maternal")
    history.add_condition(maternal_aunt.id, "breast cancer", 48)
    history.add_condition(paternal_aunt.id, "type 2 diabetes", 60)

    aunt_entries = history.grouped()["Aunt"]
    assert [(relative.side, len(conditions)) for relative, conditions in aunt_entries] == [
        ("maternal", 1),
        ("paternal", 1),
    ]
    assert list(history.grouped("maternal")) == ["Aunt", "Uncle"]
    assert [relative.id for relative in history.relatives("paternal")] == [paternal_aunt.id]


def test_unknown_age_reload_edit_and_delete(tmp_path):
    path = tmp_path / "family.json"
    history = FamilyHistoryStore(path)
    father = history.add_relative("Father", "paternal")
    entry = history.add_condition(father.id, "heart disease")

    reloaded = FamilyHistoryStore(path)
    assert reloaded.conditions_for_relative(father.id)[0].age_at_diagnosis is None
    assert "Approximate age at diagnosis:** Unknown" in render_markdown(reloaded)
    reloaded.edit_condition(entry.id, age_at_diagnosis=54, source_note="clinic-note.md")
    assert FamilyHistoryStore(path).conditions_for_relative(father.id)[0].age_at_diagnosis == 54
    reloaded.delete_relative(father.id)
    assert FamilyHistoryStore(path).grouped() == {}


def test_patient_reported_print_exports_and_source_note_link(tmp_path):
    history = FamilyHistoryStore(tmp_path / "family.json")
    sister = history.add_relative("Sister", "maternal")
    history.add_condition(sister.id, "migraine", 21, "https://example.org/visit-note")

    markdown = render_markdown(history)
    document = render_html(history)
    assert "Patient-reported information" in markdown
    assert "Approximate age at diagnosis:** 21" in markdown
    assert "[Source note](https://example.org/visit-note)" in markdown
    assert "Patient-reported information" in document
    assert "@media print" in document
    assert 'href="https://example.org/visit-note"' in document
    assert "Approximate age at diagnosis:</strong> 21" in document
    assert "Sister" in render_markdown(history, "maternal")
    assert "Sister" not in render_markdown(history, "paternal")
