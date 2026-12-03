"""Tests for project-agnostic rubric/UI rendering, 960px SVG hygiene, and the 3-domain offline demo."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

from bioevidence_validator.engine import load_profile, profile_path
from bioevidence_validator.reference import BLINDED_EXPORT_COLUMNS, assert_packet_blinded
from bioevidence_validator.reference_ui import (
    BLINDED_CSV_COLUMNS,
    FORBIDDEN_BLIND_KEYS,
    render_project_rubric,
    render_review_app,
    sanitize_blind_packet,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEMO_DIR = REPO_ROOT / "examples" / "reference_layer"
SVG_PATH = DEMO_DIR / "assets" / "reference-layer-overview.svg"


def _load_demo_module() -> Any:
    spec = importlib.util.spec_from_file_location("reference_layer_run_demo", DEMO_DIR / "run_demo.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_render_project_rubric_across_three_distinct_profiles_and_custom_flags() -> None:
    lit_prof = load_profile(profile_path("literature-claim").read_bytes())
    clinvar_prof = load_profile((REPO_ROOT / "examples/clinvar_germline/profile.yaml").read_bytes())
    validity_prof = load_profile((REPO_ROOT / "community/profiles/gene-disease-validity/profile.yaml").read_bytes())
    general_prof = load_profile(profile_path("general").read_bytes())

    lit_md = render_project_rubric(lit_prof, project_name="Literature Claim Study")
    assert "# Blinded Human Review Rubric — Literature Claim Study" in lit_md
    assert "`literature-claim`" in lit_md
    assert "`mapping_label`" in lit_md and "`correct`, `incorrect`, `uncertain`" in lit_md
    assert "`admission_label`" in lit_md and "`admitted`, `review_required`, `rejected`" in lit_md
    assert "### Use: `research_summary`" in lit_md
    assert "### Use: `knowledge_base`" in lit_md
    assert "`publication_result`" in lit_md
    assert "Yes (`true`)" in lit_md and "No (`false`)" in lit_md

    clinvar_md = render_project_rubric(clinvar_prof)
    assert "# Blinded Human Review Rubric — clinvar-germline" in clinvar_md
    for use_name in ("research_summary", "clinical_reference", "expert_reference"):
        assert f"### Use: `{use_name}`" in clinvar_md
    assert "`multi_submitter_or_expert_review`" in clinvar_md
    assert "`expert_review`" in clinvar_md

    validity_md = render_project_rubric(validity_prof, project_name="ClinGen Validity")
    assert "### Use: `research_summary`" in validity_md
    assert "### Use: `curated_catalog`" in validity_md
    assert "`classification_record`" in validity_md and "`evidence_assessment`" in validity_md

    general_md = render_project_rubric(general_prof)
    assert "any schema-valid value (unrestricted by profile)" in general_md
    assert "none specified (any supporting evidence)" in general_md

    # Custom profile exercising verified_evidence_types + require_independent_review + permissive flags
    custom_prof = {
        "id": "assay-verified",
        "version": "2.1.0",
        "description": "Custom assay profile with verified quotes and independent review.",
        "predicates": ["inhibits"],
        "subject_types": ["compound"],
        "object_types": ["protein"],
        "uses": {
            "strict_assay": {
                "required_evidence_types": ["ic50_table", "dose_curve"],
                "verified_evidence_types": ["ic50_table"],
                "require_independent_review": True,
                "require_human_acceptance": True,
                "allow_llm_only": False,
                "allow_string_match_only": False,
            },
            "exploratory_note": {
                "required_evidence_types": [],
                "allow_llm_only": True,
                "allow_string_match_only": True,
                "require_independent_review": False,
                "require_human_acceptance": False,
            },
        },
    }
    custom_md = render_project_rubric(custom_prof)
    assert "`ic50_table`" in custom_md
    assert "EvidPort block anchors" in custom_md
    assert "independent review corroboration" in custom_md

    with pytest.raises(ValueError, match="valid BioEvidence profile"):
        render_project_rubric({"id": "broken", "uses": {}})
    partial_md = render_project_rubric({"id": "mixed", "uses": {"skip": "bad", "keep": {"required_evidence_types": []}}})
    assert "### Use: `keep`" in partial_md and "`skip`" not in partial_md


def test_render_review_app_offline_xss_escaping_and_strict_blinding() -> None:
    prof = load_profile(profile_path("literature-claim").read_bytes())
    rubric_md = render_project_rubric(prof, project_name="XSS </script><script>alert(9)</script>")

    xss_quote = (
        'Verbatim quote with </script><script>window.__pwned = 1;</script> '
        '<!-- comment --> & line\u2028sep\u2029end.'
    )
    evidport_loc = "evidence:cv_" + ("ab" * 32) + "#p1"

    # Deliberately contaminate the input packet with every forbidden validator/leak field.
    contaminated_packet: dict[str, Any] = {
        "contract_version": 1,
        "project_name": 'Blind Study </script><img src=x onerror=alert(1)>',
        "profile_id": "literature-claim",
        "overall_status": "LEAK_OVERALL_STATUS_REJECTED",
        "tier": "LEAK_TIER_HUMAN_GOLD",
        "model_name": "LEAK_MODEL_GPT_99",
        "reason_codes": ["BEV019", "BEV999_SECRET"],
        "findings": [{"rule_id": "BEV019", "message": "LEAK_FINDING_MESSAGE"}],
        "cases": [
            {
                "case_code": "CASE-001",
                "split": "development",  # normalized to calibration badge in UI
                "record_sha256": "f" * 64,
                "requested_uses": ["research_summary", "knowledge_base"],
                "admission_status": "LEAK_CASE_ADMISSION",
                "predicted_status": "LEAK_PREDICTED_STATUS",
                "stratum": "LEAK_STRATUM_QUARANTINED",
                "tier": "source_verified",
                "reason_codes": ["BEV008"],
                "ground_truth": "LEAK_GROUND_TRUTH",
                "statement": {
                    "subject": {"id": "HGNC:1100", "label": "BRCA1", "type": "gene", "rule_id": "LEAK_RULE"},
                    "predicate": "associated_with",
                    "object": {"id": "MONDO:0007254", "label": "Breast cancer", "entity_type": "disease"},
                    "scope": ["NCBITaxon:9606"],
                    "statement_status": "LEAK_PROPOSED",
                },
                "source_artifacts": [
                    {
                        "id": "src-1",
                        "title": "Paper </script><script>evil()</script>",
                        "type": "publication",
                        "uri": "pmid:12345",
                        "version": "v1",
                        "sha256": "a" * 64,
                        "observed_sha256": "b" * 64,
                    }
                ],
                "evidence_items": [
                    {
                        "id": "ev-1",
                        "source": "src-1",
                        "locator": evidport_loc,
                        "quote": xss_quote,
                        "type": "publication_result",
                        "direction": "supports",
                        "scope": ["NCBITaxon:9606"],
                        "extraction_method": "LEAK_LLM_EXTRACTION",
                    }
                ],
            }
        ],
    }

    html_text = render_review_app(contaminated_packet, profile=prof, rubric_markdown=rubric_md)

    # 1. Valid standalone HTML structure & BCG-Green theme tokens
    assert html_text.startswith("<!DOCTYPE html>\n<html lang=\"en\">")
    assert html_text.strip().endswith("</html>")
    for color in ("#03522D", "#197A56", "#29BA74", "#D7FDEA", "#212427", "#FFFFFF"):
        assert color in html_text
    assert list(BLINDED_CSV_COLUMNS) == list(BLINDED_EXPORT_COLUMNS)

    # 2. Zero external network dependencies (<script src=...>, <link href=...>, @import, <img src=http...>)
    assert not re.search(r"<script\b[^>]*\bsrc\s*=", html_text, flags=re.I)
    assert not re.search(r"<link\b[^>]*\bhref\s*=\s*['\"]?https?:", html_text, flags=re.I)
    assert not re.search(r"@import\s+url\(", html_text, flags=re.I)
    assert "https://fonts." not in html_text and "https://cdn." not in html_text

    # 3. Strict XSS & </script> breakout prevention
    assert "</script><script>window.__pwned" not in html_text
    assert "</script><script>alert(9)" not in html_text
    assert "</script><script>evil()" not in html_text
    assert "<title>Blind Review — Blind Study &lt;/script&gt;&lt;img src=x onerror=alert(1)&gt;" in html_text

    # 4. Zero leaked validator verdicts, reason codes, model names, or strata anywhere in HTML
    for leak_marker in (
        "LEAK_OVERALL_STATUS_REJECTED",
        "LEAK_TIER_HUMAN_GOLD",
        "LEAK_MODEL_GPT_99",
        "BEV999_SECRET",
        "LEAK_FINDING_MESSAGE",
        "LEAK_CASE_ADMISSION",
        "LEAK_PREDICTED_STATUS",
        "LEAK_STRATUM_QUARANTINED",
        "LEAK_GROUND_TRUTH",
        "LEAK_RULE",
        "LEAK_PROPOSED",
        "LEAK_LLM_EXTRACTION",
    ):
        assert leak_marker not in html_text

    # 5. Extract embedded JSON payload and verify round-trip integrity + blinding contract
    match = re.search(
        r'<script id="blind-app-payload" type="application/json">(.*?)</script>',
        html_text,
        flags=re.S,
    )
    assert match is not None
    embedded = json.loads(match.group(1))
    embedded_packet = embedded["packet"]
    assert len(embedded_packet["profile_sha256"]) == 64
    assert embedded["csv_columns"] == list(BLINDED_CSV_COLUMNS)
    assert embedded_packet["cases"][0]["evidence"][0]["extracted_text"] == xss_quote
    assert embedded_packet["cases"][0]["evidence"][0]["locator"] == evidport_loc
    assert embedded_packet["cases"][0]["statement"]["subject"]["entity_type"] == "gene"

    # Converting 'development' -> 'calibration' makes it pass ref-engine's strict assert_packet_blinded too
    normalized_for_assert = json.loads(json.dumps(embedded_packet))
    for c in normalized_for_assert["cases"]:
        if c["split"] == "development":
            c["split"] = "calibration"
    assert_packet_blinded(normalized_for_assert)

    # Confirm zero FORBIDDEN_BLIND_KEYS exist anywhere in the serialized packet tree
    stack: list[Any] = [embedded_packet]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            assert not (set(cur) & FORBIDDEN_BLIND_KEYS)
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)

    # 6. Validate inline JavaScript syntax with Node if available on host
    node_bin = shutil.which("node")
    if node_bin:
        inline_scripts = re.findall(r"<script>(.*?)</script>", html_text, flags=re.S)
        assert len(inline_scripts) == 1
        proc = subprocess.run(
            [node_bin, "--input-type=commonjs", "--check"],
            input=inline_scripts[0],
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
            timeout=30,
        )
        assert proc.returncode == 0, proc.stderr


def test_sanitize_blind_packet_validation_errors() -> None:
    with pytest.raises(ValueError, match="packet must be a mapping"):
        sanitize_blind_packet([])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="packet\\['cases'\\] must be a list"):
        sanitize_blind_packet({"cases": "not-a-list"})
    with pytest.raises(ValueError, match="must be a mapping"):
        sanitize_blind_packet({"cases": ["bad-case"]})

    # Non-dict entries in sources/evidence and non-dict entity handled gracefully
    cleaned = sanitize_blind_packet({
        "cases": [{
            "split": "unknown-split",
            "statement": {"subject": None, "predicate": "p", "object": "bad", "scope": "not-list"},
            "sources": ["skip-me", {"id": "s1", "title": "T"}],
            "evidence": ["skip-me", {"id": "e1", "locator": "loc1"}],
        }]
    })
    assert cleaned["cases"][0]["split"] == "test"
    assert len(cleaned["cases"][0]["sources"]) == 1
    assert len(cleaned["cases"][0]["evidence"]) == 1


def test_reference_layer_svg_hygiene() -> None:
    assert SVG_PATH.is_file()
    svg_text = SVG_PATH.read_text(encoding="utf-8")

    # Zero <foreignObject> and zero dates (ignoring standard W3C SVG namespace URI)
    assert "foreignObject" not in svg_text
    svg_without_xmlns = svg_text.replace("http://www.w3.org/2000/svg", "")
    assert not re.search(r"\b20\d{2}\b", svg_without_xmlns)
    assert not re.search(r"\b\d{4}-\d{2}-\d{2}\b", svg_without_xmlns)

    root = ET.fromstring(svg_text)
    assert root.attrib.get("width") == "960"
    view_box = root.attrib.get("viewBox", "")
    assert view_box.startswith("0 0 960 ")

    # Drawn <path> vector arrows and BCG-Green colors present
    paths = [el for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "path"]
    assert len(paths) >= 8
    for token in ("#03522D", "#197A56", "#29BA74", "#D7FDEA"):
        assert token in svg_text

    # Every font-size attribute in the SVG must be >= 13px
    font_sizes: list[float] = []
    for el in root.iter():
        if "font-size" in el.attrib:
            raw_sz = el.attrib["font-size"].replace("px", "").strip()
            font_sizes.append(float(raw_sz))
    assert font_sizes, "Expected explicit font-size attributes in SVG"
    assert min(font_sizes) >= 13.0, f"Found font-size below 13px: {min(font_sizes)}"


def test_three_domain_end_to_end_demo_offline(tmp_path: Path) -> None:
    demo = _load_demo_module()
    work_dir = tmp_path / "work"
    summary_file = tmp_path / "summary.json"
    html_file = tmp_path / "review_app_demo.html"

    rc = demo.main([
        "--work-dir", str(work_dir),
        "--summary-out", str(summary_file),
        "--html-out", str(html_file),
    ])
    assert rc == 0
    summary = json.loads(summary_file.read_text(encoding="utf-8"))
    assert summary["offline_only"] is True
    assert summary["totals"]["domains_verified"] == 3
    assert summary["totals"]["revocations_triggered"] == 1

    # Verify Domain 1: Literature + EvidPort + BEV019 auto-revocation + Clopper-Pearson bound
    lit = summary["domains"][0]
    assert lit["profile_id"] == "literature-claim"
    assert lit["revoked_case_ids"] == ["bioev:lit-kcnq4-hearing"]
    assert "BEV019" in lit["revocation_codes"]
    assert lit["evidport_citations_verified"] >= 2
    assert lit["frozen_revoked_excluded"] == 1
    assert 0.0 < lit["clopper_pearson_95_upper_bound"] < 1.0
    assert lit["frozen_tier_counts"]["human_gold"] == 5
    assert lit["frozen_tier_counts"]["source_verified"] == 2

    # Verify Domain 2 (ClinVar) & Domain 3 (ClinGen Gene-Disease Validity)
    clinvar = summary["domains"][1]
    assert clinvar["profile_id"] == "clinvar-germline"
    assert clinvar["ledger_counts"]["by_use"]["research_summary"]["active"] == 6
    assert clinvar["ledger_counts"]["by_use"]["clinical_reference"]["active"] == 4
    assert clinvar["ledger_counts"]["by_use"]["expert_reference"]["active"] == 2
    assert clinvar["frozen_tier_counts"] == {"human_gold": 18, "source_verified": 12}

    validity = summary["domains"][2]
    assert validity["profile_id"] == "gene-disease-validity"
    assert validity["ledger_counts"]["by_use"]["research_summary"]["active"] == 8
    assert validity["ledger_counts"]["by_use"]["curated_catalog"]["active"] == 7
    assert validity["frozen_tier_counts"] == {"human_gold": 12, "source_verified": 15}

    # Check every generated packet & frozen reference_standard.json on disk
    for sub in ("domain1_literature", "domain2_clinvar_germline", "domain3_gene_disease_validity"):
        packet = json.loads((work_dir / sub / "gold_kit" / "reviewer_packet" / "packet.json").read_text(encoding="utf-8"))
        assert_packet_blinded(packet)
        sealed = json.loads((work_dir / sub / "frozen" / "reference_standard.json").read_text(encoding="utf-8"))
        assert sealed["status"] == "frozen"
        assert all(e["tier"] == "human_gold" for e in sealed["tiers"]["human_gold"])
        assert all(e["tier"] == "source_verified" for e in sealed["tiers"]["source_verified"])

    # Committed demo artifacts match deterministic output
    committed_summary = json.loads((DEMO_DIR / "demo_summary.json").read_text(encoding="utf-8"))
    assert committed_summary == summary
    assert (DEMO_DIR / "review_app_demo.html").read_text(encoding="utf-8") == html_file.read_text(encoding="utf-8")
