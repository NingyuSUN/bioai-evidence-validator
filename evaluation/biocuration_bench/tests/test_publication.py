import base64
import json
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

import pytest

from biocuration_bench.agents import CATEGORIES, LLM_BASELINES
from biocuration_bench.cli import main
from biocuration_bench.data import MANIFEST_SHA256
from biocuration_bench.leaderboard import format_latency_ms
from biocuration_bench.runner import leaderboard_scores
from biocuration_bench.scoring import METRICS

ROOT = Path(__file__).resolve().parents[1]
EXTRA_KEYS = {"category", "latency_ms_per_item", "api_cost", "determinism"}


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images = []
        self.download = None
        self.tables = 0

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "img":
            assert data["alt"] and data["src"].startswith("data:image/svg+xml;base64,")
            self.images.append(base64.b64decode(data["src"].split(",", 1)[1], validate=True))
        elif tag == "a" and "download" in data:
            self.download = json.loads(
                base64.b64decode(data["href"].split(",", 1)[1], validate=True)
            )
        elif tag == "table":
            self.tables += 1
        assert tag not in {"script", "link", "iframe"}


def test_published_html_and_figures(tmp_path, scores):
    assert main(["build-leaderboard", "--output-dir", str(tmp_path)]) == 0
    report = json.loads((tmp_path / "results/baseline_leaderboard.json").read_bytes())
    expected_board = leaderboard_scores()
    assert report == expected_board == json.loads((ROOT / "results/baseline_leaderboard.json").read_bytes())
    assert set(report) == set(CATEGORIES)
    for name, expected in scores.items():
        assert {k: v for k, v in report[name].items() if k not in EXTRA_KEYS} == expected
        assert report[name]["category"] == "Deterministic"
        assert report[name]["api_cost"] == "$0 local CPU"
        assert report[name]["determinism"] == "Deterministic"
    # Realistic fairness check: full_trust_stack and hybrid outrank naked text-only LLMs
    stack_j = report["full_trust_stack"]["macro"]["metrics"]["youden_j"]["value"]
    hybrid_j = report["full_trust_stack_plus_3vendor"]["macro"]["metrics"]["youden_j"]["value"]
    assert hybrid_j >= stack_j
    for llm_name in LLM_BASELINES:
        llm_j = report[llm_name]["macro"]["metrics"]["youden_j"]["value"]
        assert stack_j > llm_j
        assert report[llm_name]["api_cost"] == "Paid API"
        assert report[llm_name]["determinism"] == "Stochastic"

    html = (tmp_path / "docs/leaderboard/index.html").read_text()
    page = Page()
    page.feed(html)
    assert MANIFEST_SHA256 in html and page.tables == 4 and page.download == report
    for badge in ("Deterministic", "Frontier LLM (blind)", "Hybrid"):
        assert f">{badge}</span>" in html
    for col in ("Latency (ms/item) ↓", "API Cost", "Determinism", "$0 local CPU", "Paid API", "Stochastic"):
        assert col in html
    assert "Oracle visual-render upper bound" in html
    assert len(page.images) == 2
    for stem, image in zip(
        ["track_comparison", "leakage_vs_specificity"], page.images, strict=True
    ):
        assert image == (tmp_path / f"figures/{stem}.svg").read_bytes()
        svg = ElementTree.fromstring(image)
        assert svg.tag == "{http://www.w3.org/2000/svg}svg" and svg.attrib["viewBox"]
        assert (tmp_path / f"figures/{stem}.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert html.index("<code>full_trust_stack_plus_3vendor</code>") < html.index("<code>full_trust_stack</code>")
    assert html.index("<code>full_trust_stack</code>") < html.index("<code>naive_accept</code>")


def test_readme_table_reproduces_actual_metrics():
    readme = (ROOT / "README.md").read_text()
    board = json.loads((ROOT / "results/baseline_leaderboard.json").read_bytes())
    assert set(board) == set(CATEGORIES)
    for name, score in board.items():
        metrics = score["macro"]["metrics"]
        cells = [format(metrics[k]["value"], ".3f" if k == "youden_j" else ".1%") for k in METRICS]
        lat = format_latency_ms(float(score["latency_ms_per_item"]))
        row = (
            f"| `{name}` | {score['category']} | "
            + " | ".join(cells)
            + f" | {lat} | {score['api_cost']} | {score['determinism']} |"
        )
        assert row in readme


def test_cli_submission_round_trip(tmp_path, scores, capsys):
    directory = tmp_path / "predictions"
    assert (
        main(["run-baselines", "--output-dir", str(tmp_path), "--submissions-dir", str(directory)])
        == 0
    )
    capsys.readouterr()
    assert {p.stem for p in directory.glob("*.jsonl")} == set(scores)
    for name, expected in scores.items():
        assert main(["score", str(directory / f"{name}.jsonl")]) == 0
        assert json.loads(capsys.readouterr().out) == expected
    path = tmp_path / "empty.jsonl"
    path.write_text("")
    with pytest.raises(SystemExit) as failure:
        main(["score", str(path)])
    assert failure.value.code == 2 and "missing=" in capsys.readouterr().err
