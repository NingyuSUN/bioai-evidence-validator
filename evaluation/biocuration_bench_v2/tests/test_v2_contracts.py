"""Offline contract tests for BioCuration-Bench v2 (300 sealed real-paper items)."""

from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

BENCH_ROOT = Path(__file__).resolve().parents[1]
if str(BENCH_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT / "src"))
if str(BENCH_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT / "scripts"))

from biocuration_bench_v2.agents import (  # noqa: E402
    DETERMINISTIC_BASELINES,
    FAST_3VENDOR_ARMS,
    FLAGSHIP_3VENDOR_ARMS,
    LLM_6_ARMS,
    combine_hybrid_3vendor,
    combine_hybrid_single_vendor,
    make_baseline,
    run_agent_timed,
)
from biocuration_bench_v2.data import (  # noqa: E402
    FILES,
    FORBIDDEN_BLIND_TOKENS,
    MANIFEST_SHA256,
    PROFILES,
    load_inputs,
    load_suite,
    public_id,
    read_submission,
    sha256,
    stage_public_bundle,
    to_blind_llm_payload,
)
from biocuration_bench_v2.models import TRACKS, ProvenanceCase, SemanticCase  # noqa: E402
from biocuration_bench_v2.scoring import Evaluator  # noqa: E402
from run_v2_evaluations import build_blind_prompt  # noqa: E402

HOST_PATH_RE = re.compile(
    r"(?:file:///(?:[A-Za-z]:|home/|Users/|mnt/)|(?<![\w/:])/(?:home|Users)/[^/\s<>\"'`]+|"
    r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+(?:Users|Documents and Settings)[\\/]+)",
    re.IGNORECASE,
)
TMP_PATH_RE = re.compile(r"(?<![\w/])/tmp/[^\s\"'`<>)]+", re.IGNORECASE)
UNICODE_ARROW_RE = re.compile(r"[→←↑↓↔⇒⇐]")


def test_sealed_manifest_and_300_item_integrity() -> None:
    tasks_root = BENCH_ROOT / "tasks"
    manifest_bytes = (tasks_root / "manifest.sha256.json").read_bytes()
    assert sha256(manifest_bytes) == MANIFEST_SHA256
    manifest = json.loads(manifest_bytes)
    assert set(manifest["files"]) == set(FILES)
    for rel, expected_hash in manifest["files"].items():
        assert sha256((tasks_root / rel).read_bytes()) == expected_hash

    suite = load_suite(tasks_root)
    assert len(suite.items) == 300
    assert len(suite.gold) == 300

    for track in TRACKS:
        track_cases = [c for c in suite.items if c.track == track]
        assert len(track_cases) == 100
        defects = sum(1 for c in track_cases if suite.gold[c.item_id].defective)
        cleans = sum(1 for c in track_cases if not suite.gold[c.item_id].defective)
        assert defects == 50 and cleans == 50

    for case in suite.items:
        assert public_id(case.model_dump(mode="json", exclude={"item_id"})) == case.item_id
        g = suite.gold[case.item_id]
        assert g.anchor_pmcid.startswith("PMC")
        if isinstance(case, (ProvenanceCase, SemanticCase)):
            words = sum(len(p.split()) for s in case.document.sections for p in s.paragraphs)
            assert words >= 950, f"{case.item_id} context too short ({words} words)"


def test_zero_gold_and_pdf_oracle_leakage_in_blind_prompts(tmp_path: Path) -> None:
    tasks_root = BENCH_ROOT / "tasks"
    staged = stage_public_bundle(tasks_root, tmp_path / "public_bundle")
    assert not (staged / "gold.jsonl").exists()

    cases = load_inputs(staged)
    assert len(cases) == 300
    profiles = {p: (staged / "profiles" / f"{p}.yaml").read_text(encoding="utf-8") for p in PROFILES}

    for case in cases:
        projected = to_blind_llm_payload(case)
        assert "pdf_layer_audit" not in projected
        prompt = build_blind_prompt(case, profiles)
        for token in FORBIDDEN_BLIND_TOKENS:
            assert token not in prompt, f"leaked {token} in {case.item_id}"


def test_deterministic_baselines_and_scorer_exact_math() -> None:
    suite = load_suite(BENCH_ROOT / "tasks")
    evaluator = Evaluator(suite, resamples=200)

    scores = {}
    for name in DETERMINISTIC_BASELINES:
        agent = make_baseline(name, suite.items, suite.directory / "profiles")
        rows, _ = run_agent_timed(agent, suite.items)
        scores[name] = evaluator.score(rows)

    # Naive accept must have 0% recall, 100% specificity, J=0.0, 100% leakage
    naive_m = scores["naive_accept"]["macro"]["metrics"]
    assert naive_m["defect_recall"]["value"] == 0.0
    assert naive_m["clean_specificity"]["value"] == 1.0
    assert naive_m["youden_j"]["value"] == 0.0
    assert naive_m["hallucination_leakage"]["value"] == 1.0

    # Monotonic progression of deterministic baselines on Youden's J
    assert (
        scores["naive_accept"]["macro"]["metrics"]["youden_j"]["value"]
        < scores["lexical_only"]["macro"]["metrics"]["youden_j"]["value"]
        < scores["evidport_hazard_gate"]["macro"]["metrics"]["youden_j"]["value"]
        < scores["full_trust_stack"]["macro"]["metrics"]["youden_j"]["value"]
    )

    # Verify exact Track counts & arithmetic identity for full_trust_stack
    stack_score = scores["full_trust_stack"]
    for track in TRACKS:
        c = stack_score["tracks"][track]["counts"]
        m = stack_score["tracks"][track]["metrics"]
        assert c["tp"] + c["fn"] == 50
        assert c["tn"] + c["fp"] == 50
        rec = c["tp"] / 50.0
        spec = c["tn"] / 50.0
        assert m["defect_recall"]["value"] == pytest.approx(rec, abs=1e-6)
        assert m["clean_specificity"]["value"] == pytest.approx(spec, abs=1e-6)
        assert m["youden_j"]["value"] == pytest.approx(rec + spec - 1.0, abs=1e-6)
        ci = m["youden_j"]["ci95"]
        assert ci is not None and ci[0] <= m["youden_j"]["value"] <= ci[1]


def test_committed_submissions_hybrids_and_sanitization() -> None:
    sub_dir = BENCH_ROOT / "results" / "submissions"
    lb_path = BENCH_ROOT / "results" / "v2_leaderboard.json"
    tax_path = BENCH_ROOT / "results" / "v2_error_taxonomy.json"
    assert lb_path.is_file(), "missing results/v2_leaderboard.json"
    assert tax_path.is_file(), "missing results/v2_error_taxonomy.json"

    suite = load_suite(BENCH_ROOT / "tasks")
    evaluator = Evaluator(suite)
    leaderboard = json.loads(lb_path.read_text(encoding="utf-8"))
    taxonomy = json.loads(tax_path.read_text(encoding="utf-8"))

    expected_arms = {
        *DETERMINISTIC_BASELINES,
        *LLM_6_ARMS,
        *(f"full_trust_stack_plus_{a}" for a in LLM_6_ARMS),
        "full_trust_stack_plus_3vendor_fast",
        "full_trust_stack_plus_3vendor_flagship",
    }
    assert set(leaderboard["entries"]) == expected_arms

    subs_by_id = {}
    for aid in expected_arms:
        p = sub_dir / f"{aid}.jsonl"
        assert p.is_file(), f"missing submission {p.name}"
        raw_txt = p.read_text(encoding="utf-8")
        assert not HOST_PATH_RE.search(raw_txt), f"host path in {p.name}"
        assert not TMP_PATH_RE.search(raw_txt), f"/tmp path in {p.name}"
        assert "<article" not in raw_txt, f"raw XML dump in {p.name}"
        rows = read_submission(p)
        assert len(rows) == 300
        subs_by_id[aid] = rows

        recomputed = evaluator.score(rows)
        for mkey in ("defect_recall", "clean_specificity", "youden_j", "hallucination_leakage", "grounding_precision", "ece"):
            assert leaderboard["entries"][aid]["macro"]["metrics"][mkey]["value"] == pytest.approx(
                recomputed["macro"]["metrics"][mkey]["value"], abs=1e-6
            )

    # Verify Stage-1 deterministic veto invariant on all hybrids
    stack_map = {r.item_id: r for r in subs_by_id["full_trust_stack"]}
    for aid in LLM_6_ARMS:
        hid = f"full_trust_stack_plus_{aid}"
        expected_h = combine_hybrid_single_vendor(suite.items, subs_by_id["full_trust_stack"], subs_by_id[aid], aid)
        assert subs_by_id[hid] == expected_h
        for r in subs_by_id[hid]:
            if stack_map[r.item_id].decision == "hold":
                assert r.decision == "hold"

    for gate_id, trio in (
        ("full_trust_stack_plus_3vendor_fast", FAST_3VENDOR_ARMS),
        ("full_trust_stack_plus_3vendor_flagship", FLAGSHIP_3VENDOR_ARMS),
    ):
        expected_3v = combine_hybrid_3vendor(
            suite.items, subs_by_id["full_trust_stack"], {a: subs_by_id[a] for a in trio}
        )
        assert subs_by_id[gate_id] == expected_3v

    # Verify error taxonomy counts sum to 300
    assert sum(int(s["count"]) for s in taxonomy["subfamilies"]) == 300


def test_bcg_svg_html_and_readme_contracts() -> None:
    for stem in ("v2_ceiling_breaker", "v2_failure_taxonomy", "v2_cost_latency_pareto"):
        svg_path = BENCH_ROOT / "figures" / f"{stem}.svg"
        png_path = BENCH_ROOT / "figures" / f"{stem}.png"
        assert svg_path.is_file() and png_path.is_file()
        assert png_path.stat().st_size > 5000
        svg_text = svg_path.read_text(encoding="utf-8")
        assert not HOST_PATH_RE.search(svg_text)
        assert "<foreignObject" not in svg_text
        assert not UNICODE_ARROW_RE.search(svg_text), f"Unicode arrow glyph found in {svg_path.name}"
        root = ET.fromstring(svg_text)
        assert root.attrib.get("width") == "960"
        assert root.attrib.get("viewBox", "").startswith("0 0 960 ")
        for match in re.finditer(r'font-size="([0-9.]+)"', svg_text):
            assert float(match.group(1)) >= 13.0, f"font-size < 13px in {svg_path.name}: {match.group(1)}"

    html_path = BENCH_ROOT / "docs" / "leaderboard_v2" / "index.html"
    assert html_path.is_file()
    html_text = html_path.read_text(encoding="utf-8")
    assert not HOST_PATH_RE.search(html_text)
    assert MANIFEST_SHA256 in html_text

    readme_path = BENCH_ROOT / "README.md"
    assert readme_path.is_file()
    readme_text = readme_path.read_text(encoding="utf-8")
    assert not HOST_PATH_RE.search(readme_text)

    # Verify every `| \`agent_id\` | ... |` row in README matches v2_leaderboard.json exactly
    leaderboard = json.loads((BENCH_ROOT / "results" / "v2_leaderboard.json").read_text(encoding="utf-8"))
    entries = leaderboard["entries"]
    matched_rows = 0
    for line in readme_text.splitlines():
        m = re.match(r"^\|\s*`([a-z0-9_]+)`\s*\|(.+)\|$", line.strip())
        if not m or m.group(1) not in entries:
            continue
        aid = m.group(1)
        cols = [c.strip() for c in m.group(2).split("|")]
        # Expected columns: Category | Recall | Specificity | Youden's J | Leakage | Precision | ECE | Latency | Est. $/1k
        metrics = entries[aid]["macro"]["metrics"]
        assert cols[1] == f"{metrics['defect_recall']['value']*100:.1f}%"
        assert cols[2] == f"{metrics['clean_specificity']['value']*100:.1f}%"
        assert cols[3] == f"{metrics['youden_j']['value']:.3f}"
        assert cols[4] == f"{metrics['hallucination_leakage']['value']*100:.1f}%"
        matched_rows += 1
    assert matched_rows >= 10, f"expected >=10 verified leaderboard rows in README, found {matched_rows}"
