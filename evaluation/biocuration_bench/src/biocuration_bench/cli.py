"""Console entry points for standalone submissions and reproducible reference runs."""

import argparse
import json
from pathlib import Path

from .data import load_suite, read_submission
from .scoring import Evaluator


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="biocuration-bench", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run-baselines", help="score all four reference agents")
    run.add_argument("--output-dir", type=Path, default=Path.cwd())
    run.add_argument(
        "--submissions-dir", type=Path, help="also export one blind prediction file per agent"
    )
    score = commands.add_parser("score", help="score a complete agent JSONL file")
    score.add_argument("submission", type=Path)
    build = commands.add_parser(
        "build-leaderboard", help="publish the static reference and frontier LLM leaderboard"
    )
    build.add_argument("--output-dir", type=Path, default=Path.cwd())
    build.add_argument(
        "--submissions-dir",
        type=Path,
        help="directory containing committed blind LLM submission JSONL files",
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "score":
            result = Evaluator(load_suite()).score(read_submission(args.submission))
            print(json.dumps(result, indent=2, allow_nan=False))
        elif args.command == "build-leaderboard":
            from .leaderboard import build_leaderboard

            build_leaderboard(args.output_dir, args.submissions_dir)
            print(
                "Built docs/leaderboard/index.html, results/baseline_leaderboard.json and 4 figures."
            )
        else:
            from .runner import reference_scores, save_scores

            save_scores(reference_scores(args.submissions_dir), args.output_dir)
            print("Scored 4 baselines on 90 items. Wrote results/baseline_leaderboard.json.")
    except (ValueError, OSError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    return 0
