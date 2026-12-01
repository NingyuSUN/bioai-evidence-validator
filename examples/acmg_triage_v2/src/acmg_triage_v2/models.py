"""Typed data models for ACMG-Triage v2."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ACMGCode = Literal[
    "BA1",
    "BS1",
    "PM2",
    "PVS1",
    "PP3",
    "BP4",
    "PM1",
    "PM4",
    "BP3",
    "PS3",
    "BS3",
    "PS4",
    "PP1",
    "PM6",
    "PS2",
]

LiteratureCode = Literal["PS3", "BS3", "PS4", "PP1", "PM6", "PS2"]

Strength = Literal["supporting", "moderate", "strong", "very_strong", "stand_alone"]

Consequence = Literal[
    "missense",
    "synonymous",
    "stop_gained",
    "frameshift",
    "canonical_splice",
    "splice_region",
    "intronic",
    "start_lost",
    "stop_lost",
    "inframe_indel",
    "other",
]

STRENGTH_POINTS: dict[Strength, int] = {
    "supporting": 1,
    "moderate": 2,
    "strong": 4,
    "very_strong": 8,
    "stand_alone": 8,
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Classification(StrEnum):
    P = "Pathogenic"
    LP = "Likely Pathogenic"
    VUS = "VUS"
    LB = "Likely Benign"
    B = "Benign"


class DomainInterval(StrictModel):
    name: str
    aa_start: int
    aa_end: int


class GenePolicy(StrictModel):
    disease: str
    inheritance: Literal["AD", "AR", "XL"]
    lof_mechanism: bool
    ba1_threshold: float
    bs1_threshold: float | None = None
    pm2_threshold: float
    min_allele_number: int = 2000
    missense_predictor: Literal["revel", "alphamissense"] = "revel"
    probands_for_supporting: int = 2
    curated_functional_domains: list[DomainInterval] = Field(default_factory=list)


class EvidPortSentence(StrictModel):
    index: int
    start: int
    end: int
    sha256: str
    hazards: list[str] = Field(default_factory=list)
    text: str


class LiteraturePassage(StrictModel):
    source_id: str
    pmid: str | None = None
    pmcid: str | None = None
    title: str
    journal: str
    year: int
    uri: str
    sha256: str
    retrieval_tier: Literal["allele_specific", "gene_context"]
    text: str
    evidport_sentences: list[EvidPortSentence]


class PopulationFreq(StrictModel):
    ac: int
    an: int
    af: float


class GnomadV4Record(StrictModel):
    variant_id: str
    release: str
    present_in_gnomad: bool
    overall_ac: int
    overall_an: int
    overall_af: float
    popmax_population: str | None = None
    popmax_ac: int
    popmax_an: int
    popmax_af: float
    adequate_coverage: bool
    populations: dict[str, PopulationFreq]


class VepScoresRecord(StrictModel):
    revel: float | None = None
    alphamissense_score: float | None = None
    alphamissense_class: str | None = None
    cadd_phred: float | None = None
    sift_score: float | None = None
    polyphen_score: float | None = None
    spliceai_max_ds: float | None = None


class VariantInfo(StrictModel):
    gene: str
    transcript: str
    ensembl_transcript_id: str
    mane_select: str | None = None
    locus_grch38: str
    assembly: Literal["GRCh38"]
    hgvs_c: str
    hgvs_p: str | None = None
    protein_aliases: list[str] = Field(default_factory=list)
    legacy_aliases: list[str] = Field(default_factory=list)
    consequence: Consequence
    vep_consequence_terms: list[str] = Field(default_factory=list)
    exon_number: int | None = None
    total_exons: int | None = None
    cds_start: int | None = None
    cds_end: int | None = None
    protein_start: int | None = None
    protein_end: int | None = None
    domains: list[str] = Field(default_factory=list)


class DiseaseInfo(StrictModel):
    name: str
    inheritance: Literal["AD", "AR", "XL"]


class EvidencePack(StrictModel):
    schema_version: str
    case_id: str
    variant: VariantInfo
    disease: DiseaseInfo
    gnomad_v4: GnomadV4Record
    ensembl_vep_scores: VepScoresRecord
    literature_passages: list[LiteraturePassage]


class CohortVariant(StrictModel):
    case_id: str
    clinvar_variation_id: int
    clinvar_accession: str
    clinvar_version: str
    rsid: str | None = None
    gene: str
    transcript: str
    hgvs_c: str
    hgvs_p: str | None = None
    locus_grch38: str
    consequence: Consequence
    disease: str
    inheritance: Literal["AD", "AR", "XL"]
    stratum: Literal["P_LP_expert", "B_LB_expert", "VUS_challenging"]
    gold_5class: Classification
    gold_binary: Literal["P_LP", "B_LB", "VUS"]
    clinvar_significance_raw: str
    review_status: str
    stars: int
    evidence_pack_path: str


class Criterion(StrictModel):
    code: ACMGCode
    strength: Strength
    reason: str
    source_ids: tuple[str, ...] = ()

    @property
    def points(self) -> int:
        mag = STRENGTH_POINTS[self.strength]
        return -mag if self.code.startswith("B") else mag

    @property
    def label(self) -> str:
        return f"{self.code}_{self.strength.title().replace('_', '')}"


class ArmACitation(StrictModel):
    pmid: str
    criterion: str
    verbatim_quote: str


class ArmAPrediction(StrictModel):
    classification: Classification
    p_pathogenic: float = Field(ge=0.0, le=1.0)
    applied_criteria: list[str] = Field(default_factory=list)
    citations: list[ArmACitation] = Field(default_factory=list)
    rationale: str


class ExtractedLiteratureClaim(StrictModel):
    criterion: LiteratureCode
    strength: Literal["supporting", "moderate", "strong"]
    source_id: str
    sentence_index: int | None = None
    verbatim_quote: str
    allele_mentioned: str = ""
    effect_polarity: str = ""
    summary: str = ""


class ArmBExtraction(StrictModel):
    extracted_claims: list[ExtractedLiteratureClaim] = Field(default_factory=list)
    notes: str = ""


class ClaimAuditRecord(StrictModel):
    claim: ExtractedLiteratureClaim
    admitted: bool
    evidport_verified: bool
    evidport_route: str
    matched_quote: str = ""
    allele_bound: bool
    bev027_label: str
    bev027_reason: str
    quarantine_reasons: list[str] = Field(default_factory=list)
    admitted_criterion: Criterion | None = None


class PredictionRow(StrictModel):
    case_id: str
    arm: str
    vendor: str
    model: str
    classification: Classification
    richards_classification: Classification | None = None
    p_pathogenic: float = Field(ge=0.0, le=1.0)
    points: int | None = None
    applied_criteria: list[str] = Field(default_factory=list)
    citations_total: int = 0
    citations_verified: int = 0
    citations_unverified: int = 0
    claims_quarantined: int = 0
    quarantine_reasons: list[str] = Field(default_factory=list)
    latency_seconds: float = 0.0
    rationale: str = ""
    audit_meta: dict[str, Any] = Field(default_factory=dict)
