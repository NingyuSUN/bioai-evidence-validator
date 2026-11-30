import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from acmg_triage.benchmark import load_vignettes, run_benchmark
from acmg_triage.cli import main
from acmg_triage.io import DATA


@pytest.mark.parametrize("suffix", ["yaml", "json"])
def test_cli_exports_provenance_and_quarantine(tmp_path, suffix, cases):
    case = cases["SYN-08"]
    path = tmp_path / f"flipped.{suffix}"
    if suffix == "json":
        path.write_text(case.model_dump_json())
    else:
        path.write_bytes((Path(__file__).parents[1] / "examples/flipped-assay.yaml").read_bytes())
    result = CliRunner().invoke(main, ["evaluate", str(path)])
    assert result.exit_code == 0, result.output
    assert "Quarantined literature claims  1" in result.output and "BEV027" in result.output
    report = json.loads(path.with_suffix(".evidence.json").read_text())
    (audit,) = report["unverified_claims"]
    assert report["score"]["bayesian"] == "VUS" and report["score"]["breakdown"] == {
        "PM2_Supporting": 1,
        "PP3_Supporting": 1,
    }
    assert audit["bev_codes"] == ["BEV027"] and audit["bev"]["schema_valid"]
    md = path.with_suffix(".evidence.md").read_text()
    for value in [
        audit["claim"]["quote"],
        audit["passage"]["text"],
        audit["passage"]["sha256"],
        audit["passage"]["locator"],
        "BEV027",
        "Richards",
        "VUS",
        "PM2_Supporting",
    ]:
        assert value in md
    assert "research" in md.lower()


def test_cli_missing_source_and_input_safety(tmp_path, cases):
    p = tmp_path / "case.json"
    p.write_text(cases["SYN-03"].model_dump_json())
    lib = tmp_path / "library.json"
    lib.write_text('{"passages":[]}')
    runner = CliRunner()
    out = runner.invoke(main, ["evaluate", str(p), "--sources", str(lib)])
    assert out.exit_code == 0 and "BEV015" in out.output
    original = p.read_bytes()
    for args in (["--output", str(p)], ["--output", str(lib), "--sources", str(lib)]):
        assert runner.invoke(main, ["evaluate", str(p), *args]).exit_code != 0
        assert p.read_bytes() == original
    for content in ("id: fixture\nid: second\n", "variant: ["):
        p.write_text(content)
        out = runner.invoke(main, ["evaluate", str(p)])
        assert out.exit_code != 0 and "Error" in out.output


def test_benchmark_is_paired_reproducible_and_metrics_have_denominators(tmp_path):
    one = run_benchmark()
    out = tmp_path / "bench.json"
    cli = CliRunner().invoke(main, ["benchmark", "--output", str(out)])
    assert cli.exit_code == 0, cli.output
    assert json.loads(out.read_text()) == one.model_dump(mode="json")
    rows = one.cases
    assert len(rows) == len({r.id for r in rows}) == 28
    assert {r.gene for r in rows} == {"GJB2", "SLC26A4", "MYO7A", "MYH7", "MYBPC3", "BRCA1"}
    assert {r.expected.value for r in rows} == {
        "Benign",
        "Likely Benign",
        "VUS",
        "Likely Pathogenic",
        "Pathogenic",
    }
    assert one.unguarded.correct == 22 and one.grounded.correct == 28
    assert one.unguarded.false_pathogenic_calls == 6 and one.grounded.false_pathogenic_calls == 0
    assert one.grounded.quarantined_invalid == one.grounded.invalid_claims == 7
    assert one.grounded.quarantined_valid == 0
    for arm in (one.grounded, one.unguarded):
        assert sum(b.n for b in arm.reliability) == arm.calibration_n == 14
        assert arm.adversarial_nonpathogenic_cases == 6
    assert one.grounded.brier < one.unguarded.brier
    eligible = [r for r in rows if r.expected != "VUS"]
    brier = sum(
        (r.grounded.posterior - int(r.expected in {"Pathogenic", "Likely Pathogenic"})) ** 2
        for r in eligible
    ) / len(eligible)
    assert one.grounded.brier == pytest.approx(brier)
    for v in load_vignettes():
        assert set(v.invalid_claim_ids) <= {c.id for c in v.case.literature}
    assert (DATA / "triage-profile.yaml").is_file()


def test_missing_card_directory_preserves_previous_audit(tmp_path, cases):
    path = tmp_path / "case.json"
    path.write_text(cases["SYN-01"].model_dump_json())
    audit = tmp_path / "previous.json"
    audit.write_text("previous report")
    result = CliRunner().invoke(
        main,
        [
            "evaluate",
            str(path),
            "--output",
            str(audit),
            "--markdown",
            str(tmp_path / "missing" / "card.md"),
        ],
    )
    assert result.exit_code != 0 and audit.read_text() == "previous report"
    assert sorted(tmp_path.iterdir()) == sorted([path, audit])
