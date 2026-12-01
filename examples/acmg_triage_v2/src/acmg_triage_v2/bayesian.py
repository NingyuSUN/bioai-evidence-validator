"""Deterministic 15-rule Tavtigian 2020 Bayesian point combiner and Richards 2015 Table 5 cross-check."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from .models import Classification, Criterion

PRIOR = 0.10
ODDS_PER_POINT = 2.08


@dataclass(frozen=True)
class CombinedScore:
    classification: Classification
    richards_classification: Classification
    points: int
    posterior: float
    breakdown: dict[str, int]
    deduplicated_criteria: tuple[Criterion, ...]


def point_class(total: int) -> Classification:
    if total >= 10:
        return Classification.P
    if total >= 6:
        return Classification.LP
    if total >= 0:
        return Classification.VUS
    if total >= -5:
        return Classification.LB
    return Classification.B


def richards_class(criteria: Sequence[Criterion]) -> Classification:
    pos = Counter(c.strength for c in criteria if c.points > 0)
    neg = [c for c in criteria if c.points < 0]
    if any(c.code == "BA1" for c in neg) and not any(c.points >= 4 for c in criteria):
        return Classification.B
    if pos and neg:
        return Classification.VUS
    if neg:
        strong = sum(c.strength in {"strong", "very_strong"} for c in neg)
        if any(c.code == "BA1" for c in neg) or strong >= 2:
            return Classification.B
        return Classification.LB if len(neg) >= 2 else Classification.VUS

    vs = pos["very_strong"]
    st = pos["strong"]
    md = pos["moderate"]
    sp = pos["supporting"]
    if (
        (vs and (st or md >= 2 or (md and sp) or sp >= 2))
        or st >= 2
        or (st and md >= 3)
        or (st and md >= 2 and sp >= 2)
        or (st and md and sp >= 4)
    ):
        return Classification.P
    if (
        (vs and md)
        or (vs and sp)
        or (st and md)
        or (st and sp >= 2)
        or md >= 3
        or (md >= 2 and sp >= 2)
        or (md and sp >= 4)
    ):
        return Classification.LP
    return Classification.VUS


def deduplicate_criteria(criteria: Sequence[Criterion]) -> list[Criterion]:
    """Deduplicate by ACMG code (treating PS2/PM6 de novo as one observation axis), keeping strongest."""
    chosen: dict[str, Criterion] = {}
    for crit in sorted(criteria, key=lambda c: (-abs(c.points), c.code)):
        axis = "DE_NOVO" if crit.code in {"PS2", "PM6"} else crit.code
        if axis not in chosen:
            chosen[axis] = crit
    # Enforce Pejaver et al. 2022 SVI cap: if PP3_Strong (+4) and PM1_Moderate (+2) co-occur, downgrade PM1 to Supporting (+1)
    out: list[Criterion] = []
    has_pp3_strong = any(c.code == "PP3" and c.points >= 4 for c in chosen.values())
    for c in chosen.values():
        if has_pp3_strong and c.code == "PM1" and c.strength != "supporting":
            out.append(
                Criterion(
                    code="PM1",
                    strength="supporting",
                    reason=c.reason,
                    source_ids=c.source_ids,
                )
            )
        else:
            out.append(c)
    return sorted(out, key=lambda c: c.code)


def combine_tavtigian(criteria: Sequence[Criterion]) -> CombinedScore:
    dedup = deduplicate_criteria(criteria)
    breakdown = {c.label: c.points for c in dedup}
    points = sum(breakdown.values())

    # Stand-alone BA1 without strong opposing pathogenic evidence resolves directly to Benign
    has_ba1 = any(c.code == "BA1" for c in dedup)
    has_strong_path = any(c.points >= 4 for c in dedup)
    if has_ba1 and not has_strong_path and points > -6:
        points = -8

    odds = (PRIOR / (1.0 - PRIOR)) * (ODDS_PER_POINT ** points)
    posterior = round(odds / (1.0 + odds), 6)
    return CombinedScore(
        classification=point_class(points),
        richards_classification=richards_class(dedup),
        points=points,
        posterior=posterior,
        breakdown=breakdown,
        deduplicated_criteria=tuple(dedup),
    )
