"""Score the same blinded input set with each reference, blind LLM, and hybrid agent."""

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from .agents import (
    BASELINES,
    CATEGORIES,
    LLM_BASELINES,
    combine_hybrid_3vendor,
    make_baseline,
    run_agent,
)
from .data import load_suite, read_submission
from .models import AgentSubmission
from .scoring import Evaluator, Score

Board = dict[str, Score]
Leaderboard = dict[str, dict[str, Any]]


def default_submissions_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "results" / "submissions"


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
    scores: Board = {}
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


def _load_execution_profiles(sub_root: Path) -> dict[str, dict[str, Any]]:
    summary_path = sub_root.parent / "llm_3vendor_summary.json"
    if not summary_path.is_file():
        summary_path = default_submissions_dir().parent / "llm_3vendor_summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    profiles: dict[str, dict[str, Any]] = summary["execution_profiles"]
    return profiles


def leaderboard_scores(submissions_dir: Path | None = None) -> Leaderboard:
    """Deterministically score all reference, realistic text-only blind LLM, and hybrid baselines."""
    suite = load_suite()
    evaluator = Evaluator(suite)
    sub_root = submissions_dir or default_submissions_dir()
    exec_profiles = _load_execution_profiles(sub_root)
    board: Leaderboard = {}

    def _entry(name: str, rows: list[AgentSubmission]) -> dict[str, Any]:
        ep = exec_profiles[name]
        return {
            "category": CATEGORIES[name],
            "latency_ms_per_item": float(ep["latency_ms_per_item"]),
            "api_cost": str(ep["api_cost"]),
            "determinism": str(ep["determinism"]),
            **evaluator.score(rows),
        }

    deterministic_rows: dict[str, list[AgentSubmission]] = {}
    for name in BASELINES:
        agent = make_baseline(name, suite.items, suite.directory / "profiles")
        rows = run_agent(agent, suite.items)
        deterministic_rows[name] = rows
        board[name] = _entry(name, rows)

    vendor_rows: dict[str, list[AgentSubmission]] = {}
    for name in LLM_BASELINES:
        path = sub_root / f"{name}.jsonl"
        if not path.is_file():
            raise ValueError(f"missing committed blind LLM submission: {path.name}")
        rows = read_submission(path)
        vendor_rows[name] = rows
        board[name] = _entry(name, rows)

    hybrid_name = "full_trust_stack_plus_3vendor"
    hybrid_rows = combine_hybrid_3vendor(
        suite.items, deterministic_rows["full_trust_stack"], vendor_rows
    )
    committed_hybrid = sub_root / f"{hybrid_name}.jsonl"
    if committed_hybrid.is_file():
        checked = read_submission(committed_hybrid)
        if checked != hybrid_rows:
            raise ValueError(f"{committed_hybrid.name} diverges from deterministic hybrid rule")
    board[hybrid_name] = _entry(hybrid_name, hybrid_rows)
    return board


def save_scores(scores: Mapping[str, Any], root: Path) -> None:
    with publish_path(root / "results" / "baseline_leaderboard.json") as output:
        output.write_text(json.dumps(scores, indent=2, allow_nan=False) + "\n", encoding="utf-8")
