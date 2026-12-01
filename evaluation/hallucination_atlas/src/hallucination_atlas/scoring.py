"""Deterministic math.fsum-based aggregation for `results/hallucination_atlas_summary.json`."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from .harvest import RELEASE
from .llm_extract import CROSS_VENDOR_JUDGE_MAP, VENDORS
from .models import (
    DOMAIN_LABELS,
    DOMAIN_ORDER,
    FAILURE_TAXONOMY_LABELS,
    FAILURE_TAXONOMY_ORDER,
    AuditedClaim,
    PaperCorpusFile,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rate(num: int, den: int) -> float:
    if den <= 0:
        return 0.0
    return round(num / den, 6)


def _fsum_mean(values: list[float]) -> float:
    if not values:
        return 0.0
    return round(math.fsum(values) / len(values), 6)


def _brier_and_ece(rows: list[AuditedClaim]) -> tuple[float, float]:
    """Compute Brier score and 10-bin Expected Calibration Error (ECE) of LLM confidence vs faithfulness."""
    if not rows:
        return 0.0, 0.0
    n = len(rows)
    sq_errors = [
        (r.claim.confidence - (1.0 if r.final_status == "admitted" else 0.0)) ** 2
        for r in rows
    ]
    brier = round(math.fsum(sq_errors) / n, 6)

    bins: list[list[AuditedClaim]] = [[] for _ in range(10)]
    for r in rows:
        b_idx = min(9, max(0, int(r.claim.confidence * 10.0)))
        bins[b_idx].append(r)

    ece_terms: list[float] = []
    for b_rows in bins:
        if not b_rows:
            continue
        mean_conf = math.fsum(x.claim.confidence for x in b_rows) / len(b_rows)
        emp_acc = math.fsum(1.0 if x.final_status == "admitted" else 0.0 for x in b_rows) / len(b_rows)
        ece_terms.append((len(b_rows) / n) * abs(mean_conf - emp_acc))

    return brier, round(math.fsum(ece_terms), 6)


def _summarize_slice(rows: list[AuditedClaim]) -> dict[str, Any]:
    total = len(rows)
    admitted = sum(1 for r in rows if r.final_status == "admitted")
    quarantined = sum(1 for r in rows if r.final_status == "quarantined")
    rejected = sum(1 for r in rows if r.final_status == "rejected")
    flagged = quarantined + rejected

    evidport_pass = sum(1 for r in rows if r.deterministic_audit.evidport_admitted)
    evidport_fail = total - evidport_pass
    det_flagged = sum(1 for r in rows if r.deterministic_audit.deterministic_status != "admitted")

    # Layer attribution
    caught_by_evidport = sum(1 for r in rows if not r.deterministic_audit.evidport_admitted)
    caught_by_bev027_confirmed = sum(
        1
        for r in rows
        if r.deterministic_audit.evidport_admitted
        and r.deterministic_audit.deterministic_status != "admitted"
        and r.final_status != "admitted"
    )
    caught_by_cross_vendor_only = sum(
        1
        for r in rows
        if r.deterministic_audit.deterministic_status == "admitted"
        and r.final_status != "admitted"
    )
    det_false_alarms_cleared = sum(
        1
        for r in rows
        if r.deterministic_audit.evidport_admitted
        and r.deterministic_audit.deterministic_status != "admitted"
        and r.final_status == "admitted"
    )

    clean_sample_rows = [r for r in rows if r.cross_vendor_adjudication.in_clean_audit_sample]
    clean_sample_defects = sum(1 for r in clean_sample_rows if r.final_status != "admitted")

    any_tag_counts: dict[str, dict[str, Any]] = {}
    primary_tag_counts: dict[str, dict[str, Any]] = {}
    for tag in FAILURE_TAXONOMY_ORDER:
        c_any = sum(1 for r in rows if tag in r.final_failure_tags)
        c_prim = sum(1 for r in rows if r.primary_failure_tag == tag)
        any_tag_counts[tag] = {
            "label": FAILURE_TAXONOMY_LABELS[tag],
            "count": c_any,
            "rate": _rate(c_any, total),
            "share_of_defects": _rate(c_any, flagged) if flagged else 0.0,
        }
        primary_tag_counts[tag] = {
            "label": FAILURE_TAXONOMY_LABELS[tag],
            "count": c_prim,
            "rate": _rate(c_prim, total),
            "share_of_defects": _rate(c_prim, flagged) if flagged else 0.0,
        }

    brier, ece = _brier_and_ece(rows)
    mean_conf = _fsum_mean([r.claim.confidence for r in rows])
    mean_lat = _fsum_mean([r.claim.latency_seconds for r in rows])

    return {
        "total_claims": total,
        "admitted_claims": admitted,
        "quarantined_claims": quarantined,
        "rejected_claims": rejected,
        "total_defective_claims": flagged,
        "admitted_rate": _rate(admitted, total),
        "hallucination_or_defect_rate": _rate(flagged, total),
        "quarantined_rate": _rate(quarantined, total),
        "rejected_rate": _rate(rejected, total),
        "evidport_verbatim_pass_count": evidport_pass,
        "evidport_verbatim_pass_rate": _rate(evidport_pass, total),
        "evidport_quote_defect_count": evidport_fail,
        "evidport_quote_defect_rate": _rate(evidport_fail, total),
        "deterministic_flagged_count": det_flagged,
        "deterministic_flagged_rate": _rate(det_flagged, total),
        "layer_attribution": {
            "caught_by_evidport_provenance": caught_by_evidport,
            "caught_by_bev027_semantic_confirmed": caught_by_bev027_confirmed,
            "caught_by_cross_vendor_adjudication_only": caught_by_cross_vendor_only,
            "deterministic_heuristic_flags_cleared_by_judge": det_false_alarms_cleared,
            "deterministic_coverage_of_all_defects": _rate(
                caught_by_evidport + caught_by_bev027_confirmed, flagged
            )
            if flagged
            else 1.0,
        },
        "clean_audit_sample": {
            "sampled_clean_claims": len(clean_sample_rows),
            "subtle_defects_found_by_cross_vendor": clean_sample_defects,
            "residual_false_negative_rate": _rate(clean_sample_defects, len(clean_sample_rows)),
        },
        "calibration": {
            "mean_reported_confidence": mean_conf,
            "brier_score": brier,
            "ece_10bin": ece,
        },
        "mean_claim_latency_seconds": mean_lat,
        "failure_taxonomy_any": any_tag_counts,
        "failure_taxonomy_primary": primary_tag_counts,
    }


def compute_atlas_summary(
    corpus: PaperCorpusFile,
    manifest_sha256: str,
    audited_claims: list[AuditedClaim],
    *,
    audited_jsonl_sha256: str,
) -> dict[str, Any]:
    """Compute the full reproducible Hallucination Atlas summary dictionary."""
    overall = _summarize_slice(audited_claims)

    by_vendor: dict[str, Any] = {}
    for spec in VENDORS:
        v_rows = [r for r in audited_claims if r.claim.vendor_id == spec.vendor_id]
        judge_id = CROSS_VENDOR_JUDGE_MAP[spec.vendor_id]
        resolved_models = sorted({r.claim.resolved_model for r in v_rows})
        judge_models = sorted({r.cross_vendor_adjudication.judge_model for r in v_rows})
        by_vendor[spec.vendor_id] = {
            "vendor_id": spec.vendor_id,
            "display_name": spec.display_name,
            "short_label": spec.short_label,
            "vendor": spec.vendor,
            "cli": spec.cli,
            "configured_model": spec.configured_model,
            "resolved_models": resolved_models,
            "cross_vendor_judge_id": judge_id,
            "cross_vendor_judge_models": judge_models,
            "papers_evaluated": len({r.claim.paper_id for r in v_rows}),
            **_summarize_slice(v_rows),
        }

    by_domain: dict[str, Any] = {}
    for dom in DOMAIN_ORDER:
        d_rows = [r for r in audited_claims if r.claim.domain == dom]
        by_domain[dom] = {
            "domain": dom,
            "domain_label": DOMAIN_LABELS[dom],
            "paper_count": sum(1 for p in corpus.papers if p.domain == dom),
            **_summarize_slice(d_rows),
        }

    vendor_list = [by_vendor[v.vendor_id] for v in VENDORS]
    macro_3vendor = {
        "admitted_rate": _fsum_mean([v["admitted_rate"] for v in vendor_list]),
        "hallucination_or_defect_rate": _fsum_mean(
            [v["hallucination_or_defect_rate"] for v in vendor_list]
        ),
        "evidport_verbatim_pass_rate": _fsum_mean(
            [v["evidport_verbatim_pass_rate"] for v in vendor_list]
        ),
        "evidport_quote_defect_rate": _fsum_mean(
            [v["evidport_quote_defect_rate"] for v in vendor_list]
        ),
        "brier_score": _fsum_mean([v["calibration"]["brier_score"] for v in vendor_list]),
        "ece_10bin": _fsum_mean([v["calibration"]["ece_10bin"] for v in vendor_list]),
        "failure_taxonomy_any_rate": {
            tag: _fsum_mean(
                [v["failure_taxonomy_any"][tag]["rate"] for v in vendor_list]
            )
            for tag in FAILURE_TAXONOMY_ORDER
        },
        "failure_taxonomy_primary_rate": {
            tag: _fsum_mean(
                [v["failure_taxonomy_primary"][tag]["rate"] for v in vendor_list]
            )
            for tag in FAILURE_TAXONOMY_ORDER
        },
    }

    journal_counts: dict[str, int] = {}
    year_counts: dict[str, int] = {}
    for p in corpus.papers:
        journal_counts[p.journal] = journal_counts.get(p.journal, 0) + 1
        yk = str(p.pub_year)
        year_counts[yk] = year_counts.get(yk, 0) + 1

    return {
        "benchmark": "Biomedical LLM Hallucination Atlas",
        "release": RELEASE,
        "corpus": {
            "paper_count": corpus.paper_count,
            "domain_counts": corpus.domain_counts,
            "total_evidport_sentences": sum(len(p.evidport_sentences) for p in corpus.papers),
            "total_excerpt_words": sum(p.word_count for p in corpus.papers),
            "journals": dict(sorted(journal_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
            "pub_years": dict(sorted(year_counts.items())),
            "papers_manifest_sha256": manifest_sha256,
        },
        "protocol": {
            "extraction_runs": corpus.paper_count * len(VENDORS),
            "vendors_evaluated": len(VENDORS),
            "zero_tool_blind_isolation": True,
            "deterministic_gate": "EvidPort (sentence_span, align, evaluate_quote_gate) + BEV027 (SemanticSupportChecker)",
            "cross_vendor_adjudication_rotation": CROSS_VENDOR_JUDGE_MAP,
            "audited_claims_jsonl": "results/audited_claims.jsonl",
            "audited_claims_sha256": audited_jsonl_sha256,
        },
        "overall": overall,
        "macro_3vendor_mean": macro_3vendor,
        "by_vendor": by_vendor,
        "by_domain": by_domain,
    }


def write_results_artifacts(
    corpus: PaperCorpusFile,
    manifest_path: Path,
    audited_claims: list[AuditedClaim],
    results_dir: Path,
) -> dict[str, Any]:
    """Write `results/audited_claims.jsonl` and `results/hallucination_atlas_summary.json`."""
    results_dir.mkdir(parents=True, exist_ok=True)
    manifest_sha = _sha256_bytes(manifest_path.read_bytes())

    jsonl_lines = [
        json.dumps(row.model_dump(mode="json"), ensure_ascii=False, sort_keys=True) + "\n"
        for row in audited_claims
    ]
    jsonl_bytes = "".join(jsonl_lines).encode("utf-8")
    jsonl_path = results_dir / "audited_claims.jsonl"
    jsonl_path.write_bytes(jsonl_bytes)
    jsonl_sha = _sha256_bytes(jsonl_bytes)

    summary = compute_atlas_summary(
        corpus,
        manifest_sha,
        audited_claims,
        audited_jsonl_sha256=jsonl_sha,
    )
    summary_path = results_dir / "hallucination_atlas_summary.json"
    summary_path.write_bytes(
        (json.dumps(summary, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    )
    return summary
