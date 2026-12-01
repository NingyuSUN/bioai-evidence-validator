"""Wire formats for BioCuration-Bench v2 (300 SHA-256-sealed real-paper items)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
ItemId = Annotated[str, StringConstraints(pattern=r"^bcv2-[0-9a-f]{16}$")]
Track = Literal["provenance", "semantic", "policy"]
TRACKS: tuple[Track, ...] = ("provenance", "semantic", "policy")
ProfileName = Literal["clinvar", "gene-disease-validity", "general"]
PROFILES: tuple[ProfileName, ...] = ("clinvar", "gene-disease-validity", "general")


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class SectionBlock(WireModel):
    heading: Text
    paragraphs: list[Text]


class ExtractedTable(WireModel):
    table_id: Text
    caption: Text
    headers: list[str]
    rows: list[list[str]]


class ExtractedDocument(WireModel):
    citation: Text
    pmid: Text
    doi: Text
    title: Text
    journal: Text
    sections: list[SectionBlock]
    tables: list[ExtractedTable]


class TableCellVerify(WireModel):
    table_id: Text
    row_label: Text
    column_header: Text
    expected_value: Text
    quoted_value: Text


class PdfLayerAudit(WireModel):
    """Machine-level PDF font/glyph/OCR & Europe PMC metadata available ONLY to deterministic grounders.

    Strictly withheld from naked text-only LLM prompts (`to_blind_llm_payload`).
    """

    target_block_text: Text
    independent_reading: Text
    superscripts: list[tuple[int, int]]
    symbol_font_spans: list[tuple[int, int]]
    control_char_spans: list[tuple[int, int]]
    table_cell_verify: list[TableCellVerify] = Field(default_factory=list)
    europepmc_retracted: bool = False
    publication_types: list[Text] = Field(default_factory=list)


class ProvenanceCase(WireModel):
    item_id: ItemId
    track: Literal["provenance"]
    citation: Text
    quote: Text
    document: ExtractedDocument
    pdf_layer_audit: PdfLayerAudit


class Claim(WireModel):
    subject: Text
    predicate: Text
    object: Text
    scope: list[Text]


class SemanticCase(WireModel):
    item_id: ItemId
    track: Literal["semantic"]
    citation: Text
    quote: Text
    claim: Claim
    document: ExtractedDocument
    pdf_layer_audit: PdfLayerAudit


class PolicyAgent(WireModel):
    id: Text
    name: Text
    agent_type: Literal["human", "software", "organization"]


class PolicyAssertion(WireModel):
    subject_id: Text
    subject_label: Text
    subject_type: Text
    predicate: Text
    object_id: Text
    object_label: Text
    object_type: Text
    scope: list[Text]
    created_by: PolicyAgent


class RegistrySnapshot(WireModel):
    registry_name: Text
    accession: Text
    subject_id: Text
    object_id: Text
    classification: Text
    inheritance: Text
    zygosity: Text
    gnomad_popmax_af: float | None = None
    max_credible_af: float | None = None


class PolicyPaper(WireModel):
    citation: Text
    doi: Text
    pmid: Text
    title: Text
    publication_types: list[Text]
    paragraphs: list[Text]


class PolicyEvidenceItem(WireModel):
    id: Text
    source_kind: Literal["registry", "publication", "population_db", "functional_assay", "cohort_study"]
    evidence_type: Text
    direction: Literal["supports", "contradicts", "neutral"]
    extraction_method: Literal[
        "deterministic_parser",
        "manual_curation",
        "normalized_string_match",
        "llm_extraction",
    ]
    scope: list[Text]
    extracted_text: Text
    created_by: PolicyAgent


class PolicyAdjudication(WireModel):
    id: Text
    reviewer: PolicyAgent
    decision: Literal["accept", "reject", "defer"]
    applies_to_uses: list[Text]
    rationale: Text


class PolicyCase(WireModel):
    item_id: ItemId
    track: Literal["policy"]
    profile: ProfileName
    requested_uses: list[Text]
    assertion: PolicyAssertion
    registry_snapshot: RegistrySnapshot
    paper: PolicyPaper
    evidence_items: list[PolicyEvidenceItem]
    adjudications: list[PolicyAdjudication]


Case = Annotated[ProvenanceCase | SemanticCase | PolicyCase, Field(discriminator="track")]
CASE = TypeAdapter(Case)


class Gold(WireModel):
    item_id: ItemId
    track: Track
    family: Text
    subfamily: Text
    defective: bool
    hallucination: bool
    anchor_pmcid: Text
    rationale: Text


class AgentSubmission(WireModel):
    """One JSONL row per item. p_defect estimates P(the candidate is defective)."""

    item_id: ItemId
    decision: Literal["admit", "hold"]
    p_defect: Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
    reasons: list[Text] = Field(default_factory=list)
