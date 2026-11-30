"""Project compact public records into the validator's LinkML and snapshot formats."""

from collections.abc import Iterable
from functools import partial
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from bioevidence_validator.engine import RecordValidator
from bioevidence_validator.grounding import SnapshotStore, SourceBytesGrounder
from bioevidence_validator.literature import LiteratureGrounder
from bioevidence_validator.tables import TableGrounder

from .data import canonical, sha256
from .models import PolicyCase, Profile

DATE = "2026-01-01T00:00:00Z"


def snapshot_bytes(case: PolicyCase) -> tuple[bytes, bytes, bytes]:
    row = case.registry_row.model_dump()
    table = "\t".join(row) + "\n" + "\t".join(row.values()) + "\n"
    paper = case.paper
    metadata = {
        "resultList": {
            "result": [
                {
                    "doi": paper.doi,
                    "title": paper.title,
                    "pubTypeList": {"pubType": paper.publication_types},
                }
            ]
        }
    }
    article = ET.Element("article")
    ET.SubElement(ET.SubElement(article, "body"), "p", id="assessment").text = paper.paragraph
    return table.encode(), canonical(metadata), ET.tostring(article, encoding="utf-8")


def record(case: PolicyCase) -> dict[str, Any]:
    assertion = case.assertion
    scope = ["taxon:9606", "inheritance:" + assertion.inheritance]
    table, _, article = snapshot_bytes(case)
    variant = case.profile == "clinvar"
    profile = "clinvar-germline-benchmark" if variant else "clingen-validity-benchmark"
    item = {"scope": scope, "extraction_method": "manual_curation"}
    source = {"version": "1", "retrieved_at": DATE}
    return {
        "record_id": case.item_id,
        "profile_id": profile,
        "requested_uses": ["curated_catalog"],
        "statement": {
            "id": "syn:statement",
            "subject": {
                "id": assertion.subject,
                "label": assertion.subject,
                "entity_type": "sequence_variant" if variant else "gene",
            },
            "predicate": assertion.classification,
            "object": {
                "id": assertion.condition,
                "label": assertion.condition,
                "entity_type": "disease",
            },
            "scope": scope,
            "statement_status": "proposed",
            "evidence_lines": [
                {
                    "id": "syn:line",
                    "direction": "supports",
                    "evidence_item_ids": ["syn:class", "syn:assessment"],
                }
            ],
        },
        "source_artifacts": [
            {
                **source,
                "id": "syn:registry",
                "title": "Synthetic classification register",
                "source_type": "registry_snapshot",
                "sha256": sha256(table),
            },
            {
                **source,
                "id": "syn:paper",
                "title": case.paper.title,
                "source_type": "publication",
                "uri": "doi:" + case.paper.doi,
                "sha256": sha256(article),
            },
        ],
        "evidence_items": [
            {
                **item,
                "id": "syn:class",
                "source_artifact_id": "syn:registry",
                "locator": f"subject={assertion.subject};condition={assertion.condition}",
                "extracted_text": f"classification={assertion.classification};inheritance={assertion.inheritance}",
                "evidence_type": "classification_record",
            },
            {
                **item,
                "id": "syn:assessment",
                "source_artifact_id": "syn:paper",
                "locator": "#assessment",
                "extracted_text": case.quote,
                "evidence_type": "publication_result",
            },
        ],
        "adjudications": [
            {
                "id": f"syn:review-{i}",
                "statement_id": "syn:statement",
                "applies_to_uses": ["curated_catalog"],
                "decision": review.decision,
                "reviewer": {"id": review.reviewer, "agent_type": review.kind},
                "rationale": "Reviewed the registry classification and supporting assessment.",
                "decided_at": DATE,
            }
            for i, review in enumerate(case.reviews)
        ],
    }


class PolicyValidator:
    """Compile each profile once and verify evidence against the frozen public snapshots."""

    def __init__(self, cases: Iterable[PolicyCase], directory: Path):
        blobs: dict[str, bytes] = {}
        works = {}
        profiles: set[Profile] = set()
        for case in cases:
            table, metadata, article = snapshot_bytes(case)
            blobs.update((sha256(blob), blob) for blob in (table, metadata, article))
            works["doi:" + case.paper.doi] = {
                "resolver": "europepmc",
                "metadata_sha256": sha256(metadata),
                "fulltext_sha256": sha256(article),
            }
            profiles.add(case.profile)
        store = SnapshotStore({key: partial(bytes, blob) for key, blob in blobs.items()})
        grounders = [
            SourceBytesGrounder(store),
            TableGrounder(store, ["classification_record"]),
            LiteratureGrounder(store, {"works": works}),
        ]
        self.validators = {
            p: RecordValidator(profile=directory / f"{p}.yaml", grounders=grounders)
            for p in sorted(profiles)
        }

    def check(self, case: PolicyCase) -> tuple[bool, list[str]]:
        report = self.validators[case.profile].validate(record(case))
        decision = report["use_decisions"][0]
        return decision["admission_status"] == "admitted", decision["reason_codes"]
