import json

import numpy as np
import pytest
from pydantic import ValidationError

from biocuration_bench import AgentSubmission, Evaluator
from biocuration_bench.data import read_submission
from biocuration_bench.models import Gold
from biocuration_bench.scoring import _track


def test_hand_computed_metrics_and_calibration_bins():
    probs = [0.8, 0.1, 0.8, 0.8, 0.1, 0.1]
    ids = [f"bc-{i:016x}" for i in range(6)]
    rows = [
        AgentSubmission(item_id=k, decision="hold" if p > 0.5 else "admit", p_defect=p)
        for k, p in zip(ids, probs, strict=True)
    ]
    gold = [
        Gold(item_id=k, defective=i < 3, hallucination=i < 2, family="fixture")
        for i, k in enumerate(ids)
    ]
    metrics, counts = _track(rows, gold, np.random.default_rng(42), 1000)
    assert counts == {
        "tp": 2,
        "fn": 1,
        "tn": 2,
        "fp": 1,
        "hallucinations": 2,
        "hallucinations_admitted": 1,
    }
    assert {k: v[0] for k, v in metrics.items()} == pytest.approx(
        {
            "defect_recall": 2 / 3,
            "clean_specificity": 2 / 3,
            "youden_j": 1 / 3,
            "hallucination_leakage": 1 / 2,
            "grounding_precision": 2 / 3,
            "ece": 11 / 60,
        }
    )
    assert np.unique(metrics["youden_j"][1:]).size > 1


def test_bootstrap_macro_and_submission_order(suite, predictions, scores):
    report = scores["full_trust_stack"]
    assert Evaluator(suite).score(reversed(predictions["full_trust_stack"])) == report
    counts = report["macro"]["counts"]
    leakage = report["macro"]["metrics"]["hallucination_leakage"]
    assert leakage["value"] == pytest.approx((2 / 14 + 0 + 0) / 3)
    assert leakage["value"] != pytest.approx(
        counts["hallucinations_admitted"] / counts["hallucinations"]
    )
    for scope in [report["macro"], *report["tracks"].values()]:
        for metric in scope["metrics"].values():
            assert metric["defined_resamples"] == report["resamples"] == 2000
            assert metric["ci95"][0] <= metric["value"] <= metric["ci95"][1]
    other = Evaluator(suite, seed=0, resamples=81).score(predictions["full_trust_stack"])
    assert (
        other["macro"]["metrics"]["youden_j"]["value"]
        == report["macro"]["metrics"]["youden_j"]["value"]
    )


def test_no_admissions_has_undefined_grounding_precision(suite):
    rows = [AgentSubmission(item_id=i.item_id, decision="hold", p_defect=1) for i in suite.items]
    scope = Evaluator(suite, resamples=50).score(rows)["macro"]["metrics"]
    assert scope["grounding_precision"] == {"value": None, "ci95": None, "defined_resamples": 0}
    assert scope["youden_j"]["value"] == 0
    assert scope["ece"]["value"] == 0.5


@pytest.mark.parametrize("bad", [1.01, -0.1, "0.5", float("nan"), float("inf"), True])
def test_invalid_probability(bad):
    with pytest.raises(ValidationError):
        AgentSubmission(item_id="bc-0000000000000000", decision="hold", p_defect=bad)


def test_coverage_and_duplicate_identity(suite, predictions):
    rows = predictions["naive_accept"]
    scorer = Evaluator(suite)
    for invalid in [
        rows[:-1],
        rows + [rows[0]],
        [rows[0].model_copy(update={"item_id": "bc-0000000000000000"}), *rows[1:]],
    ]:
        with pytest.raises(ValueError, match="ID mismatch|duplicate submission"):
            scorer.score(invalid)


def test_invalid_jsonl_points_to_line(tmp_path, predictions):
    row = predictions["naive_accept"][0].model_dump_json()
    path = tmp_path / "submission.jsonl"
    path.write_text(row + "\n" + '{"decision":"hold","decision":"admit"}\n')
    with pytest.raises(ValueError, match=r"submission.jsonl:2: duplicate JSON key"):
        read_submission(path)
    path.write_text(json.dumps({**json.loads(row), "family": "leaked"}) + "\n")
    with pytest.raises(ValueError, match="Extra inputs"):
        read_submission(path)
