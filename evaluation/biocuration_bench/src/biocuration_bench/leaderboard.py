"""Publish the reference scores as a portable HTML page and two vector/raster figures."""

import base64
import json
import os
from html import escape
from pathlib import Path
from string import Template

from .data import MANIFEST_SHA256, RELEASE
from .models import TRACKS
from .runner import Board, publish_path, reference_scores, save_scores
from .scoring import METRICS, RESAMPLES, SEED, Estimate, ScopeScore

NAMES = {
    "naive_accept": "Naive accept",
    "lexical_only": "Lexical only",
    "evidport_hazard_gate": "EvidPort hazard gate",
    "full_trust_stack": "Full trust stack",
}
TRACK_NAMES = {
    "provenance": "Quote provenance",
    "semantic": "Semantic fidelity",
    "policy": "Curation policy",
}
COLORS = ("#66626d", "#95640c", "#2369a3", "#08735d")
MARKERS = ("o", "s", "D", "^")
HEADERS = (
    "Defect recall ↑",
    "Clean specificity ↑",
    "Youden’s J ↑",
    "Hallucination leakage ↓",
    "Grounding precision ↑",
    "Calibration error ↓",
)


def _point(metric: Estimate) -> float:
    point = metric["value"]
    if point is None:
        raise ValueError("reference figure requires a defined point estimate")
    return point


def figures(board: Board, root: Path) -> None:
    # Matplotlib's font cache also stays inside the selected output workspace.
    os.environ.setdefault("MPLCONFIGDIR", str(root.resolve() / ".cache" / "matplotlib"))
    import matplotlib as mpl
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.ticker import PercentFormatter

    out = root / "figures"
    out.mkdir(parents=True, exist_ok=True)
    with mpl.rc_context(
        {
            "svg.hashsalt": "biocuration-bench-v1",
            "font.family": "DejaVu Sans",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.edgecolor": "#a4ada9",
            "axes.labelcolor": "#263e36",
            "xtick.color": "#44544e",
            "ytick.color": "#44544e",
            "text.color": "#20392f",
            "font.size": 10,
            "legend.frameon": False,
        }
    ):
        for kind in ("track_comparison", "leakage_vs_specificity"):
            fig = Figure(figsize=(8.0, 4.8), facecolor="white")
            FigureCanvasAgg(fig)
            ax = fig.subplots()
            ax.set_axisbelow(True)
            ax.grid(axis="x" if kind == "track_comparison" else "both", color="#e6eae8")
            for index, (name, score) in enumerate(board.items()):
                color, marker = COLORS[index], MARKERS[index]
                if kind == "track_comparison":
                    for pos, track in enumerate(TRACKS):
                        metric = score["tracks"][track]["metrics"]["youden_j"]
                        y = 2 - pos + (1.5 - index) * 0.15
                        bounds = metric["ci95"]
                        if bounds:
                            ax.hlines(y, bounds[0], bounds[1], color=color, lw=2)
                        ax.plot(
                            _point(metric),
                            y,
                            color=color,
                            marker=marker,
                            linestyle="none",
                            markersize=7,
                            label=NAMES[name] if pos == 0 else None,
                        )
                else:
                    metrics = score["macro"]["metrics"]
                    x = metrics["clean_specificity"]
                    y_metric = metrics["hallucination_leakage"]
                    px, py = _point(x), _point(y_metric)
                    if x["ci95"] and y_metric["ci95"]:
                        ax.hlines(py, x["ci95"][0], x["ci95"][1], color=color, lw=1.5)
                        ax.vlines(px, y_metric["ci95"][0], y_metric["ci95"][1], color=color, lw=1.5)
                    ax.plot(
                        px,
                        py,
                        color=color,
                        marker=marker,
                        linestyle="none",
                        markersize=7,
                        label=NAMES[name],
                    )
            if kind == "track_comparison":
                ax.set_yticks([2, 1, 0], [TRACK_NAMES[t] for t in TRACKS])
                ax.set(xlim=(-0.055, 1.055), ylim=(-0.48, 2.48), xlabel="Youden’s J")
                title = "Defect discrimination by track"
                subtitle = (
                    "Sensitivity + specificity − 1   ·   whiskers show 95% bootstrap intervals"
                )
            else:
                ax.set(
                    xlim=(0.845, 1.012),
                    ylim=(-0.055, 1.055),
                    xlabel="Clean specificity",
                    ylabel="Hallucination leakage rate",
                )
                ax.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
                ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
                title = "Hallucination leakage versus clean specificity"
                subtitle = (
                    "Equal-weight track means   ·   whiskers show marginal 95% bootstrap intervals"
                )
            fig.subplots_adjust(left=0.205, right=0.97, top=0.80, bottom=0.24)
            fig.text(0.045, 0.925, title, fontsize=17, weight="bold")
            fig.text(0.045, 0.868, subtitle, fontsize=10, color="#4a5f54")
            fig.legend(
                loc="lower center", ncol=4, fontsize=9, columnspacing=1.3, handletextpad=0.25
            )
            with publish_path(out / f"{kind}.svg") as svg:
                fig.savefig(svg, metadata={"Date": None, "Title": title})
            with publish_path(out / f"{kind}.png") as png:
                fig.savefig(png, dpi=200, metadata={"Title": title})


def _format(value: float, name: str) -> str:
    return f"{value:.3f}" if name == "youden_j" else f"{value:.1%}"


def _table(rows: list[tuple[str, ScopeScore]], caption: str) -> str:
    headings = "".join(f'<th scope="col">{title}</th>' for title in HEADERS)
    body = []
    for name, scope in rows:
        cells = []
        for key in METRICS:
            value, ci = scope["metrics"][key]["value"], scope["metrics"][key]["ci95"]
            point = _format(value, key) if value is not None else "—"
            bounds = "–".join(_format(v, key) for v in ci) if ci else "undefined"
            cells.append(f"<td>{point}<small>{bounds}</small></td>")
        body.append(f'<tr><th scope="row"><code>{escape(name)}</code></th>{"".join(cells)}</tr>')
    return (
        f'<div class="scroll" tabindex="0" role="region" aria-label="{escape(caption)}">'
        f'<table><caption>{escape(caption)}</caption><thead><tr><th scope="col">Agent</th>{headings}'
        f"</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
    )


def _data_uri(mime: str, payload: bytes) -> str:
    return "data:" + mime + ";base64," + base64.b64encode(payload).decode("ascii")


def build_leaderboard(root: Path) -> Board:
    board = reference_scores()
    figures(board, root)
    save_scores(board, root)
    order = sorted(
        board, key=lambda n: _point(board[n]["macro"]["metrics"]["youden_j"]), reverse=True
    )
    details = []
    for track in TRACKS:
        table = _table(
            [(n, board[n]["tracks"][track]) for n in order],
            f"{TRACK_NAMES[track]} · 15 defects and 15 controls",
        )
        details.append(f"<details><summary>{TRACK_NAMES[track]}</summary>{table}</details>")
    template = Template((Path(__file__).parent / "leaderboard.html").read_text(encoding="utf-8"))
    page = template.substitute(
        version=RELEASE,
        manifest=MANIFEST_SHA256,
        resamples=f"{RESAMPLES:,}",
        seed=SEED,
        table=_table(
            [(n, board[n]["macro"]) for n in order], "Macro scores and 95% bootstrap intervals"
        ),
        details="".join(details),
        track_svg=_data_uri("image/svg+xml", (root / "figures/track_comparison.svg").read_bytes()),
        leakage_svg=_data_uri(
            "image/svg+xml", (root / "figures/leakage_vs_specificity.svg").read_bytes()
        ),
        report=_data_uri("application/json", json.dumps(board, indent=2, allow_nan=False).encode()),
    )
    with publish_path(root / "docs/leaderboard/index.html") as index:
        index.write_text(page, encoding="utf-8")
    return board
