"""Typed records used by the evidence graph ingestion core."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

USAGE_NOTICE = "仅用于知识整理，不构成诊断或治疗建议。"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ProvenanceSpan(StrictModel):
    source_id: str = Field(min_length=1)
    source_version: str | None = Field(default=None, min_length=1)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    text: str

    @model_validator(mode="after")
    def validate_span(self) -> "ProvenanceSpan":
        if self.text != "" and self.end <= self.start:
            raise ValueError("Non-empty provenance text must have a positive span")
        return self


class EvidenceSource(StrictModel):
    id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    locator: str = ""
    metadata: dict[str, str] = Field(default_factory=dict)


class Entity(StrictModel):
    id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    label: str = Field(min_length=1)
    normalized_label: str = Field(min_length=1)
    aliases: tuple[str, ...] = ()


class Claim(StrictModel):
    id: str = Field(min_length=1)
    subject_id: str = Field(min_length=1)
    predicate: str = Field(min_length=1)
    object_id: str = Field(min_length=1)
    polarity: Literal["supports", "refutes", "uncertain"]
    confidence: float = Field(ge=0.0, le=1.0)
    provenance: tuple[ProvenanceSpan, ...] = Field(min_length=1)
    interpretation: Literal["extracted_association"] = "extracted_association"


class Diagnostic(StrictModel):
    code: str
    severity: Literal["warning", "error"]
    record_index: int | None = None
    message: str


class EvidenceGraph(StrictModel):
    schema_version: Literal["1"] = "1"
    disclaimer: str = USAGE_NOTICE
    sources: tuple[EvidenceSource, ...] = ()
    entities: tuple[Entity, ...] = ()
    claims: tuple[Claim, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()

    def stable_json(self) -> str:
        return self.model_dump_json(indent=2)
