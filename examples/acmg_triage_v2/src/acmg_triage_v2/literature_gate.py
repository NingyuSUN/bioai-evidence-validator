"""EvidPort verbatim quote verification and BEV027 semantic/allele-scope gate for ACMG-Triage v2."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from evidport.quoting import align, sentence_span, sentences
from evidport.verification import evaluate_quote_gate

from bioevidence_validator.semantic_support import SemanticJudgment, SemanticSupportChecker

from .models import (
    ArmACitation,
    ClaimAuditRecord,
    Criterion,
    EvidencePack,
    ExtractedLiteratureClaim,
    LiteraturePassage,
    Strength,
    VariantInfo,
)

LIT_CODES = {"PS3", "BS3", "PS4", "PP1", "PM6", "PS2"}

DELETERIOUS_FUNC_RE = re.compile(
    r"\b(?:reduc\w*|decreas\w*|impair\w*|abolish\w*|loss[- ]of[- ]function|non[- ]?functional|"
    r"defective|abrogat\w*|disrupt\w*|destabiliz\w*|skipping|aberrant\s+splic\w*|truncated|"
    r"null\s+activity|compromis\w*|diminish\w*|inactivat\w*|deleterious|damaged|severely\s+lower\w*)\b",
    re.IGNORECASE,
)

NEUTRAL_FUNC_RE = re.compile(
    r"\b(?:wild[- ]?type\s+(?:level\w*|activity|function\w*|conductance|current\w*)|"
    r"retained\s+(?:normal|wild[- ]?type|full)|comparable\s+to\s+wild[- ]?type|"
    r"indistinguishable\s+from\s+wild[- ]?type|no\s+(?:significant\s+)?effect\s+on|"
    r"did\s+not\s+(?:impair|reduce|affect|alter)|functionally\s+neutral|normal\s+(?:activity|function|splicing|transport|conductance)|"
    r"intact\s+(?:function|activity|repair))\b",
    re.IGNORECASE,
)

PROBAND_CASE_RE = re.compile(
    r"\b(?:proband\w*|patient\w*|affected\s+individual\w*|unrelated\s+(?:cases|families|patients|probands)|"
    r"case[- ]control|odds\s+ratio|\bOR\s*[=>]\s*[1-9])\b",
    re.IGNORECASE,
)

PRECLINICAL_ONLY_RE = re.compile(
    r"\b(?:mice|mouse|murine|zebrafish|drosophila|yeast|saccharomyces|xenopus)\b",
    re.IGNORECASE,
)

HUMAN_CLINICAL_RE = re.compile(
    r"\b(?:patients?|probands?|families|individuals?|cohort|participants?|cases)\b",
    re.IGNORECASE,
)

SEGREGATION_RE = re.compile(
    r"\b(?:segregat\w*|co[- ]?segregat\w*|meios[ei]s|pedigree\w*|affected\s+(?:relatives|members|siblings))\b",
    re.IGNORECASE,
)

DE_NOVO_RE = re.compile(
    r"\b(?:de\s+novo|unaffected\s+parents|parental\s+testing|spontaneous\s+mutation)\b",
    re.IGNORECASE,
)

PVAL_NONSIG_RE = re.compile(
    r"\b(?:non[- ]?significant|not\s+statistically\s+significant|p\s*[=>]\s*0\.(?:0[5-9]|[1-9]\d*))\b",
    re.IGNORECASE,
)


def _collapse(text: str) -> str:
    return " ".join(text.split()).strip()


def _sha256_utf8(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sentence_matches(text: str, quote: str) -> bool:
    collapsed = _collapse(text)
    return any(collapsed[a:b] == quote for a, b in sentences(collapsed))


def build_variant_tokens(v: VariantInfo) -> list[str]:
    tokens: list[str] = []
    # Coding HGVS forms (e.g. c.5095C>T, 5095C>T)
    c_clean = v.hgvs_c.strip()
    tokens.append(c_clean)
    if c_clean.startswith("c."):
        tokens.append(c_clean[2:])

    for pa in v.protein_aliases:
        pa_s = pa.strip()
        if len(pa_s) >= 3 and not pa_s.endswith("="):
            tokens.append(pa_s)
            if pa_s.startswith("p."):
                tokens.append(pa_s[2:])

    for la in v.legacy_aliases:
        la_s = la.strip()
        if 3 <= len(la_s) <= 24:
            tokens.append(la_s)

    dedup: list[str] = []
    for t in tokens:
        if t and t not in dedup:
            dedup.append(t)
    return dedup


def check_allele_binding(variant: VariantInfo, passage_text: str, quote_text: str) -> bool:
    tokens = build_variant_tokens(variant)
    if not tokens:
        return False
    q_low = _collapse(quote_text).lower()
    p_low = _collapse(passage_text).lower()

    # Check if quote directly names target allele
    for tok in tokens:
        pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(tok.lower())}(?![A-Za-z0-9])")
        if pat.search(q_low):
            return True

    # Allow coreference ("this variant", "the mutant") ONLY if passage names target allele
    # AND quote does NOT exclusively name a different missense/truncating allele at another codon
    passage_mentions_target = any(
        re.search(rf"(?<![A-Za-z0-9]){re.escape(tok.lower())}(?![A-Za-z0-9])", p_low)
        for tok in tokens
    )
    if not passage_mentions_target:
        return False

    other_codon_mentions = re.findall(r"\b(?:p\.)?[A-Z][a-z]{2}\d+[A-Z][a-z]{2}\b|\b[ACDEFGHIKLMNPQRSTVWY]\d+[ACDEFGHIKLMNPQRSTVWY*X]\b", quote_text)
    if other_codon_mentions:
        # Quote explicitly names codon(s), none of which matched target variant -> sibling-allele crosstalk!
        return False

    coref_re = re.compile(r"\b(?:this\s+(?:variant|mutation|allele)|the\s+(?:variant|mutant|mutation))\b", re.I)
    return bool(coref_re.search(quote_text))


def verify_evidport_passage_quote(
    passage: LiteraturePassage,
    verbatim_quote: str,
    sentence_index: int | None = None,
) -> tuple[bool, str, str]:
    """Verify passage UTF-8 SHA-256 and EvidPort verbatim quote span + typography hazards."""
    text = _collapse(passage.text)
    if _sha256_utf8(passage.text) != passage.sha256:
        return False, "BEV014_sha256_mismatch", ""

    block: dict[str, Any] = {
        "text": text,
        "kind": "paragraph",
        "location_accuracy": "region",
        "issues": [],
        "superscripts": [],
        "symbol_font_spans": [],
        "independent_reading": {"text": text, "engine": "europepmc-oa"},
    }

    typed = _collapse(verbatim_quote)
    if sentence_index is not None and 1 <= sentence_index <= len(passage.evidport_sentences):
        pos_quote = sentence_span(text, sentence_index)
        if typed and (typed == pos_quote or align(pos_quote, typed)):
            sent_meta = passage.evidport_sentences[sentence_index - 1]
            gate, _ = evaluate_quote_gate(
                block,
                (sent_meta.start, sent_meta.end),
                mode="hybrid_hazard_first",
                quoted_by_position=True,
                matches=_sentence_matches,
            )
            if gate["route"]:
                return True, str(gate["route"]), pos_quote

    if len(typed) < 20:
        return False, "BEV017_quote_too_short", ""

    spans = [sp for sp in sentences(text) if text[sp[0] : sp[1]] == typed]
    if spans:
        gate, _ = evaluate_quote_gate(
            block,
            spans[0] if len(spans) == 1 else None,
            mode="hybrid_hazard_first",
            quoted_by_position=False,
            matches=_sentence_matches,
        )
        if gate["route"]:
            return True, str(gate["route"]), typed

    aligned = align(text, typed)
    if len(aligned) == 1:
        row = aligned[0]
        matched_q = str(row["quote"])
        if len(matched_q) >= 24:
            gate, _ = evaluate_quote_gate(
                block,
                (int(row["start"]), int(row["end"])),
                mode="hybrid_hazard_first",
                quoted_by_position=False,
                matches=lambda t, q: q in t,
            )
            if gate["route"]:
                return True, str(gate["route"]), matched_q

    return False, "BEV017_quote_not_found_in_passage", ""


class ACMGSemanticEvaluator:
    """Domain entailment & polarity evaluator implementing BEV027's SemanticEvaluator protocol."""

    name = "acmg_triage_v2_bev027"

    def evaluate(self, claim: str, quote: str, *, scope: tuple[str, ...]) -> SemanticJudgment:
        c_up = claim.upper()
        q_clean = _collapse(quote)
        if not q_clean:
            return SemanticJudgment("unassessable", "empty_quote")

        code = ""
        for cand in ("PS3", "BS3", "PS4", "PP1", "PS2", "PM6"):
            if f"[{cand}]" in c_up or c_up.startswith(cand):
                code = cand
                break

        has_del = bool(DELETERIOUS_FUNC_RE.search(q_clean))
        has_neu = bool(NEUTRAL_FUNC_RE.search(q_clean))

        if code == "PS3":
            if has_neu and not has_del:
                return SemanticJudgment("contradicted", "functional_polarity_reversal")
            if PVAL_NONSIG_RE.search(q_clean) and not has_del:
                return SemanticJudgment("contradicted", "nonsignificant_assay_effect")
            if has_del:
                return SemanticJudgment("supported", "verified_deleterious_assay")
            return SemanticJudgment("unsupported", "missing_functional_defect_evidence")

        if code == "BS3":
            if has_del and not has_neu:
                return SemanticJudgment("contradicted", "functional_polarity_reversal")
            if has_neu:
                return SemanticJudgment("supported", "verified_neutral_assay")
            return SemanticJudgment("unsupported", "missing_neutral_assay_evidence")

        if code == "PS4":
            if PRECLINICAL_ONLY_RE.search(q_clean) and not HUMAN_CLINICAL_RE.search(q_clean):
                return SemanticJudgment("unsupported", "preclinical_scope_overclaim")
            if PVAL_NONSIG_RE.search(q_clean):
                return SemanticJudgment("contradicted", "nonsignificant_case_enrichment")
            if PROBAND_CASE_RE.search(q_clean):
                return SemanticJudgment("supported", "verified_proband_or_case_enrichment")
            return SemanticJudgment("unsupported", "missing_proband_or_case_evidence")

        if code == "PP1":
            if SEGREGATION_RE.search(q_clean):
                return SemanticJudgment("supported", "verified_co_segregation")
            return SemanticJudgment("unsupported", "missing_segregation_evidence")

        if code in {"PS2", "PM6"}:
            if DE_NOVO_RE.search(q_clean):
                return SemanticJudgment("supported", "verified_de_novo_observation")
            return SemanticJudgment("unsupported", "missing_de_novo_evidence")

        return SemanticJudgment("unassessable", "unknown_literature_code")


def run_bev027_literature_check(
    gene: str, claim: ExtractedLiteratureClaim, verified_quote: str
) -> tuple[str, str]:
    evaluator = ACMGSemanticEvaluator()
    checker = SemanticSupportChecker(evaluator=evaluator)
    claim_obj = f"[{claim.criterion}] {claim.summary or claim.effect_polarity or claim.criterion}"
    record: dict[str, Any] = {
        "id": f"{gene}:{claim.source_id}:{claim.criterion}",
        "requested_uses": ["research_summary"],
        "statement": {
            "subject": {"label": gene},
            "predicate": "supports_criterion",
            "object": {"label": claim_obj},
            "scope": ["taxon:9606"],
            "evidence_lines": [{"direction": "supports", "evidence_item_ids": ["e1"]}],
        },
        "evidence_items": [{"id": "e1", "extracted_text": verified_quote}],
    }
    checks, _ = checker.check(record, {"e1"})
    row = checks[0]
    label = str(row["label"])
    reason = str(row["reason"])
    if reason == "assertion_mismatch":
        direct = evaluator.evaluate(claim_obj, verified_quote, scope=("taxon:9606",))
        return direct.label, direct.reason
    return label, reason


def calibrate_literature_strength(
    claim: ExtractedLiteratureClaim, verified_quote: str
) -> Strength:
    """Apply conservative ClinGen SVI strength caps to extracted literature claims."""
    proposed = claim.strength
    q_low = verified_quote.lower()
    if claim.criterion in {"PS3", "BS3"}:
        # Strong functional evidence requires quantitative calibration, multiplexed validated assay, or complete loss/wild-type equivalence
        quant_markers = ("%", "fold", "oddspath", "multiplex", "saturation", "abolished", "complete loss", "indistinguishable")
        if proposed == "strong" and not any(m in q_low for m in quant_markers):
            return "moderate"
        return proposed
    if claim.criterion == "PS4":
        # Strong PS4 requires explicit case-control OR > 5 or >= 10 unrelated probands
        has_high_or = bool(re.search(r"\b(?:OR|odds\s+ratio)\s*[=>]\s*(?:[5-9]|\d{2,})", verified_quote, re.I))
        proband_nums = [int(n) for n in re.findall(r"\b(\d+)\s+(?:unrelated\s+|independent\s+)?(?:probands|patients|families)", q_low)]
        max_prob = max(proband_nums, default=0)
        if has_high_or or max_prob >= 10:
            return proposed
        if max_prob >= 4 and proposed in {"moderate", "strong"}:
            return "moderate"
        return "supporting"
    if claim.criterion == "PP1":
        return "moderate" if proposed in {"moderate", "strong"} and re.search(r"\b(?:[5-9]|\d{2,})\s+meios", q_low) else "supporting"
    if claim.criterion == "PM6":
        return "moderate" if proposed in {"moderate", "strong"} else "supporting"
    return proposed


def audit_arm_b_claims(
    pack: EvidencePack, claims: list[ExtractedLiteratureClaim]
) -> list[ClaimAuditRecord]:
    by_source: dict[str, LiteraturePassage] = {}
    for p in pack.literature_passages:
        by_source[p.source_id] = p
        if p.pmid:
            by_source[p.pmid] = p
            by_source[f"PMID:{p.pmid}"] = p
        if p.pmcid:
            by_source[p.pmcid] = p

    audits: list[ClaimAuditRecord] = []
    for cl in claims:
        q_reasons: list[str] = []
        src = by_source.get(cl.source_id.strip())
        if src is None:
            audits.append(
                ClaimAuditRecord(
                    claim=cl,
                    admitted=False,
                    evidport_verified=False,
                    evidport_route="BEV015_unknown_source_id",
                    allele_bound=False,
                    bev027_label="unassessable",
                    bev027_reason="source_not_in_pack",
                    quarantine_reasons=["BEV015_unknown_source_id"],
                    admitted_criterion=None,
                )
            )
            continue

        ev_ok, ev_route, matched_q = verify_evidport_passage_quote(
            src, cl.verbatim_quote, cl.sentence_index
        )
        if not ev_ok:
            q_reasons.append(ev_route)

        quote_for_check = matched_q if ev_ok else cl.verbatim_quote
        allele_ok = check_allele_binding(pack.variant, src.text, quote_for_check)
        if not allele_ok:
            q_reasons.append("BEV027_sibling_allele_or_unscoped")

        if ev_ok:
            bev_label, bev_reason = run_bev027_literature_check(
                pack.variant.gene, cl, matched_q
            )
            if bev_label != "supported":
                q_reasons.append(f"BEV027_{bev_label}_{bev_reason}")
        else:
            bev_label, bev_reason = "unassessable", "quote_not_verified"

        admitted = ev_ok and allele_ok and bev_label == "supported" and not q_reasons
        admitted_crit = None
        if admitted:
            cal_strength = calibrate_literature_strength(cl, matched_q)
            admitted_crit = Criterion(
                code=cl.criterion,
                strength=cal_strength,
                reason=f"Verified {cl.criterion} ({cal_strength}) at {src.source_id}: {bev_reason}.",
                source_ids=(src.source_id,),
            )

        audits.append(
            ClaimAuditRecord(
                claim=cl,
                admitted=admitted,
                evidport_verified=ev_ok,
                evidport_route=ev_route,
                matched_quote=matched_q,
                allele_bound=allele_ok,
                bev027_label=bev_label,
                bev027_reason=bev_reason,
                quarantine_reasons=q_reasons,
                admitted_criterion=admitted_crit,
            )
        )
    return audits


def verify_arm_a_citations(
    pack: EvidencePack,
    applied_criteria: list[str],
    citations: list[ArmACitation],
    pmid_index: dict[str, dict[str, Any]],
) -> tuple[int, int, int, list[str]]:
    """Verify Naked LLM (Arm A) literature citations against real PubMed/Europe PMC records via EvidPort.

    Returns (total_citation_obligations, verified_count, unverified_count, failure_reasons).
    """
    claimed_lit_codes: set[str] = set()
    for raw_c in applied_criteria:
        prefix = raw_c.strip().upper().split("_", 1)[0]
        if prefix in LIT_CODES:
            claimed_lit_codes.add(prefix)

    verified = 0
    unverified = 0
    reasons: list[str] = []

    covered_codes: set[str] = set()
    for cit in citations:
        code_up = cit.criterion.strip().upper().split("_", 1)[0]
        if code_up in LIT_CODES:
            covered_codes.add(code_up)
        pmid_digits = re.sub(r"\D", "", cit.pmid.strip())
        if not pmid_digits:
            unverified += 1
            reasons.append("missing_or_malformed_pmid")
            continue
        meta = pmid_index.get(pmid_digits)
        if not meta or not meta.get("exists"):
            unverified += 1
            reasons.append(f"nonexistent_pmid:{pmid_digits}")
            continue
        if meta.get("retracted"):
            unverified += 1
            reasons.append(f"retracted_pmid:{pmid_digits}")
            continue
        corpus = _collapse(f"{meta.get('title', '')}. {meta.get('abstract', '')}")
        if pack.variant.gene.lower() not in corpus.lower():
            unverified += 1
            reasons.append(f"wrong_gene_pmid:{pmid_digits}")
            continue
        q_clean = _collapse(cit.verbatim_quote)
        if len(q_clean) < 20:
            unverified += 1
            reasons.append(f"quote_too_short:{pmid_digits}")
            continue
        exact_sent = any(corpus[a:b] == q_clean for a, b in sentences(corpus))
        aligned = align(corpus, q_clean) if not exact_sent else []
        if exact_sent or (len(aligned) == 1 and len(str(aligned[0].get("quote", ""))) >= 24):
            verified += 1
        else:
            unverified += 1
            reasons.append(f"unverified_quote:{pmid_digits}")

    # Any claimed literature rule (PS3/BS3/PS4/PP1/PS2/PM6) with zero accompanying PMID citation is ungrounded
    for unbacked_code in sorted(claimed_lit_codes - covered_codes):
        unverified += 1
        reasons.append(f"uncited_literature_rule:{unbacked_code}")

    total = verified + unverified
    return total, verified, unverified, reasons
