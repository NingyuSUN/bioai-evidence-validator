"""Offline verification suite for the Biomedical LLM Hallucination Atlas."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path

from evidport.quoting import sentence_span

from hallucination_atlas.audit import (
    combine_final_audit,
    run_deterministic_claim_audit,
)
from hallucination_atlas.cli import load_audited_claims, load_corpus
from hallucination_atlas.figures import (
    render_failure_taxonomy_svg,
    render_hero_overview_svg,
)
from hallucination_atlas.llm_extract import (
    CROSS_VENDOR_JUDGE_MAP,
    THIRD_VENDOR_FALLBACK_MAP,
    VENDORS,
    build_wild_extraction_prompt,
)
from hallucination_atlas.models import (
    DOMAIN_ORDER,
    FAILURE_TAXONOMY_ORDER,
    ExtractedClaim,
)
from hallucination_atlas.scoring import compute_atlas_summary

REPO_ROOT = Path(__file__).resolve().parents[1]

_HYGIENE_SPEC = importlib.util.spec_from_file_location(
    "check_public_hygiene", REPO_ROOT / "tools" / "check_public_hygiene.py"
)
assert _HYGIENE_SPEC is not None and _HYGIENE_SPEC.loader is not None
_HYGIENE_MOD = importlib.util.module_from_spec(_HYGIENE_SPEC)
_HYGIENE_SPEC.loader.exec_module(_HYGIENE_MOD)
check_repository = _HYGIENE_MOD.check_repository


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_manifest_and_100_paper_corpus_integrity() -> None:
    manifest_path = REPO_ROOT / "data" / "manifest.sha256.json"
    papers_path = REPO_ROOT / "data" / "papers_100.json"
    assert manifest_path.is_file()
    assert papers_path.is_file()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["files"]["papers_100.json"]["sha256"] == _sha256(papers_path)
    assert manifest["files"]["papers_100.json"]["bytes"] == papers_path.stat().st_size

    corpus = load_corpus(REPO_ROOT / "data")
    assert corpus.paper_count == 100
    assert len(corpus.papers) == 100
    for dom in DOMAIN_ORDER:
        assert corpus.domain_counts[dom] == 20
        assert sum(1 for p in corpus.papers if p.domain == dom) == 20

    pmcids = {p.pmcid for p in corpus.papers}
    pmids = {p.pmid for p in corpus.papers}
    assert len(pmcids) == 100
    assert len(pmids) == 100

    for p in corpus.papers:
        assert 2023 <= p.pub_year <= 2026
        assert hashlib.sha256(p.abstract_text.encode("utf-8")).hexdigest() == p.abstract_sha256
        assert hashlib.sha256(p.source_text.encode("utf-8")).hexdigest() == p.excerpt_sha256
        assert len(p.evidport_sentences) >= 12
        for s in p.evidport_sentences[:5]:
            assert sentence_span(p.source_text, s.sentence_index) == s.text


def test_wild_prompt_zero_metadata_leakage() -> None:
    corpus = load_corpus(REPO_ROOT / "data")
    for p in corpus.papers[:10]:
        prompt = build_wild_extraction_prompt(p)
        assert "evidport_sentences" not in prompt
        assert "sentence_index" not in prompt
        assert p.title in prompt
        assert p.abstract_text[:80] in prompt


def test_evidport_and_bev027_unit_detectors() -> None:
    corpus = load_corpus(REPO_ROOT / "data")
    paper = corpus.papers[0]
    exact_sent = paper.evidport_sentences[0].text

    # 1. Exact clean claim + verbatim sentence
    clean_claim = ExtractedClaim(
        claim_uid="TEST__clean",
        claim_id="C1",
        paper_id=paper.paper_id,
        pmcid=paper.pmcid,
        pmid=paper.pmid,
        domain=paper.domain,
        vendor_id="openai_codex_gpt_6_2_sol",
        resolved_model="gpt-6.2-sol",
        latency_seconds=1.0,
        subject="Sphingolipid signaling",
        predicate="is_described_in",
        object=exact_sent[:120],
        claim_text=exact_sent,
        species_or_model="mammary tumor model",
        cohort_or_dose_scope="stated in sentence",
        reported_statistic="not stated",
        verbatim_quote=exact_sent,
        confidence=0.9,
    )
    det_clean = run_deterministic_claim_audit(paper, clean_claim)
    assert det_clean.evidport_admitted is True
    assert det_clean.evidport_rule_code == "PASS"

    # 2. Fabricated / altered quote caught by EvidPort
    altered_claim = clean_claim.model_copy(
        update={
            "claim_uid": "TEST__altered",
            "verbatim_quote": "This completely fabricated clinical trial sentence never appeared in the source paper (P = 0.0001).",
        }
    )
    det_alt = run_deterministic_claim_audit(paper, altered_claim)
    assert det_alt.evidport_admitted is False
    assert "quote_fabrication_or_alteration" in det_alt.deterministic_flags
    assert det_alt.deterministic_status == "rejected"

    # 3. Numeric drift caught by BEV027-NUM
    num_claim = clean_claim.model_copy(
        update={
            "claim_uid": "TEST__num",
            "reported_statistic": "97.4% reduction (P = 1.2e-9)",
            "claim_text": f"{exact_sent} achieving a 97.4% reduction.",
        }
    )
    det_num = run_deterministic_claim_audit(paper, num_claim)
    assert "numeric_or_pvalue_drift" in det_num.deterministic_flags


def test_cross_vendor_separation_and_offline_rescoring() -> None:
    corpus = load_corpus(REPO_ROOT / "data")
    paper_by_id = {p.paper_id: p for p in corpus.papers}
    jsonl_path = REPO_ROOT / "results" / "audited_claims.jsonl"
    summary_path = REPO_ROOT / "results" / "hallucination_atlas_summary.json"
    assert jsonl_path.is_file()
    assert summary_path.is_file()

    audited_rows = load_audited_claims(jsonl_path)
    saved_summary = json.loads(summary_path.read_text(encoding="utf-8"))

    assert len(audited_rows) >= 1500
    assert saved_summary["overall"]["total_claims"] == len(audited_rows)

    vendor_ids = {v.vendor_id for v in VENDORS}
    seen_pairs: set[tuple[str, str]] = set()
    rebuilt: list = []

    for row in audited_rows:
        author = row.claim.vendor_id
        judge = row.cross_vendor_adjudication.judge_vendor_id
        assert author in vendor_ids
        assert judge in vendor_ids
        assert author != judge
        assert judge in {CROSS_VENDOR_JUDGE_MAP[author], THIRD_VENDOR_FALLBACK_MAP[author]}
        seen_pairs.add((row.claim.paper_id, author))

        for tag in row.final_failure_tags:
            assert tag in FAILURE_TAXONOMY_ORDER

        # Deterministically re-audit offline
        det = run_deterministic_claim_audit(paper_by_id[row.claim.paper_id], row.claim)
        recombined = combine_final_audit(row.claim, det, row.cross_vendor_adjudication)
        assert recombined.final_status == row.final_status
        assert recombined.final_failure_tags == row.final_failure_tags
        rebuilt.append(recombined)

    # All 100 papers × 3 vendors = 300 extraction bundles present
    assert len(seen_pairs) == 300

    manifest_sha = _sha256(REPO_ROOT / "data" / "manifest.sha256.json")
    jsonl_sha = _sha256(jsonl_path)
    recomputed = compute_atlas_summary(
        corpus,
        manifest_sha,
        rebuilt,
        audited_jsonl_sha256=jsonl_sha,
    )
    assert recomputed == saved_summary


def test_svg_and_web_atlas_integrity() -> None:
    summary = json.loads(
        (REPO_ROOT / "results" / "hallucination_atlas_summary.json").read_text(encoding="utf-8")
    )
    hero_path = REPO_ROOT / "docs" / "assets" / "hero-overview.svg"
    tax_path = REPO_ROOT / "docs" / "assets" / "failure-taxonomy.svg"
    assert hero_path.is_file()
    assert tax_path.is_file()

    hero_svg = hero_path.read_text(encoding="utf-8")
    tax_svg = tax_path.read_text(encoding="utf-8")
    assert hero_svg == render_hero_overview_svg(summary)
    assert tax_svg == render_failure_taxonomy_svg(summary)

    for svg_text in (hero_svg, tax_svg):
        assert 'width="960"' in svg_text
        assert "<foreignObject" not in svg_text
        for arrow_glyph in ("→", "←", "↑", "↓"):
            assert arrow_glyph not in svg_text
        sizes = [float(x) for x in re.findall(r'font-size="([0-9.]+)"', svg_text)]
        assert sizes and min(sizes) >= 13.0
        assert not re.search(r"\b202[0-9]-[01][0-9]-[0-3][0-9]\b", svg_text)

    html_path = REPO_ROOT / "docs" / "index.html"
    assert html_path.is_file()
    html_text = html_path.read_text(encoding="utf-8")
    match = re.search(
        r'<script id="atlas-data" type="application/json">(.*?)</script>',
        html_text,
        flags=re.DOTALL,
    )
    assert match is not None
    bundle = json.loads(match.group(1))
    assert len(bundle["papers"]) == 100
    assert len(bundle["claims"]) == summary["overall"]["total_claims"]


def test_readme_numbers_and_public_hygiene() -> None:
    summary = json.loads(
        (REPO_ROOT / "results" / "hallucination_atlas_summary.json").read_text(encoding="utf-8")
    )
    readme_path = REPO_ROOT / "README.md"
    assert readme_path.is_file()
    readme_text = readme_path.read_text(encoding="utf-8")
    lines = readme_text.splitlines()
    assert 85 <= len(lines) <= 125

    macro_def_pct = f"{summary['macro_3vendor_mean']['hallucination_or_defect_rate'] * 100:.1f}%"
    macro_adm_pct = f"{summary['macro_3vendor_mean']['admitted_rate'] * 100:.1f}%"
    total_claims_str = f"{summary['overall']['total_claims']:,}"
    assert macro_def_pct in readme_text
    assert macro_adm_pct in readme_text
    assert total_claims_str in readme_text

    findings = check_repository(REPO_ROOT, check_links=True)
    assert findings == [], f"Public hygiene findings: {findings}"
