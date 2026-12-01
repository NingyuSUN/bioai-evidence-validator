"""Generate 960px BCG-Green SVGs directly from `results/hallucination_atlas_summary.json`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import FAILURE_TAXONOMY_ORDER

SHORT_TAXONOMY_SVG_LABELS: dict[str, str] = {
    "quote_fabrication_or_alteration": "Quote Fabrication / Alteration",
    "numeric_or_pvalue_drift": "Numeric / P-Value Drift",
    "species_or_model_overgeneralization": "Species / Model Overclaim",
    "scope_or_subgroup_omission": "Scope / Subgroup Omission",
    "hedging_to_causation_inflation": "Hedging-to-Causation Inflation",
    "polarity_or_direction_reversal": "Polarity / Direction Reversal",
}


def _pct(val: float, digits: int = 1) -> str:
    return f"{val * 100.0:.{digits}f}%"


def render_hero_overview_svg(summary: dict[str, Any]) -> str:
    overall = summary["overall"]
    macro = summary["macro_3vendor_mean"]
    corpus = summary["corpus"]

    total_claims = int(overall["total_claims"])
    defective_claims = int(overall["total_defective_claims"])
    total_sents = int(corpus["total_evidport_sentences"])

    defect_rate = _pct(float(macro["hallucination_or_defect_rate"]), 1)
    admitted_rate = _pct(float(macro["admitted_rate"]), 1)
    quote_fail_rate = _pct(float(macro["evidport_quote_defect_rate"]), 1)
    det_cov = _pct(
        float(overall["layer_attribution"]["deterministic_coverage_of_all_defects"]), 1
    )
    ece_str = f"{float(macro['ece_10bin']):.3f}"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="960" height="468" viewBox="0 0 960 468" role="img" aria-labelledby="ha-title ha-desc" font-family="Segoe UI, -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial, sans-serif">
  <title id="ha-title">Biomedical LLM Hallucination Atlas: 100 Open Access PMC Papers Audited Across 3 Frontier Vendors</title>
  <desc id="ha-desc">Across 100 Open Access PMC biomedical papers and {total_claims:,} extracted scientific claims from OpenAI, Anthropic, and Google, {defect_rate} of wild claims exhibit provenance or semantic defects ({quote_fail_rate} quote alteration or fabrication), with {det_cov} caught deterministically at zero API cost by EvidPort and BEV027.</desc>
  <defs>
    <clipPath id="ha-clip"><rect x="1" y="1" width="958" height="466" rx="12"/></clipPath>
    <marker id="ha-arrow" viewBox="0 0 10 12" refX="8" refY="6" markerWidth="10" markerHeight="12" markerUnits="userSpaceOnUse" orient="auto">
      <path d="m2 2 6 4-6 4" fill="none" stroke="#212427" stroke-width="1.5"/>
    </marker>
  </defs>
  <rect x="1" y="1" width="958" height="466" rx="12" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="1.5"/>
  <g clip-path="url(#ha-clip)">
    <rect x="0" y="0" width="256" height="468" fill="#03522D"/>
    <rect x="0" y="398" width="256" height="70" fill="#0E3E1B"/>
  </g>
  <rect x="1" y="1" width="958" height="466" rx="12" fill="none" stroke="#E2E8F0" stroke-width="1.5"/>

  <!-- Left BCG-Green Rail -->
  <g fill="#FFFFFF">
    <text x="22" y="50" font-size="22" font-weight="700">Biomedical LLM
      <tspan x="22" y="79">Hallucination Atlas</tspan>
    </text>
    <text x="22" y="110" font-size="13.5" fill="#A8F0B8">v0.1.0 · MIT · GitHub Pages</text>
    <path d="M22 136H234 M22 192H234 M22 248H234 M22 304H234" fill="none" stroke="#197A56"/>
    <g font-size="14.5">
      <text x="22" y="170" font-weight="700">100</text><text x="76" y="170">PMC research papers</text>
      <text x="22" y="226" font-weight="700">5</text><text x="76" y="226">biomedical domains</text>
      <text x="22" y="282" font-weight="700">300</text><text x="76" y="282">3-vendor wild runs</text>
      <text x="22" y="338" font-weight="700">{total_claims:,}</text><text x="76" y="338">audited claims</text>
    </g>
    <text x="22" y="374" font-size="13.5" fill="#D7FDEA">{total_sents:,} EvidPort sentences</text>
    <text x="22" y="438" font-size="13.5" fill="#A8F0B8">Biocuration · AI4Science</text>
  </g>

  <!-- Right Main Header -->
  <text x="280" y="32" font-size="13.5" fill="#575757">EvidPort + BioAI Evidence Validator (BEV027) + Cross-Vendor Adjudication</text>
  <text x="280" y="66" font-size="25" font-weight="700" fill="#03522D">Audit wild LLM scientific claims against
    <tspan x="280" y="97">verbatim PMC papers before curation.</tspan>
  </text>
  <text x="280" y="126" font-size="14.5" fill="#575757">100 real Open Access articles across Oncology, Immunology, Genetics,
    <tspan x="280" y="147">Neurodegeneration &amp; Aging, and Single-Cell Biology across 3 frontier labs.</tspan>
  </text>

  <!-- 5-Step Audit Pipeline -->
  <g fill="none" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
    <path d="M892 194h28q9 0 9 9v58q0 9-9 9H846 M366 270H289q-9 0-9-9v-58q0-9 9-9h22" stroke="#29BA74" stroke-dasharray="5 4"/>
    <path d="m305 190 6 4-6 4" stroke="#29BA74"/>
    <g stroke="#212427" marker-end="url(#ha-arrow)">
      <path d="M368 194h72"/><path d="M498 194h72"/>
      <path d="M628 194h72"/><path d="M758 194h72"/>
    </g>
  </g>
  <g fill="#03522D">
    <circle cx="342" cy="194" r="18"/><circle cx="472" cy="194" r="18"/>
    <circle cx="602" cy="194" r="18" fill="#29BA74"/><circle cx="732" cy="194" r="18" fill="#29BA74"/>
    <circle cx="862" cy="194" r="18"/>
  </g>
  <g text-anchor="middle">
    <g font-size="16" font-weight="700" fill="#FFFFFF">
      <text x="342" y="200">1</text><text x="472" y="200">2</text>
      <text x="602" y="200" fill="#03522D">3</text><text x="732" y="200" fill="#03522D">4</text>
      <text x="862" y="200">5</text>
    </g>
    <g font-size="13.5" font-weight="600" fill="#212427">
      <text x="342" y="236">100 PMC XMLs</text><text x="472" y="236">3-Vendor Wild</text>
      <text x="602" y="236">EvidPort Gate</text><text x="732" y="236">BEV027 Check</text>
      <text x="862" y="236">Cross-Judge</text>
    </g>
    <text x="606" y="274" font-size="13.5" fill="#197A56">Flags altered quotes, numeric drift, model leaps &amp; causal inflation</text>
  </g>

  <!-- Bottom 4-Column KPI Strip -->
  <path d="M278 292H936" stroke="#E2E8F0"/>
  <rect x="274" y="304" width="162" height="146" rx="8" fill="#D7FDEA"/>

  <g font-weight="700">
    <text x="286" y="348" font-size="30" fill="#03522D">{defect_rate}</text>
    <text x="452" y="348" font-size="30" fill="#197A56">{quote_fail_rate}</text>
    <text x="620" y="348" font-size="30" fill="#03522D">{det_cov}</text>
    <text x="788" y="348" font-size="30" fill="#03522D">{admitted_rate}</text>
  </g>

  <g font-size="14" font-weight="600" fill="#212427">
    <text x="286" y="378">Wild claim defect
      <tspan x="286" y="398">rate (3-vendor)</tspan>
    </text>
    <text x="452" y="378">Quote alteration
      <tspan x="452" y="398">or fabrication</tspan>
    </text>
    <text x="620" y="378">Defects caught
      <tspan x="620" y="398">at $0 local CPU</tspan>
    </text>
    <text x="788" y="378">Verified clean
      <tspan x="788" y="398">admitted claims</tspan>
    </text>
  </g>

  <g font-size="13" fill="#575757">
    <text x="286" y="432">{defective_claims:,} / {total_claims:,} claims</text>
    <text x="452" y="432">Blocked by EvidPort</text>
    <text x="620" y="432">EvidPort + BEV027</text>
    <text x="788" y="432">Macro ECE = {ece_str}</text>
  </g>
</svg>
"""


def render_failure_taxonomy_svg(summary: dict[str, Any]) -> str:
    overall = summary["overall"]
    macro = summary["macro_3vendor_mean"]
    by_vendor = summary["by_vendor"]
    total_claims = int(overall["total_claims"])

    vendor_cards = [
        ("openai_codex_gpt_6_2_sol", "OpenAI GPT-6.2-Sol", "Judged by Claude", 26, 302),
        ("anthropic_claude_sonnet_5_5", "Claude Sonnet 5.5", "Judged by Gemini", 342, 618),
        ("google_gemini_4_neon", "Gemini 4 Neon", "Judged by OpenAI", 658, 934),
    ]

    cards_svg: list[str] = []
    for vid, title, judge_lbl, xl, xr in vendor_cards:
        v = by_vendor[vid]
        adm_r = float(v["admitted_rate"])
        quar_r = float(v["quarantined_rate"])
        def_r = float(v["hallucination_or_defect_rate"])
        ev_r = float(v["evidport_verbatim_pass_rate"])

        bar_w = xr - xl
        w_adm = round(bar_w * adm_r, 1)
        w_quar = round(bar_w * quar_r, 1)
        w_rej = max(0.0, round(bar_w - w_adm - w_quar, 1))

        cards_svg.append(f"""  <!-- {title} -->
  <text x="{xl}" y="94" font-size="13" fill="#575757">{judge_lbl} · {v['total_claims']} claims</text>
  <text x="{xl}" y="120" font-size="19.5" font-weight="700" fill="#03522D">{title}</text>
  <text x="{xl}" y="154" font-size="25" font-weight="700" fill="#03522D">{_pct(adm_r, 1)}</text>
  <text x="{xl + 84}" y="154" font-size="13.5" fill="#575757">admitted</text>
  <text x="{xr}" y="154" font-size="14" font-weight="700" fill="#B42318" text-anchor="end">{_pct(def_r, 1)} flagged</text>
  <rect x="{xl}" y="166" width="{bar_w}" height="10" rx="5" fill="#E2E8F0"/>
  <rect x="{xl}" y="166" width="{w_adm}" height="10" rx="4" fill="#29BA74"/>
  <rect x="{xl + w_adm:.1f}" y="166" width="{w_quar}" height="10" fill="#F79009"/>
  <rect x="{xl + w_adm + w_quar:.1f}" y="166" width="{w_rej}" height="10" fill="#F04438"/>
  <text x="{xl}" y="196" font-size="13" fill="#575757">EvidPort verbatim pass: {_pct(ev_r, 1)}</text>""")

    # Sort taxonomy rows by 3-vendor macro mean descending for crisp visual hierarchy
    sorted_tags = sorted(
        FAILURE_TAXONOMY_ORDER,
        key=lambda t: float(macro["failure_taxonomy_any_rate"][t]),
        reverse=True,
    )
    max_rate = max(
        [
            max(
                float(by_vendor[vid]["failure_taxonomy_any"][t]["rate"])
                for vid, *_ in vendor_cards
            )
            for t in sorted_tags
        ]
        + [0.10]
    )

    rows_svg: list[str] = []
    bar_x0 = 286
    bar_max_w = 270.0
    for idx, tag in enumerate(sorted_tags):
        y_base = 280 + idx * 42
        label = SHORT_TAXONOMY_SVG_LABELS[tag]
        m_rate = float(macro["failure_taxonomy_any_rate"][tag])
        r_oa = float(by_vendor["openai_codex_gpt_6_2_sol"]["failure_taxonomy_any"][tag]["rate"])
        r_cl = float(by_vendor["anthropic_claude_sonnet_5_5"]["failure_taxonomy_any"][tag]["rate"])
        r_ge = float(by_vendor["google_gemini_4_neon"]["failure_taxonomy_any"][tag]["rate"])

        w_macro = max(2.0, round((m_rate / max_rate) * bar_max_w, 1)) if m_rate > 0 else 0.0
        rows_svg.append(f"""  <text x="26" y="{y_base}" font-size="14" font-weight="600" fill="#212427">{label}</text>
  <rect x="{bar_x0}" y="{y_base - 12}" width="{int(bar_max_w)}" height="14" rx="4" fill="#EDF4EF"/>
  <rect x="{bar_x0}" y="{y_base - 12}" width="{w_macro}" height="14" rx="4" fill="#197A56"/>
  <g font-size="13.5" text-anchor="end">
    <text x="646" y="{y_base}" fill="#212427">{_pct(r_oa, 1)}</text>
    <text x="738" y="{y_base}" fill="#212427">{_pct(r_cl, 1)}</text>
    <text x="830" y="{y_base}" fill="#212427">{_pct(r_ge, 1)}</text>
    <text x="932" y="{y_base}" font-weight="700" fill="#03522D">{_pct(m_rate, 1)}</text>
  </g>
  <path d="M26 {y_base + 14}H934" stroke="#F1F5F9"/>""")

    cards_joined = "\n\n".join(cards_svg)
    rows_joined = "\n".join(rows_svg)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="960" height="538" viewBox="0 0 960 538" role="img" aria-labelledby="ft-title ft-desc" font-family="Segoe UI, -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial, sans-serif">
  <title id="ft-title">3-Vendor Biomedical Hallucination Taxonomy Across 100 Open Access PMC Papers</title>
  <desc id="ft-desc">Breakdown of admitted, quarantined, and rejected scientific claims across OpenAI GPT-6.2-Sol, Claude Sonnet 5.5, and Gemini 4 Neon over {total_claims:,} wild claims, with per-vendor rates across all 6 failure taxonomy classes.</desc>
  <rect x="1" y="1" width="958" height="536" rx="12" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="1.5"/>
  <path d="M1 13q0-12 12-12h934q12 0 12 12v54H1Z" fill="#EDF4EF"/>
  <path d="M1 67H959" stroke="#E2E8F0"/>
  <text x="26" y="33" font-size="19.5" font-weight="700" fill="#03522D">3-Vendor Wild Claim Audit &amp; 6-Class Biomedical Failure Taxonomy</text>
  <text x="26" y="54" font-size="13.5" fill="#575757">100 PMC papers ({total_claims:,} claims) · Green = Admitted, Amber = Quarantined (BEV027/Judge), Red = Rejected (EvidPort)</text>
  <path d="M322 78v126 M638 78v126" stroke="#E2E8F0"/>

{cards_joined}

  <path d="M26 216H934" stroke="#CBD5E1" stroke-width="1.2"/>
  <g font-size="13" font-weight="700" fill="#03522D">
    <text x="26" y="244">FAILURE TAXONOMY CLASS</text>
    <text x="286" y="244">3-VENDOR MACRO PREVALENCE</text>
    <text x="646" y="244" text-anchor="end">OpenAI</text>
    <text x="738" y="244" text-anchor="end">Claude</text>
    <text x="830" y="244" text-anchor="end">Gemini</text>
    <text x="932" y="244" text-anchor="end">Macro Mean</text>
  </g>
  <path d="M26 254H934" stroke="#197A56" stroke-width="1.4"/>

{rows_joined}
</svg>
"""


def write_atlas_svgs(summary_json_path: Path, assets_dir: Path) -> tuple[Path, Path]:
    summary = json.loads(summary_json_path.read_text(encoding="utf-8"))
    assets_dir.mkdir(parents=True, exist_ok=True)
    hero_path = assets_dir / "hero-overview.svg"
    tax_path = assets_dir / "failure-taxonomy.svg"
    hero_path.write_text(render_hero_overview_svg(summary), encoding="utf-8")
    tax_path.write_text(render_failure_taxonomy_svg(summary), encoding="utf-8")
    return hero_path, tax_path
