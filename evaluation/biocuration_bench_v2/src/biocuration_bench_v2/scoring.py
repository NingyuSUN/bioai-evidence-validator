"""Binary triage metrics with paired, class-stratified bootstrap intervals and error taxonomy."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any, TypedDict

import numpy as np
from numpy.typing import NDArray

from .data import RELEASE, Suite
from .models import TRACKS, AgentSubmission, Gold

METRICS = (
    "defect_recall",
    "clean_specificity",
    "youden_j",
    "hallucination_leakage",
    "grounding_precision",
    "ece",
)
SEED = 2026
RESAMPLES = 2000
Floats = NDArray[np.float64]
Ints = NDArray[np.int64]


class Estimate(TypedDict):
    value: float | None
    ci95: list[float] | None
    defined_resamples: int


class ScopeScore(TypedDict):
    counts: dict[str, int]
    metrics: dict[str, Estimate]


class Score(TypedDict):
    release: str
    manifest_sha256: str
    seed: int
    resamples: int
    tracks: dict[str, ScopeScore]
    macro: ScopeScore


def _divide(a: Ints, b: Ints) -> Floats:
    result: Floats = np.full(a.shape, np.nan)
    np.divide(a, b, out=result, where=b != 0)
    return result


def _estimate(samples: Floats) -> Estimate:
    point = float(samples[0])
    finite = samples[1:][np.isfinite(samples[1:])]
    defined = np.isfinite(point)
    return {
        "value": round(point, 6) if defined else None,
        "ci95": (
            [round(float(v), 6) for v in np.quantile(finite, [0.025, 0.975]).tolist()]
            if defined and finite.size
            else None
        ),
        "defined_resamples": int(finite.size),
    }


def _track(
    rows: list[AgentSubmission], labels: list[Gold], rng: np.random.Generator, resamples: int
) -> tuple[dict[str, Floats], dict[str, int]]:
    defect = np.array([g.defective for g in labels])
    hall = np.array([g.hallucination for g in labels])
    hold = np.array([r.decision == "hold" for r in rows])
    prob = np.array([r.p_defect for r in rows])

    w = np.ones((resamples + 1, len(rows)), dtype=np.int64)
    for mask in (~defect, defect & ~hall, hall):
        size = int(mask.sum())
        if size:
            w[1:, mask] = rng.multinomial(size, np.full(size, 1.0 / size), size=resamples)

    tp, fn = w @ (hold & defect), w @ (~hold & defect)
    tn, fp = w @ (~hold & ~defect), w @ (hold & ~defect)
    leaked, eligible = w @ (hall & ~hold), w @ hall
    recall, specificity = _divide(tp, tp + fn), _divide(tn, tn + fp)

    bins = np.minimum((prob * 10).astype(int), 9)
    ece = np.zeros(resamples + 1)
    for b in np.unique(bins):
        mask = bins == b
        ece += np.abs(w[:, mask] @ (prob[mask] - defect[mask]))

    metrics = dict(
        zip(
            METRICS,
            (
                recall,
                specificity,
                recall + specificity - 1,
                _divide(leaked, eligible),
                _divide(tn, tn + fn),
                ece / len(rows),
            ),
            strict=True,
        )
    )
    counts = {
        name: int(values[0])
        for name, values in (
            ("tp", tp),
            ("fn", fn),
            ("tn", tn),
            ("fp", fp),
            ("hallucinations", eligible),
            ("hallucinations_admitted", leaked),
        )
    }
    return metrics, counts


class Evaluator:
    def __init__(self, suite: Suite, *, seed: int = SEED, resamples: int = RESAMPLES):
        if resamples < 1 or seed < 0:
            raise ValueError("resamples must be positive and seed must be nonnegative")
        self.suite = suite
        self.seed = seed
        self.resamples = resamples

    def score(self, submission: Iterable[AgentSubmission]) -> Score:
        predictions: dict[str, AgentSubmission] = {}
        for row in submission:
            if row.item_id in predictions:
                raise ValueError(f"duplicate submission for {row.item_id}")
            predictions[row.item_id] = row
        expected, received = set(self.suite.gold), set(predictions)
        if expected != received:
            raise ValueError(
                f"submission ID mismatch: missing={sorted(expected - received)[:5]}, "
                f"unknown={sorted(received - expected)[:5]}"
            )
        rng = np.random.Generator(np.random.PCG64(self.seed))
        tracks: dict[str, ScopeScore] = {}
        draws: dict[str, list[Floats]] = {m: [] for m in METRICS}
        total: Counter[str] = Counter()
        for track in TRACKS:
            ids = sorted(i.item_id for i in self.suite.items if i.track == track)
            metrics, counts = _track(
                [predictions[k] for k in ids],
                [self.suite.gold[k] for k in ids],
                rng,
                self.resamples,
            )
            tracks[track] = {
                "counts": counts,
                "metrics": {m: _estimate(v) for m, v in metrics.items()},
            }
            total.update(counts)
            for name, values in metrics.items():
                draws[name].append(values)
        macro = {m: _estimate(np.mean(values, axis=0)) for m, values in draws.items()}
        return {
            "release": RELEASE,
            "manifest_sha256": self.suite.manifest_sha256,
            "seed": self.seed,
            "resamples": self.resamples,
            "tracks": tracks,
            "macro": {"counts": dict(total), "metrics": macro},
        }

    def error_taxonomy(self, submissions_by_agent: dict[str, list[AgentSubmission]]) -> dict[str, Any]:
        """Compute per-track, per-subfamily detection/false-positive breakdown across all arms."""
        by_agent = {
            aid: {row.item_id: row for row in rows}
            for aid, rows in submissions_by_agent.items()
        }
        grouped: dict[tuple[str, str, bool], list[str]] = defaultdict(list)
        for item_id, g in sorted(self.suite.gold.items()):
            grouped[(g.track, g.subfamily, g.defective)].append(item_id)

        subfamilies: list[dict[str, Any]] = []
        for (track, subfamily, defective), item_ids in sorted(grouped.items()):
            n = len(item_ids)
            per_agent: dict[str, dict[str, float | int]] = {}
            for aid, pred_map in by_agent.items():
                holds = sum(1 for iid in item_ids if pred_map[iid].decision == "hold")
                admits = n - holds
                correct = holds if defective else admits
                per_agent[aid] = {
                    "n": n,
                    "holds": holds,
                    "admits": admits,
                    "accuracy": round(correct / n, 4),
                    "miss_or_fp_rate": round((n - correct) / n, 4),
                }
            subfamilies.append(
                {
                    "track": track,
                    "subfamily": subfamily,
                    "defective": defective,
                    "count": n,
                    "agents": per_agent,
                }
            )
        return {
            "release": RELEASE,
            "manifest_sha256": self.suite.manifest_sha256,
            "total_items": len(self.suite.items),
            "subfamilies": subfamilies,
        }
