import pytest

from acmg_triage.models import Classification as C
from acmg_triage.models import Criterion
from acmg_triage.scoring import combine, point_class, richards


@pytest.mark.parametrize(
    ("points", "expected"),
    [
        (-12, C.B),
        (-6, C.B),
        (-5, C.LB),
        (-1, C.LB),
        (0, C.VUS),
        (5, C.VUS),
        (6, C.LP),
        (9, C.LP),
        (10, C.P),
        (14, C.P),
    ],
)
def test_point_boundaries(points, expected):
    assert point_class(points) == expected


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("VS S", C.P),
        ("VS M M", C.P),
        ("VS M P", C.P),
        ("VS P P", C.P),
        ("S S", C.P),
        ("S M M M", C.P),
        ("S M M P P", C.P),
        ("S M P P P P", C.P),
        ("VS M", C.LP),
        ("S M", C.LP),
        ("S M M", C.LP),
        ("S P P", C.LP),
        ("M M M", C.LP),
        ("M M P P", C.LP),
        ("M P P P P", C.LP),
        ("", C.VUS),
        ("VS", C.VUS),
        ("VS P", C.VUS),
        ("S P", C.VUS),
        ("M M P", C.VUS),
        ("A", C.B),
        ("BS BS", C.B),
        ("BS BP", C.LB),
        ("BP BP", C.LB),
        ("BP", C.VUS),
        ("BS", C.VUS),
        ("BS BS P", C.VUS),
        ("A VS", C.VUS),
    ],
)
def test_richards_table_five(pattern, expected):
    definitions = {
        "VS": ("PVS1", "very_strong"),
        "S": ("PS3", "strong"),
        "M": ("PM1", "moderate"),
        "P": ("PP1", "supporting"),
        "A": ("BA1", "stand_alone"),
        "BS": ("BS3", "strong"),
        "BP": ("BP3", "supporting"),
    }
    evidence = [
        Criterion(code=definitions[t][0], strength=definitions[t][1], reason="fixture")
        for t in pattern.split()
    ]
    assert richards(evidence) == expected


def test_posterior_exact_breakdown_and_duplicates():
    rows = [
        Criterion(code="PVS1", strength="very_strong", reason="fixture"),
        Criterion(code="BP4", strength="moderate", reason="fixture"),
    ]
    result = combine(rows)
    assert result.breakdown == {"PVS1_VeryStrong": 8, "BP4_Moderate": -2}
    assert result.points == 6 and result.bayesian == C.LP and result.richards == C.VUS
    odds = 2.08**6 / 9
    assert result.posterior == pytest.approx(odds / (1 + odds))
    assert combine([]).posterior == pytest.approx(0.1)
    with pytest.raises(ValueError, match="Duplicate"):
        combine(rows + rows)
