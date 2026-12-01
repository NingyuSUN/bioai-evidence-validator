"""Publish the deterministic, realistic blind LLM, and hybrid scores as HTML and figures."""

import base64
import json
import os
from html import escape
from pathlib import Path
from string import Template
from typing import Any

from .agents import CATEGORIES
from .data import MANIFEST_SHA256, RELEASE
from .models import TRACKS
from .runner import Leaderboard, leaderboard_scores, publish_path, save_scores
from .scoring import METRICS, RESAMPLES, SEED, Estimate, ScopeScore

NAMES = {
    "naive_accept": "Naive accept",
    "lexical_only": "Lexical only",
    "evidport_hazard_gate": "EvidPort hazard gate",
    "full_trust_stack": "Full trust stack",
    "openai_codex_gpt_6_2_sol": "OpenAI GPT-6.2-Sol (text-only)",
    "anthropic_claude_sonnet_5_5": "Claude Sonnet 5.5 (text-only)",
    "google_gemini_4_neon": "Gemini 4 Neon (text-only)",
    "full_trust_stack_plus_3vendor": "Full stack + 3-vendor LLM",
}
STYLES: dict[str, tuple[str, str]] = {
    "naive_accept": ("#6b7280", "o"),
    "lexical_only": ("#a16207", "s"),
    "evidport_hazard_gate": ("#2563eb", "D"),
    "full_trust_stack": ("#047857", "^"),
    "openai_codex_gpt_6_2_sol": ("#7c3aed", "P"),
    "anthropic_claude_sonnet_5_5": ("#c2410c", "X"),
    "google_gemini_4_neon": ("#0891b2", "v"),
    "full_trust_stack_plus_3vendor": ("#be185d", "*"),
}
BADGE_CLASS = {
    "Deterministic": "b-det",
    "Frontier LLM (blind)": "b-llm",
    "Hybrid": "b-hyb",
}
TRACK_NAMES = {
    "provenance": "Quote provenance",
    "semantic": "Semantic fidelity",
    "policy": "Curation policy",
}
HEADERS = (
    "Defect recall ↑",
    "Clean specificity ↑",
    "Youden’s J ↑",
    "Hallucination leakage ↓",
    "Grounding precision ↑",
    "Calibration error ↓",
)
OPS_HEADERS = (
    "Latency (ms/item) ↓",
    "API Cost",
    "Determinism",
)


def format_latency_ms(ms: float) -> str:
    if ms < 1.0:
        return f"{ms:.2f}"
    if ms < 100.0:
        return f"{ms:.1f}"
    return f"{ms:,.0f}"


def _point(metric: Estimate) -> float:
    point = metric["value"]
    if point is None:
        raise ValueError("reference figure requires a defined point estimate")
    return point


def _ordered_agents(board: Leaderboard) -> list[str]:
    return sorted(
        board,
        key=lambda n: (
            _point(board[n]["macro"]["metrics"]["youden_j"]),
            -_point(board[n]["macro"]["metrics"]["hallucination_leakage"]),
            -float(board[n]["latency_ms_per_item"]),
        ),
        reverse=True,
    )


def figures(board: Leaderboard, root: Path) -> None:
    os.environ.setdefault("MPLCONFIGDIR", str(root.resolve() / ".cache" / "matplotlib"))
    import matplotlib as mpl
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.ticker import PercentFormatter

    out = root / "figures"
    out.mkdir(parents=True, exist_ok=True)
    order = _ordered_agents(board)
    total_agents = len(order)
    center = (total_agents - 1) / 2.0
    step = min(0.13, 0.72 / max(total_agents - 1, 1))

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
            fig = Figure(figsize=(9.0, 5.9), facecolor="white")
            FigureCanvasAgg(fig)
            ax = fig.subplots()
            ax.set_axisbelow(True)
            ax.grid(axis="x" if kind == "track_comparison" else "both", color="#e6eae8")
            min_x = 1.0
            seen_xy: dict[tuple[float, float], int] = {}
            for index, name in enumerate(order):
                score = board[name]
                color, marker = STYLES[name]
                msize = 9.4 if marker == "*" else 7.0
                if kind == "track_comparison":
                    for pos, track in enumerate(TRACKS):
                        metric = score["tracks"][track]["metrics"]["youden_j"]
                        val = _point(metric)
                        min_x = min(min_x, val)
                        y = 2 - pos + (center - index) * step
                        bounds = metric["ci95"]
                        if bounds:
                            min_x = min(min_x, bounds[0])
                            ax.hlines(y, bounds[0], bounds[1], color=color, lw=1.8, alpha=0.88)
                        ax.plot(
                            val,
                            y,
                            color=color,
                            marker=marker,
                            linestyle="none",
                            markersize=msize,
                            label=NAMES[name] if pos == 0 else None,
                        )
                else:
                    metrics = score["macro"]["metrics"]
                    x = metrics["clean_specificity"]
                    y_metric = metrics["hallucination_leakage"]
                    px, py = _point(x), _point(y_metric)
                    min_x = min(min_x, px)
                    key_xy = (round(px, 4), round(py, 4))
                    dup_idx = seen_xy.get(key_xy, 0)
                    seen_xy[key_xy] = dup_idx + 1
                    plot_x = px - dup_idx * 0.0028
                    if x["ci95"] and y_metric["ci95"]:
                        min_x = min(min_x, x["ci95"][0])
                        ax.hlines(py, x["ci95"][0], x["ci95"][1], color=color, lw=1.5, alpha=0.85)
                        ax.vlines(
                            plot_x,
                            y_metric["ci95"][0],
                            y_metric["ci95"][1],
                            color=color,
                            lw=1.5,
                            alpha=0.85,
                        )
                    ax.plot(
                        plot_x,
                        py,
                        color=color,
                        marker=marker,
                        linestyle="none",
                        markersize=msize,
                        label=NAMES[name],
                    )
            if kind == "track_comparison":
                for sep in (0.5, 1.5):
                    ax.axhline(sep, color="#eef2f0", lw=1.0, zorder=0)
                ax.set_yticks([2, 1, 0], [TRACK_NAMES[t] for t in TRACKS])
                ax.set(
                    xlim=(min(-0.055, min_x - 0.045), 1.055),
                    ylim=(-0.52, 2.52),
                    xlabel="Youden’s J",
                )
                title = "Defect discrimination by track"
                subtitle = (
                    "Deterministic, realistic text-only blind LLM & hybrid baselines   ·   "
                    "95% bootstrap intervals"
                )
            else:
                x_lower = max(-0.04, min(0.845, min_x - 0.035))
                ax.set(
                    xlim=(x_lower, 1.022),
                    ylim=(-0.055, 1.055),
                    xlabel="Clean specificity",
                    ylabel="Hallucination leakage rate",
                )
                ax.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
                ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
                title = "Hallucination leakage versus clean specificity"
                subtitle = (
                    "Equal-weight track means across 8 baselines   ·   "
                    "marginal 95% bootstrap intervals"
                )
            fig.subplots_adjust(left=0.195, right=0.97, top=0.82, bottom=0.25)
            fig.text(0.04, 0.93, title, fontsize=17, weight="bold")
            fig.text(0.04, 0.875, subtitle, fontsize=10, color="#4a5f54")
            fig.legend(
                loc="lower center",
                ncol=4,
                fontsize=8.3,
                columnspacing=0.95,
                handletextpad=0.3,
            )
            with publish_path(out / f"{kind}.svg") as svg:
                fig.savefig(svg, metadata={"Date": None, "Title": title})
            with publish_path(out / f"{kind}.png") as png:
                fig.savefig(png, dpi=200, metadata={"Title": title})


def _format(value: float, name: str) -> str:
    return f"{value:.3f}" if name == "youden_j" else f"{value:.1%}"


def _badge(category: str) -> str:
    cls = BADGE_CLASS.get(category, "b-det")
    return f'<span class="badge {cls}">{escape(category)}</span>'


def _table(
    rows: list[tuple[str, dict[str, Any], ScopeScore]], caption: str, *, include_ops: bool = False
) -> str:
    headings = "".join(f'<th scope="col">{title}</th>' for title in HEADERS)
    if include_ops:
        headings += "".join(f'<th scope="col">{title}</th>' for title in OPS_HEADERS)
    body = []
    for name, meta, scope in rows:
        category = str(meta.get("category", CATEGORIES[name]))
        cells = [f'<td class="cat">{_badge(category)}</td>']
        for key in METRICS:
            value, ci = scope["metrics"][key]["value"], scope["metrics"][key]["ci95"]
            point = _format(value, key) if value is not None else "—"
            bounds = "–".join(_format(v, key) for v in ci) if ci else "undefined"
            cells.append(f"<td>{point}<small>{bounds}</small></td>")
        if include_ops:
            lat = format_latency_ms(float(meta["latency_ms_per_item"]))
            cost = escape(str(meta["api_cost"]))
            det = escape(str(meta["determinism"]))
            cells.append(f"<td>{lat}</td>")
            cells.append(f'<td class="meta">{cost}</td>')
            cells.append(f'<td class="meta">{det}</td>')
        body.append(f'<tr><th scope="row"><code>{escape(name)}</code></th>{"".join(cells)}</tr>')
    return (
        f'<div class="scroll" tabindex="0" role="region" aria-label="{escape(caption)}">'
        f'<table><caption>{escape(caption)}</caption><thead><tr>'
        f'<th scope="col">Agent</th><th scope="col" class="cat">Category</th>{headings}'
        f"</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
    )


def _data_uri(mime: str, payload: bytes) -> str:
    return "data:" + mime + ";base64," + base64.b64encode(payload).decode("ascii")


def build_leaderboard(root: Path, submissions_dir: Path | None = None) -> dict[str, Any]:
    board = leaderboard_scores(submissions_dir)
    figures(board, root)
    save_scores(board, root)
    order = _ordered_agents(board)
    details = []
    for track in TRACKS:
        table = _table(
            [(n, board[n], board[n]["tracks"][track]) for n in order],
            f"{TRACK_NAMES[track]} · 15 defects and 15 controls",
            include_ops=False,
        )
        details.append(f"<details><summary>{TRACK_NAMES[track]}</summary>{table}</details>")
    template = Template((Path(__file__).parent / "leaderboard.html").read_text(encoding="utf-8"))
    page = template.substitute(
        version=RELEASE,
        manifest=MANIFEST_SHA256,
        resamples=f"{RESAMPLES:,}",
        seed=SEED,
        table=_table(
            [(n, board[n], board[n]["macro"]) for n in order],
            "Macro scores, 95% bootstrap intervals, and operational characteristics",
            include_ops=True,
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
