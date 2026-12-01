"""Regenerate every committed benchmark result and figure, offline, and compare them with the repository.

    uv run --frozen --with matplotlib==3.11.2 python tools/reproduce.py            # check; exit 1 on any difference
    uv run --frozen --with matplotlib==3.11.2 python tools/reproduce.py --write    # update the committed files
    uv run --frozen --with matplotlib==3.11.2 python tools/reproduce.py --only celltype-test figures
    uv run --frozen python tools/reproduce.py --list

Model calls, agent runs and downloads are not repeated. What they produced is committed: model answers, agent
episodes, the verification of cited papers, and content-addressed source snapshots. Every table, summary and figure is
recomputed from them. Each step runs in a scratch directory and its outputs are compared with the committed files:
text with line endings normalised (the repository stores LF), everything else byte for byte. The figures are
byte-stable for one matplotlib version, so the command pins it.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BENCH = REPO / "evaluation" / "llm_benchmark"
RESULTS = BENCH / "results"
ASSETS = REPO / "docs" / "assets"
MATPLOTLIB = "3.11.2"
TEXT = {".json", ".jsonl", ".md", ".csv", ".svg", ".txt", ".tsv"}


@dataclass
class Step:
    name: str
    what: str
    commands: list[list[str]]  # run in order; "{out}" is replaced by the scratch directory
    inputs: list[Path] = field(default_factory=list)  # committed files the step replays from, copied into scratch
    outputs: dict[Path, str] = field(default_factory=dict)  # committed file -> name in scratch
    check_only: bool = False  # a self-checking command (exit status only)
    write_commands: list[list[str]] | None = None
    figures: bool = False


def folder(path: Path, skip: tuple[str, ...] = ()) -> dict[Path, str]:
    return {p: p.name for p in sorted(path.iterdir()) if p.is_file() and p.name not in skip}


def py(script: Path, *args: str) -> list[str]:
    return [sys.executable, str(script), *args]


def replay(name: str, what: str, script: str, args: list[str], inputs: list[str], outputs: list[str]) -> Step:
    base = RESULTS / name
    return Step(name, what, [py(BENCH / script, *args)], [base / i for i in inputs], {base / o: o for o in outputs})


def case(name: str, what: str) -> Step:
    """A real-data case: run.py writes a fresh directory (it refuses to overwrite earlier evidence)."""
    results = REPO / "examples" / name / "results"
    return Step(name.replace("_", "-"), what, [py(REPO / "examples" / name / "run.py", "--output", "{out}/run")],
                outputs={p: f"run/{n}" for p, n in folder(results).items()})


STEPS = [
    Step("error-taxonomy", "Error taxonomy page from evaluation/error_taxonomy.yaml and the case results",
         [py(REPO / "tools" / "render_taxonomy.py", "--check")], check_only=True,
         write_commands=[py(REPO / "tools" / "render_taxonomy.py")]),
    Step("llm-tasks", "LLM benchmark task files from the pinned ClinVar and CIViC sources",
         [py(BENCH / "tasks.py", "--check")], check_only=True),
    Step("literature-tasks", "Literature task files", [py(BENCH / "tasks_literature.py", "--check")], check_only=True),
    Step("semantic-units", "Semantic-check units",
         [py(BENCH / "semantic_eval.py", "units", "--split", "pilot", "--check")], check_only=True),
    Step("acmg-llm-benchmark", "ACMG/AMP 3-vendor blind LLM summary verified against benchmark.yaml",
         [py(REPO / "tools" / "reproduce.py", "--check-acmg-llm", "{out}/llm_3vendor_benchmark.json")],
         inputs=[REPO / "examples" / "acmg_triage" / "results" / "llm_3vendor_benchmark.json"], check_only=True),
    Step("acmg-v2-benchmark", "ACMG-Triage v2 200-variant ClinVar benchmark rescored offline from predictions.jsonl",
         [py(REPO / "tools" / "reproduce.py", "--rescore-acmg-v2", "{out}/acmg_v2_predictions.jsonl",
             "{out}/acmg_v2_benchmark.json")],
         inputs=[REPO / "examples" / "acmg_triage_v2" / "results" / "acmg_v2_predictions.jsonl"],
         outputs={REPO / "examples" / "acmg_triage_v2" / "results" / "acmg_v2_benchmark.json": "acmg_v2_benchmark.json"}),
    case("vbo_canine", "VBO canine name mapping: decisions, controlled faults, trust boundary"),
    case("clinvar_germline", "ClinVar germline: policy reproduction, stability 2023 to 2026, faults"),
    case("civic_literature", "CIViC literature grounding: negative controls on pinned papers"),
    replay("pilot", "LLM benchmark, ClinVar tasks", "score.py", ["--split", "pilot", "--output", "{out}"],
           ["answers.jsonl"], ["rows.jsonl", "summary.json", "summary.md"]),
    replay("literature-pilot", "LLM benchmark, literature tasks with the source", "score_literature.py",
           ["--split", "pilot", "--output", "{out}"], ["answers.jsonl"], ["rows.jsonl", "summary.json", "summary.md"]),
    replay("literature-plain-pilot", "Scenario 1a: plain questions with PMID and title", "score_literature.py",
           ["--split", "pilot", "--output", "{out}"], ["answers.jsonl"], ["rows.jsonl", "summary.json", "summary.md"]),
    replay("literature-claims-pilot", "Scenario 1b: plain questions, the model picks the papers", "score_claims.py",
           ["score", "--output", "{out}"], ["answers.jsonl", "verification.jsonl"],
           ["rows.jsonl", "summary.json", "summary.md"]),
    replay("semantic-pilot", "Semantic checks: independent review and cues", "semantic_eval.py",
           ["score", "--split", "pilot", "--output", "{out}"], ["answers.jsonl"],
           ["rows.jsonl", "summary.json", "summary.md"]),
    replay("agent-pilot", "Scenario 2: agent with PubMed tools and feedback", "agent_loop.py",
           ["score", "--results", "{out}"], ["episodes.jsonl"], ["summary.json", "summary.md"]),
    replay("agent-stance-pilot", "Scenario 2b: stances and a conflicting outcome", "agent_loop.py",
           ["score", "--results", "{out}"], ["episodes.jsonl"], ["summary.json", "summary.md"]),
    replay("celltype-pilot", "Scenario 3: single-cell annotation, pilot (protocol 1)", "celltype_loop.py",
           ["score", "--results", "{out}"], ["episodes.jsonl"], ["summary.json", "summary.md"]),
    replay("celltype-test", "Scenario 3: single-cell annotation, held-out (protocol 2)", "celltype_loop.py",
           ["score", "--results", "{out}"], ["episodes.jsonl"], ["summary.json", "summary.md"]),
    replay("celltype-external", "Scenario 3: single-cell annotation, external studies (protocol 3)", "celltype_loop.py",
           ["score", "--results", "{out}"], ["episodes.jsonl"], ["summary.json", "summary.md"]),
    replay("extraction-pilot", "Scenario 4: claims extracted from openly licensed papers, pilot", "extraction_loop.py",
           ["score", "--results", "{out}"], ["episodes.jsonl", "reviews.jsonl"],
           ["summary.json", "summary.md", "expert_sample/key.jsonl", "expert_sample/labels.csv",
            "expert_sample/packet.md"]),
    replay("extraction-test", "Scenario 4: claims extracted from openly licensed papers, test split", "extraction_loop.py",
           ["score", "--results", "{out}"], ["episodes.jsonl", "reviews.jsonl"],
           ["summary.json", "summary.md", "expert_sample/key.jsonl", "expert_sample/labels.csv",
            "expert_sample/packet.md"]),
    Step("risk-signals", "Which routing signals predict a wrong answer, from the committed runs",
         [py(BENCH / "risk_signals.py", "--output", "{out}")],
         outputs={RESULTS / "risk-signals" / n: n for n in ("summary.json", "summary.md")}),
    Step("celltype-audit", "Audit dry run of the auto-admitted single-cell annotations, with a stand-in auditor",
         [py(BENCH / "audit_celltype.py", "--output", "{out}/run")],
         outputs={RESULTS / "celltype-audit" / n: f"run/{n}" for n in (
             "predictions.csv", "sample/audit_sheet.csv", "sample/audit_manifest.json", "audit_packet.md",
             "stand_in_annotations.csv", "audit_report.json", "summary.json", "summary.md")}),
    Step("figures", "Figures in docs/assets, from the committed summaries",
         [py(REPO / "examples" / "clinvar_germline" / "plot.py", "--output", "{out}/clinvar_germline_benchmark.svg"),
          py(REPO / "examples" / "vbo_canine" / "plot.py", "--output", "{out}/vbo_canine_benchmark.svg"),
          py(BENCH / "plot.py", "--output", "{out}/ai_validation_results.svg", "--funnel", "{out}/ai_validation_funnel.svg",
             "--extraction", "{out}/ai_extraction_funnel.svg")],
         outputs={ASSETS / n: n for n in ("clinvar_germline_benchmark.svg", "vbo_canine_benchmark.svg",
                                          "ai_validation_results.svg", "ai_validation_funnel.svg",
                                          "ai_extraction_funnel.svg")}, figures=True),
]


def same(committed: Path, produced: Path) -> bool:
    a, b = committed.read_bytes(), produced.read_bytes()
    if committed.suffix in TEXT:
        a, b = a.replace(b"\r\n", b"\n"), b.replace(b"\r\n", b"\n")
    return a == b


def run(step: Step, write: bool) -> tuple[str, str]:
    """(status, detail) for one step."""
    if step.figures:
        try:
            import matplotlib
        except ImportError:
            return "skipped", f"needs matplotlib=={MATPLOTLIB} (uv run --with matplotlib=={MATPLOTLIB})"
        if matplotlib.__version__ != MATPLOTLIB:
            return "skipped", f"needs matplotlib=={MATPLOTLIB}, found {matplotlib.__version__}"
    with tempfile.TemporaryDirectory(prefix=f"reproduce-{step.name}-") as scratch:
        out = Path(scratch)
        for source in step.inputs:
            shutil.copyfile(source, out / source.name)
        for command in (step.write_commands if write and step.write_commands else step.commands):
            done = subprocess.run([part.replace("{out}", scratch) for part in command], cwd=out, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace")
            if done.returncode != 0:
                message = (done.stderr or done.stdout).strip().splitlines()
                return "failed", message[-1] if message else f"exit {done.returncode}"
        if step.check_only:
            return ("written" if write and step.write_commands else "identical"), ""
        different = [c for c, name in step.outputs.items() if not (out / name).exists() or not same(c, out / name)]
        if write:
            for committed, name in step.outputs.items():
                if (out / name).exists() and not same(committed, out / name):
                    committed.write_bytes((out / name).read_bytes().replace(b"\r\n", b"\n")
                                          if committed.suffix in TEXT else (out / name).read_bytes())
            return ("written" if different else "identical"), ", ".join(c.name for c in different)
        if different:
            return "different", ", ".join(str(c.relative_to(REPO)) for c in different)
        return "identical", f"{len(step.outputs)} file(s)"


def check_acmg_llm(path: Path) -> int:
    import json

    import yaml

    data = json.loads(path.read_text(encoding="utf-8"))
    bench_yaml = REPO / "examples" / "acmg_triage" / "src" / "acmg_triage" / "data" / "benchmark.yaml"
    spec = yaml.safe_load(bench_yaml.read_text(encoding="utf-8"))
    by_id = {v["case"]["id"]: v for v in spec["cases"]}
    cases = data["cases"]
    assert len(cases) == len(by_id) == 28
    pos = {"Pathogenic", "Likely Pathogenic"}
    for row in cases:
        vig = by_id[row["id"]]
        assert row["expected"] == vig["expected"]
        assert sorted(row["invalid_claim_ids"]) == sorted(vig.get("invalid_claim_ids", []))
    for vkey, vinfo in data["vendors"].items():
        m = vinfo["metrics"]
        correct = sum(1 for r in cases if r["vendors"][vkey]["classification"] == r["expected"])
        adv = [r for r in cases if r["invalid_claim_ids"] and r["expected"] not in pos]
        fp_adv = sum(1 for r in adv if r["vendors"][vkey]["classification"] in pos)
        inv_total = sum(len(r["invalid_claim_ids"]) for r in cases)
        inv_caught = sum(
            len(set(r["invalid_claim_ids"]) & set(r["vendors"][vkey]["flagged_invalid_claims"])) for r in cases
        )
        val_quar = sum(
            len(set(r["valid_claim_ids"]) & set(r["vendors"][vkey]["flagged_invalid_claims"])) for r in cases
        )
        assert (m["n"], m["completed"], m["correct"]) == (28, 28, correct)
        assert (m["adversarial_nonpathogenic_cases"], m["false_pathogenic_calls"]) == (len(adv), fp_adv)
        assert (m["invalid_claims"], m["quarantined_invalid"], m["quarantined_valid"]) == (
            inv_total,
            inv_caught,
            val_quar,
        )
    return 0


def rescore_acmg_v2(pred_jsonl: Path, out_json: Path) -> int:
    """Deterministically rebuild acmg_v2_benchmark.json offline using locked dependencies only."""
    import hashlib
    import json

    v2_root = REPO / "examples" / "acmg_triage_v2"
    v2_src = str(v2_root / "src")
    if v2_src not in sys.path:
        sys.path.insert(0, v2_src)

    from acmg_triage_v2.bayesian import ODDS_PER_POINT, PRIOR, combine_tavtigian
    from acmg_triage_v2.models import (
        CohortVariant,
        Criterion,
        EvidencePack,
        ExtractedLiteratureClaim,
        GenePolicy,
        PredictionRow,
    )
    from acmg_triage_v2.prompts import prompt_templates_sha256
    from acmg_triage_v2.rules import deterministic_sequence_criteria
    from acmg_triage_v2.scoring import score_arm_predictions

    manifest_path = v2_root / "data" / "manifest.sha256.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files: dict[str, str] = manifest["files"]
    for rel_path, expected_hash in files.items():
        actual = hashlib.sha256((v2_root / rel_path).read_bytes()).hexdigest()
        if actual != expected_hash:
            raise ValueError(f"SHA-256 mismatch on {rel_path}")
    bundle_actual = hashlib.sha256(
        json.dumps(dict(sorted(files.items())), sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    if bundle_actual != manifest["bundle_sha256"]:
        raise ValueError("ACMG-Triage v2 bundle_sha256 mismatch")

    cohort_raw = json.loads((v2_root / "data" / "clinvar_200_cohort.json").read_text(encoding="utf-8"))
    cohort = [CohortVariant.model_validate(r) for r in cohort_raw["variants"]]
    policies_raw = json.loads((v2_root / "data" / "disease_policies.json").read_text(encoding="utf-8"))
    policies = {g: GenePolicy.model_validate(p) for g, p in policies_raw["genes"].items()}
    packs = {
        p.stem: EvidencePack.model_validate_json(p.read_text(encoding="utf-8"))
        for p in sorted((v2_root / "data" / "evidence_packs").glob("CV2-*.json"))
    }

    rows = [
        PredictionRow.model_validate_json(line)
        for line in pred_jsonl.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_av: dict[tuple[str, str], list[PredictionRow]] = {}
    for r in rows:
        by_av.setdefault((r.arm, r.vendor), []).append(r)

    vendor_specs = (
        ("openai_codex_gpt_6_2_sol", "OpenAI", "OpenAI GPT-6.2-Sol (Codex)", "gpt-6.2-sol"),
        ("anthropic_claude_sonnet_5_5", "Anthropic", "Claude Sonnet 5.5 (Claude Code)", "claude-sonnet-5-5"),
        ("google_gemini_4_neon_low", "Google", "Gemini 4 Neon (AGY)", "gemini-4-neon-low"),
    )

    arms_summary: dict[str, object] = {}
    for vid, vname, dname, cmodel in vendor_specs:
        a_rows = by_av[("arm_a_naked", vid)]
        b_rows = by_av[("arm_b_grounded", vid)]
        arms_summary[f"arm_a_naked__{vid}"] = {
            "arm": "arm_a_naked",
            "mode_label": "Arm A — Naked Blind LLM",
            "vendor_id": vid,
            "vendor": vname,
            "display_name": f"{dname} [Arm A: Naked Blind]",
            "configured_model": cmodel,
            "calls_completed": len(a_rows),
            "metrics": score_arm_predictions(cohort, a_rows),
        }
        arms_summary[f"arm_b_grounded__{vid}"] = {
            "arm": "arm_b_grounded",
            "mode_label": "Arm B — ACMG-Triage v2 Grounded (EvidPort + BEV027 + Tavtigian)",
            "vendor_id": vid,
            "vendor": vname,
            "display_name": f"{dname} [Arm B: Grounded]",
            "configured_model": cmodel,
            "calls_completed": len(b_rows),
            "metrics": score_arm_predictions(cohort, b_rows),
        }

    ablations: dict[str, object] = {}
    if ("deterministic_seq_pop_only", "Deterministic") in by_av:
        ablations["deterministic_seq_pop_only"] = {
            "description": "Deterministic gnomAD v4 + Ensembl VEP + Tavtigian Bayesian without LLM literature extraction ($0 local CPU).",
            "metrics": score_arm_predictions(cohort, by_av[("deterministic_seq_pop_only", "Deterministic")]),
        }
    if ("arm_b_grounded_3vendor_consensus", "Multi-Vendor Consensus") in by_av:
        ablations["arm_b_grounded_3vendor_consensus"] = {
            "description": "2/3 majority-consensus LLM literature extraction + EvidPort + BEV027 + Tavtigian Bayesian.",
            "metrics": score_arm_predictions(cohort, by_av[("arm_b_grounded_3vendor_consensus", "Multi-Vendor Consensus")]),
        }

    unguarded_by_vendor: dict[str, object] = {}
    for vid, _, _, _ in vendor_specs:
        ung_rows: list[PredictionRow] = []
        for r in by_av[("arm_b_grounded", vid)]:
            pack = packs[r.case_id]
            seq_c = deterministic_sequence_criteria(pack, policies[pack.variant.gene])
            ext_c = [
                ExtractedLiteratureClaim.model_validate(c)
                for c in (r.audit_meta.get("extracted_claims_raw") or [])
            ]
            lit_c = [
                Criterion(
                    code=cl.criterion,
                    strength=cl.strength,
                    reason=f"Unguarded LLM extraction from {cl.source_id}",
                    source_ids=(cl.source_id,),
                )
                for cl in ext_c
            ]
            comb = combine_tavtigian([*seq_c, *lit_c])
            ung_rows.append(
                PredictionRow(
                    case_id=r.case_id,
                    arm="arm_b_unguarded",
                    vendor=vid,
                    model=r.model,
                    classification=comb.classification,
                    richards_classification=comb.richards_classification,
                    p_pathogenic=comb.posterior,
                    points=comb.points,
                    applied_criteria=[c.label for c in comb.deduplicated_criteria],
                    citations_total=r.citations_verified + r.claims_quarantined,
                    citations_verified=r.citations_verified,
                    citations_unverified=r.claims_quarantined,
                    claims_quarantined=0,
                    quarantine_reasons=r.quarantine_reasons,
                    latency_seconds=r.latency_seconds,
                    rationale=r.rationale,
                )
            )
        unguarded_by_vendor[vid] = score_arm_predictions(cohort, ung_rows)
    ablations["arm_b_without_evidport_bev027"] = {
        "description": "Diagnostic ablation admitting Arm B LLM literature extractions without EvidPort/BEV027 quarantine.",
        "by_vendor": unguarded_by_vendor,
    }

    a_keys = [f"arm_a_naked__{vid}" for vid, _, _, _ in vendor_specs]
    b_keys = [f"arm_b_grounded__{vid}" for vid, _, _, _ in vendor_specs]

    def _mean_m(klist: list[str], fn: object) -> float:
        getter = fn  # type: ignore[assignment]
        vals = [float(getter(arms_summary[k]["metrics"])) for k in klist]  # type: ignore[index, operator]
        return round(sum(vals) / len(vals), 4)

    macro_comparison = {
        "arm_a_naked_3vendor_mean": {
            "accuracy_5class": _mean_m(a_keys, lambda m: m["accuracy_5class"]["rate"]),
            "accuracy_3class": _mean_m(a_keys, lambda m: m["accuracy_3class"]["rate"]),
            "binary_macro_f1": _mean_m(a_keys, lambda m: m["binary_plp_vs_blb"]["macro_f1"]),
            "sensitivity_plp": _mean_m(a_keys, lambda m: m["binary_plp_vs_blb"]["sensitivity_plp"]),
            "specificity_no_false_plp": _mean_m(a_keys, lambda m: m["binary_plp_vs_blb"]["specificity_no_false_plp"]),
            "critical_error_rate_resolved_160": _mean_m(a_keys, lambda m: m["critical_clinical_errors"]["rate_on_resolved_160"]),
            "critical_error_count_mean": _mean_m(a_keys, lambda m: m["critical_clinical_errors"]["total_count"]),
            "unverified_citation_rate": _mean_m(a_keys, lambda m: m["citation_grounding"]["unverified_citation_rate"]),
            "brier_resolved_160": _mean_m(a_keys, lambda m: m["calibration"]["brier_resolved_160"]),
            "ece_5bin_resolved_160": _mean_m(a_keys, lambda m: m["calibration"]["ece_5bin_resolved_160"]),
        },
        "arm_b_grounded_3vendor_mean": {
            "accuracy_5class": _mean_m(b_keys, lambda m: m["accuracy_5class"]["rate"]),
            "accuracy_3class": _mean_m(b_keys, lambda m: m["accuracy_3class"]["rate"]),
            "binary_macro_f1": _mean_m(b_keys, lambda m: m["binary_plp_vs_blb"]["macro_f1"]),
            "sensitivity_plp": _mean_m(b_keys, lambda m: m["binary_plp_vs_blb"]["sensitivity_plp"]),
            "specificity_no_false_plp": _mean_m(b_keys, lambda m: m["binary_plp_vs_blb"]["specificity_no_false_plp"]),
            "critical_error_rate_resolved_160": _mean_m(b_keys, lambda m: m["critical_clinical_errors"]["rate_on_resolved_160"]),
            "critical_error_count_mean": _mean_m(b_keys, lambda m: m["critical_clinical_errors"]["total_count"]),
            "unverified_citation_rate": _mean_m(b_keys, lambda m: m["citation_grounding"]["unverified_citation_rate"]),
            "brier_resolved_160": _mean_m(b_keys, lambda m: m["calibration"]["brier_resolved_160"]),
            "ece_5bin_resolved_160": _mean_m(b_keys, lambda m: m["calibration"]["ece_5bin_resolved_160"]),
        },
    }

    summary = {
        "schema_version": "2.0.0",
        "benchmark": "ACMG-Triage v2 — 200 Real ClinVar Clinical Variant Benchmark",
        "manifest_bundle_sha256": manifest["bundle_sha256"],
        "prompt_templates_sha256": prompt_templates_sha256(),
        "protocol": {
            "n_variants": len(cohort),
            "n_vendors": len(vendor_specs),
            "n_modes": 2,
            "total_real_blind_llm_calls": len(cohort) * len(vendor_specs) * 2,
            "gold_labels_withheld_from_prompts": True,
            "zero_tool_empty_workdir_isolation": True,
            "tavtigian_prior": PRIOR,
            "tavtigian_odds_multiplier": ODDS_PER_POINT,
            "point_thresholds": {
                "Pathogenic": ">= 10",
                "Likely Pathogenic": "6..9",
                "VUS": "0..5",
                "Likely Benign": "-5..-1",
                "Benign": "<= -6 (or BA1 Stand-Alone)",
            },
        },
        "cohort_summary": {
            "strata_counts": cohort_raw["strata_counts"],
            "class_5_counts": cohort_raw["class_5_counts"],
            "consequence_counts": cohort_raw["consequence_counts"],
            "gene_counts": cohort_raw["gene_counts"],
        },
        "macro_comparison_3vendor_mean": macro_comparison,
        "arms": arms_summary,
        "ablations": ablations,
        "predictions_path": "results/acmg_v2_predictions.jsonl",
        "predictions_sha256": hashlib.sha256(pred_jsonl.read_bytes()).hexdigest(),
    }
    out_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true", help="update the committed files with what is regenerated")
    parser.add_argument("--only", nargs="+", metavar="STEP", help="run only these steps")
    parser.add_argument("--list", action="store_true", help="list the steps and exit")
    parser.add_argument("--check-acmg-llm", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--rescore-acmg-v2", nargs=2, type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.check_acmg_llm is not None:
        return check_acmg_llm(args.check_acmg_llm)
    if args.rescore_acmg_v2 is not None:
        return rescore_acmg_v2(args.rescore_acmg_v2[0], args.rescore_acmg_v2[1])
    if args.list:
        for step in STEPS:
            print(f"{step.name:24} {step.what}")
        return 0
    unknown = set(args.only or []) - {s.name for s in STEPS}
    if unknown:
        parser.error(f"unknown step(s): {', '.join(sorted(unknown))}")
    failures = 0
    for step in (s for s in STEPS if not args.only or s.name in args.only):
        started = time.monotonic()
        status, detail = run(step, args.write)
        failures += status in ("failed", "different", "skipped")
        print(f"{status:10} {step.name:24} {time.monotonic() - started:6.1f}s  {detail}", flush=True)
    print("all reproduced" if not failures else f"{failures} step(s) not reproduced")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
