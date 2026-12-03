"""Regression tests for parser, grounding, and audit edge cases."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from bioevidence_validator import cli
from bioevidence_validator.audit import audit_score
from bioevidence_validator.crosscheck import ReferenceGrounder
from bioevidence_validator.engine import evaluate_profile, load_profile, profile_path
from bioevidence_validator.grounding import SnapshotStore, SourceBytesGrounder
from bioevidence_validator.identifiers import Assemblies, Genes, Ontology, pairs
from bioevidence_validator.literature import identifier, quote_in
from bioevidence_validator.tables import TableGrounder, parse_table, same_value


def _minimal_record(sha256: str, *, observed_sha256: str | None = None,
                    locator: str = "cluster=3;gene=CD8A;", extracted_text: str | None = "   ") -> dict:
    source: dict = {
        "id": "src-1",
        "title": "Marker table",
        "source_type": "dataset_snapshot",
        "version": "1",
        "retrieved_at": "2026-01-01T00:00:00Z",
        "sha256": sha256,
    }
    if observed_sha256 is not None:
        source["observed_sha256"] = observed_sha256
    item: dict = {
        "id": "ev-1",
        "source_artifact_id": "src-1",
        "locator": locator,
        "evidence_type": "marker_gene",
        "extraction_method": "deterministic_parser",
        "scope": ["NCBITaxon:9606"],
    }
    if extracted_text is not None:
        item["extracted_text"] = extracted_text
    return {
        "record_id": "bioev:edge-1",
        "profile_id": "general",
        "statement": {
            "id": "bioev:edge-1/statement",
            "subject": {"id": "cluster:3", "label": "Cluster 3", "entity_type": "cell_cluster"},
            "predicate": "associated_with",
            "object": {"id": "CL:0000625", "label": "CD8 T cell", "entity_type": "cell_type"},
            "scope": ["NCBITaxon:9606"],
            "evidence_lines": [{"id": "line-1", "direction": "supports", "evidence_item_ids": ["ev-1"]}],
            "statement_status": "proposed",
        },
        "source_artifacts": [source],
        "evidence_items": [item],
        "adjudications": [],
        "requested_uses": ["research_summary"],
    }


def test_quote_in_does_not_truncate_decimal_numbers():
    assert not quote_in("The adjusted p-value was 0.", "The adjusted p-value was 0.49.")
    assert not quote_in("Tumor size dropped by 12.", "Tumor size dropped by 12.8%.")
    assert quote_in("The adjusted p-value was 0.01.", "The adjusted p-value was 0.01 (Table 2).")
    assert quote_in("The adjusted p-value was 0.01.", "The adjusted p-value was 0.01; controls were unchanged.")
    assert quote_in("Patients did not respond at relapse.", "Patients did not respond at relapse.16 The next cohort...")
    assert quote_in("Patients did not respond at relapse.", "Patients did not respond at relapse (Table 1).16 Next...")


def test_identifier_rejects_non_ascii_digits_and_accepts_http_dx_doi():
    assert identifier("pmid:²") is None
    assert identifier("pmid:١٢٣") is None
    assert identifier("pmid:12345") == "pmid:12345"
    assert identifier("http://dx.doi.org/10.1000/XYZ") == "doi:10.1000/xyz"


def test_tables_bom_extra_columns_overflow_and_whitespace_claims():
    bom_table = "\ufeffcluster\tgene\tpadj\n3\tCD8A\t0.01\textra_cell\n".encode()
    columns, rows = parse_table(bom_table)
    assert columns == ["cluster", "gene", "padj"]
    assert rows == [{"cluster": "3", "gene": "CD8A", "padj": "0.01"}]
    assert same_value("1e1000000", "1") is False
    assert same_value("1e-1000000", "0") is False

    sha = hashlib.sha256(bom_table).hexdigest()
    grounder = TableGrounder(SnapshotStore({sha: lambda: bom_table}), ["marker_gene"])
    record = _minimal_record(sha, locator="cluster=3;gene=CD8A;", extracted_text="   ")
    assert grounder.check(record) == []
    assert grounder.verified_items(record) == {"ev-1"}


def test_pairs_trailing_semicolon_and_cyclic_obo_ancestors():
    assert pairs("cluster=3;gene=CD8A;") == {"cluster": "3", "gene": "CD8A"}
    assert pairs("cluster=3; gene=CD8A; ") == {"cluster": "3", "gene": "CD8A"}
    assert pairs(";") == {}
    assert pairs("cluster=3;;gene=CD8A") == {}

    cyclic_obo = (
        b"ontology: test\n\n"
        b"[Term]\nid: TEST:1\nname: one\nis_a: TEST:2\n\n"
        b"[Term]\nid: TEST:2\nname: two\nis_a: TEST:1\n"
    )
    ont = Ontology.from_obo(cyclic_obo)
    assert ont.ancestors("TEST:1") == frozenset({"TEST:1", "TEST:2"})
    assert ont.related("TEST:1", "TEST:2")


def test_bom_tables_for_hgnc_assemblies_and_reference_grounder():
    hgnc = "\ufeffhgnc_id\tsymbol\tprev_symbol\talias_symbol\nHGNC:1100\tBRCA1\t\t\n".encode()
    assert Genes.from_hgnc(hgnc).problem("BRCA1") is None

    report = "\ufeff# Assembly name: GRCh38.p14\n1\tassembled-molecule\t1\tChromosome\tCM000663.2\t=\tNC_000001.11\tPrimary\t248956422\n".encode()
    assert Assemblies.from_reports([report]).sequences["NC_000001.11"] == ("GRCh38", "1", 248956422)

    ref_tsv = "\ufeffsubject\tpredicate\tobject\nCD8A\tmarker_of\tCL:0000625\n".encode()
    ref = ReferenceGrounder.from_table(ref_tsv, label="test", evidence_key="gene", relation="marker_of")
    assert len(ref.assertions) == 1


def test_uppercase_sha256_accepted_in_snapshot_store_and_engine():
    blob = b"cluster\tgene\n3\tCD8A\n"
    sha_lower = hashlib.sha256(blob).hexdigest()
    sha_upper = sha_lower.upper()
    store = SnapshotStore({sha_lower: lambda: blob})
    assert store.verified(sha_upper)
    assert store.get(sha_upper) == blob

    record = _minimal_record(sha_upper, observed_sha256=sha_lower, extracted_text=None)
    profile = load_profile(profile_path("general").read_bytes())
    assert evaluate_profile(record, profile) == []
    assert SourceBytesGrounder(store).check(record) == []


@pytest.mark.parametrize("bad_minutes", ["nan", "inf", "-inf", "-5"])
def test_audit_score_rejects_non_finite_or_negative_minutes(bad_minutes: str):
    sha = "a" * 64
    manifest = {
        "method": "bioevidence",
        "requested_use": "research_summary",
        "seed": 1,
        "population": {"admitted": 1},
        "sampled": {"c1": {"route": "admitted", "record_sha256": sha, "profile_sha256": sha}},
    }
    final = {
        ("c1", "research_summary"): {
            "record_sha256": sha,
            "profile_sha256": sha,
            "admission_label": "admitted",
            "mapping_label": "correct",
        }
    }
    annotations = [{"case_id": "c1", "requested_use": "research_summary", "minutes_spent": bad_minutes}]
    with pytest.raises(ValueError, match="finite and non-negative"):
        audit_score(manifest, final, annotations)


def test_cli_validate_accepts_utf8_bom_json(tmp_path: Path):
    sha = "a" * 64
    record = _minimal_record(sha, extracted_text=None)
    path = tmp_path / "bom_record.json"
    path.write_bytes(("\ufeff" + json.dumps(record)).encode("utf-8"))
    assert cli.main(["validate", str(path)]) == 0
