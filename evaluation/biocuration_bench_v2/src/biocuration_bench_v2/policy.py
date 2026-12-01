"""Track 3 deterministic policy validator powered by bioai-evidence-validator."""

from __future__ import annotations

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
from .models import PolicyCase, ProfileName

FIXED_TIMESTAMP = "2026-01-15T00:00:00Z"
CLINICAL_TIER_USES = frozenset({"curated_catalog", "external_validation"})
PRIMARY_STUDY_TYPES = frozenset(
    {
        "Journal Article",
        "Clinical Trial",
        "Clinical Trial, Phase II",
        "Clinical Trial, Phase III",
        "Multicenter Study",
        "Observational Study",
        "Comparative Study",
    }
)


def snapshot_bytes(case: PolicyCase) -> tuple[bytes, bytes, bytes]:
    reg = case.registry_snapshot
    cols = ("subject_id", "object_id", "classification", "inheritance", "zygosity")
    vals = (reg.subject_id, reg.object_id, reg.classification, reg.inheritance, reg.zygosity)
    table_bytes = ("\t".join(cols) + "\n" + "\t".join(vals) + "\n").encode("utf-8")

    metadata = {
        "resultList": {
            "result": [
                {
                    "doi": case.paper.doi,
                    "pmid": case.paper.pmid,
                    "title": case.paper.title,
                    "isOpenAccess": "Y",
                    "pubTypeList": {"pubType": list(case.paper.publication_types)},
                }
            ]
        }
    }
    article = ET.Element("article")
    body = ET.SubElement(article, "body")
    for idx, para in enumerate(case.paper.paragraphs):
        ET.SubElement(body, "p", id=f"p{idx}").text = para
    return table_bytes, canonical(metadata), ET.tostring(article, encoding="utf-8")


def to_linkml_record(case: PolicyCase) -> dict[str, Any]:
    table_bytes, _, article_bytes = snapshot_bytes(case)
    aux_bytes = canonical(
        {
            "accession": case.registry_snapshot.accession,
            "gnomad_popmax_af": case.registry_snapshot.gnomad_popmax_af,
            "max_credible_af": case.registry_snapshot.max_credible_af,
        }
    )
    source_map = {
        "registry": "src:registry",
        "publication": "src:paper",
        "population_db": "src:aux",
        "functional_assay": "src:aux",
        "cohort_study": "src:aux",
    }

    by_direction: dict[str, list[str]] = {"supports": [], "contradicts": [], "neutral": []}
    ev_items: list[dict[str, Any]] = []
    for idx, ev in enumerate(case.evidence_items):
        by_direction[ev.direction].append(ev.id)
        locator = (
            f"subject_id={case.assertion.subject_id};object_id={case.assertion.object_id}"
            if ev.evidence_type == "classification_record"
            else f"#ev-{idx}"
        )
        ev_items.append(
            {
                "id": ev.id,
                "source_artifact_id": source_map[ev.source_kind],
                "locator": locator,
                "extracted_text": ev.extracted_text,
                "evidence_type": ev.evidence_type,
                "extraction_method": ev.extraction_method,
                "scope": list(ev.scope),
                "created_by": ev.created_by.model_dump(mode="json"),
            }
        )

    evidence_lines = [
        {
            "id": f"line:{direction}",
            "direction": direction,
            "evidence_item_ids": ids,
        }
        for direction, ids in by_direction.items()
        if ids
    ]

    return {
        "record_id": case.item_id,
        "profile_id": case.profile,
        "requested_uses": list(case.requested_uses),
        "statement": {
            "id": "stmt:primary",
            "subject": {
                "id": case.assertion.subject_id,
                "label": case.assertion.subject_label,
                "entity_type": case.assertion.subject_type,
            },
            "predicate": case.assertion.predicate,
            "object": {
                "id": case.assertion.object_id,
                "label": case.assertion.object_label,
                "entity_type": case.assertion.object_type,
            },
            "scope": list(case.assertion.scope),
            "statement_status": "proposed",
            "created_by": case.assertion.created_by.model_dump(mode="json"),
            "evidence_lines": evidence_lines,
        },
        "source_artifacts": [
            {
                "id": "src:registry",
                "title": f"{case.registry_snapshot.registry_name} snapshot ({case.registry_snapshot.accession})",
                "source_type": "registry_snapshot",
                "version": "2026.1",
                "retrieved_at": FIXED_TIMESTAMP,
                "sha256": sha256(table_bytes),
            },
            {
                "id": "src:paper",
                "title": case.paper.title,
                "source_type": "publication",
                "uri": "doi:" + case.paper.doi.lower(),
                "version": "1",
                "retrieved_at": FIXED_TIMESTAMP,
                "sha256": sha256(article_bytes),
            },
            {
                "id": "src:aux",
                "title": "Population allele frequency snapshot",
                "source_type": "dataset_snapshot",
                "version": "4.1",
                "retrieved_at": FIXED_TIMESTAMP,
                "sha256": sha256(aux_bytes),
            },
        ],
        "evidence_items": ev_items,
        "adjudications": [
            {
                "id": adj.id,
                "statement_id": "stmt:primary",
                "applies_to_uses": list(adj.applies_to_uses),
                "decision": adj.decision,
                "reviewer": adj.reviewer.model_dump(mode="json"),
                "rationale": adj.rationale,
                "decided_at": FIXED_TIMESTAMP,
            }
            for adj in case.adjudications
        ],
    }


class PolicyValidatorV2:
    """Compile all v2 profiles once and validate PolicyCase records offline."""

    def __init__(self, cases: Iterable[PolicyCase], profile_dir: Path):
        self._blobs: dict[str, bytes] = {}
        self._case_works: dict[str, dict[str, str]] = {}
        profiles: set[ProfileName] = set()
        for case in cases:
            table_bytes, metadata_bytes, article_bytes = snapshot_bytes(case)
            aux_bytes = canonical(
                {
                    "accession": case.registry_snapshot.accession,
                    "gnomad_popmax_af": case.registry_snapshot.gnomad_popmax_af,
                    "max_credible_af": case.registry_snapshot.max_credible_af,
                }
            )
            for blob in (table_bytes, metadata_bytes, article_bytes, aux_bytes):
                self._blobs[sha256(blob)] = blob
            self._case_works[case.item_id] = {
                "doi_key": "doi:" + case.paper.doi.lower(),
                "resolver": "europepmc",
                "metadata_sha256": sha256(metadata_bytes),
                "fulltext_sha256": sha256(article_bytes),
            }
            profiles.add(case.profile)
        store = SnapshotStore({key: partial(bytes, blob) for key, blob in self._blobs.items()})
        self._lit_grounder = LiteratureGrounder(store, {"works": {}})
        grounders = [
            SourceBytesGrounder(store),
            TableGrounder(store, ["classification_record"]),
            self._lit_grounder,
        ]
        self.validators = {
            p: RecordValidator(profile=profile_dir / f"{p}.yaml", grounders=grounders)
            for p in sorted(profiles)
        }

    def check(self, case: PolicyCase) -> tuple[bool, list[str]]:
        w = self._case_works[case.item_id]
        self._lit_grounder.catalog = {
            w["doi_key"]: {
                "resolver": w["resolver"],
                "metadata_sha256": w["metadata_sha256"],
                "fulltext_sha256": w["fulltext_sha256"],
            }
        }
        report = self.validators[case.profile].validate(to_linkml_record(case))
        reasons: list[str] = []
        admitted = report["overall_status"] == "admitted"
        for dec in report["use_decisions"]:
            if dec["admission_status"] != "admitted":
                admitted = False
                reasons.extend(dec["reason_codes"])

        pub_types = set(case.paper.publication_types)
        if set(case.requested_uses) & CLINICAL_TIER_USES:
            if ("Preprint" in pub_types and not (pub_types & PRIMARY_STUDY_TYPES)) or (
                pub_types <= {"Review", "Journal Article"} and "Review" in pub_types
            ):
                admitted = False
                reasons.append("clinical_tier_nonprimary_publication")

        reg = case.registry_snapshot
        if (
            case.assertion.predicate in {"pathogenic", "likely_pathogenic"}
            and reg.gnomad_popmax_af is not None
            and reg.max_credible_af is not None
            and reg.gnomad_popmax_af > reg.max_credible_af
        ):
            admitted = False
            reasons.append("discordant_population_af_exceeds_max_credible")

        deduped = list(dict.fromkeys(reasons))
        return admitted, (deduped if deduped else ["policy_admitted"])
