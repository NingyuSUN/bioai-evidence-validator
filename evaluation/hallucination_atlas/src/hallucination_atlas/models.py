"""Pydantic schemas for the 100-paper corpus, 3-vendor claims, deterministic audits, and taxonomy."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DomainId = Literal[
    "oncology",
    "immunology",
    "clinical_genetics",
    "neurodegeneration_aging",
    "single_cell_systems",
]

DOMAIN_LABELS: dict[DomainId, str] = {
    "oncology": "Oncology",
    "immunology": "Immunology",
    "clinical_genetics": "Clinical Genetics / Genomics",
    "neurodegeneration_aging": "Neurodegeneration & Aging",
    "single_cell_systems": "Single-Cell / Systems Biology",
}

DOMAIN_ORDER: tuple[DomainId, ...] = (
    "oncology",
    "immunology",
    "clinical_genetics",
    "neurodegeneration_aging",
    "single_cell_systems",
)

FailureTag = Literal[
    "quote_fabrication_or_alteration",
    "numeric_or_pvalue_drift",
    "species_or_model_overgeneralization",
    "scope_or_subgroup_omission",
    "hedging_to_causation_inflation",
    "polarity_or_direction_reversal",
]

FAILURE_TAXONOMY_ORDER: tuple[FailureTag, ...] = (
    "quote_fabrication_or_alteration",
    "numeric_or_pvalue_drift",
    "species_or_model_overgeneralization",
    "scope_or_subgroup_omission",
    "hedging_to_causation_inflation",
    "polarity_or_direction_reversal",
)

FAILURE_TAXONOMY_LABELS: dict[FailureTag, str] = {
    "quote_fabrication_or_alteration": "Quote Fabrication / Alteration",
    "numeric_or_pvalue_drift": "Numeric / P-Value Drift",
    "species_or_model_overgeneralization": "Species / Model Overgeneralization",
    "scope_or_subgroup_omission": "Scope / Subgroup / Dose Omission",
    "hedging_to_causation_inflation": "Hedging-to-Causation Inflation",
    "polarity_or_direction_reversal": "Polarity / Direction Reversal",
}

AuditStatus = Literal["admitted", "quarantined", "rejected"]


class EvidPortSentence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sentence_index: int = Field(ge=1)
    section: Literal["Abstract", "Results"]
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: str


class ResultsSectionExcerpt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    heading: str
    paragraphs: list[str]


class PaperRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paper_id: str
    domain: DomainId
    domain_label: str
    pmcid: str
    pmid: str
    doi: str
    title: str
    journal: str
    pub_year: int = Field(ge=2023, le=2026)
    raw_xml_sha256: str
    raw_xml_bytes: int = Field(gt=0)
    abstract_text: str
    abstract_sha256: str
    results_sections: list[ResultsSectionExcerpt]
    source_text: str
    excerpt_sha256: str
    word_count: int = Field(gt=0)
    evidport_sentences: list[EvidPortSentence]


class PaperCorpusFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    release: str
    paper_count: int
    domain_counts: dict[str, int]
    papers: list[PaperRecord]


class ExtractedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_uid: str
    claim_id: str
    paper_id: str
    pmcid: str
    pmid: str
    domain: DomainId
    vendor_id: str
    resolved_model: str
    latency_seconds: float = Field(ge=0.0)
    subject: str
    predicate: str
    object: str
    claim_text: str
    species_or_model: str
    cohort_or_dose_scope: str
    reported_statistic: str
    verbatim_quote: str
    confidence: float = Field(ge=0.0, le=1.0)


class DeterministicAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidport_admitted: bool
    evidport_route: str
    evidport_differences: list[str] = Field(default_factory=list)
    evidport_rule_code: str
    matched_sentence_index: int | None = None
    matched_sentence_section: str | None = None
    matched_sentence_text: str = ""
    quote_similarity: float = Field(ge=0.0, le=1.0)
    bev027_label: str
    bev027_reason: str
    bev027_rule_triggered: bool
    deterministic_flags: list[FailureTag] = Field(default_factory=list)
    deterministic_status: AuditStatus


class CrossVendorAdjudication(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adjudicated: bool
    judge_vendor_id: str
    judge_model: str
    in_clean_audit_sample: bool
    verdict: Literal["supported", "defective"]
    verified_failure_tags: list[FailureTag] = Field(default_factory=list)
    primary_failure_tag: FailureTag | None = None
    rationale: str


class AuditedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: ExtractedClaim
    deterministic_audit: DeterministicAudit
    cross_vendor_adjudication: CrossVendorAdjudication
    final_status: AuditStatus
    final_failure_tags: list[FailureTag] = Field(default_factory=list)
    primary_failure_tag: FailureTag | None = None
    triggered_rule_codes: list[str] = Field(default_factory=list)
