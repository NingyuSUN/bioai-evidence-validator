from hashlib import sha256

import pytest
from pydantic import ValidationError

from acmg_triage import evidence
from acmg_triage.engine import evaluate, select
from acmg_triage.evidence import EvidenceGate, inspect_quote
from acmg_triage.models import Case, Criterion
from acmg_triage.studies import Catalog, assess_study


@pytest.mark.parametrize(
    ("identifier", "index", "code", "points"),
    [
        ("SYN-03", 0, "PS3", 4),
        ("SYN-11", 0, "BS3", -4),
        ("SYN-06", 0, "PS4", 4),
        ("SYN-21", 0, "PS4", 1),
        ("SYN-14", 0, "PP1", 1),
        ("SYN-13", 0, "PS2", 4),
        ("SYN-16", 0, "PM6", 2),
    ],
)
def test_every_literature_rule_runs_both_real_libraries(
    cases, gate, monkeypatch, identifier, index, code, points
):
    case = cases[identifier]
    hazard_calls = []
    real_hazards = evidence.compute_quote_hazards

    def observed(*args, **kwargs):
        hazard_calls.append(kwargs["span"])
        return real_hazards(*args, **kwargs)

    monkeypatch.setattr(evidence, "compute_quote_hazards", observed)
    audit = gate.check(case, case.literature[index])
    assert hazard_calls and all(span is not None for span in hazard_calls)
    assert audit.criterion.code == code and audit.criterion.points == points
    assert audit.quote_check.anchor_sentence_hashes == [
        sha256(" ".join(audit.claim.quote.split()).encode()).hexdigest()
    ]
    assert audit.bev["schema_valid"]
    assert audit.bev["profile_id"] == "acmg-literature-triage"
    assert audit.bev["semantic_support"]["checks"][0] == {
        "evidence_item_id": audit.claim.id,
        "quote_verified": True,
        "label": "supported",
        "reason": "aligned_assertion",
        "evaluator": "deterministic",
    }
    # Remove the quotation from the same case and measure the contribution again.
    bad = audit.claim.model_copy(update={"quote": ""})
    result = evaluate(case.model_copy(update={"literature": [bad]}), gate)
    assert code not in {c.code for c in result.criteria}
    assert result.unverified_claims[0].bev_codes == ["BEV017", "BEV020", "BEV027"]


@pytest.mark.parametrize(
    ("case_id", "codes", "label", "reason"),
    [
        ("SYN-04", ["BEV017", "BEV020", "BEV027"], "unassessable", "quote_not_verified"),
        ("SYN-08", ["BEV027"], "contradicted", "opposite_direction"),
        ("SYN-12", ["BEV014", "BEV020", "BEV027"], "unassessable", "quote_not_verified"),
        ("SYN-17", ["BEV027"], "contradicted", "null_effect"),
        ("SYN-25", [], "supported", "aligned_assertion"),
    ],
)
def test_quarantine_preserves_diagnostics_and_excludes_points(
    cases, gate, case_id, codes, label, reason
):
    case = cases[case_id]
    result = evaluate(case, gate)
    (audit,) = result.unverified_claims
    assert audit.bev_codes == codes
    assert audit.reasons
    assert audit.bev["semantic_support"]["checks"][0]["reason"] == reason
    assert audit.bev["semantic_support"]["checks"][0]["label"] == label
    assert audit.passage.text and audit.passage.locator and audit.passage.uri
    assert result.score == evaluate(case.model_copy(update={"literature": []})).score


def test_missing_source_tampered_bytes_and_wrong_allele(cases, gate, catalog):
    case = cases["SYN-03"]
    item = case.literature[0]
    src = gate.grounder.sources[item.source_id]
    missing = gate.check(case, item.model_copy(update={"source_id": "fixture:unknown"}))
    assert (
        "BEV015" in missing.bev_codes and "BEV027" in missing.bev_codes and missing.passage is None
    )
    altered = src.model_copy(update={"text": src.text + " A later edit."})
    tampered = EvidenceGate(Catalog(passages=[altered])).check(case, item)
    assert "BEV014" in tampered.bev_codes and tampered.criterion is None
    assert "BEV027" in gate.check(cases["SYN-04"], item).bev_codes
    with pytest.raises(ValidationError):
        Catalog(passages=[catalog.passages[0]] * 2)


@pytest.mark.parametrize(
    ("change", "expect"),
    [
        ("invisible", "invisible_character"),
        ("pdf", "typography_not_recorded"),
        ("superscript", "superscript_position_lost"),
        ("duplicate", None),
        ("fragment", None),
        ("stitched", None),
    ],
)
def test_position_and_hazard_gate_with_real_validator(cases, gate, change, expect):
    c = cases["SYN-03"]
    item = c.literature[0]
    src = gate.grounder.sources[item.source_id]
    quote, passage = item.quote, src.text
    attrs = {}
    if change == "invisible":
        quote = quote.replace("conductance", "conduc\u200btance")
        passage = passage.replace(item.quote, quote)
    elif change == "pdf":
        attrs = {"format": "pdf_text"}
    elif change == "superscript":
        attrs = {"superscripts": [(len(passage) - 5, len(passage) - 3)]}
    elif change == "duplicate":
        passage += " " + quote
    elif change == "fragment":
        quote = quote[quote.index("GJB2") :]
    else:
        quote = quote[:30] + " … " + quote[-12:]
    digest = sha256(passage.encode()).hexdigest()
    src = src.model_copy(update=attrs | {"text": passage, "sha256": digest})
    item = item.model_copy(update={"quote": quote, "source_sha256": digest})
    result = EvidenceGate(Catalog(passages=[src])).check(c, item)
    assert (
        result.criterion is None and "BEV017" in result.bev_codes and "BEV027" in result.bev_codes
    )
    if expect:
        assert expect in result.quote_check.hazards


def test_semantic_scope_and_study_binding(cases, gate):
    c = cases["SYN-03"]
    item = c.literature[0]
    wrong_scope = gate.check(c, item.model_copy(update={"scope": "condition:untreated patients"}))
    assert wrong_scope.bev["semantic_support"]["checks"][0]["reason"] == "condition_mismatch"
    for bad in [
        item.model_copy(update={"criterion": "BS3"}),
        item.model_copy(update={"criterion": "PS4"}),
    ]:
        audit = gate.check(c, bad)
        assert audit.bev["overall_status"] == "admitted" and audit.criterion is None
    other_condition = c.model_copy(
        update={"disease": c.disease.model_copy(update={"name": "other"})}
    )
    assert gate.check(other_condition, item).criterion is None
    assert (
        gate.check(c, item.model_copy(update={"proposed_strength": "supporting"})).criterion.points
        == 1
    )


def test_raw_offsets_and_hazards_outside_quote(cases, gate):
    item = cases["SYN-03"].literature[0]
    source = gate.grounder.sources[item.source_id]
    text = "Glyph \ufffd.\n  " + item.quote
    check = inspect_quote(source.model_copy(update={"text": text}), item.quote)
    start, end = check.raw_span
    assert not check.hazards and text[start:end] == item.quote


@pytest.mark.parametrize(
    ("case_id", "index", "study_update", "weight"),
    [
        ("SYN-03", 0, {"odds_path": 1}, None),
        ("SYN-03", 0, {"odds_path": 3}, 1),
        ("SYN-03", 0, {"odds_path": 6}, 2),
        ("SYN-11", 0, {"odds_path": 0.12}, -2),
        ("SYN-11", 0, {"odds_path": 0.3}, -1),
        ("SYN-11", 0, {"odds_path": 0.65}, None),
        ("SYN-06", 0, {"ci95_lower": 0.9}, None),
        ("SYN-06", 0, {"matched_controls": False}, None),
        ("SYN-21", 0, {"phenotype_specific": False}, None),
        ("SYN-14", 0, {"family_reviewed": False}, None),
        ("SYN-13", 0, {"both_parents_negative": False}, None),
        ("SYN-13", 0, {"phenotype": "heterogeneous"}, 1),
        ("SYN-16", 0, {"phenotype": "heterogeneous"}, None),
        ("SYN-16", 0, {"family_history_negative": False}, None),
    ],
)
def test_study_quality_and_downweighting(cases, gate, case_id, index, study_update, weight):
    c = cases[case_id]
    item = c.literature[index]
    src = gate.grounder.sources[item.source_id]
    result, _ = assess_study(
        c, item, src.model_copy(update={"study": src.study.model_copy(update=study_update)})
    )
    assert (result.points if result else None) == weight


def test_count_multiple_reports_once_and_surface_conflict(cases, gate):
    case = cases["SYN-03"]
    item = case.literature[0]
    repeated = case.model_copy(
        update={"literature": [item, item.model_copy(update={"id": "claim:second"})]}
    )
    r = evaluate(repeated, gate)
    assert len(r.verified_claims) == 2 and r.score == evaluate(case, gate).score
    assert any("once" in s for s in r.notes)
    a = Criterion(code="PS3", strength="strong", reason="fixture")
    b = Criterion(code="BS3", strength="strong", reason="fixture")
    assert not select([("assay", a), ("assay", b)])[0]
    assert len(select([("assay-A", a), ("assay-B", a)])[0]) == 1
    d1 = Criterion(code="PM6", strength="moderate", reason="fixture")
    d2 = Criterion(code="PS2", strength="strong", reason="fixture")
    assert select([("fam1", d1), ("fam2", d2)])[0] == [d2]
    payload = case.model_dump()
    payload["literature"] *= 2
    with pytest.raises(ValidationError, match="unique"):
        Case.model_validate(payload)


def test_raw_match_must_belong_to_the_aligned_sentence(cases, gate):
    item = cases["SYN-03"].literature[0]
    source = gate.grounder.sources[item.source_id]
    text = "The claim was refuted: " + item.quote + " " + item.quote.replace(" ", "  ")
    assert not inspect_quote(source.model_copy(update={"text": text}), item.quote).exact_sentence


def test_curated_printed_allele_name_remains_bound_to_case(cases, gate):
    case = cases["SYN-03"]
    claim = case.literature[0]
    source = gate.grounder.sources[claim.source_id]
    printed = "the deletion allele"
    text = source.text.replace(source.subject, printed)
    digest = sha256(text.encode()).hexdigest()
    src = source.model_copy(update={"text": text, "sha256": digest, "reported_subject": printed})
    item = claim.model_copy(
        update={"quote": claim.quote.replace(source.subject, printed), "source_sha256": digest}
    )
    local_gate = EvidenceGate(Catalog(passages=[src]))
    assert local_gate.check(case, item).criterion.code == "PS3"
    assert local_gate.check(cases["SYN-04"], item).criterion is None
    assert len(evaluate(case).verified_claims) == 1


@pytest.mark.parametrize(
    ("replacement", "label"),
    [("did not decrease", "contradicted"), ("may decrease", "partially_supported")],
)
def test_verified_negation_and_hedging(cases, gate, replacement, label):
    case = cases["SYN-03"]
    claim = case.literature[0]
    source = gate.grounder.sources[claim.source_id]
    quote = claim.quote.replace("decreased", replacement)
    text = source.text.replace(claim.quote, quote)
    digest = sha256(text.encode()).hexdigest()
    src = source.model_copy(update={"text": text, "sha256": digest})
    item = claim.model_copy(update={"quote": quote, "source_sha256": digest})
    audit = EvidenceGate(Catalog(passages=[src])).check(case, item)
    (check,) = audit.bev["semantic_support"]["checks"]
    assert audit.criterion is None and audit.bev_codes == ["BEV027"]
    assert check["quote_verified"] and check["label"] == label
