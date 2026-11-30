"""MedGraph-Agent: Explainable Clinical Phenotype Knowledge-Graph & Information-Gain Consultation Framework.

Medical Disclaimer:
    This framework is an open-source medical AI architecture and algorithmic research demonstration
    built upon synthetic textbook-level phenotype knowledge graphs. It does NOT constitute clinical
    medical advice, diagnosis, or treatment recommendations.
"""

from medgraph_agent.pipeline import MedGraphPipeline
from medgraph_agent.schemas import (
    MEDICAL_DISCLAIMER,
    ConsultationRequest,
    ConsultationResponse,
    FollowUpAnswer,
    LLMConfig,
    PatientProfile,
)

__version__ = "2.0.0"

__all__ = [
    "MEDICAL_DISCLAIMER",
    "ConsultationRequest",
    "ConsultationResponse",
    "FollowUpAnswer",
    "LLMConfig",
    "MedGraphPipeline",
    "PatientProfile",
    "__version__",
]
