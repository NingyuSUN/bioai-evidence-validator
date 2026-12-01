"""Rebuild BioCuration-Bench v2 leaderboard JSON, error taxonomy, BCG-Green SVGs/PNGs, and HTML."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BENCH_ROOT = Path(__file__).resolve().parents[1]
if str(BENCH_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT / "src"))

from biocuration_bench_v2.leaderboard import DISPLAY_NAMES, build_all_v2_artifacts  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=BENCH_ROOT)
    parser.add_argument("--submissions-dir", type=Path, default=None)
    parser.add_argument("--qa-python", type=str, default=None)
    parser.add_argument("--qa-png-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    leaderboard, _ = build_all_v2_artifacts(
        args.output_dir,
        submissions_dir=args.submissions_dir,
        qa_python=args.qa_python,
        qa_png_dir=args.qa_png_dir,
    )
    print(f"Built BioCuration-Bench v2 leaderboard ({len(leaderboard['ranking'])} arms):")
    for idx, aid in enumerate(leaderboard["ranking"], 1):
        e = leaderboard["entries"][aid]
        m = e["macro"]["metrics"]
        op = e["operational"]
        print(
            f"  {idx:2d}. {DISPLAY_NAMES.get(aid, aid):32s} [{e['category']:20s}] "
            f"J={m['youden_j']['value']:.3f} | Rec={m['defect_recall']['value']:.1%} | "
            f"Spec={m['clean_specificity']['value']:.1%} | Leak={m['hallucination_leakage']['value']:.1%} | "
            f"{op['latency_ms_per_item']:.1f} ms | ${op['estimated_cost_usd_per_1k']:.2f}/1k"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
