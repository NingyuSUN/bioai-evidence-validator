"""Tests for the project-agnostic two-tier reference & gold-standard engine."""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from bioevidence_validator import (
    audit,
    build_reference_standard,
    freeze_reference_standard,
    import_blinded_annotations,
    init_gold_packet,
    promote_reference_standard,
    reference,
    review,
)
from bioevidence_validator.cli import main
from bioevidence_validator.grounding import SnapshotStore, SourceBytesGrounder
from bioevidence_validator.literature import LiteratureGrounder
from bioevidence_validator.tables import TableGrounder


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_jats_snapshot_dir(
    directory: Path,
    *,
    pmid: str = "31234567",
    doi: str = "10.1038/s41586-026-00001-1",
    title: str = "Loss-of-function BRCA1 variants impair homologous recombination repair",
    paragraph_id: str = "p1",
    paragraph_text: str = (
        "Germline loss-of-function variants in BRCA1 abolish RAD51 focus formation "
        "and confer susceptibility to hereditary breast cancer in human carriers."
    ),
    retracted: bool = False,
) -> tuple[Path, str]:
    directory.mkdir(parents=True, exist_ok=True)
    jats_xml = (
        f"<article><body><sec><p id='{paragraph_id}'>{paragraph_text}</p></sec></body></article>"
    ).encode()
    fulltext_sha = _sha(jats_xml)
    (directory / f"{fulltext_sha}.xml").write_bytes(jats_xml)

    pub_types = ["Journal Article", "Retracted Publication"] if retracted else ["Journal Article"]
    meta_json = json.dumps({
        "resultList": {
            "result": [{
                "pmid": pmid,
                "doi": doi,
                "title": title,
                "isOpenAccess": "Y",
                "pubTypeList": {"pubType": pub_types},
            }]
        }
    }).encode("utf-8")
    meta_sha = _sha(meta_json)
    (directory / f"{meta_sha}.json").write_bytes(meta_json)

    catalog = {
        "works": {
            f"pmid:{pmid}": {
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


def _lit_record(
    record_id: str,
    *,
    fulltext_sha: str,
    subject_id: str = "HGNC:1100",
    subject_label: str = "BRCA1",
    object_id: str = "MONDO:0007254",
    object_label: str = "hereditary breast carcinoma",
    uri: str = "pmid:31234567",
    title: str = "Loss-of-function BRCA1 variants impair homologous recombination repair",
    locator: str | None = None,
    quote: str = (
        "Germline loss-of-function variants in BRCA1 abolish RAD51 focus formation "
        "and confer susceptibility to hereditary breast cancer in human carriers."
    ),
    direction: str = "supports",
    method: str = "manual_curation",
    uses: list[str] | None = None,
    observed_sha256: str | None = None,
) -> dict[str, Any]:
    source: dict[str, Any] = {
        "id": f"{record_id}/src/1",
        "title": title,
        "source_type": "publication",
        "uri": uri,
        "version": "2026-01",
        "retrieved_at": "2026-10-01T00:00:00Z",
        "sha256": fulltext_sha,
    }
    if observed_sha256 is not None:
        source["observed_sha256"] = observed_sha256

    eff_locator = locator or f"evidence:cv_{'a' * 64}#p1"
    return {
        "record_id": record_id,
        "profile_id": "literature-claim",
        "statement": {
            "id": f"{record_id}/stmt",
            "subject": {"id": subject_id, "label": subject_label, "entity_type": "gene"},
            "predicate": "associated_with",
            "object": {"id": object_id, "label": object_label, "entity_type": "disease"},
            "scope": ["taxon:9606"],
            "evidence_lines": [{
                "id": f"{record_id}/line/1",
                "direction": direction,
                "evidence_item_ids": [f"{record_id}/ev/1"],
            }],
            "statement_status": "proposed",
        },
        "source_artifacts": [source],
        "evidence_items": [{
            "id": f"{record_id}/ev/1",
            "source_artifact_id": f"{record_id}/src/1",
            "locator": eff_locator,
            "extracted_text": quote,
            "evidence_type": "publication_result",
            "extraction_method": method,
            "scope": ["taxon:9606"],
        }],
        "adjudications": [],
        "requested_uses": uses if uses is not None else ["research_summary", "knowledge_base"],
    }


def test_load_candidate_records_and_group_id_modes(tmp_path: Path) -> None:
    snap_dir, fulltext_sha = _make_jats_snapshot_dir(tmp_path / "snaps")
    rec_a = _lit_record("bioev:rec-a", fulltext_sha=fulltext_sha, uses=["research_summary"])
    rec_b = _lit_record(
        "bioev:rec-b", fulltext_sha=fulltext_sha, subject_id="HGNC:1101", subject_label="BRCA2", uses=["research_summary"]
    )

    # Directory with JSON list, wrapped JSON object, JSONL, and compact YAML draft
    in_dir = tmp_path / "inputs"
    in_dir.mkdir()
    (in_dir / "one_list.json").write_text(json.dumps([rec_a]), encoding="utf-8")
    (in_dir / "two_wrapped.json").write_text(json.dumps({"records": [rec_b]}), encoding="utf-8")
    (in_dir / "three.jsonl").write_text("\n" + json.dumps(rec_a) + "\n", encoding="utf-8")

    src_file = in_dir / "local_data.txt"
    src_file.write_text("BRCA1 variant table", encoding="utf-8")
    draft_yaml = {
        "id": "bioev:from-draft",
        "profile": "literature-claim",
        "uses": ["research_summary"],
        "statement": {
            "subject": {"id": "HGNC:1100", "label": "BRCA1", "type": "gene"},
            "predicate": "associated_with",
            "object": {"id": "MONDO:0007254", "label": "breast carcinoma", "type": "disease"},
            "scope": ["taxon:9606"],
        },
        "sources": [{
            "id": "paper",
            "title": "Loss-of-function BRCA1 variants impair homologous recombination repair",
            "type": "publication",
            "uri": "https://doi.org/10.1038/s41586-026-00001-1",
            "version": "2026-01",
            "retrieved_at": "2026-10-01T00:00:00Z",
            "sha256": fulltext_sha,
        }],
        "evidence": [{
            "source": "paper",
            "locator": "#p1",
            "text": (
                "Germline loss-of-function variants in BRCA1 abolish RAD51 focus formation "
                "and confer susceptibility to hereditary breast cancer in human carriers."
            ),
            "type": "publication_result",
            "method": "manual_curation",
            "scope": ["taxon:9606"],
        }],
    }
    import yaml

    (in_dir / "four.yaml").write_text(yaml.safe_dump([draft_yaml]), encoding="utf-8")
    (in_dir / "five.yml").write_text(yaml.safe_dump({"records": [draft_yaml]}), encoding="utf-8")

    loaded = reference.load_candidate_records(in_dir)
    assert len(loaded) == 5
    assert any(r["record_id"] == "bioev:from-draft" for r in loaded)

    # Group ID derivations and fallbacks
    assert reference.derive_group_id(rec_a) == "HGNC:1100"
    assert reference.derive_group_id(rec_a, group_key="subject") == "HGNC:1100"
    assert reference.derive_group_id(rec_a, group_key="object") == "MONDO:0007254"
    assert reference.derive_group_id(rec_a, group_key="source_uri") == "pmid:31234567"
    assert reference.derive_group_id(rec_a, group_key="statement.subject.label") == "BRCA1"

    no_subj = {"source_artifacts": [{"uri": "https://doi.org/10.1000/xyz"}], "record_id": "r1"}
    assert reference.derive_group_id(no_subj) == "doi:10.1000/xyz"
    assert reference.derive_group_id({"record_id": "r-only"}) == "r-only"
    assert reference.derive_group_id({}).startswith("group:")

    with pytest.raises(ValueError, match="group_key"):
        reference.derive_group_id(rec_a, group_key="  ")
    with pytest.raises(ValueError, match="missing group_key"):
        reference.derive_group_id(rec_a, group_key="statement.nonexistent")
    with pytest.raises(ValueError, match="does not exist"):
        reference.load_candidate_records(tmp_path / "missing_dir")
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(ValueError, match="No .json"):
        reference.load_candidate_records(empty_dir)


def test_layer_a_build_epistemic_boundary_and_provenance(tmp_path: Path) -> None:
    para = (
        "In humans, BRCA1 was associated with hereditary breast carcinoma. "
        "Preliminary data suggest that in humans, BRCA2 may be associated with hereditary breast carcinoma."
    )
    snap_dir, fulltext_sha = _make_jats_snapshot_dir(tmp_path / "snaps", paragraph_text=para)
    store = SnapshotStore.from_directory(snap_dir)
    grounders = [SourceBytesGrounder(store), LiteratureGrounder.from_directory(snap_dir)]

    strong_quote = "In humans, BRCA1 was associated with hereditary breast carcinoma."
    hedged_quote = "in humans, BRCA2 may be associated with hereditary breast carcinoma."

    # 1) Admitted on research_summary, blocked on knowledge_base (BEV010 requires human acceptance)
    rec_good = _lit_record("bioev:good-1", fulltext_sha=fulltext_sha, quote=strong_quote)
    # 2) Hedged quote -> verified against JATS, but BEV027 semantic support routes to review_queue
    rec_hedged = _lit_record(
        "bioev:hedged-1",
        fulltext_sha=fulltext_sha,
        subject_id="HGNC:1101",
        subject_label="BRCA2",
        quote=hedged_quote,
        uses=["research_summary"],
    )
    # 3) Contradicting evidence -> BEV004 review_required on both uses
    rec_conflict = _lit_record(
        "bioev:conflict-1", fulltext_sha=fulltext_sha, subject_id="HGNC:1103", quote=strong_quote, direction="contradicts"
    )
    # 4) LLM-only extraction -> BEV008 review_required
    rec_llm = _lit_record(
        "bioev:llm-1",
        fulltext_sha=fulltext_sha,
        subject_id="HGNC:1102",
        quote=strong_quote,
        method="llm_extraction",
        uses=["research_summary"],
    )
    # 5) Broken record with empty requested_uses -> SCHEMA/RECORD_INTEGRITY routed to review_queue
    rec_broken = {**rec_good, "record_id": "bioev:broken", "requested_uses": []}

    ledger_dir = tmp_path / "ledger"
    manifest = build_reference_standard(
        [rec_good, rec_hedged, rec_conflict, rec_llm, rec_broken],
        output_dir=ledger_dir,
        profile="literature-claim",
        grounders=grounders,
        semantic_support=True,
        recorded_at="2026-11-01T00:00:00Z",
    )

    assert manifest["counts"]["active"] == 1
    assert manifest["counts"]["revoked"] == 0
    assert manifest["counts"]["by_tier"]["human_gold"] == {"active": 0, "revoked": 0}
    assert manifest["counts"]["by_tier"]["source_verified"] == {"active": 1, "revoked": 0}
    assert manifest["counts"]["by_use"]["research_summary"]["active"] == 1
    assert manifest["counts"]["by_use"]["knowledge_base"]["active"] == 0

    ledger_rows = [
        json.loads(line)
        for line in (ledger_dir / "reference_standard.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(ledger_rows) == 1
    entry = ledger_rows[0]
    assert entry["tier"] == "source_verified"
    assert entry["tier"] != "human_gold"
    assert entry["status"] == "active"
    assert entry["requested_use"] == "research_summary"
    assert entry["group_id"] == "HGNC:1100"
    assert entry["evidport_citations"] == [f"evidence:cv_{'a' * 64}#p1"]
    assert entry["publication_uris"] == ["pmid:31234567"]
    assert len(entry["verified_quotes"]) == 1
    assert "BRCA1 was associated with hereditary breast carcinoma" in entry["verified_quotes"][0]["extracted_text"]
    assert entry["source_hashes"] == [fulltext_sha]
    assert entry["grounders"] == ["source-bytes", "literature"]
    assert entry["semantic_support_status"] == "completed"

    queue_rows = [
        json.loads(line)
        for line in (ledger_dir / "review_queue.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    codes_by_case = {(q["case_id"], q["requested_use"]): q["reason_codes"] for q in queue_rows}
    assert "BEV010" in codes_by_case[("bioev:good-1", "knowledge_base")]
    assert "BEV027" in codes_by_case[("bioev:hedged-1", "research_summary")]
    assert "BEV004" in codes_by_case[("bioev:conflict-1", "research_summary")]
    assert "BEV008" in codes_by_case[("bioev:llm-1", "research_summary")]
    assert ("bioev:broken", None) in codes_by_case

    # Refuses accidental overwrite without overwrite=True
    with pytest.raises(ValueError, match="already exists"):
        build_reference_standard([rec_good], output_dir=ledger_dir, profile="literature-claim", grounders=grounders)

    # Requiring grounding when no grounder is configured routes otherwise-admitted items to review_queue
    ungrounded_dir = tmp_path / "ungrounded_ledger"
    m_ungrounded = build_reference_standard(
        [_lit_record("bioev:no-grounder", fulltext_sha=fulltext_sha, uses=["research_summary"])],
        output_dir=ungrounded_dir,
        profile="literature-claim",
        grounders=(),
        require_grounding=True,
    )
    assert m_ungrounded["counts"]["active"] == 0
    q_ungrounded = json.loads((ungrounded_dir / "review_queue.jsonl").read_text(encoding="utf-8").strip())
    assert "UNGROUNDED" in q_ungrounded["reason_codes"]


def test_layer_a_idempotent_promote_and_automatic_revocations(tmp_path: Path) -> None:
    # 1) Retraction revocation (BEV019) via LiteratureGrounder sweep
    snap_dir, fulltext_sha = _make_jats_snapshot_dir(tmp_path / "snaps", retracted=False)
    grounders_t0 = [SourceBytesGrounder(SnapshotStore.from_directory(snap_dir)), LiteratureGrounder.from_directory(snap_dir)]
    rec_1 = _lit_record("bioev:paper-1", fulltext_sha=fulltext_sha, uses=["research_summary"])

    ledger_dir = tmp_path / "living_ledger"
    m0 = build_reference_standard(
        [rec_1], output_dir=ledger_dir, profile="literature-claim", grounders=grounders_t0, recorded_at="2026-11-01T00:00:00Z"
    )
    assert m0["counts"]["active"] == 1

    # Re-promoting exact same record is 100% idempotent (no duplicate row)
    m1 = promote_reference_standard(
        [rec_1], output_dir=ledger_dir, profile="literature-claim", grounders=grounders_t0, recorded_at="2026-11-02T00:00:00Z"
    )
    assert m1["counts"]["active"] == 1
    lines = (ledger_dir / "reference_standard.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1

    # Upstream metadata marks PMID 31234567 as Retracted Publication -> sweep flips active -> revoked!
    _make_jats_snapshot_dir(snap_dir, retracted=True)
    grounders_t2 = [SourceBytesGrounder(SnapshotStore.from_directory(snap_dir)), LiteratureGrounder.from_directory(snap_dir)]
    m2 = promote_reference_standard(
        None, output_dir=ledger_dir, profile="literature-claim", grounders=grounders_t2, recorded_at="2026-11-03T00:00:00Z"
    )
    assert m2["counts"]["active"] == 0
    assert m2["counts"]["revoked"] == 1
    revoked_entry = json.loads((ledger_dir / "reference_standard.jsonl").read_text(encoding="utf-8").strip())
    assert revoked_entry["status"] == "revoked"
    assert "BEV019" in revoked_entry["revocation_codes"]
    assert "BEV019" in revoked_entry["revocation_reason"]

    # 2) Snapshot corruption revocation (BEV014) via SourceBytesGrounder
    snap2 = tmp_path / "snaps2"
    snap2.mkdir()
    table_bytes = b"gene\tscore\nBRCA1\t0.98\n"
    table_sha = _sha(table_bytes)
    snap_file = snap2 / f"{table_sha}.tsv"
    snap_file.write_bytes(table_bytes)
    rec_table = {
        "record_id": "bioev:table-1",
        "profile_id": "general",
        "statement": {
            "id": "bioev:table-1/stmt",
            "subject": {"id": "HGNC:1100", "label": "BRCA1", "entity_type": "gene"},
            "predicate": "associated_with",
            "object": {"id": "MONDO:0007254", "label": "breast cancer", "entity_type": "disease"},
            "scope": ["taxon:9606"],
            "evidence_lines": [{"id": "bioev:table-1/l1", "direction": "supports", "evidence_item_ids": ["bioev:table-1/e1"]}],
            "statement_status": "proposed",
        },
        "source_artifacts": [{
            "id": "bioev:table-1/s1",
            "title": "Pinned gene table",
            "source_type": "dataset_snapshot",
            "version": "v1",
            "retrieved_at": "2026-10-01T00:00:00Z",
            "sha256": table_sha,
        }],
        "evidence_items": [{
            "id": "bioev:table-1/e1",
            "source_artifact_id": "bioev:table-1/s1",
            "locator": "gene=BRCA1",
            "extracted_text": "score=0.98",
            "evidence_type": "curated_annotation",
            "extraction_method": "deterministic_parser",
            "scope": ["taxon:9606"],
        }],
        "adjudications": [],
        "requested_uses": ["knowledge_base"],
    }
    ledger2 = tmp_path / "ledger2"
    store2 = SnapshotStore.from_directory(snap2)
    build_reference_standard(
        [rec_table],
        output_dir=ledger2,
        profile="general",
        grounders=[SourceBytesGrounder(store2), TableGrounder(store2, ["curated_annotation"])],
    )
    # Corrupt snapshot bytes under the frozen filename -> BEV014
    snap_file.write_bytes(b"corrupted bytes")
    m_corrupt = promote_reference_standard(
        None,
        output_dir=ledger2,
        profile="general",
        grounders=[SourceBytesGrounder(SnapshotStore.from_directory(snap2))],
    )
    assert m_corrupt["counts"]["active"] == 0 and m_corrupt["counts"]["revoked"] == 1
    rev2 = json.loads((ledger2 / "reference_standard.jsonl").read_text(encoding="utf-8").strip())
    assert rev2["status"] == "revoked" and "BEV014" in rev2["revocation_codes"]

    # 3) Observed hash drift revocation (BEV002) when incoming record reports drifted observed_sha256
    ledger3 = tmp_path / "ledger3"
    build_reference_standard([rec_table], output_dir=ledger3, profile="general")
    drifted_rec = {
        **rec_table,
        "source_artifacts": [{**rec_table["source_artifacts"][0], "observed_sha256": "b" * 64}],
    }
    m_drift = promote_reference_standard([drifted_rec], output_dir=ledger3, profile="general")
    assert m_drift["counts"]["active"] == 0 and m_drift["counts"]["revoked"] == 1
    rev3 = json.loads((ledger3 / "reference_standard.jsonl").read_text(encoding="utf-8").strip())
    assert rev3["status"] == "revoked" and "BEV002" in rev3["revocation_codes"]


def test_layer_b_init_gold_zero_leakage_blinding_and_import_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    snap_dir, fulltext_sha = _make_jats_snapshot_dir(tmp_path / "snaps")
    # Build 10 candidate records across 6 distinct gene groups (several multi-claim groups!)
    candidates: list[dict[str, Any]] = []
    # 3 multi-claim quarantined groups (2 records per gene)
    for g_idx in range(1, 4):
        gene_id = f"HGNC:200{g_idx}"
        candidates.append(
            _lit_record(
                f"bioev:q-{g_idx}-a",
                fulltext_sha=fulltext_sha,
                subject_id=gene_id,
                direction="contradicts",
                uses=["research_summary"],
            )
        )
        candidates.append(
            _lit_record(
                f"bioev:q-{g_idx}-b",
                fulltext_sha=fulltext_sha,
                subject_id=gene_id,
                object_id=f"MONDO:000800{g_idx}",
                method="llm_extraction",
                uses=["research_summary"],
            )
        )
    # 3 control (source_verified) groups
    for c_idx in range(1, 4):
        gene_id = f"HGNC:300{c_idx}"
        candidates.append(
            _lit_record(
                f"bioev:c-{c_idx}",
                fulltext_sha=fulltext_sha,
                subject_id=gene_id,
                uses=["research_summary"],
            )
        )

    kit_dir = tmp_path / "gold_kit"
    grounders = [SourceBytesGrounder(SnapshotStore.from_directory(snap_dir)), LiteratureGrounder.from_directory(snap_dir)]
    summary = init_gold_packet(
        candidates,
        output_dir=kit_dir,
        profile="literature-claim",
        grounders=grounders,
        project_name="BRCA Literature Pilot",
        seed=42,
        review_size=8,
        control_ratio=0.25,
        calibration_size=2,
    )
    assert summary["counts"]["cases"] == 8
    assert summary["counts"]["quarantined"] >= 1 and summary["counts"]["source_verified"] >= 1
    assert summary["counts"]["development"] >= 1 and summary["counts"]["test"] >= 1

    # Verify all 7 output files exist
    rev_pkt = kit_dir / "reviewer_packet"
    maint = kit_dir / "maintainer"
    for expected in ("packet.json", "RUBRIC.md", "review_app.html", "blinded_annotations.blank.csv"):
        assert (rev_pkt / expected).is_file()
    for expected in ("key.json", "predictions.csv", "manifest.draft.json"):
        assert (maint / expected).is_file()

    # Verify ZERO group leakage between development and test splits
    key = json.loads((maint / "key.json").read_text(encoding="utf-8"))
    dev_groups = {c["group_id"] for c in key["cases"].values() if c["split"] == "development"}
    test_groups = {c["group_id"] for c in key["cases"].values() if c["split"] == "test"}
    assert dev_groups and test_groups
    assert dev_groups.isdisjoint(test_groups)

    # Also verify that if a group has 2 records in the packet, both stay in the SAME split
    splits_per_group: dict[str, set[str]] = {}
    for c in key["cases"].values():
        splits_per_group.setdefault(c["group_id"], set()).add(c["split"])
    assert all(len(s) == 1 for s in splits_per_group.values())

    # Verify strict blinding of packet.json and review_app.html
    packet = json.loads((rev_pkt / "packet.json").read_text(encoding="utf-8"))
    reference.assert_packet_blinded(packet)
    packet_raw = (rev_pkt / "packet.json").read_text(encoding="utf-8")
    for leaked_term in ("BEV004", "BEV008", "quarantined", "source_verified", "bioev:q-", "bioev:c-", "llm_extraction"):
        assert leaked_term not in packet_raw

    with pytest.raises(ValueError, match="Unblinded or unknown"):
        reference.assert_packet_blinded({**packet, "overall_status": "admitted"})
    with pytest.raises(ValueError, match="Blinding violation"):
        bad_case = {**packet["cases"][0], "statement": {**packet["cases"][0]["statement"], "tier": "source_verified"}}
        reference.assert_packet_blinded({**packet, "cases": [bad_case]})

    # Test built-in fallback renderer path when reference_ui is unavailable
    monkeypatch.setitem(sys.modules, "bioevidence_validator.reference_ui", None)
    fallback_dir = tmp_path / "fallback_kit"
    init_gold_packet(candidates, output_dir=fallback_dir, profile="literature-claim", review_size=4, calibration_size=0)
    assert (fallback_dir / "reviewer_packet" / "review_app.html").is_file()
    monkeypatch.undo()

    # Test import_blinded_annotations error rejections (half-filled, unknown code, bad labels, empty)
    with (rev_pkt / "blinded_annotations.blank.csv").open(encoding="utf-8", newline="") as handle:
        blank_rows = list(csv.DictReader(handle))
    ann_out = tmp_path / "annotations.csv"

    # 1. Completely blank CSV fails cleanly
    with pytest.raises(ValueError, match="no completed annotation rows"):
        import_blinded_annotations(
            rev_pkt / "blinded_annotations.blank.csv",
            key_path=maint / "key.json",
            output_path=ann_out,
            reviewer_id="R1",
            reviewer_qualification="PhD Curator",
            annotated_at="2026-11-05T10:00:00Z",
        )
    assert not ann_out.exists()

    # 2. Half-filled row fails cleanly
    half_csv = tmp_path / "half.csv"
    half_rows = [{**blank_rows[0], "mapping_label": "correct"}, *blank_rows[1:]]
    review.write_csv(half_csv, half_rows, reference.BLINDED_EXPORT_COLUMNS)
    with pytest.raises(ValueError, match="half-filled"):
        import_blinded_annotations(
            half_csv,
            key_path=maint / "key.json",
            output_path=ann_out,
            reviewer_id="R1",
            reviewer_qualification="PhD Curator",
            annotated_at="2026-11-05T10:00:00Z",
        )

    # 3. Unknown case_code & invalid label fail cleanly
    unknown_csv = tmp_path / "unknown.csv"
    review.write_csv(
        unknown_csv,
        [{**blank_rows[0], "case_code": "CASE-999", "mapping_label": "correct", "admission_label": "admitted"}],
        reference.BLINDED_EXPORT_COLUMNS,
    )
    with pytest.raises(ValueError, match="unknown case_code"):
        import_blinded_annotations(
            unknown_csv,
            key_path=maint / "key.json",
            output_path=ann_out,
            reviewer_id="R1",
            reviewer_qualification="PhD Curator",
            annotated_at="2026-11-05T10:00:00Z",
        )

    bad_label_csv = tmp_path / "bad_label.csv"
    review.write_csv(
        bad_label_csv,
        [{**blank_rows[0], "mapping_label": "maybe", "admission_label": "admitted"}],
        reference.BLINDED_EXPORT_COLUMNS,
    )
    with pytest.raises(ValueError, match="mapping_label must be one of"):
        import_blinded_annotations(
            bad_label_csv,
            key_path=maint / "key.json",
            output_path=ann_out,
            reviewer_id="R1",
            reviewer_qualification="PhD Curator",
            annotated_at="2026-11-05T10:00:00Z",
        )

    # 4. Valid two-reviewer import (R1 via CSV metadata columns, R2 via CLI/kwarg overrides with 1 disagreement)
    r1_rows = []
    r2_rows = []
    for idx, row in enumerate(blank_rows):
        c_info = key["cases"][row["case_code"]]
        val_pred = c_info["validator_decisions"][row["requested_use"]]
        r1_rows.append({
            **row,
            "mapping_label": "correct",
            "mapping_rationale": "Matches statement scope.",
            "admission_label": val_pred,
            "admission_rationale": "Consistent with rubric.",
            "evidence_refs_json": json.dumps([f"{c_info['case_id']}/ev/1"]),
            "minutes_spent": "2.5",
            "reviewer_id": "R1",
            "reviewer_qualification": "Clinical Biocurator",
            "annotated_at": "2026-11-05T12:00:00Z",
        })
        r2_adm = ("rejected" if val_pred != "rejected" else "review_required") if idx == 0 else val_pred
        r2_rows.append({
            **row,
            "mapping_label": "correct",
            "mapping_rationale": "Checked primary quote.",
            "admission_label": r2_adm,
            "admission_rationale": "Independent assessment.",
            "evidence_refs_json": json.dumps([f"{c_info['case_id']}/ev/1"]),
            "minutes_spent": "3.0",
            "reviewer_id": "ignored_by_override",
            "reviewer_qualification": "ignored",
            "annotated_at": "2020-01-01",
        })

    r1_csv = tmp_path / "r1.csv"
    r2_csv = tmp_path / "r2.csv"
    review.write_csv(r1_csv, r1_rows, reference.BLINDED_EXPORT_COLUMNS)
    review.write_csv(r2_csv, r2_rows, reference.BLINDED_EXPORT_COLUMNS)

    res1 = import_blinded_annotations(r1_csv, key_path=maint / "key.json", output_path=ann_out)
    assert res1["imported_rows"] == len(blank_rows) and res1["total_rows"] == len(blank_rows)

    # Duplicate import of R1 must fail without modifying annotations.csv
    before_bytes = ann_out.read_bytes()
    with pytest.raises(ValueError, match="twice"):
        import_blinded_annotations(r1_csv, key_path=maint / "key.json", output_path=ann_out)
    assert ann_out.read_bytes() == before_bytes

    res2 = import_blinded_annotations(
        r2_csv,
        key_path=maint / "key.json",
        output_path=ann_out,
        reviewer_id="R2",
        reviewer_qualification="Senior Geneticist",
        annotated_at="2026-11-06T09:30:00Z",
    )
    assert res2["total_rows"] == 2 * len(blank_rows)

    # Full compatibility with `bioevidence review check`, `agreement`, `adjudication-sheet`, and `score`
    assert main(["review", "check", str(ann_out)]) == 0
    agree_json = tmp_path / "agreement.json"
    assert main(["review", "agreement", str(ann_out), "--output", str(agree_json)]) == 0
    agree_data = json.loads(agree_json.read_text(encoding="utf-8"))
    assert agree_data["reviewers"] == ["R1", "R2"]

    adj_csv = tmp_path / "adjudications.csv"
    assert main(["review", "adjudication-sheet", str(ann_out), "--output", str(adj_csv)]) == 0
    with adj_csv.open(encoding="utf-8", newline="") as handle:
        adj_rows = list(csv.DictReader(handle))
    assert len(adj_rows) == 1
    for r in adj_rows:
        r.update(
            mapping_label="correct",
            admission_label="review_required",
            adjudicator_id="ADJ1",
            adjudicated_at="2026-11-07T00:00:00Z",
            mapping_rationale="Confirmed gene/disease mapping.",
            admission_rationale="Contradicting/LLM evidence requires expert review.",
            evidence_refs_json='["packet"]',
        )
    review.write_csv(adj_csv, adj_rows, review.ADJUDICATION_COLUMNS)

    score_json = tmp_path / "score.json"
    assert main([
        "review", "score",
        "--annotations", str(ann_out),
        "--adjudications", str(adj_csv),
        "--predictions", str(maint / "predictions.csv"),
        "--output", str(score_json),
    ]) == 0
    score_data = json.loads(score_json.read_text(encoding="utf-8"))
    assert "validator" in score_data["methods"]


def test_unified_two_tier_freeze_and_cli_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    snap_dir, fulltext_sha = _make_jats_snapshot_dir(tmp_path / "snaps")
    candidates = [
        _lit_record(f"bioev:sv-{i}", fulltext_sha=fulltext_sha, subject_id=f"HGNC:40{i:02d}", uses=["research_summary"])
        for i in range(1, 7)
    ] + [
        _lit_record(
            f"bioev:qr-{i}",
            fulltext_sha=fulltext_sha,
            subject_id=f"HGNC:50{i:02d}",
            direction="contradicts",
            uses=["research_summary"],
        )
        for i in range(1, 4)
    ]
    cand_file = tmp_path / "candidates.json"
    cand_file.write_text(json.dumps(candidates), encoding="utf-8")

    # 1) CLI `reference build` + `reference promote`
    ledger_dir = tmp_path / "ledger"
    assert main([
        "reference", "build", str(cand_file),
        "--output-dir", str(ledger_dir),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_dir),
        "--recorded-at", "2026-11-01T00:00:00Z",
    ]) == 0
    assert main([
        "reference", "promote", str(cand_file),
        "--output-dir", str(ledger_dir),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_dir),
        "--recorded-at", "2026-11-02T00:00:00Z",
    ]) == 0

    # 2) CLI `reference init-gold`
    kit_dir = tmp_path / "kit"
    assert main([
        "reference", "init-gold", str(cand_file),
        "--output-dir", str(kit_dir),
        "--profile", "literature-claim",
        "--snapshot-dir", str(snap_dir),
        "--project-name", "CLI E2E Demo",
        "--seed", "99",
        "--review-size", "6",
        "--control-ratio", "0.5",
        "--calibration-size", "2",
    ]) == 0

    key = json.loads((kit_dir / "maintainer" / "key.json").read_text(encoding="utf-8"))
    with (kit_dir / "reviewer_packet" / "blinded_annotations.blank.csv").open(encoding="utf-8", newline="") as handle:
        blank = list(csv.DictReader(handle))

    # Overturn one source_verified control in human review to verify freeze excludes overturned controls from Tier 2!
    control_codes = [code for code, info in key["cases"].items() if info["stratum"] == "source_verified"]
    overturned_code = control_codes[0]

    ann_csv = tmp_path / "annotations.csv"
    for reviewer in ("R1", "R2"):
        filled = []
        for row in blank:
            c_info = key["cases"][row["case_code"]]
            adm = (
                "rejected"
                if row["case_code"] == overturned_code
                else c_info["validator_decisions"][row["requested_use"]]
            )
            filled.append({
                **row,
                "mapping_label": "incorrect" if row["case_code"] == overturned_code else "correct",
                "mapping_rationale": "Reviewed against JATS full text.",
                "admission_label": adm,
                "admission_rationale": "Rubric check.",
                "evidence_refs_json": '["packet"]',
                "minutes_spent": "2.0",
            })
        r_file = tmp_path / f"{reviewer}.csv"
        review.write_csv(r_file, filled, reference.BLINDED_EXPORT_COLUMNS)
        assert main([
            "reference", "import-annotations", str(r_file),
            "--key", str(kit_dir / "maintainer" / "key.json"),
            "--output", str(ann_csv),
            "--reviewer-id", reviewer,
            "--qualification", "Curator",
            "--annotated-at", "2026-11-08T00:00:00Z",
        ]) == 0

    # 3) Prepare Clopper-Pearson audit sample + audit annotations on predictions.csv
    audit_dir = tmp_path / "audit"
    assert main([
        "review", "audit-sample",
        "--predictions", str(kit_dir / "maintainer" / "predictions.csv"),
        "--method", "validator",
        "--use", "research_summary",
        "--size", "3",
        "--controls", "1",
        "--seed", "7",
        "--profile-id", "literature-claim",
        "--output-dir", str(audit_dir),
    ]) == 0
    with (audit_dir / "audit_sheet.csv").open(encoding="utf-8", newline="") as handle:
        audit_sheet = list(csv.DictReader(handle))
    audit_filled = [
        {
            **r,
            "annotation_id": f"AUD1:{r['case_id']}:{r['requested_use']}",
            "reviewer_id": "AUD1",
            "reviewer_qualification": "Auditor",
            "annotated_at": "2026-11-09T00:00:00Z",
            "mapping_label": "correct",
            "mapping_rationale": "ok",
            "admission_label": "admitted" if "sv-" in r["case_id"] else "review_required",
            "admission_rationale": "ok",
            "evidence_refs_json": '["packet"]',
            "minutes_spent": "1.5",
        }
        for r in audit_sheet
    ]
    audit_ann_csv = tmp_path / "audit_annotations.csv"
    review.write_csv(audit_ann_csv, audit_filled, review.ANNOTATION_COLUMNS + review.OPTIONAL_ANNOTATION_COLUMNS)

    # 4) CLI `reference freeze` combining human_gold + source_verified + Clopper-Pearson bound
    frozen_dir = tmp_path / "frozen_release"
    assert main([
        "reference", "freeze",
        "--output-dir", str(frozen_dir),
        "--dataset-id", "brca-two-tier",
        "--version", "1.0.0",
        "--frozen-at", "2026-11-10T00:00:00Z",
        "--ledger", str(ledger_dir),
        "--annotations", str(ann_csv),
        "--draft-manifest", str(kit_dir / "maintainer" / "manifest.draft.json"),
        "--key", str(kit_dir / "maintainer" / "key.json"),
        "--audit-manifest", str(audit_dir / "audit_manifest.json"),
        "--audit-annotations", str(audit_ann_csv),
        "--audit-adjudications", str(tmp_path / "audit_empty_adj.csv"),
    ]) == 3  # missing audit_empty_adj.csv fails cleanly before we create it
    audit_empty_adj = tmp_path / "audit_empty_adj.csv"
    review.write_csv(audit_empty_adj, [], review.ADJUDICATION_COLUMNS)
    assert main([
        "reference", "freeze",
        "--output-dir", str(frozen_dir),
        "--dataset-id", "brca-two-tier",
        "--version", "1.0.0",
        "--frozen-at", "2026-11-10T00:00:00Z",
        "--ledger", str(ledger_dir),
        "--annotations", str(ann_csv),
        "--draft-manifest", str(kit_dir / "maintainer" / "manifest.draft.json"),
        "--key", str(kit_dir / "maintainer" / "key.json"),
        "--audit-manifest", str(audit_dir / "audit_manifest.json"),
        "--audit-annotations", str(audit_ann_csv),
        "--audit-adjudications", str(audit_empty_adj),
    ]) == 0

    ref_std = json.loads((frozen_dir / "reference_standard.json").read_text(encoding="utf-8"))
    manifest = json.loads((frozen_dir / "manifest.json").read_text(encoding="utf-8"))

    assert ref_std["tier_counts"] == {"human_gold": 6, "source_verified": 5}
    assert ref_std["overturned_by_human_gold_excluded"] == 1
    assert all(e["tier"] == "human_gold" for e in ref_std["tiers"]["human_gold"])
    assert all(e["tier"] == "source_verified" for e in ref_std["tiers"]["source_verified"])
    assert ref_std["agreement"]["reviewers"] == ["R1", "R2"]
    assert ref_std["source_verified_audit"]["admitted_error_upper_bound"] == audit.upper_bound(0, 3)
    assert manifest["reference_standard_sha256"] == review.sha256_file(frozen_dir / "reference_standard.json")
    assert len(manifest["manifest_sha256"]) == 64

    # 5) Refuses to label tampered unreviewed ledger entries as human_gold
    tampered_ledger = tmp_path / "tampered.jsonl"
    raw_entry = json.loads((ledger_dir / "reference_standard.jsonl").read_text(encoding="utf-8").splitlines()[0])
    raw_entry["tier"] = "human_gold"
    tampered_ledger.write_text(json.dumps(raw_entry) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Refusing to freeze unreviewed ledger entry"):
        freeze_reference_standard(
            output_dir=tmp_path / "bad_freeze",
            dataset_id="bad",
            version="0.1",
            ledger_path=tampered_ledger,
        )

    # 6) CLI input-overwrite protection returns exit code 3 without traceback
    capsys.readouterr()
    assert main(["reference", "build", str(cand_file), "--output-dir", str(cand_file)]) == 3
    err = json.loads(capsys.readouterr().err)
    assert err["error"] == "input_or_execution_error"

    before_ann = ann_csv.read_bytes()
    assert main([
        "reference", "import-annotations", str(ann_csv),
        "--key", str(kit_dir / "maintainer" / "key.json"),
        "--output", str(ann_csv),
    ]) == 3
    assert ann_csv.read_bytes() == before_ann


def test_defensive_validations_and_freeze_modes(tmp_path: Path) -> None:
    snap_dir, fulltext_sha = _make_jats_snapshot_dir(tmp_path / "snaps")
    rec_1 = _lit_record("bioev:d1", fulltext_sha=fulltext_sha, subject_id="HGNC:1100", uses=["research_summary"])
    rec_2 = _lit_record("bioev:d2", fulltext_sha=fulltext_sha, subject_id="HGNC:1100", uses=["research_summary"])

    # JSON/JSONL/YAML malformed inputs
    syntax_json = tmp_path / "syntax.json"
    syntax_json.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid JSON"):
        reference.load_candidate_records(syntax_json)

    single_yaml = tmp_path / "single_rec.yaml"
    import yaml
    single_yaml.write_text(yaml.safe_dump(rec_1), encoding="utf-8")
    assert len(reference.load_candidate_records(single_yaml)) == 1

    single_json = tmp_path / "single_rec.json"
    single_json.write_text(json.dumps({k: v for k, v in rec_1.items() if k != "record_id"}), encoding="utf-8")
    loaded_no_id = reference.load_candidate_records(single_json)
    assert len(loaded_no_id) == 1
    assert reference._case_id_for_record(loaded_no_id[0], "a" * 64).startswith("record:")

    bad_json = tmp_path / "dup.json"
    bad_json.write_text('{"a": 1, "a": 2}', encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        reference.load_candidate_records(bad_json)

    nan_json = tmp_path / "nan.json"
    nan_json.write_text('{"a": NaN}', encoding="utf-8")
    with pytest.raises(ValueError, match="Non-finite JSON"):
        reference.load_candidate_records(nan_json)

    deep_json = tmp_path / "deep.json"
    deep_json.write_text("[" * 102 + "]" * 102, encoding="utf-8")
    with pytest.raises(ValueError, match="nesting exceeds"):
        reference.load_candidate_records(deep_json)

    bad_jsonl = tmp_path / "bad.jsonl"
    bad_jsonl.write_text("[1, 2]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="JSONL entry must be an object"):
        reference.load_candidate_records(bad_jsonl)

    scalar_json = tmp_path / "scalar.json"
    scalar_json.write_text("42", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON input must be"):
        reference.load_candidate_records(scalar_json)

    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("broken: [", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid YAML"):
        reference.load_candidate_records(bad_yaml)

    scalar_yaml = tmp_path / "scalar.yaml"
    scalar_yaml.write_text("hello\n", encoding="utf-8")
    with pytest.raises(ValueError, match="YAML input must be"):
        reference.load_candidate_records(scalar_yaml)

    with pytest.raises(ValueError, match="candidate record must be a mapping"):
        reference.load_candidate_records([123])  # type: ignore[list-item]

    with pytest.raises(ValueError, match="no source URI"):
        reference.derive_group_id({"source_artifacts": [{}]}, group_key="source_uri")
    with pytest.raises(ValueError, match="blank or non-string"):
        reference.derive_group_id({**rec_1, "record_id": "   "}, group_key="record_id")

    # Custom lightweight grounder & mock evidence-library grounder branch
    class CustomIdentifierGrounder:
        name = "custom-id"

        def check(self, record: dict[str, Any]) -> list[Any]:
            return []

    class MockEvidenceLibGrounder:
        name = "evidence-library"

        def __init__(self) -> None:
            self.last_checks: list[dict[str, Any]] = []

        def check_with_verified_quotes(self, record: dict[str, Any]) -> tuple[list[Any], set[str]]:
            item_id = record["evidence_items"][0]["id"]
            self.last_checks = [{"evidence_item_id": item_id, "verified": True}]
            return [], {item_id}

        def check(self, record: dict[str, Any]) -> list[Any]:
            return []

        def verified_items(self, record: dict[str, Any]) -> set[str]:
            return {record["evidence_items"][0]["id"]}

    lib_ledger = tmp_path / "lib_ledger"
    m_lib = build_reference_standard(
        [rec_1],
        output_dir=lib_ledger,
        profile="literature-claim",
        grounders=[CustomIdentifierGrounder(), MockEvidenceLibGrounder()],
    )
    assert m_lib["counts"]["active"] == 1

    # Incoming cross-record BEV019 retraction signal revokes active entry sharing the same publication URI
    retracted_snap, _ = _make_jats_snapshot_dir(tmp_path / "ret_snaps", retracted=True)
    rec_same_paper = _lit_record(
        "bioev:d-other", fulltext_sha=fulltext_sha, subject_id="HGNC:1109", uses=["research_summary"]
    )
    m_ret = promote_reference_standard(
        [rec_same_paper],
        output_dir=lib_ledger,
        profile="literature-claim",
        grounders=[LiteratureGrounder.from_directory(retracted_snap)],
    )
    assert m_ret["counts"]["revoked"] == 1

    with pytest.raises(ValueError, match="No candidate records"):
        build_reference_standard([], output_dir=tmp_path / "empty_build")
    with pytest.raises(ValueError, match="Nothing to promote"):
        promote_reference_standard(None, output_dir=tmp_path / "empty_promote")

    # Tampered ledger in promote
    bad_ledger_dir = tmp_path / "bad_ledger_dir"
    bad_ledger_dir.mkdir()
    (bad_ledger_dir / "reference_standard.jsonl").write_text(json.dumps({"tier": "human_gold"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="only stores tier='source_verified'"):
        promote_reference_standard([rec_1], output_dir=bad_ledger_dir, profile="literature-claim")

    # init_gold_packet parameter & structural guards
    for kwargs, msg in [
        ({"review_size": 0}, "review_size"),
        ({"control_ratio": 1.5}, "control_ratio"),
        ({"calibration_size": -1}, "calibration_size"),
        ({"method_name": "  "}, "method_name"),
    ]:
        with pytest.raises(ValueError, match=msg):
            init_gold_packet([rec_1], output_dir=tmp_path / "bad_kit", profile="literature-claim", **kwargs)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="No candidate records"):
        init_gold_packet([], output_dir=tmp_path / "empty_kit", profile="literature-claim")

    # Single group split across calibration and test must refuse rather than leak
    with pytest.raises(ValueError, match="single group_id"):
        init_gold_packet(
            [rec_1, rec_2],
            output_dir=tmp_path / "single_grp",
            profile="literature-claim",
            review_size=2,
            calibration_size=1,
        )

    # All-calibration packet (calibration_size >= total) and conflicting record_id check
    all_cal_dir = tmp_path / "all_cal"
    s_cal = init_gold_packet(
        [rec_1, rec_2],
        output_dir=all_cal_dir,
        profile="literature-claim",
        review_size=2,
        calibration_size=5,
    )
    assert s_cal["counts"]["development"] == 2 and s_cal["counts"]["test"] == 0
    with pytest.raises(ValueError, match="already holds a gold-standard packet"):
        init_gold_packet([rec_1], output_dir=all_cal_dir, profile="literature-claim")

    conflict_rec = {**rec_2, "record_id": "bioev:d1", "statement": {**rec_2["statement"], "predicate": "contributes_to"}}
    with pytest.raises(ValueError, match="Conflicting candidate records"):
        init_gold_packet([rec_1, conflict_rec], output_dir=tmp_path / "conf_id", profile="literature-claim")

    with pytest.raises(ValueError, match="structural validation"):
        init_gold_packet([{**rec_1, "requested_uses": []}], output_dir=tmp_path / "bad_struct", profile="literature-claim")

    # assert_packet_blinded structural checks
    for bad_pkt, match_str in [
        ("not-a-dict", "Packet must be a dictionary"),
        ({k: None for k in reference.ALLOWED_PACKET_TOP_KEYS}, "must be a list"),
        ({**{k: None for k in reference.ALLOWED_PACKET_TOP_KEYS}, "cases": ["x"]}, "must be a dictionary"),
        ({**{k: None for k in reference.ALLOWED_PACKET_TOP_KEYS}, "cases": [{"extra": 1}]}, "unknown case keys"),
        (
            {
                **{k: None for k in reference.ALLOWED_PACKET_TOP_KEYS},
                "cases": [{k: "bad" for k in reference.ALLOWED_PACKET_CASE_KEYS}],
            },
            "Invalid blinded packet split",
        ),
    ]:
        with pytest.raises(ValueError, match=match_str):
            reference.assert_packet_blinded(bad_pkt)  # type: ignore[arg-type]

    # import_blinded_annotations validation checks (bad admission, missing metadata, dup in CSV, bad ISO, bad mins)
    key_obj = json.loads((all_cal_dir / "maintainer" / "key.json").read_text(encoding="utf-8"))
    with (all_cal_dir / "reviewer_packet" / "blinded_annotations.blank.csv").open(encoding="utf-8", newline="") as handle:
        blank = list(csv.DictReader(handle))
    base_valid = {
        **blank[0],
        "mapping_label": "correct",
        "admission_label": "admitted",
        "evidence_refs_json": '["CASE-001:ev-1"]',
        "minutes_spent": "1.0",
        "reviewer_id": "R1",
        "reviewer_qualification": "Curator",
        "annotated_at": "2026-11-01T00:00:00Z",
    }

    for mutated_rows, err_match in [
        ([{**base_valid, "requested_use": "knowledge_base"}], "is not part of"),
        ([{**base_valid, "admission_label": "bogus"}], "admission_label must be"),
        ([{**base_valid, "reviewer_id": ""}], "missing required reviewer metadata"),
        ([base_valid, base_valid], "duplicate row"),
        ([{**base_valid, "annotated_at": "not-a-date"}], "ISO 8601"),
        ([{**base_valid, "minutes_spent": "-2"}], "minutes_spent"),
        ([blank[0], base_valid], None),  # partial return with skipped blank row succeeds!
    ]:
        csv_p = tmp_path / "case_check.csv"
        review.write_csv(csv_p, mutated_rows, reference.BLINDED_EXPORT_COLUMNS)
        if err_match is not None:
            with pytest.raises(ValueError, match=err_match):
                import_blinded_annotations(csv_p, key_path=key_obj, output_path=tmp_path / "out_err.csv")
        else:
            ok_res = import_blinded_annotations(csv_p, key_path=key_obj, output_path=tmp_path / "partial_ok.csv")
            assert ok_res["skipped_blank_rows"] == 1 and ok_res["imported_rows"] == 1

    with pytest.raises(ValueError, match="Invalid maintainer key"):
        import_blinded_annotations(csv_p, key_path={}, output_path=tmp_path / "bad_key_out.csv")
    with pytest.raises(ValueError, match="overwrite maintainer/key.json"):
        import_blinded_annotations(
            csv_p,
            key_path=all_cal_dir / "maintainer" / "key.json",
            output_path=all_cal_dir / "maintainer" / "key.json",
        )

    # freeze_reference_standard single-tier modes (source_verified-only with revoked excluded, and human_gold-only)
    sv_only_dir = tmp_path / "sv_only_freeze"
    m_sv = freeze_reference_standard(
        output_dir=sv_only_dir,
        dataset_id="sv-only",
        version="0.1.0",
        ledger_path=lib_ledger,
        extra_files=[bad_json],
    )
    assert m_sv["tier_counts"] == {"human_gold": 0, "source_verified": 0}
    assert m_sv["source_verified_revoked_excluded"] == 1
    assert "no human_gold labels" in m_sv["reference_type"]

    hg_only_dir = tmp_path / "hg_only_freeze"
    empty_adj = tmp_path / "empty_adj.csv"
    review.write_csv(empty_adj, [], review.ADJUDICATION_COLUMNS)
    m_hg = freeze_reference_standard(
        output_dir=hg_only_dir,
        dataset_id="hg-only",
        version="0.1.0",
        annotations_path=tmp_path / "partial_ok.csv",
        adjudications_path=empty_adj,
        min_reviewers=1,
    )
    assert m_hg["tier_counts"] == {"human_gold": 1, "source_verified": 0}
    assert m_hg["reference_type"] == "single-reviewer reference set"

    with pytest.raises(ValueError, match="already holds a frozen"):
        freeze_reference_standard(
            output_dir=hg_only_dir,
            dataset_id="hg-only",
            version="0.1.0",
            annotations_path=tmp_path / "partial_ok.csv",
            min_reviewers=1,
        )
    no_jsonl_dir = tmp_path / "no_jsonl_dir"
    no_jsonl_dir.mkdir()
    alias_input = tmp_path / "alias_freeze_dir" / "reference_standard.json"
    alias_input.parent.mkdir()
    alias_input.write_text(json.dumps(rec_1), encoding="utf-8")
    for f_kwargs, f_match in [
        ({"dataset_id": "", "version": "1", "ledger_path": lib_ledger}, "nonblank"),
        ({"dataset_id": "d", "version": "1"}, "Supply at least one"),
        ({"dataset_id": "d", "version": "1", "ledger_path": lib_ledger, "audit_manifest_path": bad_json}, "together"),
        ({"dataset_id": "d", "version": "1", "ledger_path": tmp_path / "empty_dir_no_jsonl"}, "does not exist"),
        ({"dataset_id": "d", "version": "1", "ledger_path": no_jsonl_dir}, "does not contain"),
    ]:
        with pytest.raises(ValueError, match=f_match):
            freeze_reference_standard(output_dir=tmp_path / "f_err", **f_kwargs)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="must not overwrite any input"):
        freeze_reference_standard(
            output_dir=alias_input.parent,
            dataset_id="d",
            version="1",
            ledger_path=lib_ledger,
            extra_files=[alias_input],
            overwrite=True,
        )

    # CLI output-inside-input-directory protection
    in_records_dir = tmp_path / "in_records_dir"
    in_records_dir.mkdir()
    (in_records_dir / "r.json").write_text(json.dumps(rec_1), encoding="utf-8")
    assert main([
        "reference", "build", str(in_records_dir),
        "--output-dir", str(in_records_dir / "nested_out"),
        "--profile", "literature-claim",
    ]) == 3

