"""Case inputs are observations. Literature admission uses a separate source catalog."""

from datetime import date
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False, strict=True)]
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False, strict=True)]
Locus = Annotated[
    str, Field(pattern=r"^chr(?:[1-9]|1[0-9]|2[0-2]|X|Y):[1-9][0-9]*:[ACGT]+>[ACGT]+$")
]
Build = Literal["GRCh37", "GRCh38"]
LiteratureCode = Literal["PS3", "BS3", "PS4", "PP1", "PM6", "PS2"]
Code = Literal[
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
Strength = Literal["supporting", "moderate", "strong", "very_strong", "stand_alone"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)


class Classification(StrEnum):
    P = "Pathogenic"
    LP = "Likely Pathogenic"
    VUS = "VUS"
    LB = "Likely Benign"
    B = "Benign"


class Population(Model):
    af: Fraction
    allele_number: Annotated[int, Field(gt=0)]
    eligible: bool = True  # QC-passing, adequately sampled, non-founder population


class Scores(Model):
    revel: Fraction | None = None
    alphamissense: Fraction | None = None
    spliceai: Fraction | None = None  # highest of the four delta scores


class NullContext(Model):
    relevant_exon: bool = False
    rescue_excluded: bool = False
    last_exon: bool | None = None
    # Position of the predicted premature stop relative to the final exon junction.
    nt_before_final_junction: Annotated[int, Field(ge=0)] | None = None
    fraction_removed: Fraction | None = None
    critical_region_removed: bool = False
    splice_frame: Literal["unknown", "in_frame", "out_of_frame"] = "unknown"
    upstream_pathogenic_before_next_start: bool | None = None


class ClinVarAssertion(Model):
    accession: Text
    classification: Text
    condition: Text
    review_status: Text
    evaluated: date | None = None


class Variant(Model):
    locus: Locus
    assembly: Build
    gene: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9-]*$")]
    transcript: Text
    hgvs_c: Annotated[str, Field(pattern=r"^c\.\S+$")]
    hgvs_p: Annotated[str, Field(pattern=r"^p\.\S+$")] | None = None
    consequence: Consequence
    gnomad: dict[Text, Population] = Field(default_factory=dict)
    gnomad_release: Text | None = None
    # Explicit evidence of surveyed, callable populations, required to infer rarity.
    adequate_population_coverage: bool = False
    frequency_exception: bool = False
    scores: Scores = Field(default_factory=Scores)
    null: NullContext = Field(default_factory=NullContext)
    curated_hotspot_or_domain: Text | None = None  # with established scarcity of benign variation
    repeat_context: Literal[
        "unknown", "nonrepeat", "repeat_without_function", "functional_repeat"
    ] = "unknown"
    clinvar: list[ClinVarAssertion] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_allele(self) -> Self:
        ref, alt = self.locus.rsplit(":", 1)[1].split(">")
        if ref == alt:
            raise ValueError("Reference and alternate alleles must differ")
        if self.gnomad and self.gnomad_release is None:
            raise ValueError("Specify the gnomAD release for frequency observations")
        return self

    @property
    def subject(self) -> str:
        return f"{self.gene} {self.locus}"


class Disease(Model):
    name: Text
    inheritance: Literal["AD", "AR", "XL"]
    lof_mechanism: bool = False
    ba1_threshold: Fraction = 0.05
    bs1_threshold: Fraction | None = None
    pm2_threshold: Fraction = 0.0
    min_allele_number: Annotated[int, Field(ge=2000)] = 2000
    missense_predictor: Literal["revel", "alphamissense"] = "revel"
    # Curator-specified disease-specific PS4 supporting proband threshold.
    probands_for_supporting: Annotated[int, Field(ge=2)] | None = None

    @model_validator(mode="after")
    def ordered_thresholds(self) -> Self:
        thresholds = [self.pm2_threshold, self.ba1_threshold]
        if self.bs1_threshold is not None:
            thresholds.insert(1, self.bs1_threshold)
        if any(a >= b for a, b in zip(thresholds, thresholds[1:], strict=False)):
            raise ValueError("Require PM2 < BS1 (if specified) < BA1")
        return self


class Claim(Model):
    id: Text
    criterion: LiteratureCode
    proposed_strength: Literal["supporting", "moderate", "strong"]
    source_id: Text
    source_accessed_at: AwareDatetime
    source_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    predicate: Text
    scope: Text
    outcome: Text
    quote: str = ""
    method: Literal["llm_extraction", "manual_curation", "deterministic_parser"] = "llm_extraction"


class Case(Model):
    id: Text
    variant: Variant
    disease: Disease
    literature: list[Claim] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct_claims(self) -> Self:
        if len({claim.id for claim in self.literature}) != len(self.literature):
            raise ValueError("Claim identifiers must be unique within a case")
        return self


class Criterion(Model):
    code: Code
    strength: Strength
    reason: Text
    claim_ids: tuple[str, ...] = ()

    @property
    def points(self) -> int:
        magnitude = {
            "supporting": 1,
            "moderate": 2,
            "strong": 4,
            "very_strong": 8,
            "stand_alone": 8,
        }
        return magnitude[self.strength] * (-1 if self.code.startswith("B") else 1)

    @property
    def label(self) -> str:
        return f"{self.code}_{self.strength.title().replace('_', '')}"
