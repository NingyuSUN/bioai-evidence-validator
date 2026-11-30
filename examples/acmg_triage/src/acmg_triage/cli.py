from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from .benchmark import run_benchmark
from .engine import evaluate
from .evidence import EvidenceGate
from .io import load_catalog, read_mapping
from .models import Case
from .report import DISCLAIMER, write_evaluation, write_json

INPUT = click.Path(exists=True, dir_okay=False, path_type=Path)
OUTPUT = click.Path(dir_okay=False, path_type=Path)


@click.group()
def main() -> None:
    """Evidence-grounded germline variant triage for research and education."""


@main.command("evaluate")
@click.argument("case_file", type=INPUT)
@click.option(
    "--sources", type=INPUT, help="Trusted passage catalog. Defaults to bundled synthetic passages."
)
@click.option("--output", type=OUTPUT, help="JSON audit path. Default: CASE.evidence.json.")
@click.option("--markdown", type=OUTPUT, help="Evidence card path. Default: CASE.evidence.md.")
def evaluate_command(
    case_file: Path, sources: Path | None, output: Path | None, markdown: Path | None
) -> None:
    """Evaluate a YAML or JSON case offline and export both reports."""
    output = output or case_file.with_suffix(".evidence.json")
    markdown = markdown or case_file.with_suffix(".evidence.md")
    paths = [p.resolve() for p in (case_file, sources, output, markdown) if p is not None]
    if len(paths) != len(set(paths)):
        raise click.ClickException("Case, catalog and output paths must be distinct.")
    try:
        case = Case.model_validate(read_mapping(case_file))
        gate = EvidenceGate(load_catalog(sources)) if sources else None
        result = evaluate(case, gate)
        write_evaluation(result, output, markdown)
    except (ValueError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    console = Console(markup=False)
    console.print(f"{case.id} · {case.variant.subject} · {case.disease.name}", style="bold")
    console.print(f"Richards  {result.score.richards.value}")
    console.print(
        f"Bayesian  {result.score.bayesian.value}   {result.score.points:+d} points   "
        f"posterior {result.score.posterior:.4f}"
    )
    table = Table("Criterion", "Points", "Evidence")
    for c in result.criteria:
        table.add_row(c.label, f"{c.points:+d}", c.reason)
    console.print(table)
    console.print(f"Quarantined literature claims  {len(result.unverified_claims)}")
    for audit in result.unverified_claims:
        console.print(f"  {audit.claim.id}  {', '.join(audit.bev_codes) or 'study ineligible'}")
    console.print(f"JSON  {output}\nMarkdown  {markdown}\n{DISCLAIMER}")


@main.command("benchmark")
@click.option(
    "--output", type=OUTPUT, help="Write paired case results and calibration bins as JSON."
)
def benchmark_command(output: Path | None) -> None:
    """Replay the built-in ClinVar-inspired synthetic benchmark offline."""
    result = run_benchmark()
    if output:
        try:
            write_json(output, result)
        except OSError as exc:
            raise click.ClickException(str(exc)) from exc
    table = Table(
        "Arm",
        "Accuracy",
        "False P/LP",
        "Caught",
        "Brier",
        "ECE",
        title=f"Synthetic benchmark · {len(result.cases)} cases",
    )
    for name, m in [("Unguarded", result.unguarded), ("Grounded", result.grounded)]:
        table.add_row(
            name,
            f"{m.correct}/{m.n}",
            f"{m.false_pathogenic_calls}/{m.adversarial_nonpathogenic_cases}",
            f"{m.quarantined_invalid}/{m.invalid_claims}",
            f"{m.brier:.4f}",
            f"{m.expected_calibration_error:.4f}",
        )
    Console().print(table)


if __name__ == "__main__":
    main()
