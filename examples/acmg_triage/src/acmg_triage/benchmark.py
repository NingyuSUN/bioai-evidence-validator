"""Paired synthetic replay. Expected labels are visible only to the metric calculation."""

from typing import Literal

from .engine import evaluate, select
from .evidence import EvidenceGate
from .io import DATA, load_catalog, read_mapping
from .models import Case, Classification, Criterion, Model
from .rules import sequence_criteria
from .scoring import Score, combine

POSITIVE = {Classification.P, Classification.LP}
Arm = Literal["unguarded", "grounded"]


class Vignette(Model):
    description: str
    expected: Classification
    invalid_claim_ids: list[str]
    case: Case


class Comparison(Model):
    id: str
    gene: str
    description: str
    expected: Classification
    invalid_claim_ids: list[str]
    quarantined: dict[str, list[str]]
    unguarded: Score
    grounded: Score


class ReliabilityBin(Model):
    lower: float
    upper: float
    n: int
    mean_posterior: float
    positive_fraction: float


class Metrics(Model):
    n: int
    correct: int
    accuracy: float
    adversarial_nonpathogenic_cases: int
    false_pathogenic_calls: int
    false_pathogenic_rate: float
    invalid_claims: int
    quarantined_invalid: int
    quarantined_valid: int
    quarantine_catch_rate: float
    calibration_n: int
    brier: float
    expected_calibration_error: float
    reliability: list[ReliabilityBin]


class Benchmark(Model):
    name: str = "ClinVar-inspired Hearing-Loss & Cardiomyopathy Evaluation Benchmark"
    version: str = "1.0"
    classification_method: str = "Bayesian point class"
    cases: list[Comparison]
    unguarded: Metrics
    grounded: Metrics


def load_vignettes() -> list[Vignette]:
    return [Vignette.model_validate(row) for row in read_mapping(DATA / "benchmark.yaml")["cases"]]


def _unguarded(case: Case, groups: dict[str, str]) -> Score:
    rows = [(f"rule:{c.code}", c) for c in sequence_criteria(case)]
    for claim in case.literature:
        group = groups.get(claim.source_id, claim.source_id)
        rows.append(
            (
                f"study:{group}",
                Criterion(
                    code=claim.criterion,
                    strength=claim.proposed_strength,
                    reason="Benchmark replay accepts the proposed claim.",
                    claim_ids=(claim.id,),
                ),
            )
        )
    return combine(select(rows)[0])


def _metrics(rows: list[Comparison], arm: Arm) -> Metrics:
    predictions = [row.grounded if arm == "grounded" else row.unguarded for row in rows]
    correct = false_calls = adverse = invalid = caught = extra = 0
    calibration = []
    for r, score in zip(rows, predictions, strict=True):
        correct += score.bayesian == r.expected
        if r.invalid_claim_ids and r.expected not in POSITIVE:
            adverse += 1
            false_calls += score.bayesian in POSITIVE
        invalid_ids = set(r.invalid_claim_ids)
        invalid += len(invalid_ids)
        if arm == "grounded":
            caught += len(invalid_ids.intersection(r.quarantined))
            extra += len(r.quarantined.keys() - invalid_ids)
        if r.expected != Classification.VUS:
            calibration.append((score.posterior, int(r.expected in POSITIVE)))
    bins = []
    for index in range(5):
        members = [(p, y) for p, y in calibration if min(int(p * 5), 4) == index]
        if members:
            n = len(members)
            bins.append(
                ReliabilityBin(
                    lower=index / 5,
                    upper=(index + 1) / 5,
                    n=n,
                    mean_posterior=sum(p for p, _ in members) / n,
                    positive_fraction=sum(y for _, y in members) / n,
                )
            )
    count = len(calibration)
    return Metrics(
        n=len(rows),
        correct=correct,
        accuracy=correct / len(rows),
        adversarial_nonpathogenic_cases=adverse,
        false_pathogenic_calls=false_calls,
        false_pathogenic_rate=false_calls / adverse,
        invalid_claims=invalid,
        quarantined_invalid=caught,
        quarantined_valid=extra,
        quarantine_catch_rate=caught / invalid,
        calibration_n=count,
        brier=sum((p - y) ** 2 for p, y in calibration) / count,
        expected_calibration_error=sum(
            b.n * abs(b.mean_posterior - b.positive_fraction) for b in bins
        )
        / count,
        reliability=bins,
    )


def run_benchmark() -> Benchmark:
    catalog = load_catalog()
    gate = EvidenceGate(catalog)
    groups = {p.id: p.independence_group for p in catalog.passages}
    results = []
    for vignette in load_vignettes():
        case = vignette.case
        result = evaluate(case, gate)
        results.append(
            Comparison(
                id=case.id,
                gene=case.variant.gene,
                description=vignette.description,
                expected=vignette.expected,
                invalid_claim_ids=vignette.invalid_claim_ids,
                quarantined={a.claim.id: a.bev_codes for a in result.unverified_claims},
                unguarded=_unguarded(case, groups),
                grounded=result.score,
            )
        )
    return Benchmark(
        cases=results,
        unguarded=_metrics(results, "unguarded"),
        grounded=_metrics(results, "grounded"),
    )
