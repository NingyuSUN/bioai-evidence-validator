"""Trusted passage snapshots and disease-specific eligibility of study designs."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from .models import Build, Case, Claim, Criterion, LiteratureCode, Model, Positive, Strength, Text


class Functional(Model):
    design: Literal["functional"]
    validated_disease_assay: bool
    odds_path: Positive
    endpoint: Text
    effect: Literal["decreased", "increased", "had no effect on"]


class CaseControl(Model):
    design: Literal["case_control"]
    matched_controls: bool
    odds_ratio: Positive
    ci95_lower: Positive
    ci95_upper: Positive

    @model_validator(mode="after")
    def ordered_interval(self) -> Self:
        if not self.ci95_lower <= self.odds_ratio <= self.ci95_upper:
            raise ValueError("Odds ratio must be within its confidence interval")
        return self


class Probands(Model):
    design: Literal["probands"]
    independent_affected: Annotated[int, Field(ge=1)]
    phenotype_specific: bool


class Segregation(Model):
    design: Literal["segregation"]
    informative_meioses: Annotated[int, Field(ge=1)]
    family_reviewed: bool


class DeNovo(Model):
    design: Literal["de_novo"]
    both_parents_negative: bool
    parentage_confirmed: bool
    family_history_negative: bool
    phenotype: Literal["highly_specific", "consistent", "heterogeneous", "inconsistent"]


Study = Annotated[
    Functional | CaseControl | Probands | Segregation | DeNovo, Field(discriminator="design")
]


class Passage(Model):
    id: Text
    title: Text
    uri: Annotated[str, Field(pattern=r"^(https://|urn:)\S+$")]
    version: Text
    retrieved_at: AwareDatetime
    locator: Text
    text: Text
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    # Native UTF-8 text has no PDF style runs. PDF spans must be supplied by its extractor.
    format: Literal["native_text", "pdf_text"] = "native_text"
    superscripts: list[tuple[int, int]] | None = None
    symbol_font_spans: list[tuple[int, int]] | None = None
    subject: Text
    reported_subject: Text | None = None  # Curated label for this allele as printed in the source.
    assembly: Build
    transcript: Text
    condition: Text
    independence_group: Text
    study: Study


class Catalog(Model):
    passages: list[Passage]

    @model_validator(mode="after")
    def unique_locations(self) -> Self:
        if len({p.id for p in self.passages}) != len(self.passages):
            raise ValueError("Passage identifiers must be unique")
        if len({(p.uri, p.version, p.locator) for p in self.passages}) != len(self.passages):
            raise ValueError("Source locations must be unique")
        return self


def assess_study(case: Case, claim: Claim, source: Passage) -> tuple[Criterion | None, str | None]:
    """Admit only a proposition licensed by a curated study design for this allele."""
    if (
        case.variant.subject,
        case.variant.assembly,
        case.variant.transcript,
        case.disease.name,
    ) != (source.subject, source.assembly, source.transcript, source.condition):
        return None, "Study allele, assembly, transcript or condition differs from the case."
    study = source.study
    code: LiteratureCode
    predicate: str
    strength: Strength
    if isinstance(study, Functional):
        if not study.validated_disease_assay:
            return None, "The assay has no qualifying disease-specific validation."
        odds = study.odds_path
        predicate, outcome = study.effect, study.endpoint
        if study.effect == "had no effect on" and odds < 0.48:
            code = "BS3"
            strength = "strong" if odds < 0.053 else "moderate" if odds < 0.23 else "supporting"
        elif study.effect != "had no effect on" and odds > 2.1:
            code = "PS3"
            strength = "strong" if odds > 18.7 else "moderate" if odds > 4.3 else "supporting"
        else:
            return (
                None,
                "Assay direction and OddsPath do not meet a calibrated functional evidence threshold.",
            )
    elif isinstance(study, CaseControl):
        if not (study.matched_controls and study.odds_ratio > 5 and study.ci95_lower > 1):
            return None, "PS4 requires matched controls, odds ratio >5 and a 95% CI lower bound >1."
        code, strength = "PS4", "strong"
        predicate, outcome = "increased", f"disease odds (OR = {study.odds_ratio:g})"
    elif isinstance(study, Probands):
        threshold = case.disease.probands_for_supporting
        if not (threshold and study.independent_affected >= threshold and study.phenotype_specific):
            return (
                None,
                "Phenotype specificity or the disease-specific independent proband threshold was not met.",
            )
        code, strength = "PS4", "supporting"
        predicate, outcome = (
            "was observed among",
            f"{study.independent_affected} independent affected probands",
        )
    elif isinstance(study, Segregation):
        if not (
            case.disease.inheritance == "AD"
            and study.family_reviewed
            and study.informative_meioses >= 3
        ):
            return (
                None,
                "PP1 requires a reviewed dominant pedigree with at least three informative meioses.",
            )
        code, strength = "PP1", "supporting"
        predicate, outcome = "segregated across", f"{study.informative_meioses} informative meioses"
    else:
        if not (study.both_parents_negative and study.family_history_negative):
            return (
                None,
                "De novo evidence requires negative parental genotypes and negative family history.",
            )
        points = {
            "highly_specific": 2.0,
            "consistent": 1.0,
            "heterogeneous": 0.5,
            "inconsistent": 0.0,
        }[study.phenotype]
        if not study.parentage_confirmed:
            points /= 2
        if points < 0.5:
            return (
                None,
                "Phenotype specificity and parentage yield less than 0.5 de novo observation points.",
            )
        code = "PS2" if study.parentage_confirmed else "PM6"
        strength = "strong" if points >= 2 else "moderate" if points >= 1 else "supporting"
        predicate = "arose de novo with"
        outcome = "confirmed parentage" if study.parentage_confirmed else "assumed parentage"
    if (claim.criterion, claim.predicate, claim.outcome) != (code, predicate, outcome):
        return (
            None,
            "Proposed code or proposition differs from the result supported by the study design.",
        )
    ranks = {"supporting": 1, "moderate": 2, "strong": 4}
    if ranks[claim.proposed_strength] < ranks[strength]:
        strength = claim.proposed_strength
    return Criterion(
        code=code,
        strength=strength,
        reason=f"{study.design} at {source.id}, {source.locator}.",
        claim_ids=(claim.id,),
    ), None
