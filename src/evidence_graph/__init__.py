"""Provenance-preserving ingestion for bounded clinical evidence records."""

from evidence_graph.ingest import IngestionLimits, ingest_records
from evidence_graph.models import EvidenceGraph

__all__ = ["EvidenceGraph", "IngestionLimits", "ingest_records"]
