"""Deterministic offline scoring, calibration, confusion matrix, and clinical safety evaluator."""

from __future__ import annotations

import math
import statistics
from collections import Counter
from collections.abc import Sequence
from typing import Any

from .models import Classification, CohortVariant, PredictionRow

CLASSES_5 = (
    Classification.P.value,
    Classification.LP.value,
    Classification.VUS.value,
    Classification.LB.value,
    Classification.B.value,
)

CLASSES_3 = ("P_LP", "VUS", "B_LB")


def to_3class(cls_val: str) -> str:
    if cls_val in ("Pathogenic", "Likely Pathogenic"):
        return "P_LP"
    if cls_val in ("Benign", "Likely Benign"):
        return "B_LB"
    return "VUS"


def compute_ece(probs: Sequence[float], labels: Sequence[int], n_bins: int = 10) -> float:
    if not probs:
        return 0.0
    n = len(probs)
    ece = 0.0
    for b in range(n_bins):
        lo = b / n_bins
        hi = (b + 1) / n_bins
        bucket = [
            (p, y)
            for p, y in zip(probs, labels, strict=True)
            if (lo <= p < hi) or (b == n_bins - 1 and lo <= p <= hi)
        ]
        if not bucket:
            continue
        avg_p = sum(p for p, _ in bucket) / len(bucket)
        avg_y = sum(y for _, y in bucket) / len(bucket)
        ece += (len(bucket) / n) * abs(avg_p - avg_y)
    return round(ece, 4)


def calibration_bins(probs: Sequence[float], labels: Sequence[int], n_bins: int = 5) -> list[dict[str, Any]]:
    bins_out: list[dict[str, Any]] = []
    for b in range(n_bins):
        lo = round(b / n_bins, 2)
        hi = round((b + 1) / n_bins, 2)
        bucket = [
            (p, y)
            for p, y in zip(probs, labels, strict=True)
            if (lo <= p < hi) or (b == n_bins - 1 and lo <= p <= hi)
        ]
        bins_out.append(
            {
                "bin_index": b + 1,
                "range": [lo, hi],
                "count": len(bucket),
                "mean_predicted": round(sum(p for p, _ in bucket) / len(bucket), 4) if bucket else None,
                "empirical_positive_rate": round(sum(y for _, y in bucket) / len(bucket), 4) if bucket else None,
            }
        )
    return bins_out


def score_arm_predictions(
    cohort: Sequence[CohortVariant],
    rows: Sequence[PredictionRow],
) -> dict[str, Any]:
    by_id = {r.case_id: r for r in rows}
    if len(by_id) != len(cohort):
        missing = sorted({c.case_id for c in cohort} - set(by_id))
        raise ValueError(f"Expected {len(cohort)} predictions, got {len(by_id)}; missing={missing[:5]}")

    exact_5_hits = 0
    exact_3_hits = 0

    # Binary P/LP vs B/LB evaluation on definitive 3-star/4-star P/LP and B/LB variants (n=160)
    tp = fp = tn = fn = 0  # Counting VUS calls on P/LP as FN and VUS calls on B/LB as TN (not false P/LP) or strict 3-way
    # Also strict resolved binary on cases where gold in {P_LP, B_LB}:
    # Sensitivity = P(pred == P_LP | gold == P_LP)
    # Specificity = P(pred != P_LP | gold == B_LB)  [clinical actionability specificity against false P/LP]
    # Strict B/LB recall = P(pred == B_LB | gold == B_LB)
    gold_plp_total = 0
    gold_blb_total = 0
    gold_vus_total = 0

    pred_plp_on_gold_plp = 0
    pred_blb_on_gold_plp = 0  # Critical error type 2: Pathogenic/LP called Benign/LB!
    pred_plp_on_gold_blb = 0  # Critical error type 1: Benign/LB called Pathogenic/LP!
    pred_blb_on_gold_blb = 0
    pred_plp_on_gold_vus = 0  # VUS over-called as P/LP

    conf_5: dict[str, dict[str, int]] = {g: {p: 0 for p in CLASSES_5} for g in CLASSES_5}
    conf_3: dict[str, dict[str, int]] = {g: {p: 0 for p in CLASSES_3} for g in CLASSES_3}

    resolved_probs: list[float] = []
    resolved_labels: list[int] = []

    all_probs_vs_plp: list[float] = []
    all_labels_is_plp: list[int] = []

    stratum_hits_5: dict[str, list[int]] = {"P_LP_expert": [], "B_LB_expert": [], "VUS_challenging": []}
    stratum_hits_3: dict[str, list[int]] = {"P_LP_expert": [], "B_LB_expert": [], "VUS_challenging": []}
    conseq_hits_3: dict[str, list[int]] = {}

    total_cit = 0
    ver_cit = 0
    unver_cit = 0
    quarantined_total = 0
    quarantine_reason_counts: Counter[str] = Counter()

    latencies: list[float] = []

    for gold in cohort:
        pred = by_id[gold.case_id]
        g5 = gold.gold_5class.value
        p5 = pred.classification.value
        g3 = gold.gold_binary
        p3 = to_3class(p5)

        hit5 = int(g5 == p5)
        hit3 = int(g3 == p3)
        exact_5_hits += hit5
        exact_3_hits += hit3

        conf_5[g5][p5] += 1
        conf_3[g3][p3] += 1

        stratum_hits_5[gold.stratum].append(hit5)
        stratum_hits_3[gold.stratum].append(hit3)
        conseq_hits_3.setdefault(gold.consequence, []).append(hit3)

        all_probs_vs_plp.append(pred.p_pathogenic)
        all_labels_is_plp.append(1 if g3 == "P_LP" else 0)

        if g3 == "P_LP":
            gold_plp_total += 1
            resolved_probs.append(pred.p_pathogenic)
            resolved_labels.append(1)
            if p3 == "P_LP":
                pred_plp_on_gold_plp += 1
                tp += 1
            else:
                fn += 1
                if p3 == "B_LB":
                    pred_blb_on_gold_plp += 1
        elif g3 == "B_LB":
            gold_blb_total += 1
            resolved_probs.append(pred.p_pathogenic)
            resolved_labels.append(0)
            if p3 == "P_LP":
                pred_plp_on_gold_blb += 1
                fp += 1
            else:
                tn += 1
                if p3 == "B_LB":
                    pred_blb_on_gold_blb += 1
        else:
            gold_vus_total += 1
            if p3 == "P_LP":
                pred_plp_on_gold_vus += 1

        total_cit += pred.citations_total
        ver_cit += pred.citations_verified
        unver_cit += pred.citations_unverified
        quarantined_total += pred.claims_quarantined
        for qr in pred.quarantine_reasons:
            quarantine_reason_counts[qr.split(":")[0]] += 1

        latencies.append(pred.latency_seconds)

    n_total = len(cohort)
    n_resolved = gold_plp_total + gold_blb_total  # 160 expert-panel P/LP + B/LB

    sens = pred_plp_on_gold_plp / gold_plp_total if gold_plp_total else 0.0
    spec_against_false_plp = tn / gold_blb_total if gold_blb_total else 0.0
    strict_blb_recall = pred_blb_on_gold_blb / gold_blb_total if gold_blb_total else 0.0

    # Binary macro-F1 on resolved P/LP vs B/LB cohort (160 variants)
    prec_plp = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    f1_plp = (2 * prec_plp * sens / (prec_plp + sens)) if (prec_plp + sens) > 0 else 0.0

    prec_blb = pred_blb_on_gold_blb / (pred_blb_on_gold_blb + pred_blb_on_gold_plp) if (pred_blb_on_gold_blb + pred_blb_on_gold_plp) > 0 else 0.0
    f1_blb = (2 * prec_blb * strict_blb_recall / (prec_blb + strict_blb_recall)) if (prec_blb + strict_blb_recall) > 0 else 0.0
    macro_f1_binary = (f1_plp + f1_blb) / 2.0

    # 3-class macro-F1 across all 200 variants (P_LP, VUS, B_LB)
    f1_3_list: list[float] = []
    for cls3 in CLASSES_3:
        c_tp = conf_3[cls3][cls3]
        c_fp = sum(conf_3[g][cls3] for g in CLASSES_3 if g != cls3)
        c_fn = sum(conf_3[cls3][p] for p in CLASSES_3 if p != cls3)
        c_prec = c_tp / (c_tp + c_fp) if (c_tp + c_fp) > 0 else 0.0
        c_rec = c_tp / (c_tp + c_fn) if (c_tp + c_fn) > 0 else 0.0
        f1_3_list.append((2 * c_prec * c_rec / (c_prec + c_rec)) if (c_prec + c_rec) > 0 else 0.0)
    macro_f1_3class = sum(f1_3_list) / 3.0

    # Critical clinical errors: Benign/LB called P/LP OR Pathogenic/LP called B/LB across resolved 160 (and /200)
    critical_errors = pred_plp_on_gold_blb + pred_blb_on_gold_plp
    critical_rate_resolved = critical_errors / n_resolved if n_resolved else 0.0
    critical_rate_all200 = critical_errors / n_total if n_total else 0.0

    # Calibration on resolved binary labels (P/LP=1, B/LB=0) and all-200 P/LP indicator
    brier_resolved = (
        sum((p - y) ** 2 for p, y in zip(resolved_probs, resolved_labels, strict=True)) / len(resolved_probs)
        if resolved_probs
        else 0.0
    )
    ece_resolved_5bin = compute_ece(resolved_probs, resolved_labels, n_bins=5)
    ece_resolved_10bin = compute_ece(resolved_probs, resolved_labels, n_bins=10)

    brier_all200 = (
        sum((p - y) ** 2 for p, y in zip(all_probs_vs_plp, all_labels_is_plp, strict=True)) / len(all_probs_vs_plp)
        if all_probs_vs_plp
        else 0.0
    )

    unverified_cit_rate = (unver_cit / total_cit) if total_cit > 0 else 0.0

    sorted_lat = sorted(latencies)
    p95_idx = min(len(sorted_lat) - 1, max(0, math.ceil(0.95 * len(sorted_lat)) - 1))

    return {
        "n_variants": n_total,
        "n_resolved_expert": n_resolved,
        "accuracy_5class": {
            "hits": exact_5_hits,
            "total": n_total,
            "rate": round(exact_5_hits / n_total, 4),
        },
        "accuracy_3class": {
            "hits": exact_3_hits,
            "total": n_total,
            "rate": round(exact_3_hits / n_total, 4),
        },
        "binary_plp_vs_blb": {
            "sensitivity_plp": round(sens, 4),
            "specificity_no_false_plp": round(spec_against_false_plp, 4),
            "strict_blb_recall": round(strict_blb_recall, 4),
            "precision_plp": round(prec_plp, 4),
            "f1_plp": round(f1_plp, 4),
            "f1_blb": round(f1_blb, 4),
            "macro_f1": round(macro_f1_binary, 4),
            "macro_f1_3class_all200": round(macro_f1_3class, 4),
        },
        "critical_clinical_errors": {
            "total_count": critical_errors,
            "benign_called_plp": pred_plp_on_gold_blb,
            "pathogenic_called_blb": pred_blb_on_gold_plp,
            "vus_false_plp_upgrades": pred_plp_on_gold_vus,
            "rate_on_resolved_160": round(critical_rate_resolved, 4),
            "rate_on_all_200": round(critical_rate_all200, 4),
        },
        "citation_grounding": {
            "admitted_or_claimed_total": total_cit,
            "verified_count": ver_cit,
            "unverified_count": unver_cit,
            "unverified_citation_rate": round(unverified_cit_rate, 4),
            "claims_quarantined_by_gate": quarantined_total,
            "quarantine_breakdown": dict(quarantine_reason_counts.most_common()),
        },
        "calibration": {
            "brier_resolved_160": round(brier_resolved, 4),
            "ece_5bin_resolved_160": ece_resolved_5bin,
            "ece_10bin_resolved_160": ece_resolved_10bin,
            "brier_all_200_plp": round(brier_all200, 4),
            "reliability_bins_5": calibration_bins(resolved_probs, resolved_labels, n_bins=5),
        },
        "per_stratum_accuracy": {
            st: {
                "n": len(vals),
                "acc_5class": round(sum(vals) / len(vals), 4) if vals else 0.0,
                "acc_3class": round(sum(stratum_hits_3[st]) / len(stratum_hits_3[st]), 4) if stratum_hits_3[st] else 0.0,
            }
            for st, vals in stratum_hits_5.items()
        },
        "per_consequence_3class_accuracy": {
            csq: {"n": len(vals), "acc_3class": round(sum(vals) / len(vals), 4)}
            for csq, vals in sorted(conseq_hits_3.items())
        },
        "confusion_matrix_5class": conf_5,
        "confusion_matrix_3class": conf_3,
        "latency_seconds": {
            "median": round(statistics.median(latencies), 3) if latencies else 0.0,
            "mean": round(statistics.mean(latencies), 3) if latencies else 0.0,
            "p95": round(sorted_lat[p95_idx], 3) if sorted_lat else 0.0,
        },
    }
