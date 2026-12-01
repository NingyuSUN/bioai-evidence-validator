import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from biocuration_bench import AgentSubmission, Evaluator
from biocuration_bench.agents import (
    HYBRID_BASELINES,
    LLM_BASELINES,
    combine_hybrid_3vendor,
)
from biocuration_bench.data import MANIFEST_SHA256, RELEASE, read_submission, sha256

ROOT = Path(__file__).resolve().parents[1]
PERSONAL_PATH_RE = re.compile(
    r"(?:file://)?(?:/[h]ome/|/[U]sers/|/[t]mp/|/[m]nt/[A-Za-z]/|[A-Za-z]:[\\/])",
    re.IGNORECASE,
)


def _load_runner_module():
    script_path = ROOT / "scripts" / "run_llm_baselines.py"
    spec = importlib.util.spec_from_file_location("run_llm_baselines", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_llm_baselines"] = module
    spec.loader.exec_module(module)
    return module


def test_blind_prompt_builder_never_stages_or_leaks_gold(suite, tmp_path):
    runner = _load_runner_module()
    staged = runner.stage_public_bundle(suite.directory, tmp_path / "bundle")
    assert not (staged / "gold.jsonl").exists()
    profiles = {
        name: (staged / "profiles" / f"{name}.yaml").read_text(encoding="utf-8")
        for name in ("clinvar", "clingen")
    }
    for case in suite.items:
        prompt = runner.build_blind_prompt(case, profiles)
        assert case.item_id in prompt
        for leaked in ("gold.jsonl", '"defective"', '"hallucination"', '"family"'):
            assert leaked not in prompt


def test_json_extractor_and_sanitizer():
    runner = _load_runner_module()
    sample_path = "/" + "home/alice/x"
    fenced = f'```json\n{{"decision": "hold", "p_defect": 0.92, "reason": "Mismatch in {sample_path}"}}\n```'
    parsed = runner.extract_json_object(fenced)
    sub = runner.validate_decision_payload(parsed, "bc-0123456789abcdef")
    assert sub.decision == "hold"
    assert sub.p_defect == pytest.approx(0.92)
    assert not PERSONAL_PATH_RE.search(sub.reasons[0])


def test_committed_3vendor_submissions_and_summary(suite, predictions):
    summary_path = ROOT / "results" / "llm_3vendor_summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert not PERSONAL_PATH_RE.search(summary_path.read_text(encoding="utf-8"))
    assert summary["release"] == RELEASE
    assert summary["manifest_sha256"] == MANIFEST_SHA256
    assert summary["protocol"]["gold_labels_accessed_during_inference"] is False
    assert summary["protocol"]["tools_enabled"] is False
    assert summary["protocol"]["items_per_vendor"] == 90

    evaluator = Evaluator(suite)
    expected_ids = {case.item_id for case in suite.items}
    vendor_rows: dict[str, list[AgentSubmission]] = {}

    assert set(summary["vendors"]) == set(LLM_BASELINES)
    for vid in LLM_BASELINES:
        vinfo = summary["vendors"][vid]
        assert vinfo["items_total"] == 90
        assert vinfo["items_completed"] == 90
        assert vinfo["category"] == "Frontier LLM (blind)"
        sub_path = ROOT / vinfo["submission_path"]
        raw_bytes = sub_path.read_bytes()
        assert not PERSONAL_PATH_RE.search(raw_bytes.decode("utf-8"))
        assert sha256(raw_bytes) == vinfo["submission_sha256"]
        rows = read_submission(sub_path)
        assert len(rows) == 90 and {r.item_id for r in rows} == expected_ids
        assert all(r.reasons for r in rows)
        score = evaluator.score(rows)
        assert vinfo["macro_youden_j"] == pytest.approx(score["macro"]["metrics"]["youden_j"]["value"])
        vendor_rows[vid] = rows

    for hid in HYBRID_BASELINES:
        hinfo = summary["hybrid"]
        assert hinfo["agent_id"] == hid
        assert hinfo["category"] == "Hybrid"
        h_path = ROOT / hinfo["submission_path"]
        assert sha256(h_path.read_bytes()) == hinfo["submission_sha256"]
        h_rows = read_submission(h_path)
        recomputed = combine_hybrid_3vendor(
            suite.items, predictions["full_trust_stack"], vendor_rows
        )
        assert h_rows == recomputed
        # Verify deterministic trust-stack veto never admits a deterministic hold
        by_stack = {r.item_id: r for r in predictions["full_trust_stack"]}
        for row in h_rows:
            if by_stack[row.item_id].decision == "hold":
                assert row.decision == "hold" and row.p_defect == 1.0
