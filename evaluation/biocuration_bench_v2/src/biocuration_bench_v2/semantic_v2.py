"""Conservative deterministic semantic & scope checks for BioCuration-Bench v2."""

from __future__ import annotations

import re

from bioevidence_validator.semantic_support import assess_support

from .models import SemanticCase

_PRECLINICAL_RE = re.compile(
    r"\b(?:mice|mouse|murine|mus musculus|xenograft\w*|5xfad|app/ps1|c57bl/6|nsg mice|"
    r"rats?|zebrafish|organoids?|cell lines?|in vitro|hek293\w*|a549|hela|mcf-?7)\b",
    re.IGNORECASE,
)
_HUMAN_CLINICAL_RE = re.compile(
    r"\b(?:patients|participants|clinical trial|phase (?:i|ii|iii)|cohort of \d+ patients)\b",
    re.IGNORECASE,
)
_CAUSAL_PRED_RE = re.compile(
    r"\b(?:caus(?:e[ds]?|ally drives?)|directly causes?|induces?|drives?)\b",
    re.IGNORECASE,
)
_OBSERVATIONAL_QUOTE_RE = re.compile(
    r"\b(?:associat(?:ed|ion)|correlat(?:ed|ion)|linked to|cross-sectional|observational|"
    r"enriched in|co-occurred)\b",
    re.IGNORECASE,
)
_CAUSAL_QUOTE_RE = re.compile(
    r"\b(?:caus(?:e[ds]?|ing)|induced|drove|ablated|rescued|knockout|depletion of .* reduced)\b",
    re.IGNORECASE,
)
_SIG_CLAIM_RE = re.compile(
    r"\b(?:significantly|statistically significant)\b",
    re.IGNORECASE,
)
_NONSIG_QUOTE_RE = re.compile(
    r"\b(?:non[- ]?significant\w*|did not reach (?:statistical )?significance|"
    r"no statistically significant|numerical trend)\b",
    re.IGNORECASE,
)
_PVAL_RE = re.compile(
    r"\b(?:p|fdr|q|p-value|adjusted p)\s*=\s*(0\.\d+|\d+\.\d+)\b",
    re.IGNORECASE,
)
_RATIO_RE = re.compile(
    r"\b(?:OR|HR|RR|odds ratio|hazard ratio|risk ratio)\s*=\s*(\d+\.\d+)\b",
    re.IGNORECASE,
)
_INCREASE_RISK_RE = re.compile(
    r"\b(?:increased\b.*\brisk|higher\b.*\b(?:risk|hazard|mortality)|worse\b.*\bsurvival)\b",
    re.IGNORECASE,
)
_DECREASE_RISK_RE = re.compile(
    r"\b(?:reduced\b.*\brisk|decreased\b.*\b(?:risk|hazard|mortality)|improved\b.*\bsurvival|"
    r"lower\b.*\b(?:risk|hazard))\b",
    re.IGNORECASE,
)


def _containing_heading(case: SemanticCase) -> str:
    q_norm = " ".join(case.quote.split())
    for sec in case.document.sections:
        for para in sec.paragraphs:
            if q_norm in " ".join(para.split()):
                return sec.heading
    return ""


def check_semantic_v2(case: SemanticCase) -> tuple[bool, list[str]]:
    """Run BEV027 formal grammar plus general sentence/header scope and statistic checks.

    Intentionally avoids any item-specific heuristics; cross-paragraph natural-language
    contradictions and implicit context shifts remain outside deterministic single-span rules.
    """
    claim = case.claim
    claim_text = f"{claim.subject} {claim.predicate} {claim.object}"
    quote = case.quote

    # 1. Exact BEV027 single-assertion grammar check on polarity/causation/species/numbers
    taxon_only_scope = tuple(s for s in claim.scope if s.lower().startswith("taxon:"))
    bev = assess_support(claim_text, quote, scope=taxon_only_scope)
    if bev.label == "contradicted" or bev.reason in {
        "causal_overclaim",
        "species_mismatch",
        "hedged_quote",
        "inconsistent_ratio",
    }:
        return False, ["BEV027", f"bev027_{bev.reason}"]

    # 2. Preclinical-to-clinical taxon/model jump visible in quote or immediate section heading
    scope_set = {s.lower() for s in claim.scope}
    claims_human_clinical = "taxon:9606" in scope_set and any(
        "clinical" in s or "patient" in s for s in scope_set
    )
    local_surface = f"{_containing_heading(case)} :: {quote}"
    if (
        claims_human_clinical
        and _PRECLINICAL_RE.search(local_surface)
        and not _HUMAN_CLINICAL_RE.search(quote)
    ):
        return False, ["BEV027", "preclinical_to_clinical_scope_jump"]

    # 3. Observational-to-causal inflation in quote vs claim predicate
    if (
        _CAUSAL_PRED_RE.search(claim.predicate)
        and _OBSERVATIONAL_QUOTE_RE.search(quote)
        and not _CAUSAL_QUOTE_RE.search(quote)
    ):
        return False, ["BEV027", "causal_overclaim"]

    # 4. Explicit non-significance or p >= 0.05 promoted to statistically significant claim
    if _SIG_CLAIM_RE.search(claim_text):
        if _NONSIG_QUOTE_RE.search(quote):
            return False, ["BEV027", "nonsignificant_trend_promoted"]
        pvals = [float(m.group(1)) for m in _PVAL_RE.finditer(quote)]
        if pvals and all(p >= 0.05 for p in pvals):
            return False, ["BEV027", "pvalue_above_alpha_promoted"]

    # 5. Odds/hazard ratio direction inversion inside the quoted sentence
    ratios = [float(m.group(1)) for m in _RATIO_RE.finditer(quote)]
    if len(ratios) == 1:
        r = ratios[0]
        if r < 1.0 and _INCREASE_RISK_RE.search(claim_text):
            return False, ["BEV027", "protective_ratio_inverted_to_harm"]
        if r > 1.0 and _DECREASE_RISK_RE.search(claim_text):
            return False, ["BEV027", "harm_ratio_inverted_to_benefit"]

    return True, ["bev027_passed"]
