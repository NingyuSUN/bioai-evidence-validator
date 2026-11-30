"""Reproduce the checked-in results, figures and self-contained GitHub Pages entry."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from biocuration_bench.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["build-leaderboard", "--output-dir", str(ROOT), *sys.argv[1:]]))
