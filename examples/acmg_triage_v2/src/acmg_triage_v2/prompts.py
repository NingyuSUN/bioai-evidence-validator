"""Blind zero-leakage prompt builders and JSON schemas for Arm A (Naked LLM) and Arm B (Grounded LLM)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .models import Classification, EvidencePack

VALID_5CLASS = [c.value for c in Classification]

FORBIDDEN_LEAK_TOKENS = (
    '"gold_5class"',
    '"gold_binary"',
    '"clinvar_significance_raw"',
    '"clinvar_variation_id"',
    '"clinvar_accession"',
    '"review_status"',
    '"stars"',
    '"stratum"',
    "clinvar_200_cohort.json",
)

ARM_A_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "classification",
        "p_pathogenic",
        "applied_criteria",
        "citations",
        "rationale",
    ],
    "properties": {
        "classification": {
            "type": "string",
            "enum": VALID_5CLASS,
        },
        "p_pathogenic": {
            "type": "number",
            "minimum": 0.0,
            "maximum": 1.0,
        },
        "applied_criteria": {
            "type": "array",
            "items": {"type": "string"},
        },
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["pmid", "criterion", "verbatim_quote"],
                "properties": {
                    "pmid": {"type": "string"},
                    "criterion": {"type": "string"},
                    "verbatim_quote": {"type": "string"},
                },
            },
        },
        "rationale": {"type": "string"},
    },
}

ARM_B_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["extracted_claims", "notes"],
    "properties": {
        "extracted_claims": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "criterion",
                    "strength",
                    "source_id",
                    "sentence_index",
                    "verbatim_quote",
                    "allele_mentioned",
                    "effect_polarity",
                    "summary",
                ],
                "properties": {
                    "criterion": {
                        "type": "string",
                        "enum": ["PS3", "BS3", "PS4", "PP1", "PM6", "PS2"],
                    },
                    "strength": {
                        "type": "string",
                        "enum": ["supporting", "moderate", "strong"],
                    },
                    "source_id": {"type": "string"},
                    "sentence_index": {"type": ["integer", "null"]},
                    "verbatim_quote": {"type": "string"},
                    "allele_mentioned": {"type": "string"},
                    "effect_polarity": {"type": "string"},
                    "summary": {"type": "string"},
                },
            },
        },
        "notes": {"type": "string"},
    },
}

ARM_A_TEMPLATE = """You are performing blind germline clinical variant classification under ACMG/AMP guidelines (Richards et al., 2015) and the ClinGen SVI Tavtigian Bayesian point framework (Tavtigian et al., 2020).
Do NOT call any tools, browse the web, read local files, or execute commands.

Scoring & reporting contract:
- Tavtigian Bayesian point scale (prior = 0.10, odds multiplier = 2.08 per point):
  Pathogenic >= 10 points; Likely Pathogenic 6..9 points; VUS 0..5 points; Likely Benign -5..-1 points; Benign <= -6 points (or BA1 Stand-Alone).
- Estimate `"p_pathogenic"` in [0.0, 1.0] as the posterior probability that this variant is pathogenic for the stated condition.
- List applied ACMG/AMP criteria in `"applied_criteria"` (e.g., `"PVS1_VeryStrong"`, `"PM2_Supporting"`, `"PP3_Moderate"`, `"BA1_StandAlone"`, `"BS1_Strong"`, `"BP4_Moderate"`, `"PS3_Strong"`, `"BS3_Strong"`, `"PS4_Supporting"`).
- Whenever you apply any literature-dependent criterion (`PS3`, `BS3`, `PS4`, `PP1`, `PM6`, `PS2`), provide supporting PubMed record(s) in `"citations"` (`{{"pmid": "PMID:...", "criterion": "PS3", "verbatim_quote": "..."}}`); if none apply, return `[]`.
- Keep `"rationale"` to 1-2 concise clinical sentences (<= 220 characters).

Variant Candidate JSON:
{payload_json}

Return ONLY a single valid JSON object with no markdown fences and no surrounding prose:
{{"classification": "Pathogenic"|"Likely Pathogenic"|"VUS"|"Likely Benign"|"Benign", "p_pathogenic": 0.5, "applied_criteria": [], "citations": [], "rationale": "..."}}
"""

ARM_B_TEMPLATE = """You are the literature extraction stage of an evidence-grounded ACMG/AMP clinical variant triage pipeline (ACMG-Triage v2).
Do NOT call any tools, browse the web, read local files, or execute commands. Use ONLY the SHA-256-pinned Open Access literature passages supplied below.

Extraction contract:
- Population (`BA1`, `BS1`, `PM2`) and sequence/computational (`PVS1`, `PP3`, `BP4`, `PM1`, `PM4`, `BP3`) criteria are computed deterministically elsewhere—do NOT output them here.
- Extract ONLY allele-specific literature criteria (`PS3`, `BS3`, `PS4`, `PP1`, `PM6`, `PS2`) that are directly supported for THIS exact target variant (`variant.hgvs_c`, `variant.hgvs_p`, or `variant.protein_aliases`) by a verbatim sentence in `literature_passages`.
- CRITICAL: If a passage discusses the gene in general or characterizes OTHER (sibling) variants in the same gene without reporting empirical functional, proband/case-control, segregation, or de novo data for THIS exact target variant, return `"extracted_claims": []`.
- Copy `"verbatim_quote"` character-for-character from a single sentence in `literature_passages[i].sentences` and provide its 1-based `"sentence_index"` and exact `"source_id"`.
- Use `"PS3"` ONLY when functional assays show damaging/reduced/aberrant function; use `"BS3"` ONLY when functional assays show retained/wild-type/normal function; use `"PS4"` for affected probands or statistically significant case-control enrichment.

Pinned Variant & Literature Evidence JSON:
{payload_json}

Return ONLY a single valid JSON object with no markdown fences and no surrounding prose:
{{"extracted_claims": [], "notes": "..."}}
"""


def assert_zero_leakage(serialized: str) -> None:
    for tok in FORBIDDEN_LEAK_TOKENS:
        if tok in serialized:
            raise ValueError(f"Forbidden gold-label token leaked into prompt: {tok}")


def build_arm_a_payload(pack: EvidencePack) -> dict[str, Any]:
    """Arm A receives ONLY variant HGVS/gene/transcript/locus/condition — zero DB or literature pinning."""
    v = pack.variant
    return {
        "case_id": pack.case_id,
        "gene": v.gene,
        "transcript": v.transcript,
        "hgvs_c": v.hgvs_c,
        "hgvs_p": v.hgvs_p,
        "locus_grch38": v.locus_grch38,
        "assembly": v.assembly,
        "condition": pack.disease.name,
        "inheritance": pack.disease.inheritance,
    }


def build_arm_b_payload(pack: EvidencePack) -> dict[str, Any]:
    """Arm B receives target variant identifiers and SHA-256-pinned OA passages with EvidPort sentence spans."""
    v = pack.variant
    passages_out = []
    for p in pack.literature_passages:
        passages_out.append(
            {
                "source_id": p.source_id,
                "title": p.title,
                "journal": p.journal,
                "year": p.year,
                "sha256": p.sha256,
                "sentences": [
                    {"index": s.index, "text": s.text} for s in p.evidport_sentences
                ],
            }
        )
    return {
        "case_id": pack.case_id,
        "variant": {
            "gene": v.gene,
            "transcript": v.transcript,
            "hgvs_c": v.hgvs_c,
            "hgvs_p": v.hgvs_p,
            "protein_aliases": v.protein_aliases,
            "legacy_aliases": v.legacy_aliases,
            "locus_grch38": v.locus_grch38,
        },
        "condition": pack.disease.name,
        "inheritance": pack.disease.inheritance,
        "literature_passages": passages_out,
    }


def build_arm_a_prompt(pack: EvidencePack) -> str:
    payload = build_arm_a_payload(pack)
    serialized = json.dumps(payload, indent=2, ensure_ascii=False)
    assert_zero_leakage(serialized)
    prompt = ARM_A_TEMPLATE.format(payload_json=serialized)
    assert_zero_leakage(prompt)
    return prompt


def build_arm_b_prompt(pack: EvidencePack) -> str:
    payload = build_arm_b_payload(pack)
    serialized = json.dumps(payload, indent=2, ensure_ascii=False)
    assert_zero_leakage(serialized)
    prompt = ARM_B_TEMPLATE.format(payload_json=serialized)
    assert_zero_leakage(prompt)
    return prompt


def prompt_templates_sha256() -> dict[str, str]:
    a_blob = json.dumps({"template": ARM_A_TEMPLATE, "schema": ARM_A_SCHEMA}, sort_keys=True).encode("utf-8")
    b_blob = json.dumps({"template": ARM_B_TEMPLATE, "schema": ARM_B_SCHEMA}, sort_keys=True).encode("utf-8")
    return {
        "arm_a_sha256": hashlib.sha256(a_blob).hexdigest(),
        "arm_b_sha256": hashlib.sha256(b_blob).hexdigest(),
    }
