import pytest
from pydantic import ValidationError

from acmg_triage.engine import evaluate
from acmg_triage.models import Case, Disease, NullContext, Population, Scores
from acmg_triage.rules import computational, null_variant, population, sequence_criteria


@pytest.mark.parametrize(
    ("af", "an", "eligible", "coverage", "exception", "expected"),
    [
        (0.051, 2000, True, True, False, "BA1"),
        (0.05, 2000, True, True, False, "BS1"),
        (0.0011, 4000, True, True, False, "BS1"),
        (0.001, 4000, True, True, False, None),
        (0.00001, 100000, True, True, False, "PM2"),
        (0.000011, 100000, True, True, False, None),
        (0, 12000, True, False, False, None),
        (0, 1999, True, True, False, None),
        (0.08, 2000, True, True, True, None),
        (0, 2000, False, True, False, None),
    ],
)
def test_population_boundaries(cases, af, an, eligible, coverage, exception, expected):
    case = cases["SYN-01"]
    v = case.variant.model_copy(
        update=dict(
            gnomad={"eas": Population(af=af, allele_number=an, eligible=eligible)},
            adequate_population_coverage=coverage,
            frequency_exception=exception,
        )
    )
    d = case.disease.model_copy(update={"pm2_threshold": 0.00001, "bs1_threshold": 0.001})
    criterion = population(v, d)
    assert (criterion.code if criterion else None) == expected
    if expected == "PM2":
        assert criterion.points == 1


def test_population_uses_maximum_and_no_data_is_unknown(cases):
    c = cases["SYN-01"]
    assert population(c.variant, c.disease).code == "BA1"
    assert population(c.variant.model_copy(update={"gnomad": {}}), c.disease) is None


@pytest.mark.parametrize(
    ("consequence", "context", "strength"),
    [
        ("stop_gained", {"last_exon": False, "nt_before_final_junction": 51}, "very_strong"),
        (
            "frameshift",
            {"last_exon": False, "nt_before_final_junction": 50, "fraction_removed": 0.10},
            "moderate",
        ),
        ("frameshift", {"last_exon": True, "fraction_removed": 0.101}, "strong"),
        ("stop_gained", {"last_exon": True, "critical_region_removed": True}, "strong"),
        ("stop_gained", {"last_exon": True}, None),
        (
            "canonical_splice",
            {"splice_frame": "out_of_frame", "last_exon": False, "nt_before_final_junction": 80},
            "very_strong",
        ),
        ("canonical_splice", {"splice_frame": "in_frame", "fraction_removed": 0.09}, "moderate"),
        ("canonical_splice", {"splice_frame": "unknown", "critical_region_removed": True}, None),
        ("canonical_splice", {"splice_frame": "out_of_frame"}, None),
        ("start_lost", {"upstream_pathogenic_before_next_start": False}, "supporting"),
        ("start_lost", {"upstream_pathogenic_before_next_start": True}, "moderate"),
        ("start_lost", {"upstream_pathogenic_before_next_start": None}, None),
        ("stop_gained", {"last_exon": None, "nt_before_final_junction": 200}, None),
        (
            "stop_gained",
            {"last_exon": False, "nt_before_final_junction": 200, "rescue_excluded": False},
            None,
        ),
        (
            "stop_gained",
            {"last_exon": False, "nt_before_final_junction": 200, "relevant_exon": False},
            None,
        ),
    ],
)
def test_null_tree(cases, consequence, context, strength):
    c = cases["SYN-05"]
    null = NullContext(**({"relevant_exon": True, "rescue_excluded": True} | context))
    v = c.variant.model_copy(update={"null": null, "consequence": consequence})
    criterion = null_variant(v, c.disease)
    assert (criterion.strength if criterion else None) == strength
    assert null_variant(v, c.disease.model_copy(update={"lof_mechanism": False})) is None


@pytest.mark.parametrize(
    ("predictor", "value", "points"),
    [
        ("revel", 0.003, -8),
        ("revel", 0.0031, -4),
        ("revel", 0.016, -4),
        ("revel", 0.183, -2),
        ("revel", 0.290, -1),
        ("revel", 0.291, 0),
        ("revel", 0.6439, 0),
        ("revel", 0.644, 1),
        ("revel", 0.773, 2),
        ("revel", 0.932, 4),
        ("alphamissense", 0.099, -2),
        ("alphamissense", 0.169, -1),
        ("alphamissense", 0.17, 0),
        ("alphamissense", 0.791, 0),
        ("alphamissense", 0.792, 1),
        ("alphamissense", 0.906, 2),
        ("alphamissense", 0.99, 4),
        ("spliceai", 0.1, -1),
        ("spliceai", 0.1001, 0),
        ("spliceai", 0.1999, 0),
        ("spliceai", 0.2, 1),
    ],
)
def test_prediction_calibrations(cases, predictor, value, points):
    c = cases["SYN-26"]
    v = c.variant.model_copy(
        update={
            "consequence": "splice_region" if predictor == "spliceai" else "missense",
            "scores": Scores(**{predictor: value}),
        }
    )
    d = (
        c.disease
        if predictor == "spliceai"
        else c.disease.model_copy(update={"missense_predictor": predictor})
    )
    criterion = computational(v, d)
    assert (criterion.points if criterion else 0) == points


def test_independent_prediction_tracks_and_domain_cap(cases):
    c = cases["SYN-26"]
    scores = Scores(revel=0.94, alphamissense=0.01, spliceai=1)
    v = c.variant.model_copy(update={"scores": scores})
    d = c.disease.model_copy(update={"missense_predictor": "revel"})
    assert [
        r.code for r in sequence_criteria(c.model_copy(update={"variant": v, "disease": d}))
    ] == ["PP3"]
    assert computational(v, c.disease).points == -2
    assert computational(v.model_copy(update={"scores": Scores(alphamissense=1)}), d) is None
    assert computational(v.model_copy(update={"consequence": "canonical_splice"}), d) is None
    assert {r.code for r in sequence_criteria(c)} == {"PM1", "PP3"}


@pytest.mark.parametrize(
    ("cons", "region", "code"),
    [
        ("inframe_indel", "nonrepeat", "PM4"),
        ("stop_lost", "unknown", "PM4"),
        ("inframe_indel", "repeat_without_function", "BP3"),
        ("inframe_indel", "unknown", None),
        ("inframe_indel", "functional_repeat", None),
        ("frameshift", "nonrepeat", None),
    ],
)
def test_length_rules(cases, cons, region, code):
    c = cases["SYN-23"]
    v = c.variant.model_copy(update={"consequence": cons, "repeat_context": region})
    assert [r.code for r in sequence_criteria(c.model_copy(update={"variant": v}))] == (
        [code] if code else []
    )


def test_assertions_never_drive_scoring(cases):
    assert cases["SYN-28"].variant.clinvar
    assert evaluate(cases["SYN-28"]).score.points == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("locus", "chr23:1:A>G"),
        ("locus", "chr13:0:A>G"),
        ("locus", "chr13:1:A>A"),
        ("hgvs_c", "c."),
        ("hgvs_p", "Val123Met"),
        ("assembly", "unknown"),
        ("extra_rule", True),
        ("gnomad_release", None),
        ("scores", {"revel": 1.1}),
        ("scores", {"spliceai": float("nan")}),
    ],
)
def test_input_validation(cases, field, value):
    payload = cases["SYN-01"].model_dump()
    payload["variant"][field] = value
    with pytest.raises(ValidationError):
        Case.model_validate(payload)


def test_disease_threshold_order():
    with pytest.raises(ValidationError):
        Disease(name="test", inheritance="AD", bs1_threshold=0.06)
