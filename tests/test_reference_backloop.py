"""Comprehensive unit, safety-invariant, and CLI tests for the Gold-Standard Back-Loop."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from bioevidence_validator import (
    ReferenceStandardGrounder,
    audit,
    build_reference_standard,
    calibrate_reference_standard,
    feedback,
    freeze_reference_standard,
    import_blinded_annotations,
    init_gold_packet,
    promote_reference_standard,
    reference,
    review,
    validate_record,
)
from bioevidence_validator.cli import main
from bioevidence_validator.engine import RecordValidator
from bioevidence_validator.grounding import SnapshotStore, SourceBytesGrounder
from bioevidence_validator.literature import LiteratureGrounder

REPO_ROOT = Path(__file__).resolve().parents[1]


def _seal_manifest(body: dict[str, Any]) -> dict[str, Any]:
    seal = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    return {**body, "manifest_sha256": seal}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _setup_jats_snapshots(
    directory: Path,
    *,
    pmid: str = "40001001",
    doi: str = "10.1038/s41586-026-90001-1",
    title: str = "Functional characterization of BRCA1 variants in homologous recombination",
    paragraphs: dict[str, str] | None = None,
    retracted: bool = False,
) -> tuple[Path, str]:
    directory.mkdir(parents=True, exist_ok=True)
    paras = paragraphs or {
        "p1": (
            "Germline truncating variants in BRCA1 abolish RAD51 focus assembly "
            "and predispose human carriers to hereditary breast carcinoma."
        ),
        "p2": (
            "No pathogenic enrichment of BRCA1 p.Lys1183Arg was observed in benign "
            "fibroadenoma cohorts compared with matched population controls."
        ),
    }
    body_xml = "".join(f"<p id='{pid}'>{txt}</p>" for pid, txt in paras.items())
    jats_xml = f"<article><body><sec>{body_xml}</sec></body></article>".encode()
    fulltext_sha = _sha(jats_xml)
    (directory / f"{fulltext_sha}.xml").write_bytes(jats_xml)

    pub_types = ["Journal Article", "Retracted Publication"] if retracted else ["Journal Article"]
    meta_bytes = json.dumps({
        "resultList": {
            "result": [{
                "pmid": pmid,
                "pmcid": f"PMC{pmid}",
                "doi": doi,
                "title": title,
                "isOpenAccess": "Y",
                "pubTypeList": {"pubType": pub_types},
            }]
        }
    }).encode("utf-8")
    meta_sha = _sha(meta_bytes)
    (directory / f"{meta_sha}.json").write_bytes(meta_bytes)

    catalog = {
        "works": {
            f"pmid:{pmid}": {
                "resolver": "europepmc",
                "metadata_sha256": meta_sha,
                "fulltext_sha256": fulltext_sha,
            },
            f"pmcid:PMC{pmid}": {
                "resolver": "europepmc",
                "metadata_sha256": meta_sha,
                "fulltext_sha256": fulltext_sha,
            },
            f"doi:{doi}": {
                "resolver": "europepmc",
                "metadata_sha256": meta_sha,
                "fulltext_sha256": fulltext_sha,
            },
        }
    }
    (directory / "literature.json").write_text(json.dumps(catalog, indent=2), encoding="utf-8")
    return directory, fulltext_sha


def _make_record(
    record_id: str,
    *,
    fulltext_sha: str,
    profile_id: str = "literature-claim",
    subject_id: str = "HGNC:1100",
    subject_label: str = "BRCA1",
    predicate: str = "associated_with",
    object_id: str = "MONDO:0007254",
    object_label: str = "hereditary breast carcinoma",
    scope: list[str] | None = None,
    uri: str = "pmid:40001001",
    title: str = "Functional characterization of BRCA1 variants in homologous recombination",
    locator: str | None = None,
    quote: str = (
        "Germline truncating variants in BRCA1 abolish RAD51 focus assembly "
        "and predispose human carriers to hereditary breast carcinoma."
    ),
    evidence_type: str = "publication_result",
    method: str = "manual_curation",
    uses: list[str] | None = None,
    adjudications: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    eff_scope = scope if scope is not None else ["taxon:9606"]
    eff_locator = locator if locator is not None else f"evidence:cv_{fulltext_sha}#p1"
    src: dict[str, Any] = {
        "id": f"{record_id}:src1",
        "title": title,
        "source_type": "publication",
        "version": "2026-10",
        "retrieved_at": "2026-10-01T00:00:00Z",
        "sha256": fulltext_sha,
    }
    if uri:
        src["uri"] = uri
    return {
        "record_id": record_id,
        "profile_id": profile_id,
        "statement": {
            "id": f"{record_id}:stmt",
            "subject": {"id": subject_id, "label": subject_label, "entity_type": "gene"},
            "predicate": predicate,
            "object": {"id": object_id, "label": object_label, "entity_type": "disease"},
            "scope": list(eff_scope),
            "evidence_lines": [{
                "id": f"{record_id}:line1",
                "direction": "supports",
                "evidence_item_ids": [f"{record_id}:ev1"],
            }],
            "statement_status": "proposed",
        },
        "source_artifacts": [src],
        "evidence_items": [{
            "id": f"{record_id}:ev1",
            "source_artifact_id": f"{record_id}:src1",
            "locator": eff_locator,
            "extracted_text": quote,
            "evidence_type": evidence_type,
            "extraction_method": method,
            "scope": list(eff_scope),
        }],
        "adjudications": list(adjudications or []),
        "requested_uses": uses if uses is not None else ["research_summary"],
    }


def _freeze_fixture_release(tmp_path: Path) -> tuple[Path, Path, str, dict[str, dict[str, Any]]]:
    """Create a sealed two-tier frozen release with admitted gold, overturned gold, and a revoked paper."""
    snap_ok, sha_ok = _setup_jats_snapshots(tmp_path / "snaps_ok")
    snap_ret_t0, sha_ret = _setup_jats_snapshots(
        tmp_path / "snaps_ret",
        pmid="40009999",
        doi="10.1038/s41586-026-99999-9",
        title="Retracted study claiming KCNQ4 causes corneal dystrophy",
        paragraphs={"p1": "Missense variants in KCNQ4 caused isolated corneal dystrophy in two cohorts."},
        retracted=False,
    )

    rec_valid = _make_record("bioev:valid-brca1", fulltext_sha=sha_ok, uses=["research_summary", "knowledge_base"])
    rec_overturned = _make_record(
        "bioev:overturned-fibroadenoma",
        fulltext_sha=sha_ok,
        subject_id="HGNC:1100",
        object_id="MONDO:0006212",
        object_label="breast fibroadenoma",
        locator=f"evidence:cv_{sha_ok}#p2",
        quote=(
            "No pathogenic enrichment of BRCA1 p.Lys1183Arg was observed in benign "
            "fibroadenoma cohorts compared with matched population controls."
        ),
        uses=["research_summary"],
    )
    rec_retracted = _make_record(
        "bioev:retracted-kcnq4",
        fulltext_sha=sha_ret,
        subject_id="HGNC:6298",
        subject_label="KCNQ4",
        object_id="MONDO:0004995",
        object_label="corneal dystrophy",
        uri="pmid:40009999",
        title="Retracted study claiming KCNQ4 causes corneal dystrophy",
        locator=f"evidence:cv_{sha_ret}#p1",
        quote="Missense variants in KCNQ4 caused isolated corneal dystrophy in two cohorts.",
        uses=["research_summary"],
    )

    # Combine snapshots into one store for initial build
    merged_snaps = tmp_path / "merged_snaps"
    _setup_jats_snapshots(merged_snaps)
    for f in snap_ret_t0.iterdir():
        if f.name != "literature.json":
            (merged_snaps / f.name).write_bytes(f.read_bytes())
    cat_ok = json.loads((merged_snaps / "literature.json").read_text(encoding="utf-8"))
    cat_ret = json.loads((snap_ret_t0 / "literature.json").read_text(encoding="utf-8"))
    cat_ok["works"].update(cat_ret["works"])
    (merged_snaps / "literature.json").write_text(json.dumps(cat_ok, indent=2), encoding="utf-8")

    grounders_t0 = [
        SourceBytesGrounder(SnapshotStore.from_directory(merged_snaps)),
        LiteratureGrounder.from_directory(merged_snaps),
    ]
    ledger_dir = tmp_path / "ledger"
    build_reference_standard(
        [rec_valid, rec_overturned, rec_retracted],
        output_dir=ledger_dir,
        profile="literature-claim",
        grounders=grounders_t0,
        recorded_at="2026-11-01T00:00:00Z",
    )

    # Flip pmid:40009999 to retracted in snapshots and sweep ledger -> revokes rec_retracted with BEV019
    _setup_jats_snapshots(
        snap_ret_t0,
        pmid="40009999",
        doi="10.1038/s41586-026-99999-9",
        title="Retracted study claiming KCNQ4 causes corneal dystrophy",
        paragraphs={"p1": "Missense variants in KCNQ4 caused isolated corneal dystrophy in two cohorts."},
        retracted=True,
    )
    for f in snap_ret_t0.iterdir():
        if f.name != "literature.json":
            (merged_snaps / f.name).write_bytes(f.read_bytes())
    cat_ret_v2 = json.loads((snap_ret_t0 / "literature.json").read_text(encoding="utf-8"))
    cat_ok["works"].update(cat_ret_v2["works"])
    (merged_snaps / "literature.json").write_text(json.dumps(cat_ok, indent=2), encoding="utf-8")

    grounders_t1 = [
        SourceBytesGrounder(SnapshotStore.from_directory(merged_snaps)),
        LiteratureGrounder.from_directory(merged_snaps),
    ]
    promote_reference_standard(
        None,
        output_dir=ledger_dir,
        profile="literature-claim",
        grounders=grounders_t1,
        recorded_at="2026-11-02T00:00:00Z",
    )

    # Blinded gold review over rec_valid + rec_overturned: reviewers overturn rec_overturned!
    kit_dir = tmp_path / "gold_kit"
    init_gold_packet(
        [rec_valid, rec_overturned],
        output_dir=kit_dir,
        profile="literature-claim",
        grounders=grounders_t1,
        review_size=2,
        calibration_size=0,
        seed=101,
    )
    key_obj = json.loads((kit_dir / "maintainer" / "key.json").read_text(encoding="utf-8"))
    with (kit_dir / "reviewer_packet" / "blinded_annotations.blank.csv").open(encoding="utf-8", newline="") as h:
        blank_rows = list(csv.DictReader(h))

    ann_csv = tmp_path / "annotations.csv"
    for rev_id in ("REV_A", "REV_B"):
        filled = []
        for row in blank_rows:
            cid = key_obj["cases"][row["case_code"]]["case_id"]
            use = row["requested_use"]
            if cid == "bioev:overturned-fibroadenoma":
                mp, adm = "incorrect", "rejected"
                m_rat = "Quote explicitly reports NO pathogenic enrichment in fibroadenoma."
                a_rat = "Negated negative-control sentence misrepresented as positive association."
            elif use == "knowledge_base":
                mp, adm = "correct", "rejected"
                m_rat = "BRCA1 breast carcinoma claim is accurate."
                a_rat = "Missing explicit human sign-off record on knowledge_base."
            else:
                mp, adm = "correct", "admitted"
                m_rat = "BRCA1 breast carcinoma claim matches JATS p1."
                a_rat = "Meets research_summary contract."
            filled.append({
                **row,
                "mapping_label": mp,
                "mapping_rationale": m_rat,
                "admission_label": adm,
                "admission_rationale": a_rat,
                "evidence_refs_json": f'["{row["case_code"]}:ev-1"]',
                "minutes_spent": "2.0",
            })
        r_csv = tmp_path / f"{rev_id}.csv"
        review.write_csv(r_csv, filled, reference.BLINDED_EXPORT_COLUMNS)
        import_blinded_annotations(
            r_csv,
            key_path=kit_dir / "maintainer" / "key.json",
            output_path=ann_csv,
            reviewer_id=rev_id,
            reviewer_qualification="PhD Curator",
            annotated_at="2026-11-03T10:00:00Z",
        )

    frozen_dir = tmp_path / "frozen_release"
    freeze_reference_standard(
        output_dir=frozen_dir,
        dataset_id="brca-backloop-gold",
        version="1.0.0",
        frozen_at="2026-11-04T00:00:00Z",
        ledger_path=ledger_dir,
        annotations_path=ann_csv,
        key_path=kit_dir / "maintainer" / "key.json",
        draft_manifest_path=kit_dir / "maintainer" / "manifest.draft.json",
    )
    records = {
        "valid": rec_valid,
        "overturned": rec_overturned,
        "retracted": rec_retracted,
    }
    return frozen_dir, snap_ok, sha_ok, records


def test_exports_and_manifest_tamper_rejection(tmp_path: Path) -> None:
    assert audit.clopper_pearson_upper is audit.upper_bound
    assert (audit.clopper_pearson_upper(0, 299, 0.95) or 1.0) < 0.01

    frozen_dir, _, _, _ = _freeze_fixture_release(tmp_path)
    ledger_dir = tmp_path / "ledger"

    # Loads cleanly from frozen release dir, frozen file, ledger dir, ledger file, and in-memory objects
    g_dir = ReferenceStandardGrounder(frozen_dir)
    assert g_dir.name == "reference-standard"
    assert g_dir.dataset_id == "brca-backloop-gold"
    assert g_dir.version == "1.0.0"

    g_file = ReferenceStandardGrounder.from_path(frozen_dir / "reference_standard.json", label="v1")
    assert g_file.name == "reference-standard:v1"

    g_ledger_dir = ReferenceStandardGrounder(ledger_dir)
    g_ledger_file = ReferenceStandardGrounder(ledger_dir / "reference_standard.jsonl")
    assert len(g_ledger_dir.revoked_entries) == 1
    assert len(g_ledger_file.revoked_entries) == 1

    raw_payload = json.loads((frozen_dir / "reference_standard.json").read_text(encoding="utf-8"))
    g_mem_dict = ReferenceStandardGrounder(raw_payload)
    g_mem_entries = ReferenceStandardGrounder({"entries": raw_payload["tiers"]["human_gold"]})
    g_mem_list = ReferenceStandardGrounder(raw_payload["tiers"]["human_gold"])
    assert len(g_mem_dict.human_gold_entries) == 3
    assert len(g_mem_entries.human_gold_entries) == 3
    assert len(g_mem_list.human_gold_entries) == 3

    # Unsealed reference_standard.json / deleted manifest.json MUST fail closed by default!
    standalone_json = tmp_path / "standalone" / "reference_standard.json"
    standalone_json.parent.mkdir()
    standalone_json.write_text(json.dumps(raw_payload), encoding="utf-8")
    with pytest.raises(ValueError, match="Missing required sealed manifest.json"):
        ReferenceStandardGrounder(standalone_json)
    with pytest.raises(ValueError, match="Missing required sealed manifest.json"):
        ReferenceStandardGrounder(standalone_json.parent)
    # Explicit opt-in allow_unsealed=True works for unsealed test fixtures
    assert len(ReferenceStandardGrounder(standalone_json, allow_unsealed=True).human_gold_entries) == 3

    # Unsealed .jsonl ledger without ledger_manifest.json MUST also fail closed by default!
    unsealed_ledger_dir = tmp_path / "unsealed_ledger"
    unsealed_ledger_dir.mkdir()
    (unsealed_ledger_dir / "reference_standard.jsonl").write_bytes(
        (ledger_dir / "reference_standard.jsonl").read_bytes()
    )
    with pytest.raises(ValueError, match="Missing required sealed ledger_manifest.json"):
        ReferenceStandardGrounder(unsealed_ledger_dir)
    assert len(ReferenceStandardGrounder(unsealed_ledger_dir, allow_unsealed=True).revoked_entries) == 1

    # 1) Tampering with reference_standard.json triggers immediate ValueError
    tampered_dir = tmp_path / "tampered_ref"
    tampered_dir.mkdir()
    (tampered_dir / "manifest.json").write_bytes((frozen_dir / "manifest.json").read_bytes())
    tampered_payload = json.loads((frozen_dir / "reference_standard.json").read_text(encoding="utf-8"))
    tampered_payload["tiers"]["human_gold"][0]["admission_label"] = "admitted"
    (tampered_dir / "reference_standard.json").write_text(json.dumps(tampered_payload, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch|tampering detected"):
        ReferenceStandardGrounder(tampered_dir)

    # 2a) Tampering with manifest.json itself (forging reference_standard_sha256 without valid seal) fails
    forged_manifest = json.loads((tampered_dir / "manifest.json").read_text(encoding="utf-8"))
    new_sha = review.sha256_file(tampered_dir / "reference_standard.json")
    forged_manifest["reference_standard_sha256"] = new_sha
    forged_manifest["files"]["reference_standard.json"] = new_sha
    (tampered_dir / "manifest.json").write_text(json.dumps(forged_manifest, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="manifest_sha256 seal mismatch"):
        ReferenceStandardGrounder(tampered_dir)

    # 2b) Deleting manifest_sha256 from manifest.json MUST also raise ValueError (no seal-deletion bypass!)
    del forged_manifest["manifest_sha256"]
    (tampered_dir / "manifest.json").write_text(json.dumps(forged_manifest, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing required manifest_sha256 seal"):
        ReferenceStandardGrounder(tampered_dir)

    # 3a) Tampering with reference_standard.jsonl when sibling ledger_manifest.json exists fails
    tampered_ledger = tmp_path / "tampered_ledger"
    tampered_ledger.mkdir()
    (tampered_ledger / "ledger_manifest.json").write_bytes((ledger_dir / "ledger_manifest.json").read_bytes())
    (tampered_ledger / "reference_standard.jsonl").write_text("{}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Ledger SHA-256 mismatch"):
        ReferenceStandardGrounder(tampered_ledger)

    # 3b) Deleting manifest_sha256 or removing files[reference_standard.jsonl] from ledger_manifest.json fails
    lman_obj = json.loads((ledger_dir / "ledger_manifest.json").read_text(encoding="utf-8"))
    del lman_obj["manifest_sha256"]
    (tampered_ledger / "ledger_manifest.json").write_text(json.dumps(lman_obj, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing required manifest_sha256 seal"):
        ReferenceStandardGrounder(tampered_ledger)

    resealed_missing_files = _seal_manifest({k: v for k, v in lman_obj.items() if k != "files"})
    (tampered_ledger / "ledger_manifest.json").write_text(
        json.dumps(resealed_missing_files, indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="does not record a SHA-256 hash"):
        ReferenceStandardGrounder(tampered_ledger)

    # 4) Missing path / empty dir / malformed structures fail closed
    with pytest.raises(ValueError, match="does not exist"):
        ReferenceStandardGrounder(tmp_path / "missing_std")
    empty_dir = tmp_path / "empty_std_dir"
    empty_dir.mkdir()
    with pytest.raises(ValueError, match="does not contain"):
        ReferenceStandardGrounder(empty_dir)
    with pytest.raises(ValueError, match="tiers' or 'entries'"):
        ReferenceStandardGrounder({"unexpected": []})


def test_human_gold_rejection_overturn_memory_and_feedback_nongameability(tmp_path: Path) -> None:
    frozen_dir, snap_ok, sha_ok, records = _freeze_fixture_release(tmp_path)
    ref_grounder = ReferenceStandardGrounder(frozen_dir)
    base_grounders = [
        SourceBytesGrounder(SnapshotStore.from_directory(snap_ok)),
        LiteratureGrounder.from_directory(snap_ok),
    ]

    # Without ReferenceStandardGrounder, rec_overturned is auto-admitted (byte-verified quote in JATS!)
    rep_without = validate_record(records["overturned"], profile="literature-claim", grounders=base_grounders)
    assert rep_without["overall_status"] == "admitted"

    # Pathway A: Exact canonical record_sha256 match -> BEV025 citing entry_id, verdict, and rationale
    rep_exact = validate_record(
        records["overturned"], profile="literature-claim", grounders=[*base_grounders, ref_grounder]
    )
    assert rep_exact["overall_status"] == "review_required"
    bev025 = [f for f in rep_exact["findings"] if f["rule_id"] == "BEV025"]
    assert len(bev025) == 1
    assert bev025[0]["severity"] == "review"
    assert "hg:" in bev025[0]["message"]
    assert "admission_label=rejected, mapping_label=incorrect" in bev025[0]["message"]
    assert "NO pathogenic enrichment in fibroadenoma" in bev025[0]["message"]

    # Pathway B: Canonical (subject.id, predicate, object.id) with compatible scope (NCBITaxon:9606 == taxon:9606)
    reworded_same_claim = _make_record(
        "bioev:reworded-fibroadenoma-claim",
        fulltext_sha=sha_ok,
        subject_id="HGNC:1100",
        predicate="associated_with",
        object_id="MONDO:0006212",
        scope=["NCBITaxon:9606", "cohort:adult"],
        quote=(
            "Germline truncating variants in BRCA1 abolish RAD51 focus assembly "
            "and predispose human carriers to hereditary breast carcinoma."
        ),
    )
    rep_claim = validate_record(
        reworded_same_claim, profile="literature-claim", grounders=[*base_grounders, ref_grounder]
    )
    assert rep_claim["overall_status"] == "review_required"
    assert any(f["rule_id"] == "BEV025" and "claim (" in f["message"] for f in rep_claim["findings"])

    # Incompatible scope (mouse taxon:10090 vs human taxon:9606) with different quote does NOT falsely trigger
    mouse_claim = _make_record(
        "bioev:mouse-fibroadenoma-claim",
        fulltext_sha=sha_ok,
        subject_id="HGNC:1100",
        predicate="associated_with",
        object_id="MONDO:0006212",
        scope=["taxon:10090"],
    )
    assert ref_grounder.check(mouse_claim) == []

    # Pathway C: Normalized (source_uri_or_sha256, extracted_text) match even when predicate & object change!
    reused_poison_quote = _make_record(
        "bioev:sneaky-quote-reuse",
        fulltext_sha=sha_ok,
        subject_id="HGNC:1100",
        predicate="contributes_to",
        object_id="MONDO:0009999",
        object_label="other breast lesion",
        locator=f"evidence:cv_{sha_ok}#p2",
        # Extra whitespace / Unicode dash variation normalized identically by literature.normalize
        quote=(
            "  No pathogenic enrichment of BRCA1 p.Lys1183Arg was observed in benign\n"
            "fibroadenoma cohorts compared with matched population controls. "
        ),
    )
    rep_quote = validate_record(
        reused_poison_quote, profile="literature-claim", grounders=[*base_grounders, ref_grounder]
    )
    assert rep_quote["overall_status"] == "review_required"
    assert any(
        f["rule_id"] == "BEV025" and f["field_path"] == "$.evidence_items[0].extracted_text"
        for f in rep_quote["findings"]
    )

    # Multi-use scoping: rec_valid was human_gold-admitted on research_summary and rejected on knowledge_base.
    # Requesting ONLY research_summary is NOT blocked by knowledge_base's rejection!
    valid_rs_only = {**records["valid"], "requested_uses": ["research_summary"]}
    rep_rs = validate_record(valid_rs_only, profile="literature-claim", grounders=[*base_grounders, ref_grounder])
    assert rep_rs["overall_status"] == "admitted"

    # Requesting BOTH research_summary and knowledge_base blocks ONLY knowledge_base via BEV025 (plus BEV010)
    g_findings_both = ref_grounder.check(records["valid"])
    assert len(g_findings_both) == 1
    assert g_findings_both[0].blocking_uses == ["knowledge_base"]

    # Non-gameability in feedback.revise: BEV025 is in feedback.JUDGMENT, so LLM stops on attempt 1 with 0 hints!
    validator = RecordValidator(profile="literature-claim", grounders=[*base_grounders, ref_grounder])
    calls = 0

    def proposer(hints: list[str]) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        assert hints == []
        return records["overturned"]

    attempts = feedback.revise(proposer, validator, rounds=4)
    assert calls == 1
    assert len(attempts) == 1
    assert feedback.to_expert(attempts[0].report) is True
    assert attempts[0].feedback == []


@pytest.mark.parametrize(
    ("recorded_pred", "incoming_pred"),
    [
        ("predicts_sensitivity_in", "predicts_resistance_in"),
        ("predicts_resistance_in", "predicts_sensitivity_in"),
        ("pathogenic", "benign"),
        ("likely_pathogenic", "likely_benign"),
        ("increases", "decreases"),
        ("activates", "inhibits"),
        ("supports", "refutes"),
        ("associated_with", "not_associated_with"),
        ("definitive", "refuted"),
        ("strong", "no_known_disease_relationship"),
        ("phosphorylates", "not_phosphorylates"),
        ("binds", "does_not_binds"),
    ],
)
def test_polarity_contradiction_symmetric_table(
    tmp_path: Path,
    recorded_pred: str,
    incoming_pred: str,
) -> None:
    _, sha_ok = _setup_jats_snapshots(tmp_path / "snaps")
    ref_payload = {
        "dataset_id": "polarity-test",
        "version": "1.0",
        "tiers": {
            "human_gold": [],
            "source_verified": [{
                "entry_id": "sv:ref001",
                "tier": "source_verified",
                "status": "active",
                "case_id": "case-ref-1",
                "statement": {
                    "subject": {"id": "HGNC:1100", "label": "BRCA1", "entity_type": "gene"},
                    "predicate": recorded_pred,
                    "object": {"id": "MONDO:0007254", "label": "breast cancer", "entity_type": "disease"},
                    "scope": ["taxon:9606"],
                },
            }],
        },
    }
    grounder = ReferenceStandardGrounder(ref_payload, opposites={"custom_pos": "custom_neg"})
    incoming = _make_record(
        "bioev:polarity-probe",
        fulltext_sha=sha_ok,
        profile_id="general",
        predicate=incoming_pred,
        uses=["research_summary"],
    )
    rep = validate_record(incoming, profile="general", grounders=[grounder])
    assert rep["overall_status"] == "review_required"
    assert any(
        f["rule_id"] == "BEV025"
        and f["field_path"] == "$.statement.predicate"
        and "sv:ref001" in f["message"]
        for f in rep["findings"]
    )

    # Custom caller-supplied opposites work symmetrically too
    custom_in = _make_record("bioev:custom-op", fulltext_sha=sha_ok, profile_id="general", predicate="custom_neg")
    custom_ref = ReferenceStandardGrounder(
        [{
            "entry_id": "hg:custom1",
            "tier": "human_gold",
            "status": "frozen",
            "admission_label": "admitted",
            "mapping_label": "correct",
            "statement": {
                "subject": {"id": "HGNC:1100"},
                "predicate": "custom_pos",
                "object": {"id": "MONDO:0007254"},
                "scope": ["taxon:9606"],
            },
        }],
        opposites={"custom_pos": ["custom_neg"]},
    )
    assert len(custom_ref.check(custom_in)) == 1


def test_revoked_reference_source_memory_bev019_and_bev025(tmp_path: Path) -> None:
    frozen_dir, _, sha_ok, _ = _freeze_fixture_release(tmp_path)
    ref_grounder = ReferenceStandardGrounder(frozen_dir)

    # 1) Citing retracted PMID (or its DOI) emits BEV019 (severity error -> rejected!) immediately
    rec_by_doi = _make_record(
        "bioev:cite-retracted-doi",
        fulltext_sha=sha_ok,
        uri="https://doi.org/10.1038/s41586-026-99999-9",
        uses=["research_summary"],
    )
    # Wait: pmid:40009999 was stored in publication_uris of the revoked entry; test both pmid and evidport hash!
    rec_by_pmid = _make_record(
        "bioev:cite-retracted-pmid",
        fulltext_sha=sha_ok,
        uri="pmid:40009999",
        uses=["research_summary"],
    )
    rep_pmid = validate_record(rec_by_pmid, profile="literature-claim", grounders=[ref_grounder])
    assert rep_pmid["overall_status"] == "rejected"
    assert any(f["rule_id"] == "BEV019" and f["severity"] == "error" for f in rep_pmid["findings"])

    # 2) Citing retracted paper ONLY via EvidPort block locator (different paragraph #p9, no source URI!)
    frozen_data = json.loads((frozen_dir / "reference_standard.json").read_text(encoding="utf-8"))
    rev_sha = frozen_data["revoked_entries"][0]["source_hashes"][0]
    rec_by_evidport = _make_record(
        "bioev:cite-retracted-evidport",
        fulltext_sha="f" * 64,
        uri="",
        locator=f"evidence:cv_{rev_sha}#p9",
        uses=["research_summary"],
    )
    rep_ev = validate_record(rec_by_evidport, profile="literature-claim", grounders=[ref_grounder])
    assert rep_ev["overall_status"] == "rejected"
    assert any(
        f["rule_id"] == "BEV019" and f["field_path"] == "$.evidence_items[0].locator"
        for f in rep_ev["findings"]
    )

    # 3) Non-retraction revocation (BEV014 hash drift) emits BEV025 (severity review -> review_required)
    drift_sha = "e" * 64
    drift_grounder = ReferenceStandardGrounder([{
        "entry_id": "sv:drifted-table",
        "tier": "source_verified",
        "status": "revoked",
        "revocation_codes": ["BEV014"],
        "revocation_reason": "BEV014 (error): Snapshot bytes do not hash to the record's frozen hash.",
        "source_hashes": [drift_sha],
        "publication_uris": ["doi:10.9999/drifted.dataset"],
    }])
    rec_drift = _make_record("bioev:cite-drifted", fulltext_sha=drift_sha, uri="https://doi.org/10.9999/drifted.dataset")
    rep_drift = validate_record(rec_drift, profile="literature-claim", grounders=[drift_grounder])
    assert rep_drift["overall_status"] == "review_required"
    assert any(f["rule_id"] == "BEV025" and "sv:drifted-table" in f["message"] for f in rep_drift["findings"])
    assert not any(f["rule_id"] == "BEV019" for f in rep_drift["findings"])

    # Unrelated DOI is unaffected
    assert ref_grounder.check(rec_by_doi) == []


def test_strict_safety_invariant_admitted_gold_never_weakens_base_checks(tmp_path: Path) -> None:
    frozen_dir, snap_ok, sha_ok, records = _freeze_fixture_release(tmp_path)
    ref_grounder = ReferenceStandardGrounder(frozen_dir)
    admitted_rec = {**records["valid"], "requested_uses": ["research_summary"]}

    # 1) Missing snapshot bytes -> BEV015 STILL fires even though record matches admitted human_gold + source_verified!
    empty_snaps = tmp_path / "empty_snaps"
    empty_snaps.mkdir()
    rep_missing = validate_record(
        admitted_rec,
        profile="literature-claim",
        grounders=[SourceBytesGrounder(SnapshotStore.from_directory(empty_snaps)), ref_grounder],
    )
    assert rep_missing["overall_status"] == "review_required"
    assert "BEV015" in {f["rule_id"] for f in rep_missing["findings"]}

    # 2) Corrupted snapshot bytes -> BEV014 STILL rejects!
    corrupt_snaps = tmp_path / "corrupt_snaps"
    corrupt_snaps.mkdir()
    (corrupt_snaps / f"{sha_ok}.xml").write_bytes(b"<article>tampered</article>")
    rep_corrupt = validate_record(
        admitted_rec,
        profile="literature-claim",
        grounders=[SourceBytesGrounder(SnapshotStore.from_directory(corrupt_snaps)), ref_grounder],
    )
    assert rep_corrupt["overall_status"] == "rejected"
    assert "BEV014" in {f["rule_id"] for f in rep_corrupt["findings"]}

    # 3) Fabricated quote on admitted claim -> BEV017 STILL rejects!
    bad_quote_rec = {
        **admitted_rec,
        "evidence_items": [{
            **admitted_rec["evidence_items"][0],
            "extracted_text": "Completely fabricated sentence that does not exist anywhere in the JATS XML.",
        }],
    }
    rep_bad_quote = validate_record(
        bad_quote_rec,
        profile="literature-claim",
        grounders=[
            SourceBytesGrounder(SnapshotStore.from_directory(snap_ok)),
            LiteratureGrounder.from_directory(snap_ok),
            ref_grounder,
        ],
    )
    assert rep_bad_quote["overall_status"] == "rejected"
    assert "BEV017" in {f["rule_id"] for f in rep_bad_quote["findings"]}

    # 4) Profile requiring `verified_evidence_types` -> ReferenceStandardGrounder NEVER supplies verified_items (BEV020 fires!)
    strict_profile = tmp_path / "strict_verified_profile.yaml"
    strict_profile.write_text(
        yaml.safe_dump({
            "id": "literature-claim",
            "version": "1.0.0",
            "description": "Strict verified quote profile.",
            "predicates": ["associated_with", "contributes_to"],
            "subject_types": ["gene"],
            "object_types": ["disease"],
            "uses": {
                "research_summary": {
                    "required_evidence_types": ["publication_result"],
                    "verified_evidence_types": ["publication_result"],
                    "require_human_acceptance": False,
                    "allow_llm_only": False,
                    "allow_string_match_only": False,
                }
            },
        }),
        encoding="utf-8",
    )
    rep_unverified = validate_record(admitted_rec, profile=strict_profile, grounders=[ref_grounder])
    assert rep_unverified["overall_status"] == "review_required"
    assert "BEV020" in {f["rule_id"] for f in rep_unverified["findings"]}

    # 5) LLM-only policy rule (BEV008) STILL fires on admitted claim when extraction_method is llm_extraction
    llm_rec = {
        **admitted_rec,
        "evidence_items": [{**admitted_rec["evidence_items"][0], "extraction_method": "llm_extraction"}],
    }
    rep_llm = validate_record(
        llm_rec,
        profile="literature-claim",
        grounders=[
            SourceBytesGrounder(SnapshotStore.from_directory(snap_ok)),
            LiteratureGrounder.from_directory(snap_ok),
            ref_grounder,
        ],
    )
    assert rep_llm["overall_status"] == "review_required"
    assert "BEV008" in {f["rule_id"] for f in rep_llm["findings"]}

    # 6) Silence/match of ReferenceStandardGrounder NEVER satisfies require_grounding=True in build_reference_standard
    ungrounded_ledger = tmp_path / "ungrounded_with_ref"
    m_ug = build_reference_standard(
        [admitted_rec],
        output_dir=ungrounded_ledger,
        profile="literature-claim",
        grounders=[ref_grounder],
        require_grounding=True,
    )
    assert m_ug["counts"]["active"] == 0
    q_row = json.loads((ungrounded_ledger / "review_queue.jsonl").read_text(encoding="utf-8").strip())
    assert "UNGROUNDED" in q_row["reason_codes"]


def test_cli_reference_standard_layering_and_calibrate_end_to_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    frozen_dir, snap_ok, sha_ok, records = _freeze_fixture_release(tmp_path)

    # Create a second sealed shared reference standard recording an opposing predicate on HGNC:9999
    shared_std_dir = tmp_path / "shared_polarity_std"
    shared_std_dir.mkdir()
    shared_ref_json = shared_std_dir / "reference_standard.json"
    shared_ref_json.write_text(
        json.dumps({
            "dataset_id": "shared-civic-ref",
            "version": "2.0.0",
            "tiers": {
                "human_gold": [{
                    "entry_id": "hg:shared-braf-sens",
                    "tier": "human_gold",
                    "status": "frozen",
                    "case_id": "shared:braf-1",
                    "requested_use": "research_summary",
                    "admission_label": "admitted",
                    "mapping_label": "correct",
                    "statement": {
                        "subject": {"id": "HGNC:9999", "label": "GENE9999", "entity_type": "gene"},
                        "predicate": "associated_with",
                        "object": {"id": "MONDO:0001234", "label": "condition X", "entity_type": "disease"},
                        "scope": ["taxon:9606"],
                    },
                }],
                "source_verified": [],
            },
        }),
        encoding="utf-8",
    )
    shared_sha = review.sha256_file(shared_ref_json)
    (shared_std_dir / "manifest.json").write_text(
        json.dumps(_seal_manifest({
            "dataset_id": "shared-civic-ref",
            "version": "2.0.0",
            "reference_standard_sha256": shared_sha,
            "files": {"reference_standard.json": shared_sha},
        })),
        encoding="utf-8",
    )

    overturned_file = tmp_path / "overturned.json"
    overturned_file.write_text(json.dumps(records["overturned"]), encoding="utf-8")
    out_report = tmp_path / "val_report.json"

    # CLI `validate` with repeatable `--reference-standard=<path>` flags
    rc_val = main([
        "validate", str(overturned_file),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_ok),
        f"--reference-standard={frozen_dir}",
        f"--reference-standard={shared_std_dir}",
        "--output", str(out_report),
    ])
    assert rc_val == 2
    val_rep = json.loads(out_report.read_text(encoding="utf-8"))
    assert val_rep["grounding"].count("reference-standard") == 2
    assert "BEV025" in {f["rule_id"] for f in val_rep["findings"]}

    # CLI `validate` refuses to overwrite a `--reference-standard` file (exit code 3)
    assert main([
        "validate", str(overturned_file),
        "--profile", "literature-claim",
        "--reference-standard", str(shared_std_dir / "reference_standard.json"),
        "--output", str(shared_std_dir / "reference_standard.json"),
    ]) == 3

    # CLI `reference build` and `reference promote` with `--reference-standard` quarantine overturned records!
    cand_jsonl = tmp_path / "round2_batch.jsonl"
    valid_rs = {**records["valid"], "requested_uses": ["research_summary"]}
    cand_jsonl.write_text(
        json.dumps(valid_rs) + "\n" + json.dumps(records["overturned"]) + "\n",
        encoding="utf-8",
    )
    r2_ledger = tmp_path / "round2_ledger"
    assert main([
        "reference", "build", str(cand_jsonl),
        "--output-dir", str(r2_ledger),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_ok),
        "--reference-standard", str(frozen_dir),
    ]) == 0
    r2_manifest = json.loads((r2_ledger / "ledger_manifest.json").read_text(encoding="utf-8"))
    assert r2_manifest["counts"]["active"] == 1
    assert r2_manifest["counts"]["review_queue"] == 1
    r2_queue = json.loads((r2_ledger / "review_queue.jsonl").read_text(encoding="utf-8").strip())
    assert r2_queue["case_id"] == "bioev:overturned-fibroadenoma"
    assert "BEV025" in r2_queue["reason_codes"]

    assert main([
        "reference", "promote", str(cand_jsonl),
        "--output-dir", str(r2_ledger),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_ok),
        "--reference-standard", str(frozen_dir),
    ]) == 0

    # Refuses to clobber frozen_dir via `reference promote --output-dir frozen_dir`
    assert main([
        "reference", "promote", str(cand_jsonl),
        "--output-dir", str(frozen_dir),
        "--profile", "literature-claim",
        "--reference-standard", str(frozen_dir),
    ]) == 3

    # CLI `reference calibrate` in `--records` mode: BEFORE vs AFTER `--reference-standard`
    all_records_file = tmp_path / "all_for_cal.jsonl"
    all_records_file.write_text(
        json.dumps(records["valid"]) + "\n" + json.dumps(records["overturned"]) + "\n",
        encoding="utf-8",
    )
    cal_before_dir = tmp_path / "cal_before"
    assert main([
        "reference", "calibrate", str(frozen_dir),
        "--records", str(all_records_file),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_ok),
        "--confidence", "0.95",
        "--calibrated-at", "2026-11-05T00:00:00Z",
        "--output-dir", str(cal_before_dir),
    ]) == 0

    cal_before = json.loads((cal_before_dir / "calibration_report.json").read_text(encoding="utf-8"))
    md_before = (cal_before_dir / "calibration_report.md").read_text(encoding="utf-8")
    reg_rows = [
        json.loads(line)
        for line in (cal_before_dir / "regression_cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    # 3 human_gold units:
    # - valid (research_summary): gold=admitted, pred=admitted -> TP
    # - valid (knowledge_base): gold=rejected, pred=rejected (BEV010) -> TN
    # - overturned (research_summary): gold=rejected/incorrect, pred=admitted -> FP!
    ov = cal_before["overall"]
    assert ov["n_gold"] == 3
    assert ov["tp"] == 1 and ov["fp"] == 1 and ov["tn"] == 1 and ov["fn"] == 0
    assert ov["precision"] == 0.5
    assert ov["recall"] == 1.0
    assert ov["specificity"] == 0.5
    assert ov["youden_j"] == 0.5
    assert ov["false_admit_rate"] == 0.5
    assert ov["clopper_pearson_upper"] == audit.clopper_pearson_upper(1, 2, 0.95)
    assert cal_before["rule_code_breakdown"]["on_fp"] == {"NO_BLOCKING_RULE": 1}
    assert cal_before["rule_code_breakdown"]["on_tn"] == {"BEV010": 1}

    rec_targets = {r["target"] for r in cal_before["recommendations"]}
    assert "--reference-standard" in rec_targets
    assert "verified_evidence_types" in rec_targets
    assert "--semantic-support" in rec_targets
    assert "# Gold-Standard Calibration Report" in md_before
    assert "`--reference-standard`" in md_before

    # Replay every exported regression case in regression_cases.jsonl with ReferenceStandardGrounder!
    assert len(reg_rows) == 2  # overturned (FP) + valid knowledge_base (rejected gold)
    ref_g = ReferenceStandardGrounder(frozen_dir)
    for reg in reg_rows:
        replayed = validate_record(
            reg["record"],
            profile="literature-claim",
            grounders=[
                SourceBytesGrounder(SnapshotStore.from_directory(snap_ok)),
                LiteratureGrounder.from_directory(snap_ok),
                ref_g,
            ],
        )
        use_dec = next(d for d in replayed["use_decisions"] if d["use"] == reg["requested_use"])
        assert use_dec["admission_status"] != "admitted"
        assert "BEV025" in use_dec["reason_codes"]

    # AFTER enabling `--reference-standard`, FP drops to 0 and specificity & Youden's J jump to 1.0!
    cal_after_dir = tmp_path / "cal_after"
    assert main([
        "reference", "calibrate", str(frozen_dir),
        "--records", str(all_records_file),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_ok),
        "--reference-standard", str(frozen_dir),
        "--calibrated-at", "2026-11-05T00:00:00Z",
        "--output-dir", str(cal_after_dir),
    ]) == 0
    cal_after = json.loads((cal_after_dir / "calibration_report.json").read_text(encoding="utf-8"))
    assert cal_after["overall"]["fp"] == 0
    assert cal_after["overall"]["false_admit_rate"] == 0.0
    assert cal_after["overall"]["precision"] == 1.0
    assert cal_after["overall"]["specificity"] == 1.0
    assert cal_after["overall"]["youden_j"] == 1.0
    assert cal_after["recommendations"] == []

    # CLI `reference calibrate` in `--predictions` mode (using `--reference-standard` fallback target too)
    preds_csv = tmp_path / "gold_kit" / "maintainer" / "predictions.csv"
    cal_preds_dir = tmp_path / "cal_preds"
    assert main([
        "reference", "calibrate",
        "--reference-standard", str(frozen_dir),
        "--predictions", str(preds_csv),
        "--profile", "literature-claim",
        "--split", "test",
        "--calibrated-at", "2026-11-05T00:00:00Z",
        "--output-dir", str(cal_preds_dir),
    ]) == 0
    cal_preds = json.loads((cal_preds_dir / "calibration_report.json").read_text(encoding="utf-8"))
    assert cal_preds["evaluation_mode"] == "predictions"
    assert cal_preds["overall"]["fp"] == 1
    capsys.readouterr()


def test_calibrate_recommendations_and_validation_guards(tmp_path: Path) -> None:
    snap_dir, sha_ok = _setup_jats_snapshots(tmp_path / "snaps")

    # Permissive profile (`allow_llm_only: true`, `allow_string_match_only: true`) + FN diagnostics (`BEV015`, `BEV010`)
    permissive_prof = tmp_path / "permissive_profile.yaml"
    permissive_prof.write_text(
        yaml.safe_dump({
            "id": "permissive-demo",
            "version": "0.1.0",
            "description": "Permissive test profile.",
            "predicates": ["associated_with"],
            "subject_types": ["gene"],
            "object_types": ["disease"],
            "uses": {
                "fast_triage": {
                    "required_evidence_types": ["publication_result"],
                    "require_human_acceptance": False,
                    "allow_llm_only": True,
                    "allow_string_match_only": True,
                },
                "strict_gate": {
                    "required_evidence_types": ["publication_result"],
                    "require_human_acceptance": True,
                    "allow_llm_only": False,
                    "allow_string_match_only": False,
                },
            },
        }),
        encoding="utf-8",
    )
    prof_sha = _sha(permissive_prof.read_bytes())

    rec_fp_llm = _make_record(
        "bioev:fp-llm",
        fulltext_sha=sha_ok,
        profile_id="permissive-demo",
        method="llm_extraction",
        uses=["fast_triage"],
    )
    rec_fn_human_gate = _make_record(
        "bioev:fn-gate",
        fulltext_sha="9" * 64,  # absent from empty snapshot store -> BEV015 + BEV010!
        profile_id="permissive-demo",
        uses=["strict_gate"],
    )
    sha_fp = reference.canonical_record_sha256(rec_fp_llm)
    sha_fn = reference.canonical_record_sha256(rec_fn_human_gate)

    synthetic_frozen = {
        "dataset_id": "perm-cal",
        "version": "0.1.0",
        "tiers": {
            "human_gold": [
                {
                    "entry_id": "hg:fp-llm",
                    "tier": "human_gold",
                    "status": "frozen",
                    "case_id": "bioev:fp-llm",
                    "record_sha256": sha_fp,
                    "profile_id": "permissive-demo",
                    "profile_sha256": prof_sha,
                    "requested_use": "fast_triage",
                    "split": "development",
                    "admission_label": "rejected",
                    "mapping_label": "incorrect",
                    "rationale": "Hallucinated LLM extraction.",
                },
                {
                    "entry_id": "hg:fn-gate",
                    "tier": "human_gold",
                    "status": "frozen",
                    "case_id": "bioev:fn-gate",
                    "record_sha256": sha_fn,
                    "profile_id": "permissive-demo",
                    "profile_sha256": prof_sha,
                    "requested_use": "strict_gate",
                    "split": "test",
                    "admission_label": "admitted",
                    "mapping_label": "correct",
                    "rationale": "Curator verified source offline.",
                },
            ],
            "source_verified": [],
        },
    }

    out_dir = tmp_path / "perm_cal_out"
    rep = calibrate_reference_standard(
        synthetic_frozen,
        output_dir=out_dir,
        records=[rec_fp_llm, rec_fn_human_gate],
        profile=permissive_prof,
        grounders=[SourceBytesGrounder(SnapshotStore.from_directory(snap_dir))],
        calibrated_at="2026-11-10T00:00:00Z",
    )
    targets = {r["target"] for r in rep["recommendations"]}
    assert "allow_llm_only: false" in targets
    assert "allow_string_match_only: false" in targets
    assert "verified_evidence_types" in targets
    assert "--reference-standard" in targets
    assert "--semantic-support" in targets
    assert "--snapshot-dir" in targets
    assert "require_human_acceptance" in targets

    # Calibration split filtering works ('calibration' matches 'development')
    cal_split_rep = calibrate_reference_standard(
        synthetic_frozen,
        output_dir=tmp_path / "cal_only_split",
        records=[rec_fp_llm],
        profile=permissive_prof,
        split="calibration",
        calibrated_at="2026-11-10T00:00:00Z",
    )
    assert cal_split_rep["overall"]["n_gold"] == 1

    # Refuses overwrite without overwrite=True
    with pytest.raises(ValueError, match="already holds calibration artifacts"):
        calibrate_reference_standard(
            synthetic_frozen,
            output_dir=out_dir,
            records=[rec_fp_llm, rec_fn_human_gate],
            profile=permissive_prof,
        )

    # Defensive input guards
    with pytest.raises(ValueError, match="Supply exactly one"):
        calibrate_reference_standard(synthetic_frozen, output_dir=tmp_path / "e1")
    with pytest.raises(ValueError, match="confidence"):
        calibrate_reference_standard(synthetic_frozen, output_dir=tmp_path / "e2", records=[rec_fp_llm], confidence=1.0)
    with pytest.raises(ValueError, match="Invalid split"):
        calibrate_reference_standard(synthetic_frozen, output_dir=tmp_path / "e3", records=[rec_fp_llm], split="bogus")
    with pytest.raises(ValueError, match="no human_gold"):
        calibrate_reference_standard(
            {"tiers": {"human_gold": [], "source_verified": []}},
            output_dir=tmp_path / "e4",
            records=[rec_fp_llm],
        )
    with pytest.raises(ValueError, match="Missing predictions or records"):
        calibrate_reference_standard(
            synthetic_frozen, output_dir=tmp_path / "e5", records=[rec_fp_llm], profile=permissive_prof
        )

    # Multi-method predictions CSV requires explicit method, and hash mismatch fails closed
    multi_preds = tmp_path / "multi_preds.csv"
    review.write_csv(
        multi_preds,
        [
            {
                "case_id": "bioev:fp-llm",
                "requested_use": "fast_triage",
                "record_sha256": sha_fp,
                "profile_sha256": prof_sha,
                "method": "m1",
                "predicted_status": "admitted",
            },
            {
                "case_id": "bioev:fp-llm",
                "requested_use": "fast_triage",
                "record_sha256": sha_fp,
                "profile_sha256": prof_sha,
                "method": "m2",
                "predicted_status": "rejected",
            },
        ],
        review.PREDICTION_COLUMNS,
    )
    with pytest.raises(ValueError, match="Multiple methods"):
        calibrate_reference_standard(
            synthetic_frozen, output_dir=tmp_path / "e6", predictions_path=multi_preds, split="calibration"
        )
    m2_rep = calibrate_reference_standard(
        synthetic_frozen,
        output_dir=tmp_path / "m2_ok",
        predictions_path=multi_preds,
        method="m2",
        split="calibration",
    )
    assert m2_rep["overall"]["tn"] == 1 and m2_rep["overall"]["fp"] == 0

    bad_hash_preds = tmp_path / "bad_hash.csv"
    review.write_csv(
        bad_hash_preds,
        [{
            "case_id": "bioev:fp-llm",
            "requested_use": "fast_triage",
            "record_sha256": "0" * 64,
            "profile_sha256": prof_sha,
            "method": "m1",
            "predicted_status": "admitted",
        }],
        review.PREDICTION_COLUMNS,
    )
    with pytest.raises(ValueError, match="does not match frozen human_gold"):
        calibrate_reference_standard(
            synthetic_frozen, output_dir=tmp_path / "e7", predictions_path=bad_hash_preds, split="calibration"
        )

    # CLI missing target reference in `--records` mode returns exit code 3
    rec_file = tmp_path / "one_rec.json"
    rec_file.write_text(json.dumps([rec_fp_llm]), encoding="utf-8")
    assert main(["reference", "calibrate", "--records", str(rec_file), "--output-dir", str(tmp_path / "e8")]) == 3


def test_backloop_loader_and_calibration_edge_branches(tmp_path: Path) -> None:
    snap_dir, sha_ok = _setup_jats_snapshots(tmp_path / "snaps")
    rec_a = _make_record("bioev:edge-a", fulltext_sha=sha_ok, scope=[])
    sha_a = reference.canonical_record_sha256(rec_a)

    # 1. _scopes_compatible empty scope + _entry_rationale empty + _entry_statement missing
    assert reference._scopes_compatible([], ["taxon:9606"]) is True
    assert reference._entry_rationale({}) == ""
    assert reference._entry_statement({}) == ("", "", "", [])

    # 2. _entry_quote_pairs via verified_quotes (fallback_uris/hashes) and via embedded record
    q_from_verified = reference._entry_quote_pairs({
        "publication_uris": ["pmid:40001001"],
        "source_hashes": [sha_ok],
        "verified_quotes": [
            {"locator": "#p1", "extracted_text": ""},  # skipped blank quote
            {"locator": "#p1", "extracted_text": "Germline truncating variants in BRCA1"},
        ],
    })
    assert any(sk == "uri:pmid:40001001" for sk, _ in q_from_verified)
    assert any(sk == f"sha256:{sha_ok}" for sk, _ in q_from_verified)

    q_from_record = reference._entry_quote_pairs({"record": rec_a})
    assert q_from_record

    # 3. _verify_sibling_manifest defensive branches
    bad_man_dir = tmp_path / "bad_man_1"
    bad_man_dir.mkdir()
    (bad_man_dir / "reference_standard.json").write_text("[]", encoding="utf-8")
    (bad_man_dir / "manifest.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="must be a JSON object"):
        ReferenceStandardGrounder(bad_man_dir)

    missing_hash_dir = tmp_path / "bad_man_2"
    missing_hash_dir.mkdir()
    (missing_hash_dir / "custom.json").write_text("[]", encoding="utf-8")
    (missing_hash_dir / "manifest.json").write_text(
        json.dumps(_seal_manifest({"files": {}})), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="does not record a SHA-256 hash"):
        ReferenceStandardGrounder(missing_hash_dir / "custom.json")

    custom_sealed_dir = tmp_path / "custom_sealed"
    custom_sealed_dir.mkdir()
    custom_file = custom_sealed_dir / "custom_ref.json"
    custom_file.write_text(
        json.dumps({"entries": [{
            "entry_id": "sv:1",
            "tier": "source_verified",
            "status": "active",
            "record": rec_a,
        }]}),
        encoding="utf-8",
    )
    (custom_sealed_dir / "manifest.json").write_text(
        json.dumps(_seal_manifest({"reference_standard_sha256": review.sha256_file(custom_file)})),
        encoding="utf-8",
    )
    assert len(ReferenceStandardGrounder(custom_file).source_verified_entries) == 1

    bad_lman_dir = tmp_path / "bad_lman"
    bad_lman_dir.mkdir()
    (bad_lman_dir / "reference_standard.jsonl").write_text("", encoding="utf-8")
    (bad_lman_dir / "ledger_manifest.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="ledger_manifest.json must be a JSON object"):
        ReferenceStandardGrounder(bad_lman_dir)

    # 4. _load_reference_standard_bundle file shapes & validation errors (with allow_unsealed=True for raw JSON fixtures)
    list_json = tmp_path / "list_ref.json"
    list_json.write_text(
        json.dumps([{
            "entry_id": "hg:rev1",
            "tier": "human_gold",
            "status": "revoked",
            "revocation_codes": ["BEV019"],
            "record": rec_a,
        }]),
        encoding="utf-8",
    )
    g_list_file = ReferenceStandardGrounder(list_json, allow_unsealed=True)
    assert len(g_list_file.revoked_entries) == 1

    # Revoked match via publication identifier directly inside item.locator (when source has no URI/hash match)
    rec_loc_pmid = _make_record(
        "bioev:loc-pmid",
        fulltext_sha="1" * 64,
        uri="",
        locator="pmid:40001001",
    )
    loc_findings = g_list_file.check(rec_loc_pmid)
    assert len(loc_findings) == 1 and loc_findings[0].rule_id == "BEV019"

    for idx, (payload_txt, err_pat) in enumerate([
        ("42", "must be an object or list"),
        ('{"tiers": {"human_gold": "bad", "source_verified": []}}', "must be lists"),
        ('{"other": 1}', "tiers' or 'entries'"),
    ]):
        p = tmp_path / f"malformed_{idx}.json"
        p.write_text(payload_txt, encoding="utf-8")
        with pytest.raises(ValueError, match=err_pat):
            ReferenceStandardGrounder(p, allow_unsealed=True)

    for mem_obj, err_pat in [
        ({"tiers": {"human_gold": [], "source_verified": []}, "revoked_entries": ["bad"]}, "Revoked reference entry"),
        ({"tiers": {"human_gold": ["bad"], "source_verified": []}}, "human_gold entry"),
        ({"tiers": {"human_gold": [], "source_verified": ["bad"]}}, "source_verified entry"),
        ({"tiers": {"human_gold": [], "source_verified": [{"status": "bogus"}]}}, "Unknown source_verified"),
        (["not-a-dict"], "Reference ledger entry"),
        ([{"tier": "unknown", "status": "active"}], "Invalid reference entry"),
    ]:
        with pytest.raises(ValueError, match=err_pat):
            ReferenceStandardGrounder(mem_obj)  # type: ignore[arg-type]

    # Revoked entries inside tiers.human_gold and tiers.source_verified are indexed cleanly
    g_tier_rev = ReferenceStandardGrounder({
        "tiers": {
            "human_gold": [{"entry_id": "hg:r", "status": "revoked", "publication_uris": ["pmid:91"]}],
            "source_verified": [{"entry_id": "sv:r", "status": "revoked", "publication_uris": ["pmid:92"]}],
        }
    })
    assert len(g_tier_rev.revoked_entries) == 2

    # 5. calibrate_reference_standard edge modes: single path, mixed [dict, path], bad elem, empty split,
    #    unknown method, unknown profile in predictions mode, FN without key.json, and record missing use.
    prof_sha = _sha((REPO_ROOT / "src/bioevidence_validator/profiles/literature-claim.yaml").read_bytes())
    frozen_mem = {
        "tiers": {
            "human_gold": [{
                "entry_id": "hg:edge-a",
                "tier": "human_gold",
                "status": "frozen",
                "case_id": "bioev:edge-a",
                "record_sha256": sha_a,
                "profile_id": "literature-claim",
                "profile_sha256": prof_sha,
                "requested_use": "knowledge_base",
                "split": "test",
                "admission_label": "admitted",
                "mapping_label": "correct",
                "record": rec_a,
            }],
            "source_verified": [],
        }
    }

    with pytest.raises(ValueError, match="no human_gold entries in split"):
        calibrate_reference_standard(
            frozen_mem, output_dir=tmp_path / "no_cal_split", records=[rec_a], split="calibration"
        )
    with pytest.raises(ValueError, match="Unsupported records element type"):
        calibrate_reference_standard(
            frozen_mem, output_dir=tmp_path / "bad_elem", records=[123]  # type: ignore[list-item]
        )
    with pytest.raises(ValueError, match="No candidate records found"):
        calibrate_reference_standard(frozen_mem, output_dir=tmp_path / "empty_recs", records=[])

    # Single Path for `records=` AND mixed `[dict, Path]` with duplicate record + missing requested_use (`knowledge_base`)
    rec_path = tmp_path / "rec_a.json"
    rec_path.write_text(json.dumps([rec_a]), encoding="utf-8")
    rep_single = calibrate_reference_standard(
        frozen_mem,
        output_dir=tmp_path / "single_path_cal",
        records=rec_path,
        profile="literature-claim",
        calibrated_at="2026-11-12T00:00:00Z",
    )
    assert rep_single["overall"]["n_gold"] == 1

    rep_mixed = calibrate_reference_standard(
        frozen_mem,
        output_dir=tmp_path / "mixed_cal",
        records=[rec_a, rec_path],
        profile="literature-claim",
        calibrated_at="2026-11-12T00:00:00Z",
    )
    assert rep_mixed["overall"]["n_gold"] == 1

    # Predictions mode without sibling key.json + unknown profile name + missing method check
    preds_no_key = tmp_path / "isolated_preds.csv"
    review.write_csv(
        preds_no_key,
        [{
            "case_id": "bioev:edge-a",
            "requested_use": "knowledge_base",
            "record_sha256": sha_a,
            "profile_sha256": prof_sha,
            "method": "baseline_v1",
            "predicted_status": "rejected",
        }],
        review.PREDICTION_COLUMNS,
    )
    with pytest.raises(ValueError, match="No rows for method"):
        calibrate_reference_standard(
            frozen_mem,
            output_dir=tmp_path / "bad_method",
            predictions_path=preds_no_key,
            method="nonexistent",
        )
    rep_unk_prof = calibrate_reference_standard(
        frozen_mem,
        output_dir=tmp_path / "unk_prof_cal",
        predictions_path=preds_no_key,
        profile="nonexistent-profile-name",
        calibrated_at="2026-11-12T00:00:00Z",
    )
    assert rep_unk_prof["overall"]["fn"] == 1
    assert rep_unk_prof["rule_code_breakdown"]["on_fn"] == {"UNSPECIFIED_BLOCK": 1}

    # Retracted source on a human_gold regression case records BEV019 in expected_backloop_rule_ids
    frozen_with_ret = {
        "tiers": {
            "human_gold": [{
                "entry_id": "hg:ret-case",
                "tier": "human_gold",
                "status": "frozen",
                "case_id": "bioev:edge-a",
                "record_sha256": sha_a,
                "profile_id": "literature-claim",
                "profile_sha256": prof_sha,
                "requested_use": "knowledge_base",
                "split": "test",
                "admission_label": "rejected",
                "mapping_label": "incorrect",
                "publication_uris": ["pmid:40001001"],
                "source_hashes": [sha_ok],
            }],
            "source_verified": [],
        },
        "revoked_entries": [{
            "entry_id": "sv:ret-src",
            "tier": "source_verified",
            "status": "revoked",
            "revocation_codes": ["BEV019"],
            "publication_uris": ["pmid:40001001"],
            "source_hashes": [sha_ok],
        }],
    }
    ret_cal_dir = tmp_path / "ret_cal_preds"
    calibrate_reference_standard(
        frozen_with_ret,
        output_dir=ret_cal_dir,
        predictions_path=preds_no_key,
        calibrated_at="2026-11-12T00:00:00Z",
    )
    ret_reg = json.loads((ret_cal_dir / "regression_cases.jsonl").read_text(encoding="utf-8").strip())
    assert ret_reg["expected_backloop_rule_ids"] == ["BEV019", "BEV025"]
