"""Two independent ways to combine an already de-duplicated set of criteria."""

from collections import Counter
from collections.abc import Sequence

from .models import Classification as C
from .models import Criterion, Model

PRIOR = 0.10
ODDS_PER_POINT = 2.08


def point_class(total: int) -> C:
    if total >= 10:
        return C.P
    if total >= 6:
        return C.LP
    if total >= 0:
        return C.VUS
    if total >= -5:
        return C.LB
    return C.B


def richards(criteria: Sequence[Criterion]) -> C:
    """Richards Table 5, with conservative projection of SVI benign strengths."""
    pos = Counter(c.strength for c in criteria if c.points > 0)
    neg = [c for c in criteria if c.points < 0]
    if pos and neg:
        return C.VUS
    if neg:
        strong = sum(c.strength in {"strong", "very_strong"} for c in neg)
        if any(c.code == "BA1" for c in neg) or strong >= 2:
            return C.B
        return C.LB if len(neg) >= 2 else C.VUS
    very_strong, strong, moderate, supporting = (
        pos[k] for k in ("very_strong", "strong", "moderate", "supporting")
    )
    if (
        (very_strong and (strong or moderate >= 2 or (moderate and supporting) or supporting >= 2))
        or strong >= 2
        or (strong and moderate >= 3)
        or (strong and moderate >= 2 and supporting >= 2)
        or (strong and moderate and supporting >= 4)
    ):
        return C.P
    if (
        (very_strong and moderate)
        or (strong and moderate)
        or (strong and supporting >= 2)
        or moderate >= 3
        or (moderate >= 2 and supporting >= 2)
        or (moderate and supporting >= 4)
    ):
        return C.LP
    return C.VUS


class Score(Model):
    point_policy: str = "Project thresholds: P >=10, LP 6..9, VUS 0..5, LB -5..-1, B <=-6"
    richards: C
    bayesian: C
    points: int
    breakdown: dict[str, int]
    posterior: float
    prior: float = PRIOR
    odds_multiplier_per_point: float = ODDS_PER_POINT


def combine(criteria: Sequence[Criterion]) -> Score:
    if len({c.code for c in criteria}) != len(criteria):
        raise ValueError("Duplicate criterion in classification")
    breakdown = {c.label: c.points for c in criteria}
    points = sum(breakdown.values())
    odds = PRIOR / (1 - PRIOR) * ODDS_PER_POINT**points
    return Score(
        richards=richards(criteria),
        bayesian=point_class(points),
        points=points,
        breakdown=breakdown,
        posterior=odds / (1 + odds),
    )
