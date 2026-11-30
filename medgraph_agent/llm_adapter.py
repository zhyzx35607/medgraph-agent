"""Optional OpenAI-Compatible LLM Enhancement Adapter (zero vendor lock-in)."""

from __future__ import annotations

import json
import re

import httpx

from medgraph_agent.phenotype_extractor import ClinicalPhenotypeExtractor
from medgraph_agent.schemas import (
    LLMConfig,
    PhenotypePolarity,
    Stage2ReasoningResult,
    Stage4EvidenceResult,
    Stage5GuardResult,
)


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


class OpenAICompatibleAdapter:
    """Async adapter for any OpenAI-compatible `/chat/completions` endpoint.

    Accepts an optional `httpx.AsyncBaseTransport` for deterministic offline testing.
    """

    def __init__(
        self,
        config: LLMConfig,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self.transport = transport

    def _build_client(self) -> httpx.AsyncClient:
        base_url = self.config.base_url.rstrip("/")
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return httpx.AsyncClient(
            base_url=base_url,
            headers=headers,
            timeout=self.config.timeout_seconds,
            transport=self.transport,
        )

    async def extract_supplemental_phenotypes(
        self,
        clinical_text: str,
        extractor: ClinicalPhenotypeExtractor,
    ) -> list[tuple[str, PhenotypePolarity, str]]:
        """Asks the LLM to identify subtle colloquial phenotypes missed by deterministic rules.

        All returned IDs are strictly validated against `extractor.entries` to prevent hallucinated codes.
        """
        if not self.config.enabled:
            return []

        lexicon_hint = "\n".join(
            f"- {entry.id}: {entry.name_zh} ({entry.name_en})"
            for entry in list(extractor.entries.values())[:50]
        )
        prompt = (
            "You are a clinical phenotype coding assistant. Map any missed clinical concepts from the text "
            "ONLY to valid phenotype IDs from the provided lexicon.\n"
            "Return strict JSON: {\"phenotypes\": [{\"id\": \"HP:...\", \"polarity\": \"present|excluded\", \"span\": \"...\"}]}.\n\n"
            f"Lexicon:\n{lexicon_hint}\n\nClinical Note:\n{clinical_text}"
        )

        payload = {
            "model": self.config.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": "Output valid JSON only."},
                {"role": "user", "content": prompt},
            ],
        }

        async with self._build_client() as client:
            resp = await client.post("/chat/completions", json=payload)
            resp.raise_for_status()
            data = resp.json()

        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(_strip_json_fences(content))
        results: list[tuple[str, PhenotypePolarity, str]] = []
        for item in parsed.get("phenotypes", []):
            pid = str(item.get("id", "")).strip()
            pol = str(item.get("polarity", "present")).strip()
            span = str(item.get("span", "")).strip()
            if pid in extractor.entries and pol in ("present", "excluded"):
                results.append((pid, pol, span))  # type: ignore[arg-type]
        return results

    async def synthesize_clinical_brief(
        self,
        clinical_text: str,
        reasoning: Stage2ReasoningResult,
        evidence: Stage4EvidenceResult,
        guard: Stage5GuardResult,
    ) -> str:
        """Generates a concise, evidence-anchored clinical reasoning narrative grounded in graph outputs."""
        if not self.config.enabled:
            return ""

        top_cands = [
            f"{c.rank}. {c.name_zh} (后验 {c.posterior_probability * 100:.1f}%, 总分 {c.total_score:.2f})"
            for c in reasoning.candidates[:3]
        ]
        ev_refs = [f"[{e.guideline_id} | {e.evidence_level}] {e.title}" for e in evidence.evidence_cards[:2]]
        issues = [f"[{i.severity.upper()}] {i.title}" for i in guard.issues]

        prompt = (
            "请基于以下知识图谱定量排序、循证指南卡和病历质控结果，撰写一段不超过180字的简洁临床推理综述（禁止编造未提供的概率或药物）：\n"
            f"主诉与病史：{clinical_text}\n"
            f"图谱候选排序：{'；'.join(top_cands)}\n"
            f"循证指南依据：{'；'.join(ev_refs)}\n"
            f"质控告警：{'；'.join(issues) if issues else '无阻断性冲突'}\n"
        )

        payload = {
            "model": self.config.model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": "你是循证医学临床决策辅助综述助手。严格依据给定结构化图谱数据总结，不编造概率。"},
                {"role": "user", "content": prompt},
            ],
        }

        async with self._build_client() as client:
            resp = await client.post("/chat/completions", json=payload)
            resp.raise_for_status()
            data = resp.json()

        return str(data["choices"][0]["message"]["content"]).strip()
