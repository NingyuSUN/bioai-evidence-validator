"""Command-line interface for BioCuration-Bench v2."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .agents import DETERMINISTIC_BASELINES, make_baseline, run_agent_timed
from .data import load_suite, read_submission, tasks_dir
from .leaderboard import build_all_v2_artifacts, publish_path
from .scoring import Evaluator


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="biocuration-bench-v2")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_score = sub.add_parser("score", help="Score a 300-row AgentSubmission JSONL file.")
    p_score.add_argument("submission", type=Path)
    p_score.add_argument("--tasks-dir", type=Path, default=tasks_dir())

    p_base = sub.add_parser("run-baselines", help="Run the 4 offline deterministic baselines.")
    p_base.add_argument("--tasks-dir", type=Path, default=tasks_dir())
    p_base.add_argument("--submissions-dir", type=Path, required=True)

    p_lb = sub.add_parser("build-leaderboard", help="Rebuild leaderboard JSON, SVGs, PNGs, and HTML.")
    p_lb.add_argument("--root", type=Path, default=tasks_dir().parent)
    p_lb.add_argument("--qa-python", type=str, default=None)
    p_lb.add_argument("--qa-png-dir", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.cmd == "score":
        suite = load_suite(args.tasks_dir)
        report = Evaluator(suite).score(read_submission(args.submission))
        print(json.dumps(report, indent=2))
        return 0

    if args.cmd == "run-baselines":
        suite = load_suite(args.tasks_dir)
        evaluator = Evaluator(suite)
        for name in DETERMINISTIC_BASELINES:
            agent = make_baseline(name, suite.items, suite.directory / "profiles")
            rows, ms = run_agent_timed(agent, suite.items)
            with publish_path(args.submissions_dir / f"{name}.jsonl") as staged:
                staged.write_text("".join(r.model_dump_json() + "\n" for r in rows), encoding="utf-8")
            sc = evaluator.score(rows)
            print(f"{name}: J={sc['macro']['metrics']['youden_j']['value']:.3f} ({ms:.3f} ms/item)")
        return 0

    if args.cmd == "build-leaderboard":
        build_all_v2_artifacts(args.root, qa_python=args.qa_python, qa_png_dir=args.qa_png_dir)
        return 0

    return 1
