"""Synthetic semantic checks and the opt-in validation/report contract."""
import json
from pathlib import Path

import pytest
from test_literature import Fetcher, claim, epmc, grounded, hit

from bioevidence_validator import cli, literature
from bioevidence_validator.engine import RecordValidator, validate_record
from bioevidence_validator.feedback import reasons, to_expert
from bioevidence_validator.grounding import Finding
from bioevidence_validator.semantic_support import SemanticJudgment, SemanticSupportChecker, assess_support

CLAIM = "Compound A increased survival"
QUOTE = "Compound A increased survival."
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("claim_text,quote,scope,label,reason", [
    (CLAIM, QUOTE, (), "supported", "aligned_assertion"),
    (CLAIM, "Compound A increases survival.", (), "supported", "aligned_assertion"),
    (CLAIM, "Compound A decreased survival.", (), "contradicted", "opposite_direction"),
    (CLAIM, "Compound A did not increase survival.", (), "contradicted", "negation_reversal"),
    (CLAIM, "Compound A failed to increase survival.", (), "contradicted", "negation_reversal"),
    (CLAIM, "Compound A had no effect on survival.", (), "contradicted", "null_effect"),
    ("Compound A was associated with survival", "No association was observed between Compound A and survival.", (),
     "contradicted", "negation_reversal"),
    ("Compound A did not increase survival", QUOTE, (), "contradicted", "negation_reversal"),
    ("Compound A did not increase survival", "Compound A did not decrease survival.", (),
     "partially_supported", "different_negated_direction"),
    ("Compound A did not increase survival", "Compound A decreased survival.", (),
     "partially_supported", "different_negated_direction"),
    ("Compound A was associated with survival", "Compound A was not associated with survival.", (),
     "contradicted", "negation_reversal"),
    (CLAIM, "Compound A may increase survival.", (), "partially_supported", "hedged_quote"),
    (CLAIM, "Compound A did not significantly increase survival.", (),
     "partially_supported", "qualified_effect"),
    ("Compound A significantly increased survival", "Compound A showed no significant increase in survival.", (),
     "contradicted", "negation_reversal"),
    (CLAIM, "Compound A did not not increase survival.", (), "unassessable", "ambiguous_assertion"),
    (CLAIM, "Compound A not only increased survival but also decreased toxicity.", (),
     "unassessable", "ambiguous_assertion"),
    (CLAIM, "Compound A increased survival. Compound A decreased survival.", (),
     "unassessable", "ambiguous_assertion"),
    (CLAIM, "Compound B decreased survival.", (), "unsupported", "assertion_mismatch"),
    (CLAIM, "Compound A decreased toxicity.", (), "unsupported", "assertion_mismatch"),
    ("Compound A increased survival compared with Compound B",
     "Compound B increased survival compared with Compound A.", (), "unsupported", "assertion_mismatch"),
    (CLAIM, "Compound A increased survival in mice.", ("NCBITaxon:9606",),
     "unsupported", "species_mismatch"),
    ("Compound A increased survival in rats", "In mice, Compound A increased survival.", (),
     "unsupported", "species_mismatch"),
    (CLAIM, "In patients, Compound A increased survival.", ("taxon:9606",),
     "supported", "aligned_assertion"),
    (CLAIM, QUOTE, ("taxon:9606",), "partially_supported", "scope_not_stated"),
    (CLAIM, "Compound A increased survival in healthy controls.", ("condition:synthetic disease",),
     "unsupported", "condition_mismatch"),
    ("In synthetic disease, Compound A increased survival", "Compound A increased survival in healthy controls.",
     (), "unsupported", "condition_mismatch"),
    (CLAIM, "Compound A increased survival in vitro.", ("NCBITaxon:9606",),
     "unsupported", "species_mismatch"),
    (CLAIM, "Compound A increased survival in humans and mice.", ("NCBITaxon:9606",),
     "partially_supported", "scope_not_stated"),
    ("Compound A caused survival", "Compound A was associated with survival.", (),
     "unsupported", "causal_overclaim"),
    ("Compound A increased survival (OR = 1.50)", "Compound A increased survival (odds ratio 1.5).", (),
     "supported", "aligned_assertion"),
    ("Compound A increased survival (OR = 1.50)", "Compound A increased survival (OR = 0.75).", (),
     "contradicted", "ratio_direction"),
    ("Compound A reduced hospitalization (HR = .6)", "Compound A reduced hospitalization (HR = 0.8).", (),
     "contradicted", "numeric_mismatch"),
    ("Compound A increased survival (p < 0.05)", "Compound A increased survival (p = 6e-2).", (),
     "contradicted", "numeric_mismatch"),
    ("Compound A increased survival (p ≤ 0.05)", "Compound A increased survival (p = 0.05).", (),
     "supported", "aligned_assertion"),
    ("Compound A increased survival (p < 0.05)", "Compound A increased survival (p ≥ 0.05).", (),
     "contradicted", "numeric_mismatch"),
    ("Compound A increased survival (p ≤ 0.05)", "Compound A increased survival (p ≥ 0.05).", (),
     "partially_supported", "numeric_precision"),
    ("Compound A increased survival (OR = 1.5; p < 0.05)",
     "Compound A increased survival in humans (p = 0.01; OR = 1.5).", ("taxon:9606",),
     "supported", "aligned_assertion"),
    (CLAIM, "Compound A increased survival (OR = 0.75).", (),
     "partially_supported", "inconsistent_ratio"),
    (CLAIM, "Compound A increased survival (OR = 1).", (),
     "partially_supported", "inconsistent_ratio"),
    (CLAIM, "Compound A increased survival (p = 1.5).", (),
     "unassessable", "ambiguous_assertion"),
    (CLAIM, "Compound A increased survival (p = 0.05, p = 0.03).", (),
     "unassessable", "ambiguous_assertion"),
    ("Compound A increased survival (p = 0.03)", "Compound A increased survival (p < 0.05).", (),
     "partially_supported", "numeric_precision"),
    ("Compound A increased survival (OR = 1.5)", "Compound A increased survival (HR = 1.5).", (),
     "partially_supported", "metric_not_stated"),
    ("Compound A increased survival by 15%", "Compound A increased survival by 15 percentage points.", (),
     "unsupported", "unit_mismatch"),
    ("Compound A increased survival by 15%", "Compound A increased survival by 12 percent.", (),
     "contradicted", "numeric_mismatch"),
    ("Compound A increased survival (OR = 1.5)", "Compound A increased survival (OR = 1.5–2.5).", (),
     "unassessable", "ambiguous_assertion"),
    (CLAIM, "", (), "unassessable", "missing_quote"),
    (" ", QUOTE, (), "unassessable", "missing_claim"),
])
def test_deterministic_support(claim_text, quote, scope, label, reason):
    result = assess_support(claim_text, quote, scope=scope)
    assert (result.label, result.reason) == (label, reason)


@pytest.fixture
def record():
    record = json.loads((ROOT / "examples/literature_claim/curated_association.json").read_text(encoding="utf-8"))
    record["profile_id"] = "general"
    record["requested_uses"] = ["research_summary"]
    record.pop("adjudications", None)
    record["statement"]["subject"]["label"] = "Compound A"
    record["statement"]["predicate"] = "increased"
    record["statement"]["object"]["label"] = "survival"
    record["statement"]["scope"] = ["taxon:9606"]
    record["evidence_items"][0].update(extracted_text="In humans, " + QUOTE, scope=["taxon:9606"])
    return record


class QuoteGrounder:
    name = "synthetic-quote-grounder"

    def __init__(self, findings=()):
        self.findings = list(findings)
        self.calls = 0

    def check_with_verified_quotes(self, record):
        self.calls += 1
        return self.findings, {item["id"] for item in record["evidence_items"]}

    def verified_items(self, record):
        return self.check_with_verified_quotes(record)[1]

    def check(self, record):
        return self.check_with_verified_quotes(record)[0]


class Judge:
    name = "synthetic-judge@1"

    def __init__(self, result):
        self.result = result
        self.calls = []

    def evaluate(self, claim, quote, *, scope):
        self.calls.append((claim, quote, scope))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_opt_in_requires_quote_specific_verification(record):
    class ItemGrounder(QuoteGrounder):
        check_with_verified_quotes = None

        def verified_items(self, record):
            return {record["evidence_items"][0]["id"]}

        def check(self, record):
            return []

    judge = Judge(SemanticJudgment("supported", "judge_agrees"))
    default = validate_record(record)
    assert default["overall_status"] == "admitted"
    assert "semantic_support" not in default
    report = validate_record(record, semantic_support=SemanticSupportChecker(judge), grounders=[ItemGrounder()])
    check, = report["semantic_support"]["checks"]
    assert check["label"] == "unassessable" and check["reason"] == "quote_not_verified"
    assert check["quote_verified"] is False
    assert report["use_decisions"][0]["reason_codes"] == ["BEV027"]
    assert judge.calls == []


def test_grounding_problems_prevent_evaluator_use(record):
    finding = Finding("BEV017", "error", "Synthetic source mismatch", "$.source_artifacts[0].title",
                      record["requested_uses"])

    class Comparison:
        name = "synthetic-comparison"

        def check(self, record):
            return [finding]

    judge = Judge(SemanticJudgment("supported", "judge_agrees"))
    report = validate_record(record, semantic_support=SemanticSupportChecker(judge),
                             grounders=[QuoteGrounder(), Comparison()])
    assert report["overall_status"] == "rejected"
    assert report["semantic_support"]["checks"][0]["reason"] == "quote_not_verified"
    assert judge.calls == []


def test_opt_in_supported_uses_one_grounding_evaluation_and_can_be_reused(record):
    grounder = QuoteGrounder()
    validator = RecordValidator(semantic_support=True, grounders=[grounder])
    report = validator.validate(record)
    assert grounder.calls == 1
    assert report["overall_status"] == "admitted"
    check, = report["semantic_support"]["checks"]
    assert report["semantic_support"]["contract_version"] == 1
    assert check == {"evidence_item_id": record["evidence_items"][0]["id"], "quote_verified": True,
                     "label": "supported", "reason": "aligned_assertion", "evaluator": "deterministic"}
    record["evidence_items"][0].pop("extracted_text")
    missing = validator.validate(record)
    assert missing["overall_status"] == "review_required"
    assert missing["semantic_support"]["checks"][0]["reason"] == "missing_quote"


def test_custom_hook_only_for_inconclusive_verified_text(record):
    quote = "In humans, there were more survivors after treatment with Compound A."
    record["evidence_items"][0]["extracted_text"] = quote
    judge = Judge(SemanticJudgment("supported", "judge_agrees"))
    validator = RecordValidator(semantic_support=SemanticSupportChecker(judge), grounders=[QuoteGrounder()])
    report = validator.validate(record)
    check, = report["semantic_support"]["checks"]
    assert judge.calls == [(CLAIM, quote, ("taxon:9606",))]
    assert check["evaluator"] == judge.name and check["label"] == "supported"
    assert check["deterministic"]["label"] == "unassessable"
    assert report["overall_status"] == "review_required"
    assert report["use_decisions"][0]["reason_codes"] == ["BEV027"]

    record["evidence_items"][0]["extracted_text"] = "In humans, Compound A decreased survival."
    report = validator.validate(record)
    assert report["semantic_support"]["checks"][0]["label"] == "contradicted"
    assert report["overall_status"] == "review_required"
    assert len(judge.calls) == 1


@pytest.mark.parametrize("result", [RuntimeError("private text"), {"label": "supported"},
                                     SemanticJudgment("unexpected", "wrong_label")])
def test_bad_hook_results_leave_the_quote_in_review(record, result):
    record["evidence_items"][0]["extracted_text"] = "No assessable relation in this quote."
    report = validate_record(record, semantic_support=SemanticSupportChecker(Judge(result)),
                             grounders=[QuoteGrounder()])
    check, = report["semantic_support"]["checks"]
    assert check["label"] == "unassessable" and check["reason"] == "evaluator_failed"
    assert report["overall_status"] == "review_required"
    assert "private text" not in json.dumps(report)


def test_invalid_record_never_runs_semantics():
    report = validate_record({}, semantic_support=True)
    assert report["semantic_support"] == {"contract_version": 1, "status": "invalid_record", "checks": []}


def test_each_supporting_quote_is_checked_once_and_conflicts_go_to_a_person(record):
    item = record["evidence_items"][0]
    record["evidence_items"].extend([
        dict(item, id="syn:opposed", extracted_text="In humans, Compound A decreased survival."),
        dict(item, id="syn:neutral", extracted_text="Neutral context."),
    ])
    record["statement"]["evidence_lines"].extend([
        {"id": "syn:second", "direction": "supports", "evidence_item_ids": [item["id"], "syn:opposed"]},
        {"id": "syn:background", "direction": "neutral", "evidence_item_ids": ["syn:neutral"]},
    ])
    report = validate_record(record, semantic_support=True, grounders=[QuoteGrounder()])
    checks = report["semantic_support"]["checks"]
    assert [(check["evidence_item_id"], check["label"]) for check in checks] == [
        (item["id"], "supported"), ("syn:opposed", "contradicted"),
    ]
    assert to_expert(report) and reasons(record, report) == []


def test_cli_json_uses_grounded_quote_for_semantic_review(record, tmp_path, capsys):
    quote = "In humans, Compound A decreased survival."
    record["evidence_items"][0]["extracted_text"] = quote
    paper = (f'<article><body><p id="p1">{quote}</p></body></article>').encode()
    responses = {literature._search_url("pmid:1001"): epmc(hit("1001", "PMC1001", "Synthetic study")),
                 f"{literature.EUROPE_PMC}/PMC1001/fullTextXML": paper}
    cited = claim(quote=quote, title="Synthetic study")
    record["source_artifacts"] = cited["source_artifacts"]
    record["evidence_items"][0]["locator"] = "pmc#p1"
    record["evidence_items"][0]["source_artifact_id"] = cited["source_artifacts"][0]["id"]
    record = grounded(record, tmp_path, Fetcher(responses))
    path = tmp_path / "record.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    args = ["validate", str(path), "--snapshot-dir", str(tmp_path / "snapshots")]
    assert cli.main(args) == 0
    assert "semantic_support" not in json.loads(capsys.readouterr().out)
    assert cli.main([*args, "--semantic-support"]) == 2
    report = json.loads(capsys.readouterr().out)
    check, = report["semantic_support"]["checks"]
    assert check["quote_verified"] and check["label"] == "contradicted"
    assert report["use_decisions"][0]["reason_codes"] == ["BEV027"]
