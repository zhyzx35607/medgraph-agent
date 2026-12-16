"""Compare research statements in local medical-paper text files."""

from medgraph_agent.evidence_table.core import (
    EvidenceClaim,
    EvidenceTable,
    StudyEvidence,
    compare_directory,
    compare_papers,
    extract_paper,
    extract_papers,
    to_csv,
    to_evidence_matrix_markdown,
    to_markdown,
    to_pico_markdown,
    to_study_markdown,
)

__all__ = [
    "EvidenceClaim",
    "EvidenceTable",
    "StudyEvidence",
    "compare_directory",
    "compare_papers",
    "extract_paper",
    "extract_papers",
    "to_csv",
    "to_evidence_matrix_markdown",
    "to_markdown",
    "to_pico_markdown",
    "to_study_markdown",
]
