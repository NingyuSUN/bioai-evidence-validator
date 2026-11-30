"""Every community profile folder is complete, and each example case meets its expected outcome."""
from pathlib import Path

import pytest
import yaml

from bioevidence_validator import build_record, load_draft, validate_record
from bioevidence_validator.engine import load_profile

GALLERY = Path(__file__).resolve().parents[1] / "community" / "profiles"
FOLDERS = sorted(p.parent for p in GALLERY.glob("*/profile.yaml"))
CASES = [(folder, case) for folder in FOLDERS
         for case in yaml.safe_load((folder / "expected.yaml").read_text(encoding="utf-8"))]


def test_gallery_is_not_empty():
    assert FOLDERS, "expected at least the _template profile"


@pytest.mark.parametrize("folder", FOLDERS, ids=lambda p: p.name)
def test_profile_folder_is_complete(folder):
    load_profile((folder / "profile.yaml").read_bytes())  # raises on any invalid field
    assert (folder / "README.md").is_file()
    expected = yaml.safe_load((folder / "expected.yaml").read_text(encoding="utf-8"))
    on_disk = {p.relative_to(folder).as_posix() for p in (folder / "cases").glob("*.yaml")}
    assert set(expected) == on_disk, "every case needs an expected outcome, and vice versa"
    outcomes = {entry["overall"] for entry in expected.values()}
    assert "admitted" in outcomes and outcomes - {"admitted"}, "include admitted and non-admitted examples"


@pytest.mark.parametrize("folder,case", CASES, ids=lambda v: v if isinstance(v, str) else v.name)
def test_case_meets_expected_outcome(folder, case):
    expected = yaml.safe_load((folder / "expected.yaml").read_text(encoding="utf-8"))[case]
    draft_path = folder / case
    report = validate_record(build_record(load_draft(draft_path), base_dir=draft_path.parent),
                             profile=folder / "profile.yaml")
    assert report["overall_status"] == expected["overall"]
    actual = {d["use"]: {"status": d["admission_status"], "reasons": d["reason_codes"]} for d in report["use_decisions"]}
    assert actual == {use: {"status": v["status"], "reasons": sorted(v["reasons"])} for use, v in expected["uses"].items()}


GENE_DISEASE = GALLERY / "gene-disease-validity"
CLASSIFICATIONS = {
    "definitive", "strong", "moderate", "limited", "disputed", "refuted", "no_known_disease_relationship",
}


def test_gene_disease_profile_covers_all_classifications_and_both_outcomes_per_use():
    profile = load_profile((GENE_DISEASE / "profile.yaml").read_bytes())
    assert set(profile["predicates"]) == CLASSIFICATIONS
    assert profile["subject_types"] == ["gene"]
    assert profile["object_types"] == ["disease"]
    expected = yaml.safe_load((GENE_DISEASE / "expected.yaml").read_text(encoding="utf-8"))
    admitted_classes = {
        load_draft(GENE_DISEASE / case)["statement"]["predicate"]
        for case, outcome in expected.items() if outcome["overall"] == "admitted"
    }
    assert admitted_classes == CLASSIFICATIONS
    for use in profile["uses"]:
        statuses = {result["uses"][use]["status"] for result in expected.values() if use in result["uses"]}
        assert "admitted" in statuses and statuses - {"admitted"}


@pytest.mark.parametrize("fault,code,status", [
    ("unlisted_class", "BEV003", "rejected"),
    ("wrong_entity", "BEV003", "rejected"),
    ("wrong_inheritance_scope", "BEV005", "rejected"),
    ("neutral_assessment", "BEV007", "rejected"),
    ("human_review_for_other_use", "BEV010", "rejected"),
    ("model_review", "BEV010", "rejected"),
    ("llm_only_evidence_assessment", "BEV008", "review_required"),
    ("contradictory_classification", "BEV004", "review_required"),
])
def test_gene_disease_profile_rejects_or_routes_policy_failures(fault, code, status):
    path = GENE_DISEASE / "cases" / "definitive.yaml"
    record = build_record(load_draft(path), base_dir=path.parent)
    if fault == "unlisted_class":
        record["statement"]["predicate"] = "putative"
    elif fault == "wrong_entity":
        record["statement"]["subject"]["entity_type"] = "variant"
    elif fault == "wrong_inheritance_scope":
        record["evidence_items"][0]["scope"][1] = "inheritance:autosomal_dominant"
    elif fault == "neutral_assessment":
        record["statement"]["evidence_lines"].append({
            "id": "synthetic:neutral", "direction": "neutral",
            "evidence_item_ids": [record["statement"]["evidence_lines"][0]["evidence_item_ids"].pop()],
        })
    elif fault == "human_review_for_other_use":
        record["adjudications"][0]["applies_to_uses"] = ["research_summary"]
    elif fault == "model_review":
        record["adjudications"][0]["reviewer"]["agent_type"] = "software"
    elif fault == "llm_only_evidence_assessment":
        record["evidence_items"][-1]["extraction_method"] = "llm_extraction"
    elif fault == "contradictory_classification":
        record["statement"]["evidence_lines"].append({
            "id": "synthetic:contradiction", "direction": "contradicts",
            "evidence_item_ids": [record["evidence_items"][0]["id"]],
        })
    report = validate_record(record, profile=GENE_DISEASE / "profile.yaml")
    catalog = next(decision for decision in report["use_decisions"] if decision["use"] == "curated_catalog")
    assert catalog["admission_status"] == status
    assert code in catalog["reason_codes"]
