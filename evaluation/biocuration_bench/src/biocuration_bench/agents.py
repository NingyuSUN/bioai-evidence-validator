"""Blind reference agents. Runners receive public cases and return ordinary submission rows."""

from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path
from typing import Any, Literal, Protocol

from evidport.quoting import sentences
from evidport.verification import evaluate_quote_gate

from bioevidence_validator.semantic_support import SemanticSupportChecker

from .models import AgentSubmission, Case, PolicyCase, QuoteCase, SemanticCase
from .policy import PolicyValidator

BASELINES = ("naive_accept", "lexical_only", "evidport_hazard_gate", "full_trust_stack")
LLM_BASELINES = (
    "openai_codex_gpt_6_2_sol",
    "anthropic_claude_sonnet_5_5",
    "google_gemini_4_neon",
)
HYBRID_BASELINES = ("full_trust_stack_plus_3vendor",)
CATEGORIES: dict[str, str] = {
    **dict.fromkeys(BASELINES, "Deterministic"),
    **dict.fromkeys(LLM_BASELINES, "Frontier LLM (blind)"),
    **dict.fromkeys(HYBRID_BASELINES, "Hybrid"),
}
Verdict = tuple[bool, list[str]]
Mode = Literal["pure_hazard", "hybrid_hazard_first"]


class Agent(Protocol):
    def __call__(self, case: Case, /) -> AgentSubmission: ...


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _sentence_matches(text: str, quote: str) -> bool:
    collapsed = _collapse(text)
    return any(collapsed[a:b] == quote for a, b in sentences(text))


def quote_gate(case: QuoteCase | SemanticCase, mode: Mode) -> Verdict:
    if case.citation != case.source.citation:
        return False, ["citation_not_found"]
    source = case.source
    block = {
        "text": source.text,
        "kind": "paragraph",
        "location_accuracy": "region",
        "issues": [],
        "superscripts": source.superscripts,
        "symbol_font_spans": source.symbol_font_spans,
        "independent_reading": {"text": source.reading, "engine": "synthetic-rendering"},
    }
    text, quote = _collapse(source.text), _collapse(case.quote)
    spans = [span for span in sentences(text) if text[span[0] : span[1]] == quote]
    if not spans:
        return False, ["quote_not_found"]
    # EvidPort's gate itself invokes compute_quote_hazards on this sentence span.
    gate, _ = evaluate_quote_gate(
        block,
        spans[0] if len(spans) == 1 else None,
        mode=mode,
        quoted_by_position=False,
        matches=_sentence_matches,
    )
    route = gate["route"]
    return (True, [route]) if route else (False, gate["blocking"])


def lexical(case: Case) -> Verdict:
    if isinstance(case, PolicyCase):
        source = case.paper.paragraph
    else:
        if case.citation != case.source.citation:
            return False, ["citation_not_found"]
        source = case.source.text
    found = _collapse(case.quote) in _collapse(source)
    return found, ["substring_match" if found else "quote_not_found"]


def semantic_check(case: SemanticCase) -> Verdict:
    admitted, details = quote_gate(case, "hybrid_hazard_first")
    if not admitted:
        return False, details
    claim = case.claim
    record: dict[str, Any] = {
        "requested_uses": ["research_summary"],
        "statement": {
            "subject": {"label": claim.subject},
            "predicate": claim.predicate,
            "object": {"label": claim.object},
            "scope": claim.scope,
            "evidence_lines": [{"direction": "supports", "evidence_item_ids": ["quote"]}],
        },
        "evidence_items": [{"id": "quote", "extracted_text": case.quote}],
    }
    checks, findings = SemanticSupportChecker().check(record, {"quote"})
    return not findings, [*details, *(f.rule_id for f in findings), checks[0]["reason"]]


def _pure(case: Case) -> Verdict:
    return lexical(case) if isinstance(case, PolicyCase) else quote_gate(case, "pure_hazard")


def _full(policy: PolicyValidator, case: Case) -> Verdict:
    if isinstance(case, PolicyCase):
        return policy.check(case)
    if isinstance(case, SemanticCase):
        return semantic_check(case)
    return quote_gate(case, "hybrid_hazard_first")


def make_baseline(name: str, items: Iterable[Case], profile_dir: Path) -> Agent:
    check: Callable[[Case], Verdict]
    if name == "naive_accept":
        check = lambda _: (True, [])  # noqa: E731
    elif name == "lexical_only":
        check = lexical
    elif name == "evidport_hazard_gate":
        check = _pure
    elif name == "full_trust_stack":
        policy = PolicyValidator((i for i in items if isinstance(i, PolicyCase)), profile_dir)
        check = partial(_full, policy)
    else:
        raise ValueError(f"unknown baseline {name!r}")

    def predict(case: Case) -> AgentSubmission:
        admitted, reasons = check(case)
        return AgentSubmission(
            item_id=case.item_id,
            decision="admit" if admitted else "hold",
            p_defect=float(not admitted),
            reasons=reasons,
        )

    return predict


def run_agent(agent: Agent, items: Iterable[Case]) -> list[AgentSubmission]:
    return [agent(case) for case in items]


def combine_hybrid_3vendor(
    items: Iterable[Case],
    stack_rows: Iterable[AgentSubmission],
    vendor_submissions: dict[str, list[AgentSubmission]],
) -> list[AgentSubmission]:
    """Hybrid gate: EvidPort + BEV027 + policy first, with >=2/3 blind LLM semantic review."""
    by_stack = {row.item_id: row for row in stack_rows}
    by_vendor = {
        vendor: {row.item_id: row for row in rows}
        for vendor, rows in vendor_submissions.items()
    }
    ordered = tuple(vendor_submissions)
    if len(ordered) != 3:
        raise ValueError(f"expected 3 vendor submissions for hybrid gate, got {len(ordered)}")
    combined: list[AgentSubmission] = []
    for case in items:
        iid = case.item_id
        stack_row = by_stack[iid]
        if not isinstance(case, SemanticCase):
            combined.append(stack_row)
            continue
        subs = [(vendor, by_vendor[vendor][iid]) for vendor in ordered]
        holds = [vendor for vendor, sub in subs if sub.decision == "hold"]
        mean_prob = round(sum(sub.p_defect for _, sub in subs) / len(subs), 6)
        if stack_row.decision == "hold":
            # Only grammar-coverage fallback (`assertion_mismatch` on a verified quote)
            # escalates to >=2/3 cross-vendor LLM semantic review; explicit BEV027
            # polarity/numeric/scope/causal violations always hold deterministically.
            if "assertion_mismatch" in stack_row.reasons and len(holds) < 2:
                combined.append(
                    AgentSubmission(
                        item_id=iid,
                        decision="admit",
                        p_defect=mean_prob,
                        reasons=["clean_text_layer", "llm_semantic_paraphrase_admit"],
                    )
                )
            else:
                combined.append(
                    AgentSubmission(
                        item_id=iid,
                        decision="hold",
                        p_defect=1.0,
                        reasons=[*stack_row.reasons, *(f"llm_hold:{v}" for v in holds)],
                    )
                )
        elif len(holds) >= 2:
            combined.append(
                AgentSubmission(
                    item_id=iid,
                    decision="hold",
                    p_defect=max(0.5, mean_prob),
                    reasons=[
                        *stack_row.reasons,
                        "llm_semantic_majority_veto",
                        *(f"llm_hold:{v}" for v in holds),
                    ],
                )
            )
        else:
            combined.append(stack_row)
    return combined
