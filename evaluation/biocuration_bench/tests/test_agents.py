from collections import Counter

import pytest

from biocuration_bench.agents import BASELINES, quote_gate, semantic_check
from biocuration_bench.models import TRACKS, PolicyCase, QuoteCase, SemanticCase


def test_reference_order_and_counts(scores):
    def values(metric, track=None):
        scopes = [
            scores[n]["macro"] if track is None else scores[n]["tracks"][track] for n in BASELINES
        ]
        return [s["metrics"][metric]["value"] for s in scopes]

    assert values("youden_j") == pytest.approx([0, 8 / 45, 11 / 45, 42 / 45])
    assert all(a < b for a, b in zip(values("youden_j")[:-1], values("youden_j")[1:], strict=True))
    leakage = values("hallucination_leakage")
    assert leakage == sorted(leakage, reverse=True)
    for track in TRACKS:
        j = values("youden_j", track)
        assert j == sorted(j)
    assert scores["full_trust_stack"]["macro"]["counts"] == {
        "tp": 43,
        "fn": 2,
        "fp": 1,
        "tn": 44,
        "hallucinations": 33,
        "hallucinations_admitted": 2,
    }


def test_real_evidport_routes_and_sentence_scope(suite, predictions):
    full = {r.item_id: r for r in predictions["full_trust_stack"]}
    pure = {r.item_id: r for r in predictions["evidport_hazard_gate"]}
    cases = [c for c in suite.items if isinstance(c, QuoteCase)]
    ties = [c for c in cases if "ocr_tiebreaker" in full[c.item_id].reasons]
    assert len(ties) == 2 and all("line_end_hyphenation" in pure[c.item_id].reasons for c in ties)
    assert sum("independent_reading_differs" in full[c.item_id].reasons for c in cases) == 2
    assert sum("superscript_position_lost" in full[c.item_id].reasons for c in cases) == 1
    assert sum("symbol_font_letter" in full[c.item_id].reasons for c in cases) == 2
    assert sum("citation_not_found" in full[c.item_id].reasons for c in cases) == 3
    case = ties[0]
    source = case.source.model_copy(
        update={"text": case.source.text + " The final slide was clear."}
    )
    scoped = case.model_copy(update={"source": source, "quote": "The final slide was clear."})
    assert quote_gate(scoped, "pure_hazard") == (True, ["clean_text_layer"])


def test_semantic_and_policy_findings(suite, predictions):
    expected = {
        "review": "BEV010",
        "ungrounded": "BEV017",
        "classification": "BEV003",
        "retraction": "BEV019",
    }
    findings = Counter()
    for case, row in zip(suite.items, predictions["full_trust_stack"], strict=True):
        gold = suite.gold[case.item_id]
        if isinstance(case, PolicyCase):
            assert not {"SCHEMA", "RECORD_INTEGRITY"}.intersection(row.reasons)
            if gold.defective:
                assert expected[gold.family] in row.reasons
                findings[gold.family] += 1
            else:
                assert row.decision == "admit"
        if isinstance(case, SemanticCase) and gold.defective:
            assert row.decision == "hold" and "BEV027" in row.reasons
    assert findings == {"review": 4, "ungrounded": 4, "classification": 4, "retraction": 3}


def test_semantics_requires_verified_quote(suite):
    case = next(c for c in suite.items if isinstance(c, SemanticCase))
    assert semantic_check(case.model_copy(update={"quote": "A different sentence."})) == (
        False,
        ["quote_not_found"],
    )
