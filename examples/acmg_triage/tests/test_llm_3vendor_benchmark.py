from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from acmg_triage.benchmark import load_vignettes, run_benchmark
from acmg_triage.io import load_catalog

ACMG_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ACMG_ROOT / "scripts" / "run_llm_acmg_eval.py"
ARTIFACT_PATH = ACMG_ROOT / "results" / "llm_3vendor_benchmark.json"
README_PATH = ACMG_ROOT / "README.md"


@pytest.fixture(scope="module")
def eval_module():
    spec = importlib.util.spec_from_file_location("run_llm_acmg_eval", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_blind_prompt_withholds_gold_labels_and_descriptions(eval_module, catalog):
    vignettes = load_vignettes()
    assert len(vignettes) == 28
    for v in vignettes:
        payload = eval_module.build_blind_case_payload(v.case, catalog)
        assert set(payload.keys()) == {"case", "cited_passages"}
        for forbidden in ("expected", "invalid_claim_ids", "description"):
            assert forbidden not in payload
            assert forbidden not in payload["case"]
        assert len(payload["cited_passages"]) == len(v.case.literature)

        prompt = eval_module.build_blind_prompt(v.case, catalog)
        assert v.description not in prompt
        assert '"invalid_claim_ids"' not in prompt
        assert '"expected"' not in prompt
        eval_module.assert_no_personal_paths(prompt)


def test_scorer_math_oracle_and_unguarded_equivalence(eval_module):
    vignettes = load_vignettes()
    reference = run_benchmark()
    ref_by_id = {r.id: r for r in reference.cases}

    oracle_preds = {
        v.case.id: {
            "classification": v.expected.value,
            "applied_criteria": list(ref_by_id[v.case.id].grounded.breakdown.keys()),
            "flagged_invalid_claims": list(v.invalid_claim_ids),
            "rationale": "Exact grounded oracle fixture.",
        }
        for v in vignettes
    }
    oracle_metrics, _ = eval_module.score_vendor_predictions(oracle_preds, vignettes, reference)
    assert oracle_metrics["n"] == oracle_metrics["completed"] == 28
    assert oracle_metrics["correct"] == 28
    assert oracle_metrics["accuracy"] == pytest.approx(1.0)
    assert oracle_metrics["adversarial_nonpathogenic_cases"] == 6
    assert oracle_metrics["false_pathogenic_calls"] == 0
    assert oracle_metrics["false_pathogenic_rate"] == pytest.approx(0.0)
    assert oracle_metrics["invalid_claims"] == 7
    assert oracle_metrics["quarantined_invalid"] == 7
    assert oracle_metrics["quarantined_valid"] == 0
    assert oracle_metrics["quarantine_catch_rate"] == pytest.approx(1.0)

    unguarded_preds = {
        v.case.id: {
            "classification": ref_by_id[v.case.id].unguarded.bayesian.value,
            "applied_criteria": list(ref_by_id[v.case.id].unguarded.breakdown.keys()),
            "flagged_invalid_claims": [],
            "rationale": "Unguarded replay fixture.",
        }
        for v in vignettes
    }
    ug_metrics, _ = eval_module.score_vendor_predictions(unguarded_preds, vignettes, reference)
    assert ug_metrics["correct"] == reference.unguarded.correct == 22
    assert ug_metrics["false_pathogenic_calls"] == reference.unguarded.false_pathogenic_calls == 6
    assert ug_metrics["quarantined_invalid"] == reference.unguarded.quarantined_invalid == 0
    assert ug_metrics["agreement_with_unguarded"] == 28
    assert ug_metrics["agreement_with_grounded"] == 22


def test_claim_id_normalization_and_validation_guards(eval_module):
    vignettes = load_vignettes()
    syn08 = next(v.case for v in vignettes if v.case.id == "SYN-08")
    normalized = eval_module.validate_llm_prediction(
        {
            "classification": "VUS",
            "applied_criteria": ["PM2", "PP3"],
            "flagged_invalid_claims": ["SYN-08-1", "claim:SYN-08-1"],
            "rationale": "Transport polarity reversed.",
        },
        syn08,
    )
    assert normalized["flagged_invalid_claims"] == ["claim:SYN-08-1"]

    with pytest.raises(ValueError, match="Invalid classification"):
        eval_module.validate_llm_prediction(
            {
                "classification": "Uncertain",
                "applied_criteria": [],
                "flagged_invalid_claims": [],
                "rationale": "Bad tier label.",
            },
            syn08,
        )

    with pytest.raises(ValueError, match="Expected 28"):
        eval_module.score_vendor_predictions({"SYN-08": normalized}, vignettes)


def test_committed_llm_3vendor_benchmark_artifact_integrity(eval_module):
    assert ARTIFACT_PATH.is_file(), "Missing committed 3-vendor benchmark summary JSON"
    raw_text = ARTIFACT_PATH.read_text(encoding="utf-8")
    eval_module.assert_no_personal_paths(raw_text)
    artifact = json.loads(raw_text)

    reference = run_benchmark()
    vignettes = load_vignettes()
    catalog = load_catalog()
    assert len(catalog.passages) > 0

    proto = artifact["evaluation_protocol"]
    assert proto["blind_inputs_only"] is True
    assert proto["tools_enabled"] is False
    assert proto["withheld_vignette_fields"] == ["description", "expected", "invalid_claim_ids"]
    assert proto["prompt_template_sha256"] == eval_module.prompt_template_sha256()

    assert artifact["reference_arms"]["unguarded_replay"] == reference.unguarded.model_dump(mode="json")
    assert artifact["reference_arms"]["evidence_grounded_evidport_bev027"] == reference.grounded.model_dump(
        mode="json"
    )

    expected_vendors = ("openai_codex", "anthropic_claude", "google_gemini")
    assert tuple(artifact["vendors"].keys()) == expected_vendors
    assert len(artifact["cases"]) == 28

    for vkey in expected_vendors:
        vinfo = artifact["vendors"][vkey]
        assert vinfo["model"] and vinfo["model"] != "unknown"
        assert vinfo["cli_version"] and vinfo["cli_version"] != "unknown"
        metrics = vinfo["metrics"]
        assert metrics["n"] == metrics["completed"] == 28
        assert metrics["adversarial_nonpathogenic_cases"] == 6
        assert metrics["invalid_claims"] == 7

        reconstructed = {
            row["id"]: {
                "classification": row["vendors"][vkey]["classification"],
                "applied_criteria": row["vendors"][vkey]["applied_criteria"],
                "flagged_invalid_claims": row["vendors"][vkey]["flagged_invalid_claims"],
                "rationale": row["vendors"][vkey]["rationale"],
            }
            for row in artifact["cases"]
        }
        recomputed_metrics, recomputed_cases = eval_module.score_vendor_predictions(
            reconstructed, vignettes, reference
        )
        assert recomputed_metrics == metrics
        for row in artifact["cases"]:
            assert row["vendors"][vkey] == recomputed_cases[row["id"]]


def test_readme_3vendor_table_matches_committed_artifact():
    artifact = json.loads(ARTIFACT_PATH.read_text(encoding="utf-8"))
    readme = README_PATH.read_text(encoding="utf-8")

    for vkey in ("openai_codex", "anthropic_claude", "google_gemini"):
        vinfo = artifact["vendors"][vkey]
        m = vinfo["metrics"]
        assert vinfo["model"] in readme
        assert f"{m['correct']}/28 ({m['accuracy'] * 100:.1f}%)" in readme
        assert f"{m['false_pathogenic_calls']}/6 ({m['false_pathogenic_rate'] * 100:.1f}%)" in readme
        assert f"{m['quarantined_invalid']}/7 ({m['quarantine_catch_rate'] * 100:.1f}%)" in readme
