from pathlib import Path

from medgraph_agent.medication_compare import extract_regimens

SOURCES = Path(__file__).resolve().parents[1] / "examples" / "medication_compare"


def test_regimen_dose_evidence_keeps_its_source_and_line():
    source_paths = sorted(SOURCES.glob("*.txt"))

    regimens = extract_regimens(source_paths)

    assert [(regimen.medication, regimen.dose[0].value) for regimen in regimens] == [
        ("Metformin", "500 mg"),
        ("Metformin", "1000 mg"),
    ]
    assert [
        (evidence.source, evidence.line, evidence.quote)
        for regimen in regimens
        for evidence in regimen.dose
    ] == [
        ("01-synthetic-clinician-note.txt", 5, "Dose: 500 mg"),
        ("02-synthetic-guideline-excerpt.txt", 5, "Dose: 1000 mg"),
    ]
