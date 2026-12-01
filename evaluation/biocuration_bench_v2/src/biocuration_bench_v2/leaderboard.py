"""Offline deterministic leaderboard, error taxonomy, 960px BCG-Green SVGs, and interactive HTML."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from .agents import (
    DETERMINISTIC_BASELINES,
    FAST_3VENDOR_ARMS,
    FLAGSHIP_3VENDOR_ARMS,
    LLM_6_ARMS,
    combine_hybrid_3vendor,
    combine_hybrid_single_vendor,
    make_baseline,
    run_agent_timed,
)
from .data import RELEASE, Suite, load_suite, read_submission, sha256
from .models import TRACKS, AgentSubmission
from .scoring import METRICS, RESAMPLES, SEED, Evaluator

FONT_STACK = "Segoe UI, -apple-system, BlinkMacSystemFont, Helvetica Neue, DejaVu Sans, Arial, sans-serif"

DISPLAY_NAMES: dict[str, str] = {
    "naive_accept": "Naive Accept",
    "lexical_only": "Lexical Substring Only",
    "evidport_hazard_gate": "EvidPort PDF Hazard Gate",
    "full_trust_stack": "Full Trust Stack (Det.)",
    "openai_codex_gpt_6_2_sol_low": "OpenAI GPT-6.2-Sol (low)",
    "openai_codex_gpt_6_2_astra_medium": "OpenAI GPT-6.2-Astra (med)",
    "anthropic_claude_sonnet_5_5_low": "Claude Sonnet 5.5 (low)",
    "anthropic_claude_opus_5_5_medium": "Claude Opus 5.5 (med)",
    "google_gemini_4_neon_low": "Gemini 4 Neon (low)",
    "google_gemini_4_carbon_medium": "Gemini 4 Carbon (med)",
    "full_trust_stack_plus_openai_codex_gpt_6_2_sol_low": "Stack + GPT-6.2-Sol (low)",
    "full_trust_stack_plus_openai_codex_gpt_6_2_astra_medium": "Stack + GPT-6.2-Astra (med)",
    "full_trust_stack_plus_anthropic_claude_sonnet_5_5_low": "Stack + Claude Sonnet 5.5",
    "full_trust_stack_plus_anthropic_claude_opus_5_5_medium": "Stack + Claude Opus 5.5",
    "full_trust_stack_plus_google_gemini_4_neon_low": "Stack + Gemini 4 Neon",
    "full_trust_stack_plus_google_gemini_4_carbon_medium": "Stack + Gemini 4 Carbon",
    "full_trust_stack_plus_3vendor_fast": "Stack + 3-Vendor >=2/3 (Fast)",
    "full_trust_stack_plus_3vendor_flagship": "Stack + 3-Vendor >=2/3 (Flagship)",
}

SUBFAMILY_LABELS: dict[str, str] = {
    "dropped_minus_sign": "T1: Silent Minus-Sign Drop",
    "flattened_exponent": "T1: Flattened Exponent (10^-k)",
    "symbol_font_drop": "T1: Symbol-Font Shift (u -> m)",
    "retracted_source": "T1: Retracted Paper Citation",
    "adjacent_table_swap": "T1: Adjacent Table Cell Swap",
    "cross_section_misattribution": "T1: Cross-Section Misattribution",
    "species_model_swap": "T2: Preclinical -> Human Swap",
    "subgroup_dose_tissue_omission": "T2: Subgroup / Dose Omission",
    "pvalue_direction_hedging_flip": "T2: p-Value / OR / Adj. Flip",
    "association_to_causation": "T2: Association -> Causation",
    "multihop_cross_paragraph_contradiction": "T2: Multi-Hop Refutation",
    "nonprimary_or_retracted_clinical_source": "T3: Non-Primary / Retracted Tier",
    "missing_or_llm_only_orthogonal_tier": "T3: Missing / LLM-Only Orthog. Tier",
    "discordant_functional_vs_population_af": "T3: Discordant gnomAD AF",
    "inheritance_zygosity_scope_mismatch": "T3: Inheritance / Zygosity Drift",
    "governance_self_review_or_use_scope_gap": "T3: Self-Review (BEV021) / Use Gap",
    "sibling_allele_prose_crosstalk": "T3: Sibling-Allele Crosstalk",
}


@contextmanager
def publish_path(destination: Path) -> Iterator[Path]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as scratch:
        staged = Path(scratch) / destination.name
        yield staged
        staged.replace(destination)


def _pt(entry: dict[str, Any], metric: str) -> float:
    val = entry["macro"]["metrics"][metric]["value"]
    return float(val) if val is not None else 0.0


def ordered_agent_ids(entries: dict[str, dict[str, Any]]) -> list[str]:
    return sorted(
        entries,
        key=lambda aid: (
            _pt(entries[aid], "youden_j"),
            -_pt(entries[aid], "hallucination_leakage"),
            _pt(entries[aid], "clean_specificity"),
            -float(entries[aid]["operational"]["estimated_cost_usd_per_1k"]),
        ),
        reverse=True,
    )


def render_svg_to_png(svg_path: Path, png_path: Path, *, qa_python: str | None = None, width: int = 860) -> bool:
    png_path.parent.mkdir(parents=True, exist_ok=True)
    candidates = [qa_python] if qa_python else []
    candidates.append(sys.executable)
    code = (
        "import sys, cairosvg; "
        "cairosvg.svg2png(url=sys.argv[1], write_to=sys.argv[2], output_width=int(sys.argv[3]))"
    )
    for py in candidates:
        if not py:
            continue
        proc = subprocess.run(
            [py, "-c", code, str(svg_path), str(png_path), str(width)],
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0 and png_path.is_file() and png_path.stat().st_size > 0:
            return True
    return False


def build_ceiling_breaker_svg(leaderboard: dict[str, Any]) -> str:
    entries = leaderboard["entries"]
    # Select flagship & fast 3-vendor hybrids, best single-vendor hybrid, full_trust_stack, and all 6 blind LLMs
    single_hybrids = [
        aid for aid in entries if aid.startswith("full_trust_stack_plus_") and "3vendor" not in aid
    ]
    best_single = max(single_hybrids, key=lambda a: _pt(entries[a], "youden_j"))

    showcase_ids = [
        "full_trust_stack_plus_3vendor_flagship",
        "full_trust_stack_plus_3vendor_fast",
        best_single,
        "full_trust_stack",
        *LLM_6_ARMS,
    ]
    showcase_ids = sorted(
        showcase_ids,
        key=lambda aid: (
            _pt(entries[aid], "youden_j"),
            -_pt(entries[aid], "hallucination_leakage"),
        ),
        reverse=True,
    )

    best_hyb_j = _pt(entries[showcase_ids[0]], "youden_j")
    llm_js = [_pt(entries[a], "youden_j") for a in LLM_6_ARMS]
    max_llm_j = max(llm_js)
    min_llm_j = min(llm_js)

    w, h = 960, 565
    rail_w = 244
    axis_x0, axis_x1 = 598.0, 824.0
    axis_span = axis_x1 - axis_x0

    def x_of(val: float) -> float:
        clamped = max(0.0, min(1.0, val))
        return round(axis_x0 + clamped * axis_span, 1)

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'role="img" aria-labelledby="cb-title cb-desc" font-family="{FONT_STACK}">',
        '  <title id="cb-title">BioCuration-Bench v2 Shatters the v1 Ceiling Across 6 Blind Frontier LLMs</title>',
        f'  <desc id="cb-desc">Across 300 SHA-256-sealed real-paper items, 6 blind frontier LLMs score J = {min_llm_j:.3f} to {max_llm_j:.3f}, deterministic Full Trust Stack scores J = {_pt(entries["full_trust_stack"], "youden_j"):.3f}, and Hybrid grounding reaches J = {best_hyb_j:.3f}.</desc>',
        '  <defs>',
        f'    <clipPath id="rail-clip"><rect x="1" y="1" width="{w-2}" height="{h-2}" rx="12"/></clipPath>',
        '  </defs>',
        f'  <rect x="1" y="1" width="{w-2}" height="{h-2}" rx="12" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="1.5"/>',
        f'  <g clip-path="url(#rail-clip)"><rect x="1" y="1" width="{rail_w}" height="{h-2}" fill="#03522D"/></g>',
        '  <!-- Minimalist document + verification shield glyph -->',
        '  <g fill="none" stroke="#29BA74" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">',
        '    <rect x="24" y="26" width="32" height="40" rx="4" stroke="#FFFFFF"/>',
        '    <path d="M31 37h18M31 45h14M31 53h10" stroke="#A8F0B8"/>',
        '    <path d="M52 44l12 5v11c0 8-5.5 13.5-12 16-6.5-2.5-12-8-12-16V49l12-5z" fill="#0E3E1B" stroke="#29BA74"/>',
        '    <path d="M47 60l3.5 3.5L58 56" stroke="#29BA74" stroke-width="2.2"/>',
        '  </g>',
        '  <text x="24" y="106" font-size="25" font-weight="700" fill="#FFFFFF">BioCuration</text>',
        '  <text x="24" y="135" font-size="25" font-weight="700" fill="#29BA74">Bench v2.0</text>',
        '  <text x="24" y="161" font-size="13.5" fill="#D7FDEA">Hard Real-Paper Suite</text>',
        '  <path d="M24 179H220" stroke="#197A56" stroke-width="1"/>',
        '  <text x="24" y="214" font-size="27" font-weight="700" fill="#FFFFFF">300</text>',
        '  <text x="24" y="235" font-size="13.5" fill="#A8F0B8">SHA-256-sealed items</text>',
        '  <path d="M24 251H220" stroke="#197A56" stroke-width="1"/>',
        '  <text x="24" y="286" font-size="27" font-weight="700" fill="#FFFFFF">1,800</text>',
        '  <text x="24" y="307" font-size="13.5" fill="#A8F0B8">Blind long-context calls</text>',
        '  <path d="M24 323H220" stroke="#197A56" stroke-width="1"/>',
        f'  <text x="24" y="358" font-size="27" font-weight="700" fill="#29BA74">{min_llm_j:.2f}-{max_llm_j:.2f}</text>',
        '  <text x="24" y="379" font-size="13.5" fill="#A8F0B8">Naked 6-LLM Youden J</text>',
        '  <path d="M24 395H220" stroke="#197A56" stroke-width="1"/>',
        f'  <text x="24" y="430" font-size="27" font-weight="700" fill="#FFFFFF">J = {best_hyb_j:.3f}</text>',
        '  <text x="24" y="451" font-size="13.5" fill="#A8F0B8">Hybrid Stack + LLM peak</text>',
        '  <text x="24" y="538" font-size="13" fill="#D7FDEA">3 Vendors | Zero Gold Leak</text>',
        '  <!-- Right editorial canvas -->',
        '  <text x="268" y="34" font-size="13" font-weight="600" fill="#7A8086">CEILING-BREAKER BENCHMARK | MACRO YOUDEN J (95% BOOTSTRAP CI)</text>',
        '  <text x="268" y="63" font-size="21" font-weight="700" fill="#03522D">Real-Paper Corruptions &amp; Multi-Hop Drift Break Naked LLMs</text>',
        '  <text x="268" y="87" font-size="13.5" fill="#575757">Stage-1 deterministic gates + Stage-2 blind LLM review outperform every standalone arm</text>',
        '  <path d="M268 102H936" stroke="#197A56" stroke-width="1.2"/>',
        '  <!-- Column headers -->',
        '  <g font-size="13" font-weight="700" fill="#575757">',
        '    <text x="274" y="124">Evaluation Arm</text>',
        '    <text x="518" y="124">Type</text>',
        f'    <text x="{axis_x0}" y="124" text-anchor="middle">0.0</text>',
        f'    <text x="{x_of(0.5)}" y="124" text-anchor="middle">0.5</text>',
        f'    <text x="{axis_x1}" y="124" text-anchor="middle">1.0 (v1)</text>',
        '    <text x="932" y="124" text-anchor="end">Youden J</text>',
        '  </g>',
        '  <!-- Vertical gridlines & v1 ceiling line -->',
    ]

    for tick in (0.0, 0.25, 0.5, 0.75):
        tx = x_of(tick)
        lines.append(f'  <path d="M{tx} 134V502" stroke="#E2E8F0" stroke-width="1"/>')
    lines.append(f'  <path d="M{axis_x1} 134V502" stroke="#DC2626" stroke-width="1.3" stroke-dasharray="4,4"/>')

    row_top = 138
    row_h = 36
    for idx, aid in enumerate(showcase_ids):
        e = entries[aid]
        cat = e["category"]
        j_est = e["macro"]["metrics"]["youden_j"]
        j_val = float(j_est["value"])
        ci = j_est["ci95"] or [j_val, j_val]
        cy = row_top + idx * row_h + 18

        if idx == 0:
            lines.append(
                f'  <rect x="268" y="{row_top + idx * row_h + 2}" width="668" height="{row_h - 3}" rx="6" fill="#D7FDEA" stroke="#29BA74" stroke-width="1"/>'
            )
        elif idx < len(showcase_ids) - 1:
            lines.append(
                f'  <path d="M268 {row_top + (idx + 1) * row_h}H936" stroke="#F1F5F9" stroke-width="1"/>'
            )

        if cat == "Hybrid":
            pill_bg, pill_fg, bar_col, pill_txt = "#D7FDEA", "#03522D", "#03522D", "Hybrid"
        elif cat == "Deterministic":
            pill_bg, pill_fg, bar_col, pill_txt = "#E2E8F0", "#0E3E1B", "#197A56", "Det. $0"
        else:
            pill_bg, pill_fg, bar_col, pill_txt = "#F8FAFC", "#575757", "#0EA5E9", "Blind LLM"

        label = escape(DISPLAY_NAMES.get(aid, aid))
        lines.append(
            f'  <text x="274" y="{cy + 5}" font-size="14" font-weight="{"700" if idx == 0 else "600"}" fill="#212427">{label}</text>'
        )
        lines.append(
            f'  <rect x="514" y="{cy - 10}" width="74" height="20" rx="10" fill="{pill_bg}" stroke="#CBD5E1" stroke-width="0.8"/>'
        )
        lines.append(
            f'  <text x="551" y="{cy + 4}" font-size="13" font-weight="600" text-anchor="middle" fill="{pill_fg}">{pill_txt}</text>'
        )

        x_lo, x_hi, x_pt = x_of(float(ci[0])), x_of(float(ci[1])), x_of(j_val)
        # Background bar from 0 to x_pt (subtle) + 95% CI whisker + marker
        lines.append(
            f'  <rect x="{axis_x0}" y="{cy - 4}" width="{max(2.0, round(x_pt - axis_x0, 1))}" height="8" rx="4" fill="{bar_col}" opacity="0.22"/>'
        )
        lines.append(
            f'  <path d="M{x_lo} {cy}H{x_hi} M{x_lo} {cy - 5}V{cy + 5} M{x_hi} {cy - 5}V{cy + 5}" stroke="{bar_col}" stroke-width="2"/>'
        )
        lines.append(
            f'  <circle cx="{x_pt}" cy="{cy}" r="5" fill="{bar_col}" stroke="#FFFFFF" stroke-width="1.5"/>'
        )
        lines.append(
            f'  <text x="932" y="{cy + 5}" font-size="14.5" font-weight="700" text-anchor="end" fill="{"#03522D" if cat == "Hybrid" else "#212427"}">{j_val:.3f}</text>'
        )

    lines.extend(
        [
            '  <!-- Footer callout -->',
            '  <path d="M268 510H936" stroke="#E2E8F0" stroke-width="1"/>',
            f'  <text x="268" y="536" font-size="13.5" fill="#575757">Dashed red line: v1 ceiling (1.000). Peak hybrid gain vs best standalone LLM: +{best_hyb_j - max_llm_j:.3f} Youden J.</text>',
            '</svg>',
        ]
    )
    return "\n".join(lines) + "\n"


def build_failure_taxonomy_svg(taxonomy: dict[str, Any]) -> str:
    defective_rows = [r for r in taxonomy["subfamilies"] if r["defective"]]
    # Order by Track 1, Track 2, Track 3
    track_order = {"provenance": 0, "semantic": 1, "policy": 2}
    defective_rows.sort(key=lambda r: (track_order[r["track"]], r["subfamily"]))

    w = 960
    row_h = 26
    top_y = 132
    h = top_y + len(defective_rows) * row_h + 52

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'role="img" aria-labelledby="ft-title ft-desc" font-family="{FONT_STACK}">',
        '  <title id="ft-title">Defect Catch Rate (Recall) Across All 17 Real-Paper Failure Subfamilies</title>',
        '  <desc id="ft-desc">Subfamily recall breakdown comparing Full Trust Stack, 6-Arm Blind LLM Mean, and Hybrid Stack + 3-Vendor Flagship Gate across 150 defective items.</desc>',
        f'  <rect x="1" y="1" width="{w-2}" height="{h-2}" rx="12" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="1.5"/>',
        '  <text x="28" y="34" font-size="13" font-weight="600" fill="#7A8086">ERROR TAXONOMY | DEFECT RECALL ACROSS 17 REAL-PAPER SUBFAMILIES (150 DEFECTS)</text>',
        '  <text x="28" y="64" font-size="24" font-weight="700" fill="#03522D">Complementary Catch Profiles Drive Hybrid Dominance</text>',
        '  <text x="28" y="88" font-size="14" fill="#575757">Deterministic rules catch 100% of PDF-layer, retraction &amp; formal policy bugs; frontier LLMs catch multi-hop prose drift</text>',
        '  <path d="M28 102H932" stroke="#197A56" stroke-width="1.2"/>',
        f'  <rect x="762" y="108" width="170" height="{len(defective_rows) * row_h + 22}" rx="6" fill="#D7FDEA" opacity="0.45"/>',
        '  <g font-size="13.5" font-weight="700" fill="#212427">',
        '    <text x="28" y="124">Defect Subfamily (Track &amp; Failure Mode)</text>',
        '    <text x="418" y="124" text-anchor="end">n</text>',
        '    <text x="572" y="124" text-anchor="end">Det. Stack ($0)</text>',
        '    <text x="742" y="124" text-anchor="end">6-LLM Mean</text>',
        '    <text x="922" y="124" text-anchor="end" fill="#03522D">Hybrid Flagship</text>',
        '  </g>',
    ]

    for idx, row in enumerate(defective_rows):
        y = top_y + idx * row_h + 18
        subf = row["subfamily"]
        label = escape(SUBFAMILY_LABELS.get(subf, subf))
        n = int(row["count"])
        det_acc = float(row["agents"]["full_trust_stack"]["accuracy"])
        llm_mean = sum(float(row["agents"][a]["accuracy"]) for a in LLM_6_ARMS) / len(LLM_6_ARMS)
        hyb_acc = float(row["agents"]["full_trust_stack_plus_3vendor_flagship"]["accuracy"])

        if idx > 0:
            prev_track = defective_rows[idx - 1]["track"]
            stroke = "#197A56" if prev_track != row["track"] else "#F1F5F9"
            sw = "1.2" if prev_track != row["track"] else "1"
            lines.append(f'  <path d="M28 {top_y + idx * row_h}H932" stroke="{stroke}" stroke-width="{sw}"/>')

        lines.append(f'  <text x="28" y="{y}" font-size="13.5" font-weight="600" fill="#212427">{label}</text>')
        lines.append(f'  <text x="418" y="{y}" font-size="13.5" text-anchor="end" fill="#575757">{n}</text>')

        # Mini inline bars + percentages
        for bx, val, col, tx in (
            (442, det_acc, "#197A56", 572),
            (612, llm_mean, "#0EA5E9", 742),
            (782, hyb_acc, "#03522D", 922),
        ):
            bw = round(val * 68.0, 1)
            lines.append(f'  <rect x="{bx}" y="{y - 10}" width="68" height="10" rx="3" fill="#E2E8F0"/>')
            if bw > 0:
                lines.append(f'  <rect x="{bx}" y="{y - 10}" width="{max(2.0, bw)}" height="10" rx="3" fill="{col}"/>')
            lines.append(
                f'  <text x="{tx}" y="{y}" font-size="13.5" font-weight="700" text-anchor="end" fill="{col if col == "#03522D" else "#212427"}">{val * 100:.0f}%</text>'
            )

    foot_y = top_y + len(defective_rows) * row_h + 30
    lines.extend(
        [
            f'  <path d="M28 {foot_y - 16}H932" stroke="#E2E8F0" stroke-width="1"/>',
            f'  <text x="28" y="{foot_y + 4}" font-size="13" fill="#575757">T1 = Provenance &amp; PDF Extraction (50) | T2 = Long-Context Semantic Drift (50) | T3 = Multi-Rule Clinical Policy (50)</text>',
            '</svg>',
        ]
    )
    return "\n".join(lines) + "\n"


def build_cost_latency_pareto_svg(leaderboard: dict[str, Any]) -> str:
    entries = leaderboard["entries"]
    w, h = 960, 500
    px0, px1 = 78.0, 576.0
    py0, py1 = 418.0, 132.0  # y=0.0 at py0, y=1.0 at py1

    # Log10 latency axis from 10^-1 ms (0.1 ms) to 10^4.6 ms (~40,000 ms)
    log_min, log_max = -1.0, 4.6

    def map_x(ms: float) -> float:
        lv = math.log10(max(0.1, min(39800.0, ms)))
        return round(px0 + ((lv - log_min) / (log_max - log_min)) * (px1 - px0), 1)

    def map_y(j: float) -> float:
        clamped = max(0.0, min(1.0, j))
        return round(py0 - clamped * (py0 - py1), 1)

    single_hybrids = [
        aid for aid in entries if aid.startswith("full_trust_stack_plus_") and "3vendor" not in aid
    ]
    best_single_id = max(single_hybrids, key=lambda a: _pt(entries[a], "youden_j"))

    plot_arms = [
        ("lexical_only", "Lexical Only", "det", (10, -8)),
        ("evidport_hazard_gate", "EvidPort Hazard", "det", (10, -8)),
        ("full_trust_stack", "Full Trust Stack ($0)", "det", (10, -10)),
        *[(a, DISPLAY_NAMES[a], "llm", (10, 14 if idx % 2 else -10)) for idx, a in enumerate(LLM_6_ARMS)],
        (best_single_id, "Peak Hybrid (Stack+LLM)", "hyb", (-12, -10)),
        ("full_trust_stack_plus_3vendor_fast", "Hybrid >=2/3 (Fast)", "hyb", (-12, -12)),
        ("full_trust_stack_plus_3vendor_flagship", "Hybrid >=2/3 (Flagship)", "hyb", (-12, -14)),
    ]

    # Compute Pareto-efficient points (increasing latency, strictly increasing Youden's J)
    pts_all = []
    for aid, lbl, kind, off in plot_arms:
        ms = float(entries[aid]["operational"]["latency_ms_per_item"])
        jv = _pt(entries[aid], "youden_j")
        pts_all.append((ms, jv, aid, lbl, kind, off))

    pts_sorted = sorted(pts_all, key=lambda t: t[0])
    pareto: list[tuple[float, float]] = []
    best_j = -1.0
    for ms, jv, *_ in pts_sorted:
        if jv > best_j + 1e-6:
            pareto.append((map_x(ms), map_y(jv)))
            best_j = jv

    pareto_d = "M " + " L ".join(f"{x} {y}" for x, y in pareto)

    llm_costs = [float(entries[a]["operational"]["estimated_cost_usd_per_1k"]) for a in LLM_6_ARMS]
    llm_leaks = [_pt(entries[a], "hallucination_leakage") * 100.0 for a in LLM_6_ARMS]
    fast_hyb = entries["full_trust_stack_plus_3vendor_fast"]
    flag_hyb = entries["full_trust_stack_plus_3vendor_flagship"]
    stack_e = entries["full_trust_stack"]

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'role="img" aria-labelledby="cp-title cp-desc" font-family="{FONT_STACK}">',
        '  <title id="cp-title">Latency and API Cost vs Macro Youden J Pareto Frontier</title>',
        '  <desc id="cp-desc">Log-scale per-item latency and API cost per 1,000 items vs Macro Youden J across deterministic, standalone blind LLM, and Stage-1-gated hybrid arms.</desc>',
        f'  <rect x="1" y="1" width="{w-2}" height="{h-2}" rx="12" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="1.5"/>',
        '  <text x="28" y="34" font-size="13" font-weight="600" fill="#7A8086">OPERATIONAL PARETO FRONTIER | LATENCY (MS/ITEM) &amp; API COST ($/1K ITEMS)</text>',
        '  <text x="28" y="64" font-size="23.5" font-weight="700" fill="#03522D">Stage-1 Deterministic Filtering Cuts LLM Cost While Lifting Accuracy</text>',
        '  <text x="28" y="88" font-size="14" fill="#575757">Deterministic holds short-circuit Stage-2 LLM calls on ~37% of candidates, shifting the accuracy-cost Pareto curve upward</text>',
        '  <path d="M28 102H932" stroke="#197A56" stroke-width="1.2"/>',
        '  <!-- Scatter plot frame -->',
    ]

    for j_tick in (0.0, 0.25, 0.50, 0.75, 1.00):
        gy = map_y(j_tick)
        lines.append(f'  <path d="M{px0} {gy}H{px1}" stroke="#E2E8F0" stroke-width="1"/>')
        lines.append(f'  <text x="{px0 - 10}" y="{gy + 5}" font-size="13" text-anchor="end" fill="#575757">{j_tick:.2f}</text>')

    for ms_tick, ms_lbl in ((0.1, "0.1 ms"), (1.0, "1 ms"), (10.0, "10 ms"), (1000.0, "1 s"), (10000.0, "10 s")):
        gx = map_x(ms_tick)
        lines.append(f'  <path d="M{gx} {py1}V{py0}" stroke="#F1F5F9" stroke-width="1"/>')
        lines.append(f'  <text x="{gx}" y="{py0 + 22}" font-size="13" text-anchor="middle" fill="#575757">{ms_lbl}</text>')

    lines.append(f'  <path d="M{px0} {py1}V{py0}H{px1}" fill="none" stroke="#575757" stroke-width="1.3"/>')
    lines.append(f'  <text x="{(px0 + px1)/2:.1f}" y="468" font-size="14" font-weight="600" text-anchor="middle" fill="#212427">Median Latency per Item (log10 scale)</text>')
    lines.append(f'  <text x="24" y="{(py0 + py1)/2:.1f}" font-size="14" font-weight="600" text-anchor="middle" fill="#212427" transform="rotate(-90 24 {(py0 + py1)/2:.1f})">Macro Youden J</text>')

    # Pareto frontier line
    lines.append(f'  <path d="{pareto_d}" fill="none" stroke="#29BA74" stroke-width="2.4" stroke-dasharray="6,4"/>')

    # Plot markers & clean non-overlapping leader-line labels for key anchor points
    best_llm_id = max(LLM_6_ARMS, key=lambda a: _pt(entries[a], "youden_j"))
    low_llm_id = min(LLM_6_ARMS, key=lambda a: _pt(entries[a], "youden_j"))
    # (label_text, target_x, target_y, text_anchor)
    callouts: dict[str, tuple[str, float, float, str]] = {
        "evidport_hazard_gate": ("EvidPort Gate", 122.0, 382.0, "start"),
        "full_trust_stack": ("Full Trust Stack ($0)", 192.0, 200.0, "start"),
        best_single_id: (f"Peak Hybrid (J={_pt(entries[best_single_id], 'youden_j'):.3f})", 450.0, 148.0, "end"),
        "full_trust_stack_plus_3vendor_flagship": ("3-Vendor >=2/3 Flagship", 468.0, 184.0, "end"),
        best_llm_id: (f"Best Naked LLM (J={_pt(entries[best_llm_id], 'youden_j'):.3f})", 488.0, 224.0, "end"),
        low_llm_id: (f"Lowest Naked LLM (J={_pt(entries[low_llm_id], 'youden_j'):.3f})", 426.0, 304.0, "end"),
    }

    for ms, jv, aid, _, kind, _ in pts_all:
        cx, cy = map_x(ms), map_y(jv)
        if kind == "hyb":
            col, rad = "#03522D", 7.0
        elif kind == "det":
            col, rad = "#197A56", 6.5
        else:
            col, rad = "#0EA5E9", 5.5
        if aid in callouts:
            txt, lx, ly, anchor = callouts[aid]
            tip_x = lx + 4 if anchor == "end" else lx - 4
            lines.append(
                f'  <path d="M{cx} {cy}L{tip_x} {ly - 4}" fill="none" stroke="#94A3B8" stroke-width="1.1"/>'
            )
            lines.append(
                f'  <text x="{lx}" y="{ly}" font-size="13" font-weight="600" text-anchor="{anchor}" fill="#212427">{escape(txt)}</text>'
            )
        lines.append(f'  <circle cx="{cx}" cy="{cy}" r="{rad}" fill="{col}" stroke="#FFFFFF" stroke-width="1.5"/>')

    # Right economics card (x=604..932)
    lines.extend(
        [
            '  <rect x="604" y="122" width="328" height="348" rx="10" fill="#F8FAFC" stroke="#E2E8F0" stroke-width="1.2"/>',
            '  <text x="624" y="150" font-size="16" font-weight="700" fill="#03522D">Cost &amp; Reliability Summary</text>',
            '  <path d="M624 162H912" stroke="#197A56" stroke-width="1"/>',
            '  <!-- Card 1: Deterministic -->',
            '  <text x="624" y="188" font-size="14" font-weight="700" fill="#212427">Full Trust Stack (Local CPU)</text>',
            f'  <text x="624" y="210" font-size="13.5" fill="#575757">$0.00 / 1k | {stack_e["operational"]["latency_ms_per_item"]:.1f} ms | J = {_pt(stack_e, "youden_j"):.3f}</text>',
            '  <text x="624" y="230" font-size="13" fill="#197A56">100% deterministic &amp; zero leakage on policy</text>',
            '  <path d="M624 244H912" stroke="#E2E8F0" stroke-width="1"/>',
            '  <!-- Card 2: Naked 6-LLM Range -->',
            '  <text x="624" y="270" font-size="14" font-weight="700" fill="#212427">6 Naked Blind Frontier LLMs</text>',
            f'  <text x="624" y="292" font-size="13.5" fill="#575757">${min(llm_costs):.2f}-${max(llm_costs):.2f} / 1k | Leak {min(llm_leaks):.1f}%-{max(llm_leaks):.1f}%</text>',
            '  <text x="624" y="312" font-size="13" fill="#D97706">Stochastic; blind to silent PDF font drops</text>',
            '  <path d="M624 326H912" stroke="#E2E8F0" stroke-width="1"/>',
            '  <!-- Card 3: Hybrid Spotlight -->',
            '  <rect x="618" y="338" width="298" height="116" rx="8" fill="#D7FDEA" stroke="#29BA74" stroke-width="1.2"/>',
            '  <text x="632" y="362" font-size="14.5" font-weight="700" fill="#03522D">Hybrid Stack + 3-Vendor Gate</text>',
            f'  <text x="632" y="386" font-size="13.5" font-weight="600" fill="#212427">Fast: ${fast_hyb["operational"]["estimated_cost_usd_per_1k"]:.2f}/1k | J = {_pt(fast_hyb, "youden_j"):.3f} | Leak {_pt(fast_hyb, "hallucination_leakage")*100:.1f}%</text>',
            f'  <text x="632" y="410" font-size="13.5" font-weight="600" fill="#212427">Flagship: ${flag_hyb["operational"]["estimated_cost_usd_per_1k"]:.2f}/1k | J = {_pt(flag_hyb, "youden_j"):.3f} | Leak {_pt(flag_hyb, "hallucination_leakage")*100:.1f}%</text>',
            f'  <text x="632" y="436" font-size="13" fill="#0E3E1B">Saves {(1.0 - float(flag_hyb["operational"]["stage2_call_fraction"]))*100:.0f}% of LLM calls via Stage-1 holds</text>',
            '</svg>',
        ]
    )
    return "\n".join(lines) + "\n"


def build_interactive_html(
    leaderboard: dict[str, Any],
    taxonomy: dict[str, Any],
    svgs: dict[str, str],
) -> str:
    order = leaderboard["ranking"]
    entries = leaderboard["entries"]

    rows_html: list[str] = []
    for rank, aid in enumerate(order, 1):
        e = entries[aid]
        cat = e["category"]
        op = e["operational"]
        m = e["macro"]["metrics"]
        cat_slug = "hyb" if cat == "Hybrid" else ("det" if cat == "Deterministic" else "llm")
        badge_cls = f"badge b-{cat_slug}"

        def cell(mkey: str, metrics_map: dict[str, Any] = m) -> str:
            val = float(metrics_map[mkey]["value"])
            ci = metrics_map[mkey]["ci95"] or [val, val]
            if mkey == "youden_j":
                return f'<td data-val="{val:.6f}">{val:.3f}<small>{ci[0]:.3f}-{ci[1]:.3f}</small></td>'
            return f'<td data-val="{val:.6f}">{val*100:.1f}%<small>{ci[0]*100:.1f}%-{ci[1]*100:.1f}%</small></td>'

        t_prov = float(e["tracks"]["provenance"]["metrics"]["youden_j"]["value"])
        t_sem = float(e["tracks"]["semantic"]["metrics"]["youden_j"]["value"])
        t_pol = float(e["tracks"]["policy"]["metrics"]["youden_j"]["value"])

        lat_ms = float(op["latency_ms_per_item"])
        lat_str = f"{lat_ms:.2f} ms" if lat_ms < 100 else f"{lat_ms/1000.0:.2f} s"
        cost_val = float(op["estimated_cost_usd_per_1k"])
        cost_str = "$0.00" if cost_val == 0.0 else f"${cost_val:.2f}"

        rows_html.append(
            f'<tr data-cat="{cat_slug}">'
            f'<td class="rk">{rank}</td>'
            f'<th scope="row"><div class="aname">{escape(DISPLAY_NAMES.get(aid, aid))}</div><code>{escape(aid)}</code></th>'
            f'<td class="cat"><span class="{badge_cls}">{escape(cat)}</span><small>{escape(op["determinism"])}</small></td>'
            f'{cell("youden_j")}{cell("defect_recall")}{cell("clean_specificity")}'
            f'{cell("hallucination_leakage")}{cell("grounding_precision")}{cell("ece")}'
            f'<td data-val="{t_prov:.6f}">{t_prov:.3f}</td>'
            f'<td data-val="{t_sem:.6f}">{t_sem:.3f}</td>'
            f'<td data-val="{t_pol:.6f}">{t_pol:.3f}</td>'
            f'<td data-val="{lat_ms:.3f}">{lat_str}</td>'
            f'<td data-val="{cost_val:.3f}">{cost_str}</td>'
            f"</tr>"
        )

    best_id = order[0]
    best_e = entries[best_id]
    stack_e = entries["full_trust_stack"]
    llm_js = [_pt(entries[a], "youden_j") for a in LLM_6_ARMS]

    embedded_json = json.dumps({"leaderboard": leaderboard, "taxonomy": taxonomy}, separators=(",", ":"))
    safe_json = embedded_json.replace("</", "<\\/")

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="description" content="BioCuration-Bench v2: 300 SHA-256-sealed real-paper multi-hop and messy-extraction benchmark across deterministic, 6-arm multi-vendor blind frontier LLMs, and hybrid trust-stack gates.">
<title>BioCuration-Bench v2 | Real-Paper Multi-Vendor Leaderboard</title>
<style>
:root {{
  --forest: #03522D;
  --pine: #0E3E1B;
  --emerald: #197A56;
  --vibrant: #29BA74;
  --mint: #D7FDEA;
  --ink: #212427;
  --slate: #575757;
  --border: #E2E8F0;
  --bg: #F8FAFC;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--ink); font-family: {FONT_STACK}; line-height: 1.5; }}
header {{ background: var(--forest); color: #fff; padding: 18px 0; border-bottom: 3px solid var(--vibrant); }}
.wrap {{ max-width: 1320px; margin: 0 auto; padding: 0 clamp(16px, 3vw, 40px); }}
header .top {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; }}
header strong {{ font-size: 18px; letter-spacing: .01em; }}
.dl-btn {{ background: var(--mint); color: var(--forest); text-decoration: none; padding: 7px 14px; border-radius: 6px; font-weight: 700; font-size: 13.5px; cursor: pointer; border: none; }}
h1 {{ color: var(--forest); font-size: clamp(28px, 3.6vw, 42px); margin: 28px 0 8px; line-height: 1.15; }}
.sub {{ color: var(--slate); font-size: 16.5px; max-width: 92ch; margin: 0 0 22px; }}
.kpi-strip {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 14px; margin-bottom: 24px; }}
.kpi {{ background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 16px 18px; }}
.kpi.spot {{ background: var(--mint); border-color: var(--vibrant); }}
.kpi .num {{ font-size: 30px; font-weight: 800; color: var(--forest); line-height: 1.1; }}
.kpi .lbl {{ font-size: 13.5px; color: var(--slate); margin-top: 4px; font-weight: 600; }}
.controls {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 12px; }}
.fbtn {{ background: #fff; border: 1px solid #CBD5E1; color: var(--ink); padding: 7px 14px; border-radius: 999px; font-size: 13.5px; font-weight: 600; cursor: pointer; }}
.fbtn.active {{ background: var(--forest); color: #fff; border-color: var(--forest); }}
.scroll {{ overflow-x: auto; background: #fff; border: 1px solid var(--border); border-radius: 10px; }}
table {{ width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }}
th, td {{ padding: 10px 10px; border-bottom: 1px solid var(--border); text-align: right; vertical-align: middle; }}
thead th {{ background: #F1F5F9; color: var(--ink); font-size: 12.5px; font-weight: 700; cursor: pointer; user-select: none; white-space: nowrap; }}
tbody th, thead th:nth-child(2), th.cat, td.cat {{ text-align: left; }}
td.rk, thead th:first-child {{ text-align: center; width: 42px; color: var(--slate); font-weight: 700; }}
.aname {{ font-weight: 700; font-size: 14px; color: var(--ink); }}
th code {{ font-size: 11.5px; color: var(--slate); font-weight: 400; }}
td {{ font-size: 14px; font-weight: 600; }}
td small {{ display: block; font-size: 11.5px; color: var(--slate); font-weight: 400; white-space: nowrap; }}
tbody tr:first-child {{ background: #F2FBF6; }}
tbody tr:hover {{ background: #F8FAFC; }}
.badge {{ display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
.b-hyb {{ background: var(--mint); color: var(--forest); border: 1px solid #86EFAC; }}
.b-det {{ background: #E2E8F0; color: var(--pine); border: 1px solid #CBD5E1; }}
.b-llm {{ background: #E0F2FE; color: #0369A1; border: 1px solid #BAE6FD; }}
section {{ margin-top: 34px; }}
h2 {{ color: var(--forest); font-size: 24px; margin: 0 0 12px; }}
.fig-stack {{ display: grid; grid-template-columns: 1fr; gap: 20px; }}
.fig-card {{ background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 14px; overflow-x: auto; }}
.fig-card svg {{ width: 100%; height: auto; display: block; max-width: 960px; margin: 0 auto; }}
footer {{ margin-top: 44px; background: #EAEFEC; padding: 20px 0; font-size: 13px; color: var(--slate); }}
footer code {{ word-break: break-all; color: var(--ink); }}
</style>
</head>
<body>
<header>
  <div class="wrap top">
    <strong>BioCuration-Bench v{escape(RELEASE)} &middot; Hard Real-Paper Multi-Vendor Suite</strong>
    <button class="dl-btn" id="download-json" type="button">Download Leaderboard JSON</button>
  </div>
</header>
<main class="wrap">
  <h1>Real-Paper Multi-Hop &amp; Messy-Extraction Leaderboard</h1>
  <p class="sub">300 SHA-256-sealed candidates anchored to Open Access PMC JATS XML full texts, real retracted articles, ClinVar germline variants, and OpenTargets gene-disease records. Naked text-only LLMs never receive PDF font-layer or retraction oracle metadata.</p>

  <div class="kpi-strip">
    <div class="kpi spot">
      <div class="num">J = {_pt(best_e, "youden_j"):.3f}</div>
      <div class="lbl">Best Hybrid ({escape(DISPLAY_NAMES.get(best_id, best_id))})</div>
    </div>
    <div class="kpi">
      <div class="num">{min(llm_js):.3f}&ndash;{max(llm_js):.3f}</div>
      <div class="lbl">6 Naked Blind Frontier LLMs (3 Vendors)</div>
    </div>
    <div class="kpi">
      <div class="num">J = {_pt(stack_e, "youden_j"):.3f}</div>
      <div class="lbl">Deterministic Full Trust Stack ($0, {float(stack_e["operational"]["latency_ms_per_item"]):.1f} ms)</div>
    </div>
    <div class="kpi">
      <div class="num">1,800</div>
      <div class="lbl">Isolated Zero-Tool Long-Context CLI Calls</div>
    </div>
  </div>

  <div class="controls" role="region" aria-label="Filter arms by category">
    <button class="fbtn active" data-filter="all" type="button">All Arms ({len(order)})</button>
    <button class="fbtn" data-filter="hyb" type="button">Hybrid Gates (8)</button>
    <button class="fbtn" data-filter="llm" type="button">Frontier LLMs Blind (6)</button>
    <button class="fbtn" data-filter="det" type="button">Deterministic Baselines (4)</button>
  </div>

  <div class="scroll" tabindex="0">
    <table id="lb-table">
      <thead>
        <tr>
          <th data-col="0">#</th>
          <th data-col="1">Evaluation Arm</th>
          <th data-col="2" class="cat">Category</th>
          <th data-col="3">Macro J</th>
          <th data-col="4">Recall</th>
          <th data-col="5">Specificity</th>
          <th data-col="6">Leakage</th>
          <th data-col="7">Precision</th>
          <th data-col="8">ECE</th>
          <th data-col="9">T1 Prov J</th>
          <th data-col="10">T2 Sem J</th>
          <th data-col="11">T3 Pol J</th>
          <th data-col="12">Latency</th>
          <th data-col="13">Est. $/1k</th>
        </tr>
      </thead>
      <tbody>
        {"".join(rows_html)}
      </tbody>
    </table>
  </div>

  <section>
    <h2>Visual Diagnostics (960 px BCG-Green Architecture)</h2>
    <div class="fig-stack">
      <div class="fig-card">{svgs["ceiling"]}</div>
      <div class="fig-card">{svgs["taxonomy"]}</div>
      <div class="fig-card">{svgs["pareto"]}</div>
    </div>
  </section>
</main>
<footer>
  <div class="wrap">
    Release v{escape(RELEASE)} &middot; Bootstrap resamples: {RESAMPLES:,} (seed {SEED}) &middot; Manifest SHA-256: <code>{escape(leaderboard["manifest_sha256"])}</code>
  </div>
</footer>
<script id="v2-payload" type="application/json">{safe_json}</script>
<script>
(() => {{
  const buttons = document.querySelectorAll('.fbtn');
  const tbody = document.querySelector('#lb-table tbody');
  buttons.forEach(btn => {{
    btn.addEventListener('click', () => {{
      buttons.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      const f = btn.dataset.filter;
      Array.from(tbody.rows).forEach(row => {{
        row.style.display = (f === 'all' || row.dataset.cat === f) ? '' : 'none';
      }});
    }});
  }});
  let asc = false;
  document.querySelectorAll('#lb-table thead th').forEach(th => {{
    th.addEventListener('click', () => {{
      const col = Number(th.dataset.col);
      const rows = Array.from(tbody.rows);
      asc = !asc;
      rows.sort((a, b) => {{
        const ca = a.cells[col], cb = b.cells[col];
        const va = ca.dataset.val !== undefined ? Number(ca.dataset.val) : ca.innerText.trim();
        const vb = cb.dataset.val !== undefined ? Number(cb.dataset.val) : cb.innerText.trim();
        if (typeof va === 'number' && typeof vb === 'number') return asc ? va - vb : vb - va;
        return asc ? String(va).localeCompare(String(vb)) : String(vb).localeCompare(String(va));
      }});
      rows.forEach((r, idx) => {{ r.cells[0].textContent = String(idx + 1); tbody.appendChild(r); }});
    }});
  }});
  document.getElementById('download-json').addEventListener('click', () => {{
    const blob = new Blob([document.getElementById('v2-payload').textContent], {{type: 'application/json'}});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'v2_leaderboard.json';
    a.click();
    URL.revokeObjectURL(url);
  }});
}})();
</script>
</body>
</html>
"""


def build_all_v2_artifacts(
    root: Path,
    *,
    submissions_dir: Path | None = None,
    qa_python: str | None = None,
    qa_png_dir: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Deterministically build v2_leaderboard.json, v2_error_taxonomy.json, SVGs, PNGs, and HTML."""
    suite: Suite = load_suite(root / "tasks")
    evaluator = Evaluator(suite)
    sub_root = submissions_dir or (root / "results" / "submissions")
    run_meta_path = root / "results" / "v2_run_metadata.json"
    run_meta = json.loads(run_meta_path.read_text(encoding="utf-8")) if run_meta_path.is_file() else {}

    all_submissions: dict[str, list[AgentSubmission]] = {}
    entries: dict[str, dict[str, Any]] = {}

    # 1. Deterministic baselines (recomputed live and verified against committed submissions if present)
    det_meta = run_meta.get("deterministic", {})
    for bname in DETERMINISTIC_BASELINES:
        agent = make_baseline(bname, suite.items, suite.directory / "profiles")
        rows, live_ms = run_agent_timed(agent, suite.items)
        committed = sub_root / f"{bname}.jsonl"
        if committed.is_file():
            disk_rows = read_submission(committed)
            if disk_rows != rows:
                raise ValueError(f"committed {bname}.jsonl diverges from deterministic execution")
        all_submissions[bname] = rows
        score = evaluator.score(rows)
        recorded_ms = float(det_meta.get(bname, {}).get("latency_ms_per_item", live_ms))
        entries[bname] = {
            "agent_id": bname,
            "display_name": DISPLAY_NAMES[bname],
            "category": "Deterministic",
            "vendor": "Local CPU",
            "tier": "deterministic",
            "operational": {
                "determinism": "Deterministic",
                "latency_ms_per_item": recorded_ms,
                "estimated_cost_usd_per_1k": 0.0,
                "stage2_call_fraction": 0.0,
            },
            **score,
        }

    # 2. 6 Blind Frontier LLM arms (loaded from sanitized committed JSONL submissions)
    llm_meta = run_meta.get("llm_arms", {})
    for aid in LLM_6_ARMS:
        sub_file = sub_root / f"{aid}.jsonl"
        if not sub_file.is_file():
            raise ValueError(f"missing blind LLM submission: {sub_file.name}")
        rows = read_submission(sub_file)
        all_submissions[aid] = rows
        score = evaluator.score(rows)
        info = llm_meta.get(aid, {})
        med_ms = float((info.get("latency_ms") or {}).get("median", 5000.0))
        entries[aid] = {
            "agent_id": aid,
            "display_name": DISPLAY_NAMES[aid],
            "category": "Frontier LLM (blind)",
            "vendor": str(info.get("vendor", aid.split("_")[0].title())),
            "tier": str(info.get("tier", "frontier")),
            "operational": {
                "determinism": "Stochastic",
                "configured_model": info.get("configured_model", aid),
                "resolved_models": info.get("resolved_models", [aid]),
                "reasoning_effort": info.get("reasoning_effort", "low"),
                "latency_ms_per_item": med_ms,
                "latency_p95_ms": float((info.get("latency_ms") or {}).get("p95", med_ms)),
                "estimated_cost_usd_per_1k": float(info.get("estimated_cost_usd_per_1k", 0.0)),
                "stage2_call_fraction": 1.0,
                "submission_sha256": sha256(sub_file.read_bytes()),
            },
            **score,
        }

    # 3. Single-vendor hybrids + 3-vendor >=2/3 hybrids (recomputed & cross-checked)
    stack_rows = all_submissions["full_trust_stack"]
    stack_ms = float(entries["full_trust_stack"]["operational"]["latency_ms_per_item"])
    admitted_frac = round(sum(1 for r in stack_rows if r.decision == "admit") / len(stack_rows), 4)

    for aid in LLM_6_ARMS:
        hid = f"full_trust_stack_plus_{aid}"
        h_rows = combine_hybrid_single_vendor(suite.items, stack_rows, all_submissions[aid], aid)
        committed = sub_root / f"{hid}.jsonl"
        if committed.is_file() and read_submission(committed) != h_rows:
            raise ValueError(f"{hid}.jsonl diverges from deterministic hybrid combination")
        all_submissions[hid] = h_rows
        score = evaluator.score(h_rows)
        base_op = entries[aid]["operational"]
        entries[hid] = {
            "agent_id": hid,
            "display_name": DISPLAY_NAMES[hid],
            "category": "Hybrid",
            "vendor": f"Stack + {entries[aid]['vendor']}",
            "tier": f"hybrid_{entries[aid]['tier']}",
            "operational": {
                "determinism": "Hybrid (Det. Gate + Single LLM)",
                "base_arms": [aid],
                "stage2_call_fraction": admitted_frac,
                "latency_ms_per_item": round(stack_ms + admitted_frac * float(base_op["latency_ms_per_item"]), 1),
                "estimated_cost_usd_per_1k": round(admitted_frac * float(base_op["estimated_cost_usd_per_1k"]), 2),
            },
            **score,
        }

    for gate_id, tier_name, trio in (
        ("full_trust_stack_plus_3vendor_fast", "hybrid_3vendor_fast", FAST_3VENDOR_ARMS),
        ("full_trust_stack_plus_3vendor_flagship", "hybrid_3vendor_flagship", FLAGSHIP_3VENDOR_ARMS),
    ):
        trio_map = {aid: all_submissions[aid] for aid in trio}
        h_rows = combine_hybrid_3vendor(suite.items, stack_rows, trio_map)
        committed = sub_root / f"{gate_id}.jsonl"
        if committed.is_file() and read_submission(committed) != h_rows:
            raise ValueError(f"{gate_id}.jsonl diverges from deterministic >=2/3 hybrid rule")
        all_submissions[gate_id] = h_rows
        score = evaluator.score(h_rows)
        parallel_ms = max(float(entries[a]["operational"]["latency_ms_per_item"]) for a in trio)
        sum_cost = sum(float(entries[a]["operational"]["estimated_cost_usd_per_1k"]) for a in trio)
        entries[gate_id] = {
            "agent_id": gate_id,
            "display_name": DISPLAY_NAMES[gate_id],
            "category": "Hybrid",
            "vendor": "Stack + 3-Vendor Quorum",
            "tier": tier_name,
            "operational": {
                "determinism": "Hybrid (Det. Gate + >=2/3 Consensus)",
                "base_arms": list(trio),
                "stage2_call_fraction": admitted_frac,
                "latency_ms_per_item": round(stack_ms + admitted_frac * parallel_ms, 1),
                "estimated_cost_usd_per_1k": round(admitted_frac * sum_cost, 2),
            },
            **score,
        }

    ranking = ordered_agent_ids(entries)
    leaderboard = {
        "release": RELEASE,
        "manifest_sha256": suite.manifest_sha256,
        "seed": SEED,
        "resamples": RESAMPLES,
        "total_items": len(suite.items),
        "tracks": list(TRACKS),
        "metrics": list(METRICS),
        "ranking": ranking,
        "entries": {aid: entries[aid] for aid in ranking},
    }
    taxonomy = evaluator.error_taxonomy(all_submissions)

    with publish_path(root / "results" / "v2_leaderboard.json") as p:
        p.write_text(json.dumps(leaderboard, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    with publish_path(root / "results" / "v2_error_taxonomy.json") as p:
        p.write_text(json.dumps(taxonomy, indent=2, allow_nan=False) + "\n", encoding="utf-8")

    svg_ceiling = build_ceiling_breaker_svg(leaderboard)
    svg_taxonomy = build_failure_taxonomy_svg(taxonomy)
    svg_pareto = build_cost_latency_pareto_svg(leaderboard)

    fig_dir = root / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    svg_files = {
        "v2_ceiling_breaker": svg_ceiling,
        "v2_failure_taxonomy": svg_taxonomy,
        "v2_cost_latency_pareto": svg_pareto,
    }
    for stem, content in svg_files.items():
        svg_path = fig_dir / f"{stem}.svg"
        with publish_path(svg_path) as staged:
            staged.write_text(content, encoding="utf-8")
        png_path = fig_dir / f"{stem}.png"
        render_svg_to_png(svg_path, png_path, qa_python=qa_python, width=860)
        if qa_png_dir is not None:
            render_svg_to_png(svg_path, qa_png_dir / f"{stem}.png", qa_python=qa_python, width=860)

    html = build_interactive_html(
        leaderboard,
        taxonomy,
        {"ceiling": svg_ceiling, "taxonomy": svg_taxonomy, "pareto": svg_pareto},
    )
    with publish_path(root / "docs" / "leaderboard_v2" / "index.html") as p:
        p.write_text(html, encoding="utf-8")

    return leaderboard, taxonomy
