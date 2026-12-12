"""Workbench regressions for the shared medication matcher."""

import pytest
from fastapi.testclient import TestClient

from medgraph_agent.web.app import app

client = TestClient(app)


def test_workbench_entry_explains_input_and_announces_status():
    response = client.get("/")

    assert response.status_code == 200
    assert 'id="consultationHelp"' in response.text
    assert 'id="clinicalText"' in response.text
    assert 'id="consultationStatus" role="status" aria-live="polite"' in response.text


@pytest.mark.parametrize(
    ("medications", "expected_pair"),
    [
        (["warfarin 5 mg", "sodium chloride", "阿司匹林 100mg"], (0, 2)),
        (["aspirin 100 mg", "华法林 5mg"], (0, 1)),
        (["warfarinlike", "aspirin"], None),
    ],
)
def test_ddi_matrix_maps_results_to_input_positions(medications, expected_pair):
    response = client.post("/api/ddi-matrix", json={"medications": medications})
    assert response.status_code == 200
    pairs = response.json()["pairs"]
    if expected_pair is None:
        assert pairs == []
    else:
        assert [(pair["left"], pair["right"]) for pair in pairs] == [expected_pair]
        assert pairs[0]["issues"][0]["rule_id"] == "QC-V2-003"


def test_ddi_matrix_bounds_pairwise_work():
    response = client.post("/api/ddi-matrix", json={"medications": ["aspirin"] * 25})
    assert response.status_code == 422
