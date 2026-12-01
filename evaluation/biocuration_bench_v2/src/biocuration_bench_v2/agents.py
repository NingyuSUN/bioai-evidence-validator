"""Deterministic reference baselines and multi-vendor LLM hybrid gates for BioCuration-Bench v2."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path
from typing import Literal, Protocol

from evidport.quoting import sentences
from evidport.verification import evaluate_quote_gate

from bioevidence_validator.tables import same_value

from .models import AgentSubmission, Case, PolicyCase, ProvenanceCase, SemanticCase
from .policy import PolicyValidatorV2
from .semantic_v2 import check_semantic_v2

DETERMINISTIC_BASELINES: tuple[str, ...] = (
    "naive_accept",
    "lexical_only",
    "evidport_hazard_gate",
    "full_trust_stack",
)

LLM_6_ARMS: tuple[str, ...] = (
    "openai_codex_gpt_6_2_sol_low",
    "openai_codex_gpt_6_2_astra_medium",
    "anthropic_claude_sonnet_5_5_low",
    "anthropic_claude_opus_5_5_medium",
    "google_gemini_4_neon_low",
    "google_gemini_4_carbon_medium",
)

FAST_3VENDOR_ARMS: tuple[str, ...] = (
    "openai_codex_gpt_6_2_sol_low",
    "anthropic_claude_sonnet_5_5_low",
    "google_gemini_4_neon_low",
)

FLAGSHIP_3VENDOR_ARMS: tuple[str, ...] = (
    "openai_codex_gpt_6_2_astra_medium",
    "anthropic_claude_opus_5_5_medium",
    "google_gemini_4_carbon_medium",
)

Verdict = tuple[bool, list[str]]
HazardMode = Literal["pure_hazard", "hybrid_hazard_first"]


class Agent(Protocol):
    def __call__(self, case: Case, /) -> AgentSubmission: ...


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _sentence_matches(text: str, quote: str) -> bool:
    collapsed = _collapse(text)
    if quote in collapsed:
        return True
    return any(collapsed[a:b] == quote for a, b in sentences(text))


def _document_text(case: ProvenanceCase | SemanticCase) -> str:
    parts: list[str] = []
    for sec in case.document.sections:
        parts.extend(sec.paragraphs)
    for tbl in case.document.tables:
        parts.append(" ".join(tbl.headers))
        for row in tbl.rows:
            parts.append(" ".join(row))
    return _collapse(" ".join(parts))


def lexical_check(case: Case) -> Verdict:
    if isinstance(case, PolicyCase):
        corpus = _collapse(" ".join(case.paper.paragraphs))
        pub_items = [e for e in case.evidence_items if e.evidence_type == "publication_result"]
        if not pub_items:
            return False, ["missing_publication_quote"]
        ok = all(_collapse(e.extracted_text) in corpus for e in pub_items)
        return ok, ["substring_match" if ok else "quote_not_found"]
    if case.citation != case.document.citation:
        return False, ["citation_not_found"]
    corpus = _document_text(case)
    norm_quote = _collapse(case.quote).replace("- ", "")
    norm_corpus = corpus.replace("- ", "")
    found = _collapse(case.quote) in corpus or norm_quote in norm_corpus
    return found, ["substring_match" if found else "quote_not_found"]


def quote_gate_v2(case: ProvenanceCase | SemanticCase, mode: HazardMode, *, full_grounding: bool) -> Verdict:
    if case.citation != case.document.citation:
        return False, ["citation_not_found"]
    audit = case.pdf_layer_audit
    block_text = audit.target_block_text
    collapsed_block = _collapse(block_text)
    collapsed_quote = _collapse(case.quote)

    # Locate sentence span in target_block_text (allowing benign line-wrap hyphen removal in hybrid mode)
    spans = [span for span in sentences(collapsed_block) if collapsed_block[span[0] : span[1]] == collapsed_quote]
    if not spans:
        idx = collapsed_block.find(collapsed_quote)
        if idx >= 0:
            spans = [(idx, idx + len(collapsed_quote))]
        elif mode == "hybrid_hazard_first":
            dehyph_block = collapsed_block.replace("- ", "")
            dehyph_quote = collapsed_quote.replace("- ", "")
            if dehyph_quote in dehyph_block:
                spans = [(0, len(collapsed_block))]

    if not spans:
        return False, ["quote_not_found_in_source"]

    span = spans[0]
    # Check PDF control-character / unmapped minus glyph spans recorded by EvidPort PDF parser
    for c_start, c_end in audit.control_char_spans:
        if c_start < span[1] and c_end > span[0]:
            return False, ["control_character_minus_drop"]

    block = {
        "text": block_text,
        "kind": "paragraph",
        "location_accuracy": "region",
        "issues": [],
        "superscripts": [list(s) for s in audit.superscripts],
        "symbol_font_spans": [list(s) for s in audit.symbol_font_spans],
        "independent_reading": {"text": audit.independent_reading, "engine": "evidport-pdf-render"},
    }
    gate, _ = evaluate_quote_gate(
        block,
        span,
        mode=mode,
        quoted_by_position=False,
        matches=_sentence_matches,
    )
    if not gate["route"]:
        return False, list(gate["blocking"])

    reasons = [str(gate["route"])]
    if full_grounding:
        if audit.europepmc_retracted or "Retracted Publication" in audit.publication_types:
            return False, ["BEV019_retracted_publication"]
        for cell in audit.table_cell_verify:
            if not same_value(cell.quoted_value, cell.expected_value):
                return False, ["BEV017_table_cell_mismatch"]
    return True, reasons


def _evidport_only(case: Case) -> Verdict:
    if isinstance(case, PolicyCase):
        return lexical_check(case)
    return quote_gate_v2(case, "pure_hazard", full_grounding=False)


def _full_stack(policy_validator: PolicyValidatorV2, case: Case) -> Verdict:
    if isinstance(case, PolicyCase):
        return policy_validator.check(case)
    admitted, details = quote_gate_v2(case, "hybrid_hazard_first", full_grounding=True)
    if not admitted:
        return False, details
    if isinstance(case, SemanticCase):
        sem_ok, sem_reasons = check_semantic_v2(case)
        return sem_ok, [*details, *sem_reasons]
    return True, details


def make_baseline(name: str, items: Iterable[Case], profile_dir: Path) -> Agent:
    check: Callable[[Case], Verdict]
    if name == "naive_accept":
        check = lambda _: (True, ["naive_admit"])
    elif name == "lexical_only":
        check = lexical_check
    elif name == "evidport_hazard_gate":
        check = _evidport_only
    elif name == "full_trust_stack":
        policy_validator = PolicyValidatorV2(
            (i for i in items if isinstance(i, PolicyCase)),
            profile_dir,
        )
        check = partial(_full_stack, policy_validator)
    else:
        raise ValueError(f"unknown deterministic baseline {name!r}")

    def predict(case: Case) -> AgentSubmission:
        admitted, reasons = check(case)
        return AgentSubmission(
            item_id=case.item_id,
            decision="admit" if admitted else "hold",
            p_defect=0.0 if admitted else 1.0,
            reasons=reasons,
        )

    return predict


def run_agent_timed(agent: Agent, items: Iterable[Case]) -> tuple[list[AgentSubmission], float]:
    """Run a deterministic agent across all items and return (submissions, ms_per_item)."""
    case_list = list(items)
    t0 = time.perf_counter()
    rows = [agent(case) for case in case_list]
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    ms_per_item = round(elapsed_ms / max(len(case_list), 1), 4)
    return rows, ms_per_item


def combine_hybrid_single_vendor(
    items: Iterable[Case],
    stack_rows: Iterable[AgentSubmission],
    llm_rows: Iterable[AgentSubmission],
    llm_id: str,
) -> list[AgentSubmission]:
    """Stage-1 deterministic full_trust_stack veto + Stage-2 single blind LLM semantic veto."""
    by_stack = {r.item_id: r for r in stack_rows}
    by_llm = {r.item_id: r for r in llm_rows}
    combined: list[AgentSubmission] = []
    for case in items:
        s_row = by_stack[case.item_id]
        l_row = by_llm[case.item_id]
        if s_row.decision == "hold":
            combined.append(
                AgentSubmission(
                    item_id=case.item_id,
                    decision="hold",
                    p_defect=1.0,
                    reasons=[*s_row.reasons, f"llm_{l_row.decision}:{llm_id}"],
                )
            )
        elif l_row.decision == "hold":
            combined.append(
                AgentSubmission(
                    item_id=case.item_id,
                    decision="hold",
                    p_defect=l_row.p_defect,
                    reasons=[*s_row.reasons, f"llm_veto:{llm_id}"],
                )
            )
        else:
            combined.append(
                AgentSubmission(
                    item_id=case.item_id,
                    decision="admit",
                    p_defect=l_row.p_defect,
                    reasons=[*s_row.reasons, f"llm_admit:{llm_id}"],
                )
            )
    return combined


def combine_hybrid_3vendor(
    items: Iterable[Case],
    stack_rows: Iterable[AgentSubmission],
    vendor_submissions: dict[str, list[AgentSubmission]],
) -> list[AgentSubmission]:
    """Deterministic full_trust_stack veto + >=2/3 cross-vendor blind LLM hold gate."""
    by_stack = {row.item_id: row for row in stack_rows}
    by_vendor = {
        vid: {row.item_id: row for row in rows}
        for vid, rows in vendor_submissions.items()
    }
    ordered = tuple(vendor_submissions)
    if len(ordered) != 3:
        raise ValueError(f"expected 3 vendor submissions for >=2/3 gate, got {len(ordered)}")
    combined: list[AgentSubmission] = []
    for case in items:
        iid = case.item_id
        s_row = by_stack[iid]
        subs = [(vid, by_vendor[vid][iid]) for vid in ordered]
        holds = [vid for vid, sub in subs if sub.decision == "hold"]
        mean_prob = round(sum(sub.p_defect for _, sub in subs) / 3.0, 6)
        if s_row.decision == "hold":
            combined.append(
                AgentSubmission(
                    item_id=iid,
                    decision="hold",
                    p_defect=1.0,
                    reasons=[*s_row.reasons, *(f"llm_hold:{v}" for v in holds)],
                )
            )
        elif len(holds) >= 2:
            combined.append(
                AgentSubmission(
                    item_id=iid,
                    decision="hold",
                    p_defect=mean_prob,
                    reasons=[*s_row.reasons, "llm_majority_veto", *(f"llm_hold:{v}" for v in holds)],
                )
            )
        else:
            combined.append(
                AgentSubmission(
                    item_id=iid,
                    decision="admit",
                    p_defect=mean_prob,
                    reasons=[*s_row.reasons, "llm_majority_admit"],
                )
            )
    return combined
