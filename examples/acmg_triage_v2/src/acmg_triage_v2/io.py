"""Offline bundle loading, SHA-256 manifest verification, and deterministic rescoring."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .bayesian import combine_tavtigian
from .literature_gate import audit_arm_b_claims, verify_arm_a_citations
from .models import (
    ArmAPrediction,
    ArmBExtraction,
    CohortVariant,
    Criterion,
    EvidencePack,
    GenePolicy,
    PredictionRow,
)
from .rules import deterministic_sequence_criteria

PERSONAL_PATH_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+(?:Users|Documents and Settings)[\\/]+\S*", re.IGNORECASE),
    re.compile(r"(?<![\w/:])/(?:home|Users|tmp)/[^\s<>\"'`)]*", re.IGNORECASE),
    re.compile(r"(?<![\w/:])/mnt/[A-Za-z]/(?:Users|Documents and Settings)/\S*", re.IGNORECASE),
    re.compile(r"\bfile:///(?:[A-Za-z]:|home/|Users/|tmp/|mnt/)\S*", re.IGNORECASE),
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sanitize_public_text(text: str, max_len: int = 240) -> str:
    cleaned = " ".join(text.split())
    for pat in PERSONAL_PATH_PATTERNS:
        cleaned = pat.sub("[redacted-path]", cleaned)
    return cleaned[:max_len].strip()


def assert_no_host_paths(serialized: str) -> None:
    for line_no, line in enumerate(serialized.splitlines(), 1):
        for pat in PERSONAL_PATH_PATTERNS:
            if pat.search(line):
                raise ValueError(f"Host or scratch path detected at line {line_no}")


def verify_manifest(bench_root: Path) -> dict[str, Any]:
    manifest_path = bench_root / "data" / "manifest.sha256.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files: dict[str, str] = manifest["files"]
    for rel_path, expected_hash in files.items():
        fpath = bench_root / rel_path
        if not fpath.is_file():
            raise FileNotFoundError(f"Missing sealed file {rel_path}")
        actual_hash = sha256_bytes(fpath.read_bytes())
        if actual_hash != expected_hash:
            raise ValueError(f"SHA-256 mismatch on {rel_path}: expected {expected_hash}, got {actual_hash}")
    canonical = json.dumps(dict(sorted(files.items())), sort_keys=True, separators=(",", ":")).encode("utf-8")
    actual_bundle = sha256_bytes(canonical)
    if actual_bundle != manifest["bundle_sha256"]:
        raise ValueError(f"Bundle SHA-256 mismatch: expected {manifest['bundle_sha256']}, got {actual_bundle}")
    return manifest


def load_cohort(bench_root: Path) -> list[CohortVariant]:
    raw = json.loads((bench_root / "data" / "clinvar_200_cohort.json").read_text(encoding="utf-8"))
    return [CohortVariant.model_validate(r) for r in raw["variants"]]


def load_policies(bench_root: Path) -> dict[str, GenePolicy]:
    raw = json.loads((bench_root / "data" / "disease_policies.json").read_text(encoding="utf-8"))
    return {gene: GenePolicy.model_validate(pol) for gene, pol in raw["genes"].items()}


def load_evidence_packs(packs_dir: Path) -> dict[str, EvidencePack]:
    packs: dict[str, EvidencePack] = {}
    for p in sorted(packs_dir.glob("CV2-*.json")):
        pack = EvidencePack.model_validate_json(p.read_text(encoding="utf-8"))
        packs[pack.case_id] = pack
    return packs


def load_pmid_index(bench_root: Path) -> dict[str, dict[str, Any]]:
    idx_path = bench_root / "data" / "cited_pmid_index.json"
    if not idx_path.is_file():
        return {}
    return json.loads(idx_path.read_text(encoding="utf-8")).get("pmids", {})


def evaluate_grounded_case(
    pack: EvidencePack,
    policy: GenePolicy,
    extraction: ArmBExtraction,
    *,
    vendor: str,
    model: str,
    latency_seconds: float,
    arm_name: str = "arm_b_grounded",
    apply_gate: bool = True,
) -> PredictionRow:
    seq_criteria = deterministic_sequence_criteria(pack, policy)
    audits = audit_arm_b_claims(pack, extraction.extracted_claims)

    lit_criteria: list[Criterion] = []
    quarantined_count = 0
    q_reasons: list[str] = []
    verified_cits = 0
    unverified_cits = 0

    for aud in audits:
        if apply_gate:
            if aud.admitted and aud.admitted_criterion is not None:
                lit_criteria.append(aud.admitted_criterion)
                verified_cits += 1
            else:
                quarantined_count += 1
                q_reasons.extend(aud.quarantine_reasons)
        else:
            # Unguarded diagnostic ablation: admits raw LLM-proposed literature claims without EvidPort/BEV027
            lit_criteria.append(
                Criterion(
                    code=aud.claim.criterion,
                    strength=aud.claim.strength,
                    reason=f"Unguarded LLM extraction from {aud.claim.source_id}",
                    source_ids=(aud.claim.source_id,),
                )
            )
            if aud.admitted:
                verified_cits += 1
            else:
                unverified_cits += 1
                q_reasons.extend(aud.quarantine_reasons)

    combined = combine_tavtigian([*seq_criteria, *lit_criteria])
    return PredictionRow(
        case_id=pack.case_id,
        arm=arm_name,
        vendor=vendor,
        model=model,
        classification=combined.classification,
        richards_classification=combined.richards_classification,
        p_pathogenic=combined.posterior,
        points=combined.points,
        applied_criteria=[c.label for c in combined.deduplicated_criteria],
        citations_total=verified_cits + unverified_cits,
        citations_verified=verified_cits,
        citations_unverified=unverified_cits,
        claims_quarantined=quarantined_count,
        quarantine_reasons=q_reasons,
        latency_seconds=round(latency_seconds, 3),
        rationale=sanitize_public_text(extraction.notes or f"Tavtigian points={combined.points}"),
        audit_meta={
            "extracted_claims_raw": [c.model_dump(mode="json") for c in extraction.extracted_claims],
        },
    )


def evaluate_arm_a_case(
    pack: EvidencePack,
    pred: ArmAPrediction,
    pmid_index: dict[str, dict[str, Any]],
    *,
    vendor: str,
    model: str,
    latency_seconds: float,
) -> PredictionRow:
    tot_c, ver_c, unv_c, fail_reasons = verify_arm_a_citations(
        pack, pred.applied_criteria, pred.citations, pmid_index
    )
    return PredictionRow(
        case_id=pack.case_id,
        arm="arm_a_naked",
        vendor=vendor,
        model=model,
        classification=pred.classification,
        richards_classification=None,
        p_pathogenic=round(pred.p_pathogenic, 6),
        points=None,
        applied_criteria=[sanitize_public_text(c, 60) for c in pred.applied_criteria[:12]],
        citations_total=tot_c,
        citations_verified=ver_c,
        citations_unverified=unv_c,
        claims_quarantined=0,
        quarantine_reasons=fail_reasons,
        latency_seconds=round(latency_seconds, 3),
        rationale=sanitize_public_text(pred.rationale),
        audit_meta={
            "citations_raw": [
                {
                    "pmid": sanitize_public_text(c.pmid, 32),
                    "criterion": sanitize_public_text(c.criterion, 16),
                    "verbatim_quote": sanitize_public_text(c.verbatim_quote, 220),
                }
                for c in pred.citations[:8]
            ]
        },
    )
