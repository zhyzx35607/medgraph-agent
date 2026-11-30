"""Stage 1: Clinical Phenotype Standardizer with negation-scope & modifier resolution."""

from __future__ import annotations

import operator
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from medgraph_agent.aho import AhoCorasick
from medgraph_agent.knowledge import catalog_rows
from medgraph_agent.schemas import (
    ExtractedPhenotype,
    FollowUpAnswer,
    Laterality,
    OnsetModifier,
    PatientProfile,
    PhenotypePolarity,
    Stage1ExtractionResult,
)

DEFAULT_PHENOTYPES_PATH = Path(__file__).resolve().parent / "data" / "phenotypes.json"

# Clause splitters break negation propagation across independent clinical statements
CLAUSE_SPLIT_RE = re.compile(r"[，,。；;！!？?\n\r]+|\.(?=\s|$)|(?=(?:但|惟|唯|查体|裂隙灯|眼底|并见|同时有)|(?<!不)伴[随有])")

# Explicit negation cues in Chinese & English clinical notes
NEGATION_PREFIX_RE = re.compile(
    r"(否认|未见|未发现|未诉|未出现|排除|无明显|不伴[随有]?|没有|无|denies|no\s+evidence\s+of|without|no\b)",
    re.IGNORECASE,
)

# Positive boundary cues that terminate an active negation scope inside the same sub-clause
POSITIVE_RESET_RE = re.compile(r"(但见|但有|可见|出现|伴有|伴|查体见|呈|\bbut\b|\bhowever\b|\bwith\b)", re.IGNORECASE)

DURATION_RE = re.compile(
    r"(\d+(?:\.\d+)?\s*(?:分钟|小时|天|日|周|个月|月|年)|半小时|半天|数分钟|数小时|数日|数年)"
)


# Synthetic adult evaluation thresholds. Explicit units prevent accidental cross-unit comparisons.
NUMERIC_FINDINGS = (
    (r"(?:血糖|(?:blood )?glucose)\s*[:：为]?\s*(\d+(?:\.\d+)?)\s*mmol/L", "<", 3.9, "MG:ENDO_03_1"),
    (r"(?:血糖|(?:blood )?glucose)\s*[:：为]?\s*(\d+(?:\.\d+)?)\s*mmol/L", ">=", 11.1, "MG:ENDO_01_5"),
    (r"(?:血氧(?:饱和度)?|SpO2)\s*[:：为]?\s*(\d+(?:\.\d+)?)\s*%", "<", 90, "MG:RESP_01_2"),
    (r"(?:体温|temperature)\s*[:：为]?\s*(\d+(?:\.\d+)?)\s*(?:°C|℃)", ">=", 38, "HP:0001945"),
    (r"(?:白细胞(?:计数)?|WBC)\s*[:：为]?\s*(\d+(?:\.\d+)?)\s*[×x]\s*10\^?9\s*/L", ">", 11,
     "MG:RESP_03_5"),
)
_COMPARISONS = {"<": operator.lt, ">=": operator.ge, ">": operator.gt}
NUMERIC_FINDINGS = tuple((re.compile(pattern, re.IGNORECASE), _COMPARISONS[op], threshold, pid)
                         for pattern, op, threshold, pid in NUMERIC_FINDINGS)
SERIAL_TROPONIN_RE = re.compile(
    r"(?:肌钙蛋白|troponin)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*(?:→|->|升至)\s*"
    r"(\d+(?:\.\d+)?)\s*ng/L\s*[(（](?:参考上限|ULN)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*ng/L[)）]",
    re.IGNORECASE,
)


_BILATERAL_RE = re.compile(r"(双眼|双侧|两眼|\bOU\b|\bbilateral\b)", re.IGNORECASE)
_RIGHT_RE = re.compile(r"(右眼|右侧|\bOD\b|\bright\s+eye\b)", re.IGNORECASE)
_LEFT_RE = re.compile(r"(左眼|左侧|\bOS\b|\bleft\s+eye\b)", re.IGNORECASE)
_HYPERACUTE_RE = re.compile(r"(突发|骤然|骤降|瞬间|数分钟|(?<!\d)[1-4]\s*小时|\bsudden\b|\babrupt\b)", re.IGNORECASE)
_SUBACUTE_RE = re.compile(r"(亚急性|(?<!\d)[1-3]\s*周|\bsubacute\b)", re.IGNORECASE)
_ACUTE_RE = re.compile(r"(急性|半天|(?<!\d)[1-7]\s*[天日]|数日|\bacute\b)", re.IGNORECASE)
_CHRONIC_RE = re.compile(r"(渐进性|慢性|数年|\d+\s*(?:个月|月|年)|\bchronic\b|\bgradual\b)", re.IGNORECASE)
_COLLOQUIAL_RULES = (
        (re.compile(r"(不痛|无痛性|无眼痛|\bpainless\b)", re.IGNORECASE), "HP:0200026"),
        (re.compile(r"(不痒|无眼痒)", re.IGNORECASE), "HP:0030838"),
        (re.compile(r"(眼不红|不红|无充血)", re.IGNORECASE), "HP:0030833"),
        (re.compile(r"(不畏光|不怕光)", re.IGNORECASE), "HP:0000992"),
)


@dataclass(frozen=True)
class PhenotypeEntry:
    """In-memory lexicon entry for a canonical HPO-style phenotype."""

    id: str
    name_zh: str
    name_en: str
    category: str
    is_red_flag_signal: bool
    question_prompt: str
    synonyms: tuple[str, ...]


class ClinicalPhenotypeExtractor:
    """Maps free-text clinical notes into present and explicitly excluded standard phenotypes."""

    def __init__(self, lexicon_path: Path | None = None) -> None:
        rows = catalog_rows(lexicon_path or DEFAULT_PHENOTYPES_PATH, "phenotypes", lexicon_path is None)
        self.entries: dict[str, PhenotypeEntry] = {}
        # List of (term_lower, phenotype_id, match_method) sorted longest-first to avoid substring shadowing
        search_terms: list[tuple[str, str, str]] = []

        for item in rows:
            entry = PhenotypeEntry(
                id=item["id"],
                name_zh=item["name_zh"],
                name_en=item["name_en"],
                category=item["category"],
                is_red_flag_signal=bool(item.get("is_red_flag_signal", False)),
                question_prompt=item.get("question_prompt", ""),
                synonyms=tuple(item.get("synonyms", [])),
            )
            self.entries[entry.id] = entry
            search_terms.append((entry.name_zh.lower(), entry.id, "exact"))
            search_terms.append((entry.name_en.lower(), entry.id, "exact"))
            for syn in entry.synonyms:
                if syn.strip():
                    search_terms.append((syn.strip().lower(), entry.id, "synonym"))

        # Deduplicate terms keeping exact over synonym, then sort by descending character length
        dedup: dict[str, tuple[str, str]] = {}
        for term, pid, method in search_terms:
            if term not in dedup or (dedup[term][1] != "exact" and method == "exact"):
                dedup[term] = (pid, method)

        self.terms = dedup
        self.matcher = AhoCorasick(dedup)

    def _matches(self, clause: str) -> Iterable[tuple[int, int, str, str, str]]:
        # Case conversion can expand Unicode characters. Preserve source offsets.
        # Per-character lowering preserves the original handling of contextual Greek sigma.
        lowered = clause.lower() if "Σ" not in clause else "".join(map(str.lower, clause))
        offsets = range(len(clause))
        if len(lowered) != len(clause):
            parts = [char.lower() for char in clause]
            lowered = "".join(parts)
            offsets = [index for index, part in enumerate(parts) for _ in part]
        longest_at_start: dict[int, tuple[int, str]] = {}
        for start, end, term in self.matcher.matches(lowered):
            if term.isascii() and (
                (start and lowered[start - 1].isalnum()) or (end < len(lowered) and lowered[end].isalnum())
            ):
                continue
            if end > longest_at_start.get(start, (0, ""))[0]:
                longest_at_start[start] = (end, term)

        occupied_until = 0
        for start in range(len(lowered)):
            match = longest_at_start.get(start)
            if match is not None and start >= occupied_until:
                end, term = match
                occupied_until = end
                pid, method = self.terms[term]
                yield offsets[start], offsets[end - 1] + 1, term, pid, method

    def get_entry(self, phenotype_id: str) -> PhenotypeEntry | None:
        return self.entries.get(phenotype_id)

    @staticmethod
    def detect_laterality(text: str) -> Laterality:
        has_bi = bool(_BILATERAL_RE.search(text))
        if has_bi:
            return "bilateral"
        has_right = bool(_RIGHT_RE.search(text))
        has_left = bool(_LEFT_RE.search(text))
        if has_right and has_left:
            return "bilateral"
        if has_right:
            return "right"
        if has_left:
            return "left"
        return "unspecified"

    @staticmethod
    def detect_onset(text: str) -> tuple[OnsetModifier, str]:
        durations = DURATION_RE.findall(text)
        duration_str = durations[0].strip() if durations else ""

        if _HYPERACUTE_RE.search(text):
            return "hyperacute", duration_str
        if _SUBACUTE_RE.search(text):
            return "subacute", duration_str
        if _ACUTE_RE.search(text):
            return "acute", duration_str
        if _CHRONIC_RE.search(text):
            return "chronic", duration_str
        return "unspecified", duration_str

    def _is_negated_in_clause(self, clause: str, match_start: int, matched_term: str) -> bool:
        """Determines whether a matched span at `match_start` falls inside an active negation scope."""
        # Intrinsic positive terms containing '无痛' represent 'painless vision loss' (positive entity), not negated
        if "无痛" in matched_term or "painless" in matched_term:
            return False

        prefix = clause[:match_start]
        neg_matches = list(NEGATION_PREFIX_RE.finditer(prefix))
        if not neg_matches:
            return False

        last_neg = neg_matches[-1]
        between = prefix[last_neg.end() :]

        # If a positive reset word occurs after the negation cue, negation scope has ended
        if POSITIVE_RESET_RE.search(between):
            return False

        # Ensure '无痛性' right before '视力下降' only negates pain, not vision loss itself
        return not (
            last_neg.group(0) == "无"
            and clause[last_neg.start() : match_start + len(matched_term)].startswith("无痛")
        )

    def _apply_colloquial_negations(
        self,
        clause: str,
        clause_lat: Laterality,
        onset: OnsetModifier,
        duration_str: str,
        resolved: dict[str, ExtractedPhenotype],
    ) -> None:
        """Captures compact colloquial negated forms like '不痛不痒', '眼不红', '无痛性'."""
        for pattern, pid in _COLLOQUIAL_RULES:
            m = pattern.search(clause)
            if m and pid in self.entries:
                entry = self.entries[pid]
                resolved[pid] = ExtractedPhenotype(
                    id=pid,
                    name_zh=entry.name_zh,
                    name_en=entry.name_en,
                    category=entry.category,
                    polarity="excluded",
                    laterality=clause_lat,
                    onset=onset,
                    duration_text=duration_str,
                    matched_span=m.group(0),
                    match_method="implied_negation",
                    confidence=0.95,
                    is_red_flag_signal=entry.is_red_flag_signal,
                )

    def _apply_numeric_clinical_rules(
        self,
        text: str,
        dominant_lat: Laterality,
        onset: OnsetModifier,
        duration_str: str,
        resolved: dict[str, ExtractedPhenotype],
    ) -> None:
        """Translates quantitative ophthalmic/vital measurements into standardized phenotypes."""
        # 1. Intraocular pressure (IOP): > 21 mmHg -> Ocular hypertension (present); 10-21 mmHg -> excluded
        for m in re.finditer(
            r"(?:右眼|左眼|双眼|\bOD\b|\bOS\b)?[^，。；\n]{0,10}?眼压[^\d]{0,6}(\d{1,2}(?:\.\d+)?)\s*mmHg",
            text,
            re.IGNORECASE,
        ):
            val = float(m.group(1))
            span_lat = self.detect_laterality(m.group(0))
            lat = span_lat if span_lat != "unspecified" else dominant_lat
            entry = self.entries.get("HP:0007906")
            if entry is None:
                continue
            if val > 21.0:
                resolved["HP:0007906"] = ExtractedPhenotype(
                    id=entry.id,
                    name_zh=entry.name_zh,
                    name_en=entry.name_en,
                    category=entry.category,
                    polarity="present",
                    laterality=lat,
                    onset=onset,
                    duration_text=duration_str,
                    matched_span=m.group(0).strip(),
                    match_method="numeric_rule",
                    confidence=0.98,
                    is_red_flag_signal=entry.is_red_flag_signal,
                )
            elif 8.0 <= val <= 21.0 and "HP:0007906" not in resolved:
                resolved["HP:0007906"] = ExtractedPhenotype(
                    id=entry.id,
                    name_zh=entry.name_zh,
                    name_en=entry.name_en,
                    category=entry.category,
                    polarity="excluded",
                    laterality=lat,
                    onset=onset,
                    duration_text=duration_str,
                    matched_span=m.group(0).strip(),
                    match_method="numeric_rule",
                    confidence=0.95,
                    is_red_flag_signal=entry.is_red_flag_signal,
                )

        # 2. Visual acuity: < 0.5 -> Reduced visual acuity (HP:0007663)
        for m in re.finditer(r"视力\s*(?:降至|为|:|：)?\s*(0\.\d+|手动|光感|数指|指数)", text):
            raw_va = m.group(1)
            is_low = raw_va in {"手动", "光感", "数指", "指数"} or (
                raw_va.startswith("0.") and float(raw_va) < 0.6
            )
            if is_low and "HP:0007663" not in resolved:
                entry = self.entries.get("HP:0007663")
                if entry is None:
                    continue
                resolved["HP:0007663"] = ExtractedPhenotype(
                    id=entry.id,
                    name_zh=entry.name_zh,
                    name_en=entry.name_en,
                    category=entry.category,
                    polarity="present",
                    laterality=dominant_lat,
                    onset=onset,
                    duration_text=duration_str,
                    matched_span=m.group(0).strip(),
                    match_method="numeric_rule",
                    confidence=0.95,
                    is_red_flag_signal=entry.is_red_flag_signal,
                )

        # 3. High myopia: <= -6.0 D -> HP:0000545
        for m in re.finditer(r"-\s*(\d{1,3}(?:\.\d+)?)\s*(?:D\b|度|屈光度)", text, re.IGNORECASE):
            val = float(m.group(1))
            if (val >= 600.0 or (val >= 6.0 and not m.group(0).endswith("度"))) and "HP:0000545" not in resolved:
                entry = self.entries.get("HP:0000545")
                if entry is None:
                    continue
                resolved["HP:0000545"] = ExtractedPhenotype(
                    id=entry.id,
                    name_zh=entry.name_zh,
                    name_en=entry.name_en,
                    category=entry.category,
                    polarity="present",
                    laterality=dominant_lat,
                    onset="chronic",
                    duration_text=duration_str,
                    matched_span=m.group(0).strip(),
                    match_method="numeric_rule",
                    confidence=0.95,
                    is_red_flag_signal=entry.is_red_flag_signal,
                )

        # 4. Blood pressure: >= 140/90 mmHg -> Hypertension (HP:0000822)
        for m in re.finditer(r"血压\s*(?:高达|为|:|：)?\s*(\d{2,3})\s*/\s*(\d{2,3})\s*mmHg", text, re.IGNORECASE):
            sbp, dbp = int(m.group(1)), int(m.group(2))
            if (sbp >= 140 or dbp >= 90) and "HP:0000822" not in resolved:
                entry = self.entries.get("HP:0000822")
                if entry is None:
                    continue
                resolved["HP:0000822"] = ExtractedPhenotype(
                    id=entry.id,
                    name_zh=entry.name_zh,
                    name_en=entry.name_en,
                    category=entry.category,
                    polarity="present",
                    laterality="unspecified",
                    onset=onset,
                    duration_text=duration_str,
                    matched_span=m.group(0).strip(),
                    match_method="numeric_rule",
                    confidence=0.96,
                    is_red_flag_signal=entry.is_red_flag_signal,
                )

    def _apply_vital_and_lab_rules(
        self,
        clause: str,
        onset: OnsetModifier,
        duration: str,
        resolved: dict[str, ExtractedPhenotype],
    ) -> None:
        matches = [
            (match, pid)
            for pattern, op, threshold, pid in NUMERIC_FINDINGS
            for match in pattern.finditer(clause)
            if op(float(match.group(1)), threshold)
        ]
        for match in SERIAL_TROPONIN_RE.finditer(clause):
            initial, repeat, upper_reference = map(float, match.groups())
            if repeat > max(initial, upper_reference):
                matches.append((match, "MG:CV_01_3"))
        for match, pid in matches:
            entry = self.entries.get(pid)
            if entry is None or pid in resolved or self._is_negated_in_clause(clause, match.start(), match.group()):
                continue
            resolved[pid] = ExtractedPhenotype(
                id=pid, name_zh=entry.name_zh, name_en=entry.name_en, category=entry.category,
                polarity="present", laterality="unspecified", onset=onset, duration_text=duration,
                matched_span=match.group(), match_method="numeric_rule", confidence=0.95,
                is_red_flag_signal=entry.is_red_flag_signal,
            )

    def extract(
        self,
        clinical_text: str,
        patient_profile: PatientProfile | None = None,
        followup_answers: Iterable[FollowUpAnswer] | None = None,
        llm_extra_phenotypes: list[tuple[str, PhenotypePolarity, str]] | None = None,
    ) -> Stage1ExtractionResult:
        """Extracts and normalizes clinical phenotypes with polarity, laterality, and onset metadata."""
        dominant_lat = self.detect_laterality(clinical_text)
        dominant_onset, duration_str = self.detect_onset(clinical_text)

        resolved: dict[str, ExtractedPhenotype] = {}
        clauses = [c.strip() for c in CLAUSE_SPLIT_RE.split(clinical_text) if c and c.strip()]

        for clause in clauses:
            clause_lat = self.detect_laterality(clause)
            effective_lat = clause_lat if clause_lat != "unspecified" else dominant_lat
            clause_onset, clause_dur = self.detect_onset(clause)
            effective_onset = clause_onset if clause_onset != "unspecified" else dominant_onset
            effective_dur = clause_dur or duration_str

            for idx, end_idx, term, pid, method in self._matches(clause):
                is_neg = self._is_negated_in_clause(clause, idx, term)
                polarity: PhenotypePolarity = "excluded" if is_neg else "present"
                entry = self.entries[pid]

                # Explicit exclusion or new phenotype overrides; if already present, an explicit local negation wins
                existing = resolved.get(pid)
                if existing is None or (existing.polarity == "present" and polarity == "excluded"):
                    resolved[pid] = ExtractedPhenotype(
                        id=pid,
                        name_zh=entry.name_zh,
                        name_en=entry.name_en,
                        category=entry.category,
                        polarity=polarity,
                        laterality=effective_lat if entry.category.startswith("ophthalmic") else "unspecified",
                        onset=effective_onset,
                        duration_text=effective_dur,
                        matched_span=clause[idx:end_idx],
                        match_method=method,  # type: ignore[arg-type]
                        confidence=1.0 if method == "exact" else 0.94,
                        is_red_flag_signal=entry.is_red_flag_signal,
                    )

            # Check compact colloquial negations (e.g., "无痛性", "不痛不痒")
            self._apply_colloquial_negations(clause, effective_lat, effective_onset, effective_dur, resolved)
            self._apply_vital_and_lab_rules(clause, effective_onset, effective_dur, resolved)

        # Apply quantitative clinical thresholds (IOP, visual acuity, refraction, blood pressure)
        self._apply_numeric_clinical_rules(clinical_text, dominant_lat, dominant_onset, duration_str, resolved)

        # Merge structured PatientProfile past_history items
        if patient_profile and patient_profile.past_history:
            for history in patient_profile.past_history:
                for start, _, term, pid, _ in self._matches(history):
                    if pid in resolved or self._is_negated_in_clause(history, start, term):
                        continue
                    entry = self.entries[pid]
                    resolved[pid] = ExtractedPhenotype(
                        id=pid,
                        name_zh=entry.name_zh,
                        name_en=entry.name_en,
                        category=entry.category,
                        polarity="present",
                        laterality="unspecified",
                        onset="chronic",
                        duration_text="",
                        matched_span=term,
                        match_method="profile_history",
                        confidence=0.96,
                        is_red_flag_signal=entry.is_red_flag_signal,
                    )

        # Merge optional LLM-augmented spans (strictly validated against canonical lexicon IDs)
        if llm_extra_phenotypes:
            for pid, polarity, span in llm_extra_phenotypes:
                if pid in self.entries and pid not in resolved:
                    entry = self.entries[pid]
                    resolved[pid] = ExtractedPhenotype(
                        id=pid,
                        name_zh=entry.name_zh,
                        name_en=entry.name_en,
                        category=entry.category,
                        polarity=polarity,
                        laterality=dominant_lat if entry.category.startswith("ophthalmic") else "unspecified",
                        onset=dominant_onset,
                        duration_text=duration_str,
                        matched_span=span or entry.name_zh,
                        match_method="llm_augmented",
                        confidence=0.86,
                        is_red_flag_signal=entry.is_red_flag_signal,
                    )

        # Merge clinician/patient multi-turn follow-up answers (highest priority override)
        unknown_ids: list[str] = []
        if followup_answers:
            for ans in followup_answers:
                pid = ans.phenotype_id
                if pid not in self.entries:
                    continue
                if ans.status == "unknown":
                    if pid not in unknown_ids:
                        unknown_ids.append(pid)
                    continue
                entry = self.entries[pid]
                resolved[pid] = ExtractedPhenotype(
                    id=pid,
                    name_zh=entry.name_zh,
                    name_en=entry.name_en,
                    category=entry.category,
                    polarity=ans.status,
                    laterality=dominant_lat if entry.category.startswith("ophthalmic") else "unspecified",
                    onset=dominant_onset,
                    duration_text=duration_str,
                    matched_span=ans.note or f"追问确认:{ans.status}",
                    match_method="followup_answer",
                    confidence=1.0,
                    is_red_flag_signal=entry.is_red_flag_signal,
                )

        present_list = sorted(
            [p for p in resolved.values() if p.polarity == "present"],
            key=lambda x: (not x.is_red_flag_signal, x.id),
        )
        excluded_list = sorted(
            [p for p in resolved.values() if p.polarity == "excluded"],
            key=lambda x: x.id,
        )

        return Stage1ExtractionResult(
            dominant_laterality=dominant_lat,
            dominant_onset=dominant_onset,
            duration_summary=duration_str,
            present_phenotypes=present_list,
            excluded_phenotypes=excluded_list,
            unknown_phenotype_ids=unknown_ids,
        )
