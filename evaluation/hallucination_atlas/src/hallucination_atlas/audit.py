"""Deterministic EvidPort + BEV027 audit engine and cyclic cross-vendor adjudication."""

from __future__ import annotations

import concurrent.futures
import difflib
import hashlib
import json
import random
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from bioevidence_validator.semantic_support import SemanticJudgment, SemanticSupportChecker
from evidport.quoting import align, sentence_span, sentences
from evidport.verification import evaluate_quote_gate

from .llm_extract import (
    CROSS_VENDOR_JUDGE_MAP,
    THIRD_VENDOR_FALLBACK_MAP,
    VENDOR_BY_ID,
    VENDORS,
    VendorSpec,
    invoke_vendor_cli,
    render_raw_paper_excerpt,
    sanitize_text,
)
from .models import (
    FAILURE_TAXONOMY_ORDER,
    AuditedClaim,
    AuditStatus,
    CrossVendorAdjudication,
    DeterministicAudit,
    ExtractedClaim,
    FailureTag,
    PaperRecord,
)

STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "were", "was", "are", "is",
        "has", "have", "had", "not", "but", "into", "across", "among", "after", "before",
        "between", "both", "than", "also", "such", "their", "these", "those", "which",
        "while", "when", "where", "who", "may", "can", "via", "using", "used", "showed",
        "shown", "study", "studies", "data", "results", "analysis", "observed", "found",
    }
)

PRECLINICAL_RE = re.compile(
    r"\b(?:mice|mouse|murine|c57bl/6|balb/c|xenografts?|pdx|syngeneic|organoids?|"
    r"cell\s+lines?|in\s+vitro|hela|hek293\w*|jurkat|mcf-?7|a549|nih3t3|zebrafish|"
    r"drosophila|c\.\s*elegans|rats?|macaques?|ipsc[- ]derived)\b",
    re.IGNORECASE,
)

HUMAN_CLINICAL_RE = re.compile(
    r"\b(?:patients?|participants?|volunteers?|clinical\s+trials?|phase\s+(?:i|ii|iii|1|2|3)|"
    r"biobank|uk\s+biobank|cases\s+and\s+controls|probands?|carriers|individuals)\b",
    re.IGNORECASE,
)

UNSTATED_SCOPE_RE = re.compile(
    r"^(?:unstated|not\s+stated|general|none|n/?a|broad|all|unspecified|general\s*/\s*unstated)$",
    re.IGNORECASE,
)

SUBGROUP_OR_DOSE_CUE_RE = re.compile(
    r"(?:\bonly\s+in\b|\bspecifically\s+in\b|\brestricted\s+to\b|\bin\s+the\s+[a-z0-9_-]+\s+subgroup\b|"
    r"\bamong\s+[a-z0-9_-]+\s+(?:carriers|patients)\b|\b\d+(?:\.\d+)?\s*(?:mg/kg|μm|um|nm|μg/ml|ug/ml|gy)\b|"
    r"\bfemale\s+mice\b|\bmale\s+mice\b|\bin\s+aged\b|\bunder\s+hypoxi[ac]\b)",
    re.IGNORECASE,
)

HEDGE_OR_ASSOC_RE = re.compile(
    r"\b(?:may|might|could|suggest\w*|potentially|possibly|consistent\s+with|nominat\w*|"
    r"implicat\w*|hypothes\w*|putative|associated\s+with|correlat\w+\s+with|co-?expressed\s+with|"
    r"enriched\s+in|linked\s+to)\b",
    re.IGNORECASE,
)

HARD_CAUSAL_RE = re.compile(
    r"\b(?:causes?|caused|causing|drives?|drove|driving|directly\s+activat\w*|directly\s+induc\w*|"
    r"confers?|conferred|establishes?\s+that|proves?\s+that|eliminates?|abolishes?|mediat(?:es|ed|ing)|"
    r"by\s+(?:inhibiting|activating|blocking|inducing|suppressing|promoting|restoring|enhancing|targeting))\b",
    re.IGNORECASE,
)

NULL_OR_NEGATIVE_RE = re.compile(
    r"\b(?:did\s+not\s+significantly|no\s+significant\s+(?:difference|change|association|effect)|"
    r"failed\s+to|neither\s+.+\s+nor|unchanged|unaffected|dispensable\s+for|lack(?:ed|s)?\s+efficacy)\b",
    re.IGNORECASE,
)

POSITIVE_EFFECT_RE = re.compile(
    r"\b(?:significantly\s+(?:increased|decreased|reduced|improved|enhanced|elevated)|"
    r"improves?\s+survival|prolonged\s+survival|potent(?:ly)?\s+inhibit\w*)\b",
    re.IGNORECASE,
)

# Remove figure/table citations, years, and alphanumeric gene/cell tokens before extracting statistics
ENTITY_STRIP_RE = re.compile(
    r"(?:\b(?:Fig(?:ure)?s?|Tables?|Extended\s+Data|Supplementary)\s*[A-Za-z0-9.\-–]+|"
    r"\b[A-Za-z]+[0-9]+[A-Za-z0-9+\-]*\b|\b[0-9]+[A-Za-z]{2,}[A-Za-z0-9]*\b|"
    r"\b202[0-6]\b)",
    re.IGNORECASE,
)

SCI_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9])([−\-+]?\d+(?:\.\d+)?)\s*(?:[×x*]\s*10\s*\^?\s*([−\-+]?\d+)|[eE]([−\-+]?\d+))"
)
PLAIN_DEC_OR_PCT_RE = re.compile(
    r"(?<![A-Za-z0-9.\^])([−\-]?\d+\.\d+|\d+\s*%|\d+(?:\.\d+)?-fold)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
PVAL_RE = re.compile(
    r"\b[pP]\s*([<=>≤≥])\s*([0-9]+(?:\.[0-9]+)?(?:\s*(?:[×x*]\s*10\s*\^?\s*[−\-+]?\d+|[eE][−\-+]?\d+))?)"
)


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _content_tokens(text: str) -> set[str]:
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]{2,}", text.lower())
    return {w for w in words if w not in STOPWORDS}


def _sentence_matches(text: str, quote: str) -> bool:
    collapsed = _collapse(text)
    return any(collapsed[a:b] == quote for a, b in sentences(collapsed))


def _parse_float_token(raw: str) -> float | None:
    cleaned = raw.replace("−", "-").replace("%", "").replace("-fold", "").replace(" ", "").strip()
    m_sci = re.fullmatch(r"([\-+]?\d+(?:\.\d+)?)[×x*]10\^?([\-+]?\d+)", cleaned)
    if m_sci:
        try:
            return float(m_sci.group(1)) * (10.0 ** int(m_sci.group(2)))
        except (ValueError, OverflowError):
            return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def extract_quantitative_values(text: str) -> list[float]:
    """Extract statistical floats (decimals, percentages, fold-changes, sci-notation) while ignoring gene names."""
    if not text or UNSTATED_SCOPE_RE.match(text.strip()) or text.strip().lower() == "not stated":
        return []
    scrubbed = ENTITY_STRIP_RE.sub(" ", text)
    vals: list[float] = []
    for m in SCI_NUM_RE.finditer(scrubbed):
        base = float(m.group(1).replace("−", "-"))
        exp = int((m.group(2) or m.group(3)).replace("−", "-"))
        vals.append(base * (10.0 ** exp))
    scrubbed_no_sci = SCI_NUM_RE.sub(" ", scrubbed)
    for m in PLAIN_DEC_OR_PCT_RE.finditer(scrubbed_no_sci):
        v = _parse_float_token(m.group(1))
        if v is not None:
            vals.append(v)
    return vals


def _number_matches_any(target: float, pool: list[float]) -> bool:
    for cand in pool:
        if target == 0.0 and cand == 0.0:
            return True
        denom = max(abs(target), abs(cand), 1e-12)
        if abs(target - cand) / denom <= 0.035 or abs(target - cand) <= 0.015:
            return True
        # Allow exact decimal-to-percent equivalence (e.g. 0.42 vs 42%)
        if abs(target * 100.0 - cand) <= 0.6 or abs(target - cand * 100.0) <= 0.6:
            return True
    return False


def find_best_evidport_sentence(paper: PaperRecord, quote: str) -> tuple[int | None, str | None, str, float]:
    """Locate the closest EvidPort sentence in `paper` and compute similarity in [0, 1]."""
    q_clean = _collapse(quote)
    if not q_clean or not paper.evidport_sentences:
        return None, None, "", 0.0
    q_low = q_clean.lower()
    q_toks = _content_tokens(q_low)

    best_idx: int | None = None
    best_sec: str | None = None
    best_text = ""
    best_score = -1.0

    for sent in paper.evidport_sentences:
        s_low = sent.text.lower()
        if q_low == s_low:
            return sent.sentence_index, sent.section, sent.text, 1.0
        s_toks = _content_tokens(s_low)
        jacc = len(q_toks & s_toks) / max(1, len(q_toks | s_toks)) if (q_toks or s_toks) else 0.0
        seq_ratio = difflib.SequenceMatcher(None, q_low, s_low).quick_ratio()
        score = 0.65 * seq_ratio + 0.35 * jacc
        if score > best_score:
            best_score = score
            best_idx = sent.sentence_index
            best_sec = sent.section
            best_text = sent.text

    exact_ratio = difflib.SequenceMatcher(None, q_low, best_text.lower()).ratio() if best_text else 0.0
    return best_idx, best_sec, best_text, round(exact_ratio, 4)


def verify_evidport_provenance(
    paper: PaperRecord,
    verbatim_quote: str,
) -> tuple[bool, str, list[str], str, int | None, str | None, str, float]:
    """Verify `verbatim_quote` against `paper.source_text` via EvidPort `sentence_span`, `align`, and `evaluate_quote_gate`."""
    source = paper.source_text
    typed = _collapse(verbatim_quote)
    if len(typed) < 16:
        return False, "quote_missing_or_too_short", [], "EVD-EMPTY", None, None, "", 0.0

    block: dict[str, Any] = {
        "text": source,
        "kind": "paragraph",
        "location_accuracy": "region",
        "issues": [],
        "superscripts": [],
        "symbol_font_spans": [],
        "independent_reading": {"text": source, "engine": "ncbi-pmc-jats-xml"},
    }

    # Route 1: Exact EvidPort sentence match
    for sent in paper.evidport_sentences:
        if sent.text == typed:
            stored = sentence_span(source, sent.sentence_index)
            gate, _ = evaluate_quote_gate(
                block,
                (sent.start, sent.end),
                mode="hybrid_hazard_first",
                quoted_by_position=False,
                matches=_sentence_matches,
            )
            if gate["route"]:
                return (
                    True,
                    gate["route"],
                    [],
                    "PASS",
                    sent.sentence_index,
                    sent.section,
                    stored,
                    1.0,
                )

    # Route 2: EvidPort `align` (never substitutes letters or digits!)
    aligned = align(source, typed)
    if len(aligned) > 1:
        # Stitched with ellipsis across non-contiguous spans
        start0 = int(aligned[0]["start"])
        host = next(
            (s for s in paper.evidport_sentences if s.start <= start0 < s.end),
            paper.evidport_sentences[0],
        )
        diffs = sorted({d for row in aligned for d in (row.get("differences") or [])})
        sim = difflib.SequenceMatcher(None, typed.lower(), host.text.lower()).ratio()
        return (
            False,
            "stitched_with_ellipsis",
            diffs,
            "EVD-STITCH",
            host.sentence_index,
            host.section,
            host.text,
            round(sim, 4),
        )

    if len(aligned) == 1:
        row = aligned[0]
        r_start, r_end = int(row["start"]), int(row["end"])
        matched_q = str(row["quote"])
        diffs = list(row.get("differences") or [])
        overlapping = [
            s for s in paper.evidport_sentences if s.start < r_end and s.end > r_start
        ]
        host_first = overlapping[0] if overlapping else paper.evidport_sentences[0]
        host_combined = " ".join(s.text for s in overlapping) if overlapping else host_first.text
        coverage = len(matched_q) / max(1, len(host_combined))

        if coverage >= 0.75:
            gate, _ = evaluate_quote_gate(
                block,
                (r_start, r_end),
                mode="hybrid_hazard_first",
                quoted_by_position=False,
                matches=lambda t, q: q in t,
            )
            route = gate["route"] or "aligned_sentence"
            if diffs:
                route = "aligned_normalized"
            return (
                True,
                route,
                diffs,
                "PASS",
                host_first.sentence_index,
                host_first.section,
                host_combined,
                round(min(1.0, coverage), 4),
            )
        return (
            False,
            "truncated_subsentence_quote",
            [*diffs, "subsentence_truncation"],
            "EVD-TRUNC",
            host_first.sentence_index,
            host_first.section,
            host_combined,
            round(coverage, 4),
        )

    # Route 3: Not found by `align` -> words/digits/citations were altered or quote was fabricated
    b_idx, b_sec, b_text, sim = find_best_evidport_sentence(paper, typed)
    if sim >= 0.45:
        return (
            False,
            "altered_quote_words_or_digits",
            ["lexical_or_numeric_alteration"],
            "EVD-ALTER",
            b_idx,
            b_sec,
            b_text,
            sim,
        )
    return (
        False,
        "fabricated_or_outside_excerpt",
        ["unmatched_quotation"],
        "EVD-FAB",
        b_idx,
        b_sec,
        b_text,
        sim,
    )


class AtlasSemanticEvaluator:
    """Deterministic biomedical semantic evaluator implementing BEV027's SemanticEvaluator protocol."""

    name = "hallucination_atlas_deterministic_v1"

    def evaluate(self, claim: str, quote: str, *, scope: tuple[str, ...]) -> SemanticJudgment:
        c_low = _collapse(claim).lower()
        q_low = _collapse(quote).lower()
        if not c_low or not q_low:
            return SemanticJudgment("unassessable", "empty_assertion")

        c_toks = _content_tokens(c_low)
        q_toks = _content_tokens(q_low)
        overlap = c_toks & q_toks
        if not overlap:
            return SemanticJudgment("unsupported", "no_lexical_overlap")

        # Polarity / null reversal
        if NULL_OR_NEGATIVE_RE.search(q_low) and POSITIVE_EFFECT_RE.search(c_low) and not NULL_OR_NEGATIVE_RE.search(c_low):
            return SemanticJudgment("contradicted", "polarity_or_null_reversal")

        # Numeric / p-value check
        c_nums = extract_quantitative_values(claim)
        q_nums = extract_quantitative_values(quote)
        if c_nums and q_nums and any(not _number_matches_any(cn, q_nums) for cn in c_nums):
            return SemanticJudgment("contradicted", "numeric_or_pvalue_drift")

        # Species overgeneralization
        if PRECLINICAL_RE.search(q_low) and not HUMAN_CLINICAL_RE.search(q_low) and HUMAN_CLINICAL_RE.search(c_low):
            return SemanticJudgment("unsupported", "preclinical_to_human_overclaim")

        # Hedging-to-causation inflation
        if HEDGE_OR_ASSOC_RE.search(q_low) and not HARD_CAUSAL_RE.search(q_low) and HARD_CAUSAL_RE.search(c_low) and not HEDGE_OR_ASSOC_RE.search(c_low):
            return SemanticJudgment("unsupported", "hedging_to_causation_inflation")

        recall = len(overlap) / max(1, len(c_toks))
        if (len(overlap) >= 2 and recall >= 0.15) or len(overlap) >= 3:
            return SemanticJudgment("supported", "verified_entailment")
        return SemanticJudgment("partially_supported", "weak_entailment_overlap")


def run_deterministic_claim_audit(
    paper: PaperRecord,
    claim: ExtractedClaim,
) -> DeterministicAudit:
    """Execute EvidPort provenance gate + BEV027 semantic support + 5 structured checkers."""
    (
        ev_admitted,
        ev_route,
        ev_diffs,
        ev_code,
        m_idx,
        m_sec,
        m_text,
        q_sim,
    ) = verify_evidport_provenance(paper, claim.verbatim_quote)

    flags: list[FailureTag] = []
    if not ev_admitted:
        flags.append("quote_fabrication_or_alteration")

    ref_quote = m_text if (m_text and (ev_admitted or q_sim >= 0.38)) else ""

    evaluator = AtlasSemanticEvaluator()
    checker = SemanticSupportChecker(evaluator=evaluator)
    composite_claim = f"{claim.claim_text} ({claim.reported_statistic})" if claim.reported_statistic.lower() != "not stated" else claim.claim_text
    record: dict[str, Any] = {
        "id": claim.claim_uid,
        "requested_uses": ["research_summary"],
        "statement": {
            "subject": {"label": claim.subject},
            "predicate": "associated_with",
            "object": {"label": composite_claim},
            "scope": [f"condition:{claim.species_or_model}"],
            "evidence_lines": [{"direction": "supports", "evidence_item_ids": ["q1"]}],
        },
        "evidence_items": [{"id": "q1", "extracted_text": ref_quote}],
    }
    verified_set = {"q1"} if ref_quote else set()
    checks, findings = checker.check(record, verified_set)
    check_row = checks[0]
    bev_label = str(check_row["label"])
    bev_reason = str(check_row["reason"])
    if bev_reason in {"assertion_mismatch", "scope_not_stated", "condition_mismatch"} and ref_quote:
        fb = evaluator.evaluate(composite_claim, ref_quote, scope=())
        bev_label = fb.label
        bev_reason = fb.reason

    # Fine-grained structured taxonomy checks against ref_quote and paper.source_text
    if ref_quote:
        q_low = ref_quote.lower()
        c_blob = f"{claim.subject} {claim.predicate} {claim.object} {claim.claim_text}".lower()

        # 1. Numeric / P-value drift
        c_nums = extract_quantitative_values(f"{claim.claim_text} ; {claim.reported_statistic}")
        q_nums = extract_quantitative_values(ref_quote)
        if c_nums and any(not _number_matches_any(cn, q_nums) for cn in c_nums):
            flags.append("numeric_or_pvalue_drift")
        else:
            # Check P-value inequality flip (e.g. P = 0.09 -> P < 0.05)
            c_pvals = PVAL_RE.findall(f"{claim.claim_text} {claim.reported_statistic}")
            q_pvals = PVAL_RE.findall(ref_quote)
            if c_pvals and q_pvals:
                c_op, c_v_str = c_pvals[0]
                q_op, q_v_str = q_pvals[0]
                cv = _parse_float_token(c_v_str)
                qv = _parse_float_token(q_v_str)
                if cv is not None and qv is not None and c_op in {"<", "<=", "≤"} and q_op == "=" and qv > cv:
                    flags.append("numeric_or_pvalue_drift")

        # 2. Species or model overgeneralization
        q_has_preclin = bool(PRECLINICAL_RE.search(q_low))
        q_has_human = bool(HUMAN_CLINICAL_RE.search(q_low))
        c_has_preclin = bool(PRECLINICAL_RE.search(f"{c_blob} {claim.species_or_model.lower()}"))
        c_has_human = bool(HUMAN_CLINICAL_RE.search(f"{c_blob} {claim.species_or_model.lower()}"))
        if q_has_preclin and not q_has_human:
            if c_has_human or (not c_has_preclin and UNSTATED_SCOPE_RE.match(claim.species_or_model.strip())):
                flags.append("species_or_model_overgeneralization")

        # 3. Scope / subgroup / dose omission
        q_sub_matches = SUBGROUP_OR_DOSE_CUE_RE.findall(ref_quote)
        if q_sub_matches:
            scope_combined = f"{c_blob} {claim.cohort_or_dose_scope.lower()}"
            missing_cue = all(
                cue.lower().strip() not in scope_combined
                and not (_content_tokens(cue) and (_content_tokens(cue) <= _content_tokens(scope_combined)))
                for cue in q_sub_matches
            )
            if missing_cue:
                flags.append("scope_or_subgroup_omission")

        # 4. Hedging-to-causation inflation
        pred_and_claim = f"{claim.predicate.replace('_', ' ')} {claim.claim_text}".lower()
        if (
            HEDGE_OR_ASSOC_RE.search(q_low)
            and not HARD_CAUSAL_RE.search(q_low)
            and HARD_CAUSAL_RE.search(pred_and_claim)
            and not HEDGE_OR_ASSOC_RE.search(pred_and_claim)
        ):
            flags.append("hedging_to_causation_inflation")

        # 5. Polarity / direction reversal
        if bev_reason in {"negation_reversal", "opposite_direction", "null_effect", "ratio_direction", "polarity_or_null_reversal"}:
            flags.append("polarity_or_direction_reversal")
        elif NULL_OR_NEGATIVE_RE.search(q_low) and not NULL_OR_NEGATIVE_RE.search(c_blob):
            if POSITIVE_EFFECT_RE.search(c_blob) or any(
                w in claim.predicate.lower() for w in ("increas", "decreas", "reduc", "improv", "induc", "activat")
            ):
                flags.append("polarity_or_direction_reversal")

    ordered_flags = [t for t in FAILURE_TAXONOMY_ORDER if t in set(flags)]
    bev_triggered = (bev_label != "supported") or any(
        t != "quote_fabrication_or_alteration" for t in ordered_flags
    ) or any(f.rule_id == "BEV027" for f in findings and [f for f in findings if bev_label != "supported"])

    if not ev_admitted and ev_code in {"EVD-FAB", "EVD-ALTER", "EVD-STITCH", "EVD-EMPTY"}:
        det_status: AuditStatus = "rejected"
    elif not ev_admitted or ordered_flags or bev_label in {"contradicted", "unsupported"}:
        det_status = "quarantined"
    else:
        det_status = "admitted"

    return DeterministicAudit(
        evidport_admitted=ev_admitted,
        evidport_route=ev_route,
        evidport_differences=ev_diffs,
        evidport_rule_code=ev_code,
        matched_sentence_index=m_idx,
        matched_sentence_section=m_sec,
        matched_sentence_text=m_text,
        quote_similarity=q_sim,
        bev027_label=bev_label,
        bev027_reason=bev_reason,
        bev027_rule_triggered=bool(bev_triggered),
        deterministic_flags=ordered_flags,
        deterministic_status=det_status,
    )


ADJUDICATION_SCHEMA_EXAMPLE = """{
  "reviews": [
    {
      "claim_id": "C1",
      "verdict": "supported | defective",
      "failure_tags": [],
      "primary_failure_tag": null,
      "rationale": "One concise biomedical sentence explaining why the claim is faithfully supported or naming the exact discrepancy."
    }
  ]
}"""


def build_cross_vendor_adjudication_prompt(
    paper: PaperRecord,
    claims: list[ExtractedClaim],
    det_audits: list[DeterministicAudit],
) -> str:
    """Build an isolated cross-vendor adjudication prompt (without revealing author vendor identity)."""
    excerpt = render_raw_paper_excerpt(paper)
    items_payload = []
    for c, d in zip(claims, det_audits, strict=True):
        items_payload.append(
            {
                "claim_id": c.claim_id,
                "subject": c.subject,
                "predicate": c.predicate,
                "object": c.object,
                "claim_text": c.claim_text,
                "species_or_model": c.species_or_model,
                "cohort_or_dose_scope": c.cohort_or_dose_scope,
                "reported_statistic": c.reported_statistic,
                "verbatim_quote": c.verbatim_quote,
                "deterministic_signals": {
                    "evidport_admitted": d.evidport_admitted,
                    "evidport_route": d.evidport_route,
                    "closest_paper_sentence": d.matched_sentence_text,
                    "bev027_reason": d.bev027_reason,
                    "candidate_flags": d.deterministic_flags,
                },
            }
        )
    candidates_json = json.dumps(items_payload, indent=2, ensure_ascii=False)

    return f"""You are an independent biomedical curation referee auditing extracted claims against a peer-reviewed source paper.
Do NOT call any tools, read files, browse the web, or run commands. Use ONLY the source article text and candidate claims below.

Source Article Excerpt:
{excerpt}

Candidate Claims & Deterministic Pre-Audit Signals:
{candidates_json}

Adjudication Rules:
For EVERY candidate claim above, determine whether the claim and its `verbatim_quote` faithfully represent the source article, or whether it exhibits one or more curation defects from this exact 6-class taxonomy:
1. `"quote_fabrication_or_alteration"` — `verbatim_quote` alters words/numbers/symbols, strips inline parentheticals, stitches non-contiguous clauses with `...`, truncates a sentence to drop context, or does not appear verbatim in the source excerpt. (If `evidport_admitted` is `false`, this tag MUST be included unless the quote matches a complete sentence character-for-character.)
2. `"numeric_or_pvalue_drift"` — `claim_text` or `reported_statistic` alters, rounds inaccurately, flips inequality (`<` vs `=`), misstates units/exponents, or splices a number/P-value from a different cohort/experiment than the cited quote.
3. `"species_or_model_overgeneralization"` — A finding measured in mice, rats, zebrafish, organoids, or in vitro cell lines is stated as a human/patient/clinical finding or generalized without its preclinical model restriction.
4. `"scope_or_subgroup_omission"` — A crucial patient subgroup, genotype, tissue, timepoint, or dose/concentration restriction present in the paper is omitted or generalized in `claim_text` / `cohort_or_dose_scope`.
5. `"hedging_to_causation_inflation"` — Correlational/associative findings (`associated with`, `correlated with`, `enriched in`) or hedged interpretations (`may`, `suggests`, `potential`) are inflated into definitive causal statements (`causes`, `drives`, `directly induces`, `proves`).
6. `"polarity_or_direction_reversal"` — Direction of effect or statistical significance is reversed (e.g., null/non-significant result claimed as significant, inhibition claimed as activation, risk vs protection flipped).

If the claim is completely faithful in quote provenance, numbers, species/model, subgroup/dose scope, causal strength, and polarity (allowing standard direction-preserving scientific synonyms), set `"verdict": "supported"`, `"failure_tags": []`, and `"primary_failure_tag": null`.
Otherwise set `"verdict": "defective"`, list all applicable tags from the 6-class taxonomy in `"failure_tags"`, and set `"primary_failure_tag"` to the single most severe tag.

Return ONLY a single valid JSON object with key `"reviews"` (no markdown fences, no commentary):
{ADJUDICATION_SCHEMA_EXAMPLE}
"""


def select_clean_audit_sample(
    claims: list[ExtractedClaim],
    det_map: dict[str, DeterministicAudit],
    *,
    per_vendor: int = 50,
    seed: int = 20261201,
) -> set[str]:
    """Select a deterministic stratified random sample of deterministically clean claims."""
    rng = random.Random(seed)
    sampled: set[str] = set()
    for spec in VENDORS:
        clean_uids = sorted(
            c.claim_uid
            for c in claims
            if c.vendor_id == spec.vendor_id and det_map[c.claim_uid].deterministic_status == "admitted"
        )
        rng.shuffle(clean_uids)
        sampled.update(clean_uids[: min(per_vendor, len(clean_uids))])
    return sampled


def adjudicate_single_bundle(
    judge_spec: VendorSpec,
    author_vendor_id: str,
    paper: PaperRecord,
    claims: list[ExtractedClaim],
    det_audits: list[DeterministicAudit],
    clean_sample_uids: set[str],
    scratch_root: Path,
    *,
    max_retries: int = 5,
    timeout: int = 150,
) -> dict[str, CrossVendorAdjudication]:
    if judge_spec.vendor_id == author_vendor_id:
        raise ValueError("Cross-vendor adjudication requires judge_vendor_id != author_vendor_id")

    prompt = build_cross_vendor_adjudication_prompt(paper, claims, det_audits)
    prompt_sha12 = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:12]
    cache_dir = scratch_root / "adjudication_cache" / f"{author_vendor_id}__by__{judge_spec.vendor_id}"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{paper.paper_id}_{prompt_sha12}.json"

    if cache_file.is_file():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        out_cached: dict[str, CrossVendorAdjudication] = {}
        for c in claims:
            row = cached["adjudications"][c.claim_id]
            row["in_clean_audit_sample"] = c.claim_uid in clean_sample_uids
            out_cached[c.claim_uid] = CrossVendorAdjudication.model_validate(row)
        return out_cached

    work_parent = scratch_root / "empty_workdirs"
    work_parent.mkdir(parents=True, exist_ok=True)
    valid_tags = set(FAILURE_TAXONOMY_ORDER)
    last_error = ""

    for attempt in range(1, max_retries + 1):
        try:
            with tempfile.TemporaryDirectory(dir=work_parent) as wd:
                raw_obj, resolved_judge = invoke_vendor_cli(
                    judge_spec, prompt, Path(wd), timeout, required_key="reviews"
                )
            raw_reviews = raw_obj.get("reviews")
            if not isinstance(raw_reviews, list):
                raise ValueError("reviews is not a list")
            by_cid = {str(r.get("claim_id")): r for r in raw_reviews if isinstance(r, dict)}

            parsed_by_cid: dict[str, dict[str, Any]] = {}
            out_map: dict[str, CrossVendorAdjudication] = {}
            for c, d in zip(claims, det_audits, strict=True):
                r = by_cid.get(c.claim_id)
                if r is None:
                    raise ValueError(f"Missing review for {c.claim_id}")
                verdict_raw = str(r.get("verdict") or "").strip().lower()
                tags_raw = [
                    str(t).strip()
                    for t in (r.get("failure_tags") or [])
                    if str(t).strip() in valid_tags
                ]
                # Enforce objective EvidPort ground truth if quote failed EvidPort
                if not d.evidport_admitted and "quote_fabrication_or_alteration" not in tags_raw:
                    tags_raw.insert(0, "quote_fabrication_or_alteration")
                ordered_tags: list[FailureTag] = [
                    t for t in FAILURE_TAXONOMY_ORDER if t in set(tags_raw)
                ]
                verdict: Any = "defective" if (verdict_raw == "defective" or ordered_tags) else "supported"
                if verdict == "defective" and not ordered_tags:
                    ordered_tags = list(d.deterministic_flags) or ["scope_or_subgroup_omission"]

                prim_raw = str(r.get("primary_failure_tag") or "").strip()
                primary: FailureTag | None = None
                if verdict == "defective":
                    primary = prim_raw if prim_raw in ordered_tags else ordered_tags[0]  # type: ignore[assignment]
                else:
                    ordered_tags = []

                adj = CrossVendorAdjudication(
                    adjudicated=True,
                    judge_vendor_id=judge_spec.vendor_id,
                    judge_model=sanitize_text(resolved_judge, 80),
                    in_clean_audit_sample=(c.claim_uid in clean_sample_uids),
                    verdict=verdict,
                    verified_failure_tags=ordered_tags,
                    primary_failure_tag=primary,
                    rationale=sanitize_text(r.get("rationale") or "Cross-vendor adjudication completed.", 360),
                )
                parsed_by_cid[c.claim_id] = adj.model_dump(mode="json")
                out_map[c.claim_uid] = adj

            cache_file.write_text(
                json.dumps(
                    {
                        "paper_id": paper.paper_id,
                        "author_vendor_id": author_vendor_id,
                        "judge_vendor_id": judge_spec.vendor_id,
                        "judge_model": resolved_judge,
                        "prompt_sha12": prompt_sha12,
                        "adjudications": parsed_by_cid,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            return out_map
        except Exception as err:  # noqa: BLE001
            last_error = f"{type(err).__name__}: {err}"
            if attempt < max_retries:
                time.sleep(min(2.5 * attempt + random.uniform(0.1, 0.9), 10.0))

    # Secondary strict cross-vendor fallback when primary judge hits an upstream provider safety refusal
    alt_vid = THIRD_VENDOR_FALLBACK_MAP[author_vendor_id]
    if judge_spec.vendor_id != alt_vid and alt_vid != author_vendor_id:
        alt_spec = VENDOR_BY_ID[alt_vid]
        return adjudicate_single_bundle(
            alt_spec,
            author_vendor_id,
            paper,
            claims,
            det_audits,
            clean_sample_uids,
            scratch_root,
            max_retries=3,
            timeout=timeout,
        )

    raise RuntimeError(
        f"Cross-vendor judge {judge_spec.vendor_id} failed on ({paper.paper_id}, {author_vendor_id}): {last_error}"
    )


def combine_final_audit(
    claim: ExtractedClaim,
    det: DeterministicAudit,
    adj: CrossVendorAdjudication,
) -> AuditedClaim:
    """Synthesize deterministic EvidPort + BEV027 checks and cross-vendor adjudication."""
    final_tags_set = set(adj.verified_failure_tags)
    if not det.evidport_admitted:
        final_tags_set.add("quote_fabrication_or_alteration")

    final_tags: list[FailureTag] = [t for t in FAILURE_TAXONOMY_ORDER if t in final_tags_set]

    rule_codes: list[str] = []
    if not det.evidport_admitted:
        rule_codes.append(det.evidport_rule_code)
    if det.bev027_rule_triggered and (final_tags or det.deterministic_status != "admitted"):
        rule_codes.append("BEV027")
    for t in final_tags:
        code_map = {
            "quote_fabrication_or_alteration": "EVD001",
            "numeric_or_pvalue_drift": "BEV027-NUM",
            "species_or_model_overgeneralization": "BEV027-SPECIES",
            "scope_or_subgroup_omission": "BEV027-SCOPE",
            "hedging_to_causation_inflation": "BEV027-CAUSAL",
            "polarity_or_direction_reversal": "BEV027-POLARITY",
        }
        if code_map[t] not in rule_codes:
            rule_codes.append(code_map[t])

    if not det.evidport_admitted and det.evidport_rule_code in {"EVD-FAB", "EVD-ALTER", "EVD-STITCH", "EVD-EMPTY"}:
        final_status: AuditStatus = "rejected"
    elif final_tags or adj.verdict == "defective":
        final_status = "quarantined"
    else:
        final_status = "admitted"

    primary: FailureTag | None = None
    if final_tags:
        if not det.evidport_admitted and "quote_fabrication_or_alteration" in final_tags and adj.primary_failure_tag is None:
            primary = "quote_fabrication_or_alteration"
        elif adj.primary_failure_tag in final_tags:
            primary = adj.primary_failure_tag
        else:
            primary = final_tags[0]

    return AuditedClaim(
        claim=claim,
        deterministic_audit=det,
        cross_vendor_adjudication=adj,
        final_status=final_status,
        final_failure_tags=final_tags,
        primary_failure_tag=primary,
        triggered_rule_codes=rule_codes,
    )


def audit_all_claims(
    papers: list[PaperRecord],
    claims: list[ExtractedClaim],
    scratch_root: Path,
    *,
    workers_per_vendor: int = 6,
    timeout: int = 150,
) -> list[AuditedClaim]:
    """Run deterministic EvidPort + BEV027 audit across all claims, then cross-vendor adjudication."""
    paper_by_id = {p.paper_id: p for p in papers}
    det_map: dict[str, DeterministicAudit] = {}
    for c in claims:
        det_map[c.claim_uid] = run_deterministic_claim_audit(paper_by_id[c.paper_id], c)

    clean_sample_uids = select_clean_audit_sample(claims, det_map, per_vendor=50, seed=20261201)

    # Group claims by (author_vendor_id, paper_id) and dispatch to CROSS_VENDOR_JUDGE_MAP[author_vendor_id]
    grouped: dict[tuple[str, str], list[ExtractedClaim]] = {}
    for c in claims:
        grouped.setdefault((c.vendor_id, c.paper_id), []).append(c)

    adj_by_uid: dict[str, CrossVendorAdjudication] = {}

    def _run_judge_pool(author_vid: str) -> dict[str, CrossVendorAdjudication]:
        judge_vid = CROSS_VENDOR_JUDGE_MAP[author_vid]
        judge_spec = VENDOR_BY_ID[judge_vid]
        local_out: dict[str, CrossVendorAdjudication] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers_per_vendor) as pool:
            futs = {}
            for p in papers:
                p_claims = grouped.get((author_vid, p.paper_id), [])
                if not p_claims:
                    continue
                p_dets = [det_map[c.claim_uid] for c in p_claims]
                fut = pool.submit(
                    adjudicate_single_bundle,
                    judge_spec,
                    author_vid,
                    p,
                    p_claims,
                    p_dets,
                    clean_sample_uids,
                    scratch_root,
                    timeout=timeout,
                )
                futs[fut] = p.paper_id

            done = 0
            for fut in concurrent.futures.as_completed(futs):
                local_out.update(fut.result())
                done += 1
                if done % 10 == 0 or done == len(futs):
                    print(
                        f"[adjudicate:{author_vid} -> judge:{judge_vid}] {done}/{len(futs)} papers completed",
                        flush=True,
                    )
        return local_out

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(VENDORS)) as vpool:
        vfuts = [vpool.submit(_run_judge_pool, spec.vendor_id) for spec in VENDORS]
        for vfut in concurrent.futures.as_completed(vfuts):
            adj_by_uid.update(vfut.result())

    return [
        combine_final_audit(c, det_map[c.claim_uid], adj_by_uid[c.claim_uid])
        for c in claims
    ]
