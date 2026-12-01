"""Render evaluation/biocuration_bench_v2/README.md directly from results/v2_leaderboard.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

BENCH_ROOT = Path(__file__).resolve().parents[1]
if str(BENCH_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT / "src"))

from biocuration_bench_v2.agents import LLM_6_ARMS  # noqa: E402
from biocuration_bench_v2.leaderboard import DISPLAY_NAMES  # noqa: E402


def _fmt_lat(ms: float) -> str:
    return f"{ms:.2f} ms" if ms < 100 else f"{ms / 1000.0:.2f} s"


def _fmt_cost(usd: float) -> str:
    return "$0.00" if usd == 0.0 else f"${usd:.2f}"


def main() -> int:
    lb_path = BENCH_ROOT / "results" / "v2_leaderboard.json"
    tax_path = BENCH_ROOT / "results" / "v2_error_taxonomy.json"
    lb = json.loads(lb_path.read_text(encoding="utf-8"))
    tax = json.loads(tax_path.read_text(encoding="utf-8"))
    entries = lb["entries"]
    ranking = lb["ranking"]

    best_id = ranking[0]
    best_e = entries[best_id]
    best_j = best_e["macro"]["metrics"]["youden_j"]["value"]
    best_rec = best_e["macro"]["metrics"]["defect_recall"]["value"] * 100
    best_spec = best_e["macro"]["metrics"]["clean_specificity"]["value"] * 100
    best_leak = best_e["macro"]["metrics"]["hallucination_leakage"]["value"] * 100

    flag_3v = entries["full_trust_stack_plus_3vendor_flagship"]
    fast_3v = entries["full_trust_stack_plus_3vendor_fast"]
    stack_e = entries["full_trust_stack"]
    llm_js = [entries[a]["macro"]["metrics"]["youden_j"]["value"] for a in LLM_6_ARMS]
    llm_leaks = [entries[a]["macro"]["metrics"]["hallucination_leakage"]["value"] * 100 for a in LLM_6_ARMS]

    table_rows = []
    for aid in ranking:
        e = entries[aid]
        m = e["macro"]["metrics"]
        op = e["operational"]
        table_rows.append(
            f"| `{aid}` | {e['category']} | "
            f"{m['defect_recall']['value']*100:.1f}% | "
            f"{m['clean_specificity']['value']*100:.1f}% | "
            f"{m['youden_j']['value']:.3f} | "
            f"{m['hallucination_leakage']['value']*100:.1f}% | "
            f"{m['grounding_precision']['value']*100:.1f}% | "
            f"{m['ece']['value']*100:.1f}% | "
            f"{_fmt_lat(float(op['latency_ms_per_item']))} | "
            f"{_fmt_cost(float(op['estimated_cost_usd_per_1k']))} |"
        )

    # Compute key subfamily highlights
    sub_by_name = {s["subfamily"]: s for s in tax["subfamilies"] if s["defective"]}
    retract_llm_mean = sum(sub_by_name["retracted_source"]["agents"][a]["accuracy"] for a in LLM_6_ARMS) / 6.0 * 100
    minus_llm_mean = sum(sub_by_name["dropped_minus_sign"]["agents"][a]["accuracy"] for a in LLM_6_ARMS) / 6.0 * 100
    multihop_det = sub_by_name["multihop_cross_paragraph_contradiction"]["agents"]["full_trust_stack"]["accuracy"] * 100
    multihop_hyb = sub_by_name["multihop_cross_paragraph_contradiction"]["agents"]["full_trust_stack_plus_3vendor_flagship"]["accuracy"] * 100

    readme = f"""<p align="center">
  <img src="figures/v2_ceiling_breaker.svg" alt="BioCuration-Bench v2 — 300-Item Real-Paper Multi-Vendor Evaluation" width="100%">
</p>

<p align="center">
  <a href="docs/leaderboard_v2/index.html"><img src="https://img.shields.io/badge/Interactive_Leaderboard-300_Sealed_Items-03522D?style=flat-square" alt="Leaderboard"></a>
  <a href="results/v2_leaderboard.json"><img src="https://img.shields.io/badge/Blind_LLM_Calls-1%2C800_(3_Vendors)-197A56?style=flat-square" alt="1,800 Blind Calls"></a>
  <a href="tasks/manifest.sha256.json"><img src="https://img.shields.io/badge/SHA--256-Sealed_Suite-03522D?style=flat-square" alt="SHA-256 Sealed"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-197A56?style=flat-square" alt="MIT License"></a>
</p>

# BioCuration-Bench v2

**BioCuration-Bench v2** is a 300-item, SHA-256-sealed real-paper evaluation benchmark designed to break the synthetic saturation ceiling of v1 across long-context provenance, multi-hop semantic drift, and multi-rule clinical curation policy. Anchored to Open Access PMC full-text XML articles (1,500–5,000+ token passages and tables), real retracted publications, ClinVar germline records, and OpenTargets gene-disease associations, v2 evaluates 4 offline deterministic baselines, **6 blinded zero-tool frontier LLM arms across OpenAI, Anthropic, and Google (1,800 real long-context calls)**, and 8 deterministic-plus-LLM hybrid gates.

Across the 6 naked text-only frontier LLMs (strictly without internal `EvidPort` PDF font-layer or retraction oracle metadata), macro Youden's J spans **{min(llm_js):.3f}–{max(llm_js):.3f}** with **{min(llm_leaks):.1f}%–{max(llm_leaks):.1f}%** hallucination leakage, while pairing the `$0.00` deterministic `full_trust_stack` (`J = {stack_e['macro']['metrics']['youden_j']['value']:.3f}`, `{stack_e['operational']['latency_ms_per_item']:.2f} ms/item`) with frontier LLM review lifts Youden's J to **{best_j:.3f}** (`{DISPLAY_NAMES[best_id]}`, **{best_rec:.1f}%** recall, **{best_spec:.1f}%** specificity, **{best_leak:.1f}%** leakage) and **{flag_3v['macro']['metrics']['youden_j']['value']:.3f}** on the 3-vendor `>=2/3` flagship consensus gate (`{fast_3v['macro']['metrics']['youden_j']['value']:.3f}` fast gate).

[Interactive HTML Leaderboard](docs/leaderboard_v2/index.html) · [Machine-Readable Scores](results/v2_leaderboard.json) · [Subfamily Error Taxonomy](results/v2_error_taxonomy.json) · [Sealed Manifest](tasks/manifest.sha256.json)

## Benchmark architecture (300 SHA-256-sealed items)

| Track | Items (Defect / Clean) | Real-world failure modes tested | Blindness & grounding boundary |
|---|---:|---|---|
| **1. Provenance & Silent Extraction Corruption** | 100 (50 / 50) | Silent PDF minus-sign glyph drops, flattened scientific exponents (`10^-6 -> 106`), Symbol-font `u -> m` 1,000x shifts, real retracted OA papers, adjacent table swaps, cross-section splices | Naked LLMs see extracted text + tables only (`pdf_layer_audit` strictly withheld); `EvidPort` + `LiteratureGrounder` inspect PDF typography spans & Europe PMC retraction metadata |
| **2. Long-Context Semantic & Scope Drift** | 100 (50 / 50) | Preclinical mouse/in-vitro to human clinical swaps, biomarker/dose/compartment omissions, `p >= 0.05` & protective `HR < 1` inversions, multivariable attenuation, causal inflation, multi-hop cross-paragraph refutations | Verbatim quotes inside 1,500–4,000 token PMC passages; requires cross-paragraph synthesis beyond single-sentence `BEV027` rules |
| **3. Clinical Policy & Multi-Rule Compliance** | 100 (50 / 50) | Non-primary (`Preprint`/`Review`) or retracted clinical sources, missing or `llm_extraction`-only orthogonal tiers (`BEV007`/`BEV008`), discordant `gnomAD` AF vs `max_credible_af`, inheritance/zygosity drift (`BEV005`), AI self-certification (`BEV021`), sibling-allele crosstalk | Evaluated against public `clinvar`, `gene-disease-validity`, and `general` YAML profiles |

## Multi-vendor leaderboard (18 arms across 300 items)

| Agent | Category | Recall | Specificity | Youden's J | Leakage | Grounding precision | ECE | Latency | Est. $/1k |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(table_rows)}

### Empirical failure taxonomy highlights

- **Silent PDF corruptions & retractions defeat naked text-only LLMs:** Without `EvidPort` font-layer metadata or Europe PMC retraction snapshots, the 6 naked frontier LLMs catch **{retract_llm_mean:.1f}%** of unwatermarked retracted-paper citations and **{minus_llm_mean:.1f}%** of silent minus-sign drops on average, whereas `full_trust_stack` catches **100.0%** deterministically in `{stack_e['operational']['latency_ms_per_item']:.2f} ms/item`.
- **Multi-hop cross-paragraph refutations defeat pure deterministic rules:** Single-span formal `BEV027` rules catch **{multihop_det:.1f}%** of multi-hop primary-screen-vs-orthogonal-control refutations in Track 2, whereas the `full_trust_stack_plus_3vendor_flagship` hybrid catches **{multihop_hyb:.1f}%**.
- **Stage-1 deterministic short-circuiting improves cost and latency:** Because `full_trust_stack` deterministically holds `{100.0 * (1.0 - float(flag_3v['operational']['stage2_call_fraction'])):.1f}%` of candidates locally at `$0.00`, hybrid arms invoke Stage-2 LLMs on only `{100.0 * float(flag_3v['operational']['stage2_call_fraction']):.1f}%` of items—simultaneously lowering API cost and latency while strictly increasing recall.

<p align="center">
  <img src="figures/v2_failure_taxonomy.svg" alt="Subfamily Defect Catch Rate Breakdown" width="100%">
</p>

<p align="center">
  <img src="figures/v2_cost_latency_pareto.svg" alt="Latency and Cost vs Accuracy Pareto Frontier" width="100%">
</p>

## Quickstart & offline verification

All committed scores, SVG/PNG figures, and the standalone HTML leaderboard rebuild 100% deterministically offline from the sealed `tasks/` bundle and sanitized `results/submissions/*.jsonl`:

```bash
PYTHONPATH=evaluation/biocuration_bench_v2/src .venv/bin/pytest evaluation/biocuration_bench_v2/tests -q
.venv/bin/python evaluation/biocuration_bench_v2/scripts/build_leaderboard_v2.py
```

To re-run the isolated zero-tool 6-arm multi-vendor evaluation from scratch (caches raw CLI outputs outside the repository):

```bash
.venv/bin/python evaluation/biocuration_bench_v2/scripts/run_v2_evaluations.py --workers 8
.venv/bin/python evaluation/biocuration_bench_v2/scripts/build_leaderboard_v2.py
```

Released under the [MIT License](LICENSE). Citation metadata is provided in [CITATION.cff](CITATION.cff). Manifest SHA-256: `{lb['manifest_sha256']}`.
"""
    (BENCH_ROOT / "README.md").write_text(readme, encoding="utf-8")
    print(f"Wrote README.md ({len(readme.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
