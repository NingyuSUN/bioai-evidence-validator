"""Score the same blinded input set with each reference agent."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .agents import BASELINES, make_baseline, run_agent
from .data import load_suite
from .scoring import Evaluator, Score

Board = dict[str, Score]


@contextmanager
def publish_path(destination: Path) -> Iterator[Path]:
    """Replace a published artifact only after its complete contents are available."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as scratch:
        staged = Path(scratch) / destination.name
        yield staged
        staged.replace(destination)


def reference_scores(submissions_dir: Path | None = None) -> Board:
    suite = load_suite()
    evaluator = Evaluator(suite)
    scores = {}
    for name in BASELINES:
        agent = make_baseline(name, suite.items, suite.directory / "profiles")
        predictions = run_agent(agent, suite.items)
        scores[name] = evaluator.score(predictions)
        if submissions_dir is not None:
            with publish_path(submissions_dir / f"{name}.jsonl") as output:
                output.write_text(
                    "".join(p.model_dump_json() + "\n" for p in predictions), encoding="utf-8"
                )
    return scores


def save_scores(scores: Board, root: Path) -> None:
    with publish_path(root / "results" / "baseline_leaderboard.json") as output:
        output.write_text(json.dumps(scores, indent=2, allow_nan=False) + "\n", encoding="utf-8")
