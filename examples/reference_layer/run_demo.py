"""Reproducible offline 3-domain demo for the Two-Tier Reference & Gold-Standard Layer.

Runs the real ``bioevidence reference`` and ``bioevidence review`` CLI workflow offline
across three distinct biomedical curation domains:
1. Biomedical Literature Curation (``literature-claim`` profile with pinned JATS quotes,
   ``evidence:cv_<64hex>#p1`` EvidPort block citations, idempotent promotion, and
   incremental ``BEV019`` retraction auto-revocation + Clopper-Pearson audit bound).
2. Clinical Variant Triage (``examples/clinvar_germline/profile.yaml`` over real frozen
   ClinVar germline variant records spanning expert, multi-submitter, single-submitter,
   conflicting, and no-criteria strata).
3. ClinGen Gene-Disease Validity (``community/profiles/gene-disease-validity/profile.yaml``
   over compact YAML drafts separating ``research_summary`` from ``curated_catalog``).
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import importlib.util
import io
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from bioevidence_validator import cli
from bioevidence_validator import review as review_module
from bioevidence_validator.draft import build_record, load_draft
from bioevidence_validator.literature import EUROPE_PMC, _search_url, ground_record
from bioevidence_validator.reference import BLINDED_EXPORT_COLUMNS, assert_packet_blinded

DEMO_DIR = Path(__file__).resolve().parent
REPO_ROOT = DEMO_DIR.parents[1]
RECORDED_T1 = "2026-10-10T09:00:00Z"
RECORDED_T2 = "2026-10-12T09:00:00Z"
FROZEN_AT = "2026-10-15T12:00:00Z"

PAPER_SYNG1 = b"""<?xml version="1.0" encoding="UTF-8"?>
<article><front><article-meta><title-group>
<article-title>Biallelic loss-of-function variants in SYNG1 cause early-onset rod-cone retinal dystrophy</article-title>
</title-group><permissions><license license-type="open-access" xlink:href="https://creativecommons.org/licenses/by/4.0/" xmlns:xlink="http://www.w3.org/1999/xlink">
<license-p>Creative Commons Attribution 4.0</license-p></license></permissions></article-meta></front>
<body><sec><title>Results</title>
<p id="p1">Biallelic loss-of-function variants in SYNG1 caused early-onset rod-cone retinal dystrophy across five unrelated families.</p>
<p id="p2">Heterozygous carriers exhibited normal electroretinogram amplitudes throughout longitudinal follow-up.</p>
</sec></body></article>"""

PAPER_KCNQ4 = b"""<?xml version="1.0" encoding="UTF-8"?>
<article><front><article-meta><title-group>
<article-title>Dominant missense substitutions in KCNQ4 impair outer hair cell potassium currents</article-title>
</title-group><permissions><license license-type="open-access" xlink:href="https://creativecommons.org/licenses/by/4.0/" xmlns:xlink="http://www.w3.org/1999/xlink">
<license-p>Creative Commons Attribution 4.0</license-p></license></permissions></article-meta></front>
<body><sec><title>Results</title>
<p id="p1">Dominant missense substitutions in KCNQ4 impaired outer hair cell potassium currents and caused progressive sensorineural hearing loss.</p>
</sec></body></article>"""

PAPER_ABCA4 = b"""<?xml version="1.0" encoding="UTF-8"?>
<article><front><article-meta><title-group>
<article-title>Compound heterozygous ABCA4 variants in Stargardt macular dystrophy pedigrees</article-title>
</title-group><permissions><license license-type="open-access" xlink:href="https://creativecommons.org/licenses/by/4.0/" xmlns:xlink="http://www.w3.org/1999/xlink">
<license-p>Creative Commons Attribution 4.0</license-p></license></permissions></article-meta></front>
<body><sec><title>Results</title>
<p id="p1">Compound heterozygous ABCA4 variants segregated with Stargardt macular dystrophy in three pedigrees without anterior corneal abnormalities.</p>
<p id="p2">No pathogenic enrichment of ABCA4 variants was detected in isolated corneal dystrophy cases compared with matched controls.</p>
</sec></body></article>"""


def _epmc_hit(pmid: str, pmcid: str, title: str, *, retracted: bool = False) -> bytes:
    pub_types = ["research-article", "Retracted Publication"] if retracted else ["research-article"]
    corrections = [{"type": "Retraction in"}] if retracted else []
    payload = {
        "resultList": {
            "result": [{
                "pmid": pmid,
                "pmcid": pmcid,
                "doi": f"10.9999/bioev.demo.{pmid}",
                "title": title,
                "isOpenAccess": "Y",
                "license": "cc by",
                "pubTypeList": {"pubType": pub_types},
                "commentCorrectionList": {"commentCorrection": corrections},
            }]
        }
    }
    return json.dumps(payload).encode("utf-8")


def _run_cli_with_code(argv: list[str], *, allowed_codes: set[int]) -> tuple[int, str]:
    buf = io.StringIO()
    err = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            code = cli.main(argv)
    except SystemExit as exc:
        raise RuntimeError(f"CLI {argv} exited with {exc.code}: {err.getvalue().strip()}") from exc
    if code not in allowed_codes:
        raise RuntimeError(f"CLI {argv} exited with {code}: {err.getvalue().strip() or buf.getvalue().strip()}")
    return code, buf.getvalue()


def _run_cli(argv: list[str]) -> str:
    _, out = _run_cli_with_code(argv, allowed_codes={0})
    return out


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)
    path.write_text(payload, encoding="utf-8", newline="\n")


def _simulate_two_blinded_reviewers_and_adjudicate(
    kit_dir: Path,
    *,
    reviewer_a: str,
    reviewer_b: str,
    adjudicator: str,
) -> tuple[Path, Path]:
    """Simulate two independent reviewers filling blinded CSVs using ONLY packet.json, then adjudicate."""
    packet = json.loads((kit_dir / "reviewer_packet" / "packet.json").read_text(encoding="utf-8"))
    assert_packet_blinded(packet)
    key_path = kit_dir / "maintainer" / "key.json"
    annotations_out = kit_dir / "maintainer" / "annotations.csv"
    adjudications_out = kit_dir / "maintainer" / "adjudications.csv"

    rows_a: list[dict[str, str]] = []
    rows_b: list[dict[str, str]] = []

    for idx, case in enumerate(packet["cases"]):
        code = case["case_code"]
        evidence_items = case["evidence"]
        has_contradiction = any(ev.get("direction") == "contradicts" for ev in evidence_items)
        has_quotes = any(bool((ev.get("extracted_text") or "").strip()) for ev in evidence_items)
        ev_types = {ev.get("evidence_type") for ev in evidence_items}
        refs_json = json.dumps([ev["id"] for ev in evidence_items[:2]] or [case["sources"][0]["id"]])

        base_map = "incorrect" if has_contradiction else "correct"
        for use in case["requested_uses"]:
            if has_contradiction:
                adm_a = "rejected"
            elif use in {"knowledge_base", "curated_catalog"}:
                adm_a = "admitted" if (has_quotes or "evidence_assessment" in ev_types) else "review_required"
            elif use == "expert_reference":
                adm_a = "admitted" if "expert_review" in ev_types else "rejected"
            elif use == "clinical_reference":
                adm_a = "admitted" if "multi_submitter_or_expert_review" in ev_types else "rejected"
            else:
                adm_a = "admitted" if ev_types - {"classification_without_criteria", "record_without_classification"} else "rejected"

            # Introduce one realistic reviewer disagreement on the first case's first use to exercise adjudication.
            adm_b = ("review_required" if adm_a == "admitted" else "admitted") if idx == 0 and rows_b == [] else adm_a

            rows_a.append({
                "case_code": code,
                "requested_use": use,
                "mapping_label": base_map,
                "mapping_rationale": f"Independent review of {code} statement and scope.",
                "admission_label": adm_a,
                "admission_rationale": f"Evaluated {code} evidence items against {use} rubric contract.",
                "evidence_refs_json": refs_json,
                "minutes_spent": "1.75",
                "reviewer_id": reviewer_a,
                "reviewer_qualification": "PhD Biomedical Biocuration",
                "annotated_at": "2026-10-14T10:00:00Z",
            })
            rows_b.append({
                "case_code": code,
                "requested_use": use,
                "mapping_label": base_map,
                "mapping_rationale": f"Second independent blind check of {code}.",
                "admission_label": adm_b,
                "admission_rationale": f"Second reviewer assessment for {use} under blinded protocol.",
                "evidence_refs_json": refs_json,
                "minutes_spent": "2.10",
                "reviewer_id": reviewer_b,
                "reviewer_qualification": "MD/PhD Molecular Genetics",
                "annotated_at": "2026-10-14T11:30:00Z",
            })

    csv_a = kit_dir / "reviewer_a_blinded.csv"
    csv_b = kit_dir / "reviewer_b_blinded.csv"
    review_module.write_csv(csv_a, rows_a, BLINDED_EXPORT_COLUMNS)
    review_module.write_csv(csv_b, rows_b, BLINDED_EXPORT_COLUMNS)

    _run_cli(["reference", "import-annotations", str(csv_a), "--key", str(key_path), "--output", str(annotations_out)])
    _run_cli(["reference", "import-annotations", str(csv_b), "--key", str(key_path), "--output", str(annotations_out)])
    _run_cli(["review", "check", str(annotations_out)])
    _run_cli(["review", "adjudication-sheet", str(annotations_out), "--output", str(adjudications_out)])

    loaded_anns = review_module.load_annotations(annotations_out)
    blank_adj, incomplete = review_module.adjudication_sheet(loaded_anns, min_reviewers=2)
    if incomplete:
        raise RuntimeError(f"Unexpected incomplete units: {incomplete}")

    filled_adj: list[dict[str, str]] = []
    anns_by_unit: dict[tuple[str, str], list[dict[str, str]]] = {}
    for ann in loaded_anns:
        anns_by_unit.setdefault((ann["case_id"], ann["requested_use"]), []).append(ann)

    for row in blank_adj:
        unit = (row["case_id"], row["requested_use"])
        first_rev = anns_by_unit[unit][0]
        filled_adj.append({
            **row,
            "mapping_label": first_rev["mapping_label"],
            "admission_label": first_rev["admission_label"],
            "adjudicator_id": adjudicator,
            "adjudicated_at": "2026-10-14T16:00:00Z",
            "mapping_rationale": "Confirmed primary scope and entity mapping against cited source.",
            "admission_rationale": "Resolved reviewer split using declared per-use evidence requirements.",
            "evidence_refs_json": first_rev["evidence_refs_json"],
        })
    review_module.write_csv(adjudications_out, filled_adj, review_module.ADJUDICATION_COLUMNS)
    _run_cli(["review", "check", str(annotations_out), "--adjudications", str(adjudications_out)])
    return annotations_out, adjudications_out


def _run_domain_1_literature(work_dir: Path) -> tuple[dict[str, Any], Path]:
    domain_dir = work_dir / "domain1_literature"
    snap_v1 = domain_dir / "snapshots_v1"
    snap_v2 = domain_dir / "snapshots_v2"

    title_1 = "Biallelic loss-of-function variants in SYNG1 cause early-onset rod-cone retinal dystrophy"
    title_2 = "Dominant missense substitutions in KCNQ4 impair outer hair cell potassium currents"
    title_3 = "Compound heterozygous ABCA4 variants in Stargardt macular dystrophy pedigrees"

    responses_v1 = {
        _search_url("pmid:1001"): _epmc_hit("1001", "PMC1001", title_1, retracted=False),
        f"{EUROPE_PMC}/PMC1001/fullTextXML": PAPER_SYNG1,
        _search_url("pmid:1002"): _epmc_hit("1002", "PMC1002", title_2, retracted=False),
        f"{EUROPE_PMC}/PMC1002/fullTextXML": PAPER_KCNQ4,
        _search_url("pmid:1003"): _epmc_hit("1003", "PMC1003", title_3, retracted=False),
        f"{EUROPE_PMC}/PMC1003/fullTextXML": PAPER_ABCA4,
    }
    responses_v2 = {
        **responses_v1,
        _search_url("pmid:1002"): _epmc_hit("1002", "PMC1002", title_2, retracted=True),
    }

    def make_lit_record(
        rec_id: str,
        subj_id: str,
        subj_label: str,
        predicate: str,
        obj_id: str,
        obj_label: str,
        pmid: str,
        title: str,
        paper_bytes: bytes,
        quote: str,
        uses: list[str],
        *,
        method: str = "manual_curation",
        contradicting_quote: str | None = None,
    ) -> dict[str, Any]:
        cv_hash = hashlib.sha256(paper_bytes).hexdigest()
        ev_items = [{
            "id": f"{rec_id}:ev1",
            "source_artifact_id": f"{rec_id}:src1",
            "locator": f"evidence:cv_{cv_hash}#p1",
            "extracted_text": quote,
            "evidence_type": "publication_result",
            "extraction_method": method,
            "scope": ["NCBITaxon:9606"],
        }]
        ev_lines = [{
            "id": f"{rec_id}:line-sup",
            "direction": "supports",
            "evidence_item_ids": [f"{rec_id}:ev1"],
            "rationale": "Primary experimental result paragraph.",
        }]
        if contradicting_quote:
            ev_items.append({
                "id": f"{rec_id}:ev2",
                "source_artifact_id": f"{rec_id}:src1",
                "locator": f"evidence:cv_{cv_hash}#p2",
                "extracted_text": contradicting_quote,
                "evidence_type": "publication_result",
                "extraction_method": method,
                "scope": ["NCBITaxon:9606"],
            })
            ev_lines.append({
                "id": f"{rec_id}:line-con",
                "direction": "contradicts",
                "evidence_item_ids": [f"{rec_id}:ev2"],
                "rationale": "Negative control cohort finding.",
            })
        raw = {
            "record_id": rec_id,
            "profile_id": "literature-claim",
            "statement": {
                "id": f"{rec_id}:stmt",
                "subject": {"id": subj_id, "label": subj_label, "entity_type": "gene"},
                "predicate": predicate,
                "object": {"id": obj_id, "label": obj_label, "entity_type": "disease"},
                "scope": ["NCBITaxon:9606"],
                "evidence_lines": ev_lines,
                "statement_status": "proposed",
            },
            "source_artifacts": [{
                "id": f"{rec_id}:src1",
                "title": title,
                "source_type": "publication",
                "uri": f"pmid:{pmid}",
                "version": "epmc-jats-v1",
                "retrieved_at": RECORDED_T1,
                "sha256": "0" * 64,
                "observed_sha256": "0" * 64,
            }],
            "evidence_items": ev_items,
            "adjudications": [],
            "requested_uses": uses,
        }
        grounded, _ = ground_record(raw, snap_v1, lambda u: responses_v1[u], now=RECORDED_T1)
        # Also populate snap_v2 (with pmid:1002 retracted in its refreshed catalog).
        ground_record(raw, snap_v2, lambda u: responses_v2[u], now=RECORDED_T2, refresh=(pmid == "1002"))
        return grounded

    r_syng1 = make_lit_record(
        "bioev:lit-syng1-retinal", "HGNC:SYNG1", "SYNG1", "associated_with",
        "MONDO:0019118", "Retinal dystrophy", "1001", title_1, PAPER_SYNG1,
        "Biallelic loss-of-function variants in SYNG1 caused early-onset rod-cone retinal dystrophy across five unrelated families.",
        ["research_summary", "knowledge_base"],
    )
    r_syng1_llm = make_lit_record(
        "bioev:lit-syng1-llm-draft", "HGNC:SYNG1", "SYNG1", "contributes_to",
        "MONDO:0019118", "Retinal dystrophy", "1001", title_1, PAPER_SYNG1,
        "Biallelic loss-of-function variants in SYNG1 caused early-onset rod-cone retinal dystrophy across five unrelated families.",
        ["research_summary"],
        method="llm_extraction",
    )
    r_kcnq4 = make_lit_record(
        "bioev:lit-kcnq4-hearing", "HGNC:KCNQ4", "KCNQ4", "associated_with",
        "MONDO:0005366", "Sensorineural hearing loss", "1002", title_2, PAPER_KCNQ4,
        "Dominant missense substitutions in KCNQ4 impaired outer hair cell potassium currents and caused progressive sensorineural hearing loss.",
        ["research_summary"],
    )
    r_abca4_ok = make_lit_record(
        "bioev:lit-abca4-stargardt", "HGNC:ABCA4", "ABCA4", "associated_with",
        "MONDO:0019353", "Stargardt macular dystrophy", "1003", title_3, PAPER_ABCA4,
        "Compound heterozygous ABCA4 variants segregated with Stargardt macular dystrophy in three pedigrees without anterior corneal abnormalities.",
        ["research_summary"],
    )
    r_abca4_conflict = make_lit_record(
        "bioev:lit-abca4-corneal-conflict", "HGNC:ABCA4", "ABCA4", "associated_with",
        "MONDO:0004995", "Corneal dystrophy", "1003", title_3, PAPER_ABCA4,
        "Compound heterozygous ABCA4 variants segregated with Stargardt macular dystrophy in three pedigrees without anterior corneal abnormalities.",
        ["research_summary"],
        contradicting_quote="No pathogenic enrichment of ABCA4 variants was detected in isolated corneal dystrophy cases compared with matched controls.",
    )

    batch1_path = domain_dir / "inputs" / "batch1.jsonl"
    batch2_path = domain_dir / "inputs" / "batch2.jsonl"
    all_candidates_path = domain_dir / "inputs" / "all_candidates.jsonl"
    _write_jsonl(batch1_path, [r_syng1, r_syng1_llm, r_kcnq4])
    _write_jsonl(batch2_path, [r_abca4_ok, r_abca4_conflict])
    _write_jsonl(all_candidates_path, [r_syng1, r_syng1_llm, r_kcnq4, r_abca4_ok, r_abca4_conflict])

    ledger_dir = domain_dir / "ledger"
    # Step 1: Initial build (2 active source_verified: syng1 + kcnq4; 2 queued: syng1 knowledge_base + syng1_llm)
    _run_cli([
        "reference", "build", str(batch1_path),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_v1),
        "--recorded-at", RECORDED_T1,
        "--output-dir", str(ledger_dir),
    ])
    initial_manifest = json.loads((ledger_dir / "ledger_manifest.json").read_text(encoding="utf-8"))

    # Step 2: Idempotent re-promote of batch1 -> zero duplicate entries
    _run_cli([
        "reference", "promote", str(batch1_path),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_v1),
        "--recorded-at", RECORDED_T1,
        "--output-dir", str(ledger_dir),
    ])
    idempotent_manifest = json.loads((ledger_dir / "ledger_manifest.json").read_text(encoding="utf-8"))
    assert idempotent_manifest["counts"] == initial_manifest["counts"]

    # Step 3: Incremental promote of batch2 against refreshed snapshots (pmid:1002 now retracted -> BEV019 revokes kcnq4!)
    _run_cli([
        "reference", "promote", str(batch2_path),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_v2),
        "--recorded-at", RECORDED_T2,
        "--output-dir", str(ledger_dir),
    ])
    promoted_manifest = json.loads((ledger_dir / "ledger_manifest.json").read_text(encoding="utf-8"))
    ledger_rows = _read_jsonl(ledger_dir / "reference_standard.jsonl")
    revoked_entries = [e for e in ledger_rows if e["status"] == "revoked"]
    assert len(revoked_entries) == 1 and "BEV019" in revoked_entries[0]["revocation_codes"]

    # Step 4: Blinded gold packet + interactive HTML + 2-reviewer unblinding + adjudication
    gold_dir = domain_dir / "gold_kit"
    _run_cli([
        "reference", "init-gold", str(all_candidates_path),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_v1),
        "--project-name", "Literature & EvidPort Reference Demo",
        "--review-size", "5",
        "--calibration-size", "2",
        "--control-ratio", "0.4",
        "--seed", "20261001",
        "--output-dir", str(gold_dir),
    ])
    anns_path, adjs_path = _simulate_two_blinded_reviewers_and_adjudicate(
        gold_dir, reviewer_a="rev_lit_01", reviewer_b="rev_lit_02", adjudicator="adj_lit_lead"
    )

    # Step 5: Seeded audit sample on research_summary + Clopper-Pearson two-tier freeze
    audit_dir = domain_dir / "audit"
    _run_cli([
        "review", "audit-sample",
        "--predictions", str(gold_dir / "maintainer" / "predictions.csv"),
        "--method", "validator",
        "--use", "research_summary",
        "--profile-id", "literature-claim",
        "--size", "2",
        "--controls", "1",
        "--seed", "20261002",
        "--output-dir", str(audit_dir),
    ])
    audit_sheet_path = audit_dir / "audit_sheet.csv"
    audit_rows = review_module._read_csv(
        audit_sheet_path, review_module.ANNOTATION_COLUMNS, review_module.OPTIONAL_ANNOTATION_COLUMNS
    )
    filled_audit = [
        {
            **row,
            "annotation_id": f"audit:{row['case_id']}:{row['requested_use']}",
            "reviewer_id": "auditor_lit_01",
            "reviewer_qualification": "PhD Biocuration Auditor",
            "annotated_at": "2026-10-14T18:00:00Z",
            "mapping_label": "correct",
            "mapping_rationale": "Audited primary JATS quote and EvidPort block locator.",
            "admission_label": "admitted" if row["case_id"] in {"bioev:lit-syng1-retinal", "bioev:lit-kcnq4-hearing", "bioev:lit-abca4-stargardt"} else "review_required",
            "admission_rationale": "Confirmed admission route against literature-claim contract.",
            "evidence_refs_json": json.dumps([f"{row['case_id']}:ev1"]),
            "minutes_spent": "1.50",
        }
        for row in audit_rows
    ]
    audit_filled_path = audit_dir / "audit_annotations.csv"
    review_module.write_csv(
        audit_filled_path, filled_audit, review_module.ANNOTATION_COLUMNS + review_module.OPTIONAL_ANNOTATION_COLUMNS
    )

    frozen_dir = domain_dir / "frozen"
    _run_cli([
        "reference", "freeze",
        "--ledger", str(ledger_dir),
        "--annotations", str(anns_path),
        "--adjudications", str(adjs_path),
        "--draft-manifest", str(gold_dir / "maintainer" / "manifest.draft.json"),
        "--key", str(gold_dir / "maintainer" / "key.json"),
        "--audit-manifest", str(audit_dir / "audit_manifest.json"),
        "--audit-annotations", str(audit_filled_path),
        "--dataset-id", "demo-literature-claim-ref",
        "--version", "1.0.0",
        "--frozen-at", FROZEN_AT,
        "--output-dir", str(frozen_dir),
    ])
    frozen_manifest = json.loads((frozen_dir / "manifest.json").read_text(encoding="utf-8"))
    active_evidport = sorted({
        cit
        for e in ledger_rows
        if e["status"] == "active"
        for cit in e.get("evidport_citations", [])
    })

    summary = {
        "domain": "Biomedical Literature Curation",
        "profile_id": "literature-claim",
        "initial_ledger_counts": initial_manifest["counts"],
        "post_retraction_ledger_counts": promoted_manifest["counts"],
        "revoked_case_ids": [e["case_id"] for e in revoked_entries],
        "revocation_codes": revoked_entries[0]["revocation_codes"],
        "evidport_citations_verified": len(active_evidport),
        "blinded_packet_cases": len(json.loads((gold_dir / "reviewer_packet" / "packet.json").read_text(encoding="utf-8"))["cases"]),
        "frozen_tier_counts": frozen_manifest["tier_counts"],
        "frozen_revoked_excluded": frozen_manifest["source_verified_revoked_excluded"],
        "clopper_pearson_95_upper_bound": frozen_manifest["source_verified_audit"]["admitted_error_upper_bound"],
        "manifest_sha256": frozen_manifest["manifest_sha256"],
    }
    return summary, gold_dir / "reviewer_packet" / "review_app.html"


def _run_domain_2_clinvar(work_dir: Path) -> dict[str, Any]:
    domain_dir = work_dir / "domain2_clinvar_germline"
    clinvar_dir = REPO_ROOT / "examples" / "clinvar_germline"
    profile_yaml = clinvar_dir / "profile.yaml"

    spec = importlib.util.spec_from_file_location("demo_clinvar_pipe", clinvar_dir / "pipeline.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load examples/clinvar_germline/pipeline.py")
    cv_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cv_mod)
    sample = cv_mod.ClinVarSample(clinvar_dir)

    wanted_quotas = {
        "expert_panel": 2,
        "multiple_submitters": 2,
        "single_submitter": 2,
        "conflicting": 1,
        "no_criteria": 1,
    }
    picked_records: list[dict[str, Any]] = []
    seen_genes: set[str] = set()
    counts_by_stratum: dict[str, int] = {k: 0 for k in wanted_quotas}
    for case in sample.cases:
        st = case["stratum"]
        if st in wanted_quotas and counts_by_stratum[st] < wanted_quotas[st] and case["gene"] not in seen_genes:
            picked_records.append(sample.record(case))
            seen_genes.add(case["gene"])
            counts_by_stratum[st] += 1
        if sum(counts_by_stratum.values()) == sum(wanted_quotas.values()):
            break

    snap_dir = domain_dir / "snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    raw_projection = gzip.decompress((clinvar_dir / sample.manifest["projection_file"]).read_bytes())
    (snap_dir / f"{sample.observed_sha256}.jsonl").write_bytes(raw_projection)

    inputs_path = domain_dir / "inputs" / "clinvar_candidates.jsonl"
    _write_jsonl(inputs_path, picked_records)

    ledger_dir = domain_dir / "ledger"
    _run_cli([
        "reference", "build", str(inputs_path),
        "--profile", str(profile_yaml),
        "--snapshot-dir", str(snap_dir),
        "--recorded-at", RECORDED_T1,
        "--output-dir", str(ledger_dir),
    ])
    ledger_manifest = json.loads((ledger_dir / "ledger_manifest.json").read_text(encoding="utf-8"))

    gold_dir = domain_dir / "gold_kit"
    _run_cli([
        "reference", "init-gold", str(inputs_path),
        "--profile", str(profile_yaml),
        "--snapshot-dir", str(snap_dir),
        "--project-name", "ClinVar Germline Triage Reference",
        "--review-size", "6",
        "--calibration-size", "2",
        "--control-ratio", "0.33",
        "--seed", "20261003",
        "--output-dir", str(gold_dir),
    ])
    anns_path, adjs_path = _simulate_two_blinded_reviewers_and_adjudicate(
        gold_dir, reviewer_a="rev_cv_01", reviewer_b="rev_cv_02", adjudicator="adj_cv_lead"
    )

    frozen_dir = domain_dir / "frozen"
    _run_cli([
        "reference", "freeze",
        "--ledger", str(ledger_dir),
        "--annotations", str(anns_path),
        "--adjudications", str(adjs_path),
        "--draft-manifest", str(gold_dir / "maintainer" / "manifest.draft.json"),
        "--key", str(gold_dir / "maintainer" / "key.json"),
        "--dataset-id", "demo-clinvar-germline-ref",
        "--version", "1.0.0",
        "--frozen-at", FROZEN_AT,
        "--output-dir", str(frozen_dir),
    ])
    frozen_manifest = json.loads((frozen_dir / "manifest.json").read_text(encoding="utf-8"))
    return {
        "domain": "Clinical Variant Triage",
        "profile_id": "clinvar-germline",
        "candidate_records": len(picked_records),
        "ledger_counts": ledger_manifest["counts"],
        "blinded_packet_cases": len(json.loads((gold_dir / "reviewer_packet" / "packet.json").read_text(encoding="utf-8"))["cases"]),
        "frozen_tier_counts": frozen_manifest["tier_counts"],
        "manifest_sha256": frozen_manifest["manifest_sha256"],
    }


def _run_domain_3_clingen_validity(work_dir: Path) -> dict[str, Any]:
    domain_dir = work_dir / "domain3_gene_disease_validity"
    validity_dir = REPO_ROOT / "community" / "profiles" / "gene-disease-validity"
    profile_yaml = validity_dir / "profile.yaml"
    cases_dir = validity_dir / "cases"

    reg_bytes = (cases_dir / "synthetic_curations.txt").read_bytes()
    reg_sha = hashlib.sha256(reg_bytes).hexdigest()
    snap_dir = domain_dir / "snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    (snap_dir / f"{reg_sha}.txt").write_bytes(reg_bytes)

    ledger_dir = domain_dir / "ledger"
    _run_cli([
        "reference", "build", str(cases_dir),
        "--profile", str(profile_yaml),
        "--snapshot-dir", str(snap_dir),
        "--recorded-at", RECORDED_T1,
        "--output-dir", str(ledger_dir),
    ])
    ledger_manifest = json.loads((ledger_dir / "ledger_manifest.json").read_text(encoding="utf-8"))

    gold_dir = domain_dir / "gold_kit"
    _run_cli([
        "reference", "init-gold", str(cases_dir),
        "--profile", str(profile_yaml),
        "--snapshot-dir", str(snap_dir),
        "--project-name", "ClinGen Gene-Disease Validity Reference",
        "--review-size", "6",
        "--calibration-size", "2",
        "--control-ratio", "0.5",
        "--seed", "20261004",
        "--output-dir", str(gold_dir),
    ])
    anns_path, adjs_path = _simulate_two_blinded_reviewers_and_adjudicate(
        gold_dir, reviewer_a="rev_gdv_01", reviewer_b="rev_gdv_02", adjudicator="adj_gdv_lead"
    )

    frozen_dir = domain_dir / "frozen"
    _run_cli([
        "reference", "freeze",
        "--ledger", str(ledger_dir),
        "--annotations", str(anns_path),
        "--adjudications", str(adjs_path),
        "--draft-manifest", str(gold_dir / "maintainer" / "manifest.draft.json"),
        "--key", str(gold_dir / "maintainer" / "key.json"),
        "--dataset-id", "demo-gene-disease-validity-ref",
        "--version", "1.0.0",
        "--frozen-at", FROZEN_AT,
        "--output-dir", str(frozen_dir),
    ])
    frozen_manifest = json.loads((frozen_dir / "manifest.json").read_text(encoding="utf-8"))
    return {
        "domain": "ClinGen Gene-Disease Validity",
        "profile_id": "gene-disease-validity",
        "ledger_counts": ledger_manifest["counts"],
        "blinded_packet_cases": len(json.loads((gold_dir / "reviewer_packet" / "packet.json").read_text(encoding="utf-8"))["cases"]),
        "frozen_tier_counts": frozen_manifest["tier_counts"],
        "manifest_sha256": frozen_manifest["manifest_sha256"],
    }


def _run_backloop_flywheel(work_dir: Path) -> dict[str, Any]:
    """Demonstrate the Round-2 closed Gold-Standard Back-Loop and calibration guard."""
    flywheel_dir = work_dir / "backloop_flywheel"
    flywheel_dir.mkdir(parents=True, exist_ok=True)

    d1_dir = work_dir / "domain1_literature"
    d1_snap_v1 = d1_dir / "snapshots_v1"
    d1_frozen = d1_dir / "frozen"
    d1_candidates = _read_jsonl(d1_dir / "inputs" / "all_candidates.jsonl")
    by_id = {r["record_id"]: r for r in d1_candidates}

    d3_dir = work_dir / "domain3_gene_disease_validity"
    d3_snap = d3_dir / "snapshots"
    d3_frozen = d3_dir / "frozen"
    d3_profile = REPO_ROOT / "community" / "profiles" / "gene-disease-validity" / "profile.yaml"
    d3_definitive_draft = REPO_ROOT / "community" / "profiles" / "gene-disease-validity" / "cases" / "definitive.yaml"

    # 1. Repeat subtle hallucination: drops contradicting paragraph #p2 from ABCA4 corneal claim,
    #    keeping only verbatim paragraph #p1 ("...without anterior corneal abnormalities.").
    abca4_orig = by_id["bioev:lit-abca4-corneal-conflict"]
    subtle_repeat = {
        **abca4_orig,
        "record_id": "bioev:lit-round2-abca4-corneal-repeat",
        "statement": {
            **abca4_orig["statement"],
            "evidence_lines": [abca4_orig["statement"]["evidence_lines"][0]],
        },
        "evidence_items": [abca4_orig["evidence_items"][0]],
    }
    subtle_path = flywheel_dir / "round2_subtle_repeat.json"
    subtle_path.write_text(json.dumps(subtle_repeat, indent=2) + "\n", encoding="utf-8")

    code_base_1, out_base_1 = _run_cli_with_code(
        ["validate", str(subtle_path), "--profile", "literature-claim", "--snapshot-dir", str(d1_snap_v1)],
        allowed_codes={0},
    )
    rep_base_1 = json.loads(out_base_1)
    assert code_base_1 == 0 and rep_base_1["overall_status"] == "admitted"

    code_bl_1, out_bl_1 = _run_cli_with_code(
        [
            "validate", str(subtle_path),
            "--profile", "literature-claim",
            "--snapshot-dir", str(d1_snap_v1),
            "--reference-standard", str(d1_frozen),
            "--reference-standard", str(d3_frozen),
        ],
        allowed_codes={2},
    )
    rep_bl_1 = json.loads(out_bl_1)
    assert code_bl_1 == 2 and rep_bl_1["overall_status"] == "review_required"
    assert "BEV025" in {f["rule_id"] for f in rep_bl_1["findings"]}

    # 2. Polarity contradiction: flips SYN:SYNLD1 gene-disease validity from `definitive` to `refuted`.
    definitive_rec = build_record(load_draft(d3_definitive_draft), base_dir=d3_definitive_draft.parent)
    polarity_flip = {
        **definitive_rec,
        "record_id": "SYN:round2-validity-polarity-flip",
        "statement": {
            **definitive_rec["statement"],
            "predicate": "refuted",
        },
        "adjudications": [],
        "requested_uses": ["research_summary"],
    }
    polarity_path = flywheel_dir / "round2_polarity_flip.json"
    polarity_path.write_text(json.dumps(polarity_flip, indent=2) + "\n", encoding="utf-8")

    code_base_2, out_base_2 = _run_cli_with_code(
        ["validate", str(polarity_path), "--profile", str(d3_profile), "--snapshot-dir", str(d3_snap)],
        allowed_codes={0},
    )
    rep_base_2 = json.loads(out_base_2)
    assert code_base_2 == 0 and rep_base_2["overall_status"] == "admitted"

    code_bl_2, out_bl_2 = _run_cli_with_code(
        [
            "validate", str(polarity_path),
            "--profile", str(d3_profile),
            "--snapshot-dir", str(d3_snap),
            "--reference-standard", str(d1_frozen),
            "--reference-standard", str(d3_frozen),
        ],
        allowed_codes={2},
    )
    rep_bl_2 = json.loads(out_bl_2)
    assert code_bl_2 == 2 and rep_bl_2["overall_status"] == "review_required"
    assert "BEV025" in {f["rule_id"] for f in rep_bl_2["findings"]}

    # 3. Revoked source memory: new KCNQ4 follow-up record citing retracted pmid:1002 against unrefreshed snap_v1.
    kcnq4_orig = by_id["bioev:lit-kcnq4-hearing"]
    revoked_cite = {
        **kcnq4_orig,
        "record_id": "bioev:lit-round2-kcnq4-followup",
        "statement": {
            **kcnq4_orig["statement"],
            "predicate": "contributes_to",
        },
    }
    revoked_path = flywheel_dir / "round2_revoked_source.json"
    revoked_path.write_text(json.dumps(revoked_cite, indent=2) + "\n", encoding="utf-8")

    code_base_3, out_base_3 = _run_cli_with_code(
        ["validate", str(revoked_path), "--profile", "literature-claim", "--snapshot-dir", str(d1_snap_v1)],
        allowed_codes={0},
    )
    rep_base_3 = json.loads(out_base_3)
    assert code_base_3 == 0 and rep_base_3["overall_status"] == "admitted"

    code_bl_3, out_bl_3 = _run_cli_with_code(
        [
            "validate", str(revoked_path),
            "--profile", "literature-claim",
            "--snapshot-dir", str(d1_snap_v1),
            "--reference-standard", str(d1_frozen),
        ],
        allowed_codes={1},
    )
    rep_bl_3 = json.loads(out_bl_3)
    assert code_bl_3 == 1 and rep_bl_3["overall_status"] == "rejected"
    assert "BEV019" in {f["rule_id"] for f in rep_bl_3["findings"]}

    # 4. Closed-loop calibration & regression benchmark export (`bioevidence reference calibrate`):
    #    Evaluate candidate batch where the ABCA4 corneal case lacks its explicit contradicting line
    #    before vs. after enabling `--reference-standard`.
    subtle_same_case = {**subtle_repeat, "record_id": "bioev:lit-abca4-corneal-conflict"}
    cal_candidates = [
        subtle_same_case if r["record_id"] == "bioev:lit-abca4-corneal-conflict" else r
        for r in d1_candidates
    ]
    cal_records_path = flywheel_dir / "round2_calibration_candidates.jsonl"
    _write_jsonl(cal_records_path, cal_candidates)

    cal_before_dir = flywheel_dir / "calibration_before_backloop"
    _run_cli([
        "reference", "calibrate", str(d1_frozen),
        "--records", str(cal_records_path),
        "--profile", "literature-claim",
        "--snapshot-dir", str(d1_snap_v1),
        "--calibrated-at", FROZEN_AT,
        "--output-dir", str(cal_before_dir),
    ])
    cal_before = json.loads((cal_before_dir / "calibration_report.json").read_text(encoding="utf-8"))
    reg_before = _read_jsonl(cal_before_dir / "regression_cases.jsonl")
    assert (cal_before_dir / "calibration_report.md").is_file()
    assert cal_before["overall"]["fp"] == 1
    assert len(reg_before) == 1

    cal_after_dir = flywheel_dir / "calibration_after_backloop"
    _run_cli([
        "reference", "calibrate", str(d1_frozen),
        "--records", str(cal_records_path),
        "--profile", "literature-claim",
        "--snapshot-dir", str(d1_snap_v1),
        "--reference-standard", str(d1_frozen),
        "--calibrated-at", FROZEN_AT,
        "--output-dir", str(cal_after_dir),
    ])
    cal_after = json.loads((cal_after_dir / "calibration_report.json").read_text(encoding="utf-8"))
    assert cal_after["overall"]["fp"] == 0
    assert cal_after["overall"]["false_admit_rate"] == 0.0

    return {
        "round2_probes": {
            "subtle_hallucination_repeat": {
                "without_reference_standard": rep_base_1["overall_status"],
                "with_reference_standard": rep_bl_1["overall_status"],
                "triggered_rules": sorted({f["rule_id"] for f in rep_bl_1["findings"]}),
            },
            "polarity_contradiction": {
                "without_reference_standard": rep_base_2["overall_status"],
                "with_reference_standard": rep_bl_2["overall_status"],
                "triggered_rules": sorted({f["rule_id"] for f in rep_bl_2["findings"]}),
            },
            "revoked_source_memory": {
                "without_reference_standard": rep_base_3["overall_status"],
                "with_reference_standard": rep_bl_3["overall_status"],
                "triggered_rules": sorted({f["rule_id"] for f in rep_bl_3["findings"]}),
            },
        },
        "calibration_before_backloop": {
            "overall": cal_before["overall"],
            "recommendation_targets": [r["target"] for r in cal_before["recommendations"]],
            "regression_cases_count": cal_before["regression_cases_count"],
        },
        "calibration_after_backloop": {
            "overall": cal_after["overall"],
            "recommendation_targets": [r["target"] for r in cal_after["recommendations"]],
            "regression_cases_count": cal_after["regression_cases_count"],
        },
    }


def run_all_demos(
    *,
    work_dir: Path | None = None,
    summary_out: Path | None = DEMO_DIR / "demo_summary.json",
    html_out: Path | None = DEMO_DIR / "review_app_demo.html",
) -> dict[str, Any]:
    """Execute all three domain pipelines offline and optionally write repo demo artifacts."""
    temp_ctx = tempfile.TemporaryDirectory(prefix="bioev_ref_demo_") if work_dir is None else None
    try:
        effective_work = Path(temp_ctx.name) if temp_ctx is not None else Path(work_dir)  # type: ignore[arg-type]
        effective_work.mkdir(parents=True, exist_ok=True)

        lit_summary, lit_html_path = _run_domain_1_literature(effective_work)
        clinvar_summary = _run_domain_2_clinvar(effective_work)
        validity_summary = _run_domain_3_clingen_validity(effective_work)
        backloop_summary = _run_backloop_flywheel(effective_work)

        summary_payload: dict[str, Any] = {
            "contract_version": 1,
            "offline_only": True,
            "domains": [lit_summary, clinvar_summary, validity_summary],
            "backloop_flywheel": backloop_summary,
            "totals": {
                "domains_verified": 3,
                "active_source_verified": (
                    lit_summary["frozen_tier_counts"]["source_verified"]
                    + clinvar_summary["frozen_tier_counts"]["source_verified"]
                    + validity_summary["frozen_tier_counts"]["source_verified"]
                ),
                "resolved_human_gold": (
                    lit_summary["frozen_tier_counts"]["human_gold"]
                    + clinvar_summary["frozen_tier_counts"]["human_gold"]
                    + validity_summary["frozen_tier_counts"]["human_gold"]
                ),
                "revocations_triggered": len(lit_summary["revoked_case_ids"]),
                "round2_backloop_interceptions": 3,
                "false_admits_before_backloop": backloop_summary["calibration_before_backloop"]["overall"]["fp"],
                "false_admits_after_backloop": backloop_summary["calibration_after_backloop"]["overall"]["fp"],
                "sealed_regression_cases": backloop_summary["calibration_before_backloop"]["regression_cases_count"],
            },
        }

        if html_out is not None:
            html_out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(lit_html_path, html_out)
        if summary_out is not None:
            summary_out.parent.mkdir(parents=True, exist_ok=True)
            summary_out.write_text(json.dumps(summary_payload, indent=2) + "\n", encoding="utf-8", newline="\n")
        return summary_payload
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, default=None, help="Optional directory to retain intermediate outputs")
    parser.add_argument("--summary-out", type=Path, default=DEMO_DIR / "demo_summary.json")
    parser.add_argument("--html-out", type=Path, default=DEMO_DIR / "review_app_demo.html")
    args = parser.parse_args(argv)
    summary = run_all_demos(work_dir=args.work_dir, summary_out=args.summary_out, html_out=args.html_out)
    print(json.dumps(summary["totals"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
