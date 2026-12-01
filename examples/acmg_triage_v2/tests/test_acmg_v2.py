"""Offline integrity, anti-leakage, grounding gate, rescoring, and hygiene tests for ACMG-Triage v2."""

from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

BENCH_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BENCH_ROOT.parents[1]
for cand in (BENCH_ROOT / "src", REPO_ROOT / "src"):
    if str(cand) not in sys.path:
        sys.path.insert(0, str(cand))

from acmg_triage_v2.bayesian import combine_tavtigian, point_class  # noqa: E402
from acmg_triage_v2.io import (  # noqa: E402
    PERSONAL_PATH_PATTERNS,
    assert_no_host_paths,
    load_cohort,
    load_evidence_packs,
    load_policies,
    verify_manifest,
)
from acmg_triage_v2.literature_gate import audit_arm_b_claims  # noqa: E402
from acmg_triage_v2.models import (  # noqa: E402
    Classification,
    Criterion,
    ExtractedLiteratureClaim,
)
from acmg_triage_v2.prompts import (  # noqa: E402
    FORBIDDEN_LEAK_TOKENS,
    build_arm_a_prompt,
    build_arm_b_prompt,
)

# Check scripts import cleanly for offline deterministic rescoring
if str(BENCH_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT / "scripts"))
from run_acmg_v2_eval import rescore_from_predictions_jsonl  # noqa: E402


def test_sha256_manifest_and_cohort_balance() -> None:
    manifest = verify_manifest(BENCH_ROOT)
    assert manifest["total_variants"] == 200
    assert len(manifest["files"]) >= 202

    cohort = load_cohort(BENCH_ROOT)
    assert len(cohort) == 200

    strata = {}
    genes = set()
    consequences = set()
    for row in cohort:
        strata[row.stratum] = strata.get(row.stratum, 0) + 1
        genes.add(row.gene)
        consequences.add(row.consequence)
        if row.stratum in ("P_LP_expert", "B_LB_expert"):
            assert row.stars >= 3, f"{row.case_id} in {row.stratum} must be >=3 stars"

    assert strata["P_LP_expert"] == 80
    assert strata["B_LB_expert"] == 80
    assert strata["VUS_challenging"] == 40
    assert len(genes) >= 15
    assert {"missense", "synonymous"} <= consequences
    assert consequences & {"frameshift", "stop_gained", "canonical_splice"}


def test_zero_gold_label_leakage_in_packs_and_prompts() -> None:
    packs = load_evidence_packs(BENCH_ROOT / "data" / "evidence_packs")
    assert len(packs) == 200

    leak_re = re.compile(
        r"\b(?:clinvar|clingen|expert\s+panel|enigma|vcep|classified\s+as|"
        r"likely\s+pathogenic|likely\s+benign|uncertain\s+significance)\b",
        re.IGNORECASE,
    )

    for cid, pack in packs.items():
        assert pack.ensembl_vep_scores.alphamissense_class is None
        raw_pack = (BENCH_ROOT / "data" / "evidence_packs" / f"{cid}.json").read_text(encoding="utf-8")
        for tok in FORBIDDEN_LEAK_TOKENS:
            assert tok not in raw_pack, f"{cid}: forbidden token {tok} in evidence pack"
        for p in pack.literature_passages:
            assert not leak_re.search(p.text), f"{cid}/{p.source_id}: clinical classification leaked in passage text"

        pa = build_arm_a_prompt(pack)
        pb = build_arm_b_prompt(pack)
        for tok in FORBIDDEN_LEAK_TOKENS:
            assert tok not in pa
            assert tok not in pb
        # Arm A must not receive gnomAD, VEP scores, or literature passages
        assert '"gnomad_v4"' not in pa
        assert '"revel"' not in pa
        assert '"literature_passages"' not in pa


def test_evidport_and_bev027_quarantine_defects() -> None:
    packs = load_evidence_packs(BENCH_ROOT / "data" / "evidence_packs")
    sample_pack = next(iter(packs.values()))
    p0 = sample_pack.literature_passages[0]
    real_sentence = p0.evidport_sentences[0].text

    # 1. Fabricated quote must be quarantined by EvidPort (BEV017)
    fab_claim = ExtractedLiteratureClaim(
        criterion="PS3",
        strength="strong",
        source_id=p0.source_id,
        sentence_index=999,
        verbatim_quote="This completely fabricated functional assay sentence does not appear in the passage.",
        allele_mentioned=sample_pack.variant.hgvs_c,
        effect_polarity="deleterious_function",
        summary="Fabricated loss of function",
    )
    aud_fab = audit_arm_b_claims(sample_pack, [fab_claim])[0]
    assert not aud_fab.admitted
    assert not aud_fab.evidport_verified
    assert any("BEV017" in r for r in aud_fab.quarantine_reasons)

    # 2. Unknown source_id must be quarantined (BEV015)
    unk_claim = ExtractedLiteratureClaim(
        criterion="PS3",
        strength="moderate",
        source_id="PMID:999999999",
        sentence_index=1,
        verbatim_quote=real_sentence,
        summary="Unknown source",
    )
    aud_unk = audit_arm_b_claims(sample_pack, [unk_claim])[0]
    assert not aud_unk.admitted
    assert "BEV015_unknown_source_id" in aud_unk.quarantine_reasons

    # 3. Sibling-allele crosstalk quote naming a different codon must fail allele binding
    for cand_pack in packs.values():
        gene_only_passages = [p for p in cand_pack.literature_passages if p.retrieval_tier == "gene_context"]
        if gene_only_passages:
            gp = gene_only_passages[0]
            s0 = gp.evidport_sentences[0].text
            if cand_pack.variant.hgvs_c not in s0 and all(
                al not in s0 for al in cand_pack.variant.protein_aliases
            ):
                sib_claim = ExtractedLiteratureClaim(
                    criterion="PS3",
                    strength="strong",
                    source_id=gp.source_id,
                    sentence_index=1,
                    verbatim_quote=s0,
                    summary="Sibling allele crosstalk test",
                )
                aud_sib = audit_arm_b_claims(cand_pack, [sib_claim])[0]
                assert not aud_sib.admitted
                assert "BEV027_sibling_allele_or_unscoped" in aud_sib.quarantine_reasons
                break


def test_tavtigian_bayesian_combiner_math() -> None:
    assert point_class(10) == Classification.P
    assert point_class(6) == Classification.LP
    assert point_class(5) == Classification.VUS
    assert point_class(0) == Classification.VUS
    assert point_class(-1) == Classification.LB
    assert point_class(-5) == Classification.LB
    assert point_class(-6) == Classification.B

    score_plp = combine_tavtigian(
        [
            Criterion(code="PVS1", strength="very_strong", reason="LoF"),
            Criterion(code="PM2", strength="supporting", reason="Rare"),
        ]
    )
    assert score_plp.points == 9
    assert score_plp.classification == Classification.LP
    assert 0.98 < score_plp.posterior < 0.999

    score_ba1 = combine_tavtigian(
        [
            Criterion(code="BA1", strength="stand_alone", reason="High AF"),
            Criterion(code="PP3", strength="supporting", reason="Noisy score"),
        ]
    )
    assert score_ba1.classification == Classification.B


def test_offline_deterministic_rescoring_exact_match() -> None:
    policies = load_policies(BENCH_ROOT)
    assert len(policies) >= 20

    saved_path = BENCH_ROOT / "results" / "acmg_v2_benchmark.json"
    assert saved_path.is_file()
    saved = json.loads(saved_path.read_text(encoding="utf-8"))

    assert saved["protocol"]["n_variants"] == 200
    assert saved["protocol"]["total_real_blind_llm_calls"] == 1200
    assert len(saved["arms"]) == 6
    for arm_key, arm_obj in saved["arms"].items():
        assert arm_obj["calls_completed"] == 200, f"{arm_key} incomplete"
        if arm_obj["arm"] == "arm_b_grounded":
            assert arm_obj["metrics"]["citation_grounding"]["unverified_citation_rate"] == 0.0

    recomputed = rescore_from_predictions_jsonl(BENCH_ROOT)
    assert recomputed == saved


def test_svg_hygiene_and_960px_typography_floor() -> None:
    date_re = re.compile(r"\b202[4-9]-\d{2}-\d{2}\b")
    for svg_name in ("acmg_v2_accuracy_safety.svg", "acmg_v2_calibration_confusion.svg"):
        svg_path = BENCH_ROOT / "figures" / svg_name
        assert svg_path.is_file(), f"Missing {svg_name}"
        text = svg_path.read_text(encoding="utf-8")
        assert "<foreignObject" not in text
        assert not date_re.search(text)
        assert_no_host_paths(text)

        root = ET.fromstring(text)
        assert root.attrib.get("width") == "960"
        assert root.attrib.get("viewBox", "").startswith("0 0 960 ")
        for el in root.iter():
            fs = el.attrib.get("font-size")
            if fs is not None:
                assert float(fs.replace("px", "")) >= 13.0, f"{svg_name} has font-size {fs} < 13px"


def test_readme_to_json_consistency_and_zero_host_paths() -> None:
    summary = json.loads((BENCH_ROOT / "results" / "acmg_v2_benchmark.json").read_text(encoding="utf-8"))
    readme = (BENCH_ROOT / "README.md").read_text(encoding="utf-8")

    # Verify key headline numbers from JSON appear verbatim in README.md
    macro_a = summary["macro_comparison_3vendor_mean"]["arm_a_naked_3vendor_mean"]
    macro_b = summary["macro_comparison_3vendor_mean"]["arm_b_grounded_3vendor_mean"]

    expected_tokens = [
        "1,200",
        "200",
        f"{macro_b['accuracy_5class'] * 100:.1f}%",
        f"{macro_a['accuracy_5class'] * 100:.1f}%",
        f"{macro_b['binary_macro_f1'] * 100:.1f}%",
        f"{macro_b['critical_error_rate_resolved_160'] * 100:.1f}%",
        f"{macro_a['unverified_citation_rate'] * 100:.1f}%",
        summary["manifest_bundle_sha256"][:16],
    ]
    for tok in expected_tokens:
        assert tok in readme, f"Expected benchmark token {tok!r} missing from README.md"

    # Scan every non-pyc file under examples/acmg_triage_v2 for zero host or /tmp paths in data/results/docs/README/figures
    for sub in ("data", "results", "figures", "docs"):
        for f in (BENCH_ROOT / sub).rglob("*"):
            if f.is_file():
                content = f.read_text(encoding="utf-8")
                assert_no_host_paths(content)

    readme_no_fences = re.sub(r"```.*?```", "", readme, flags=re.DOTALL)
    for line in readme_no_fences.splitlines():
        for pat in PERSONAL_PATH_PATTERNS:
            assert not pat.search(line), f"Personal/scratch path leaked in README.md: {line}"
