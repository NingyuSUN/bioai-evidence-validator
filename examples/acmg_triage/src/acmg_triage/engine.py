"""Evaluate all submitted evidence, then select independent contributions."""

from collections import defaultdict
from collections.abc import Iterable

from . import __version__
from .evidence import ClaimAudit, EvidenceGate
from .io import load_catalog
from .models import Case, Criterion, Model
from .rules import sequence_criteria
from .scoring import Score, combine


class Evaluation(Model):
    schema_version: str = "1.0"
    engine_version: str = __version__
    case: Case
    criteria: list[Criterion]
    score: Score
    verified_claims: list[ClaimAudit]
    unverified_claims: list[ClaimAudit]
    notes: list[str]


def select(criteria: Iterable[tuple[str, Criterion]]) -> tuple[list[Criterion], list[str]]:
    """Do not count the same observation, family or criterion twice."""
    groups: dict[str, list[Criterion]] = defaultdict(list)
    notes = []
    for group, criterion in criteria:
        groups[group].append(criterion)
    independent = []
    for group, rows in sorted(groups.items()):
        if any(row.points < 0 for row in rows) and any(row.points > 0 for row in rows):
            notes.append(f"Conflicting directions in observation group {group}. Group excluded.")
            continue
        independent.append(sorted(rows, key=lambda c: (-abs(c.points), c.code, c.claim_ids))[0])
        if len(rows) > 1:
            notes.append(f"Counted observation group {group} once.")
    chosen: dict[str, Criterion] = {}
    for row in sorted(independent, key=lambda c: (-abs(c.points), c.code, c.claim_ids)):
        key = "de_novo" if row.code in {"PS2", "PM6"} else row.code
        if key in chosen:
            notes.append(
                f"Additional {row.code} observation omitted to prevent duplicate weighting."
            )
        else:
            chosen[key] = row
    return sorted(chosen.values(), key=lambda c: c.code), notes


def evaluate(case: Case, gate: EvidenceGate | None = None) -> Evaluation:
    rows = [(f"rule:{c.code}", c) for c in sequence_criteria(case)]
    audits = []
    if case.literature:
        gate = gate or EvidenceGate(load_catalog())
        for claim in case.literature:
            audit = gate.check(case, claim)
            audits.append(audit)
            if audit.criterion and audit.passage:
                rows.append((f"study:{audit.passage.independence_group}", audit.criterion))
    criteria, notes = select(rows)
    if case.variant.curated_hotspot_or_domain and any(
        c.code == "PP3" and c.points >= 4 for c in criteria
    ):
        notes.append("PM1 omitted to cap combined PM1 and PP3 at Strong.")
    if any(c.points < 0 for c in criteria) and any(c.points > 0 for c in criteria):
        notes.append("Conflicting pathogenic and benign evidence requires review.")
    score = combine(criteria)
    if score.richards != score.bayesian:
        notes.append("The combining rules and Bayesian classification disagree.")
    return Evaluation(
        case=case,
        criteria=criteria,
        score=score,
        notes=notes,
        verified_claims=[a for a in audits if a.criterion],
        unverified_claims=[a for a in audits if not a.criterion],
    )
