<p align="center">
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

Across the 6 naked text-only frontier LLMs (strictly without internal `EvidPort` PDF font-layer or retraction oracle metadata), macro Youden's J spans **0.500–0.907** with **0.0%–6.5%** hallucination leakage, while pairing the `$0.00` deterministic `full_trust_stack` (`J = 0.727`, `1.43 ms/item`) with frontier LLM review lifts Youden's J to **0.987** (`Stack + Gemini 4 Neon`, **100.0%** recall, **98.7%** specificity, **0.0%** leakage) and **0.907** on the 3-vendor `>=2/3` flagship consensus gate (`0.687` fast gate).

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
| `full_trust_stack_plus_google_gemini_4_neon_low` | Hybrid | 100.0% | 98.7% | 0.987 | 0.0% | 100.0% | 1.9% | 8.48 s | $1.29 |
| `full_trust_stack_plus_google_gemini_4_carbon_medium` | Hybrid | 100.0% | 96.7% | 0.967 | 0.0% | 100.0% | 2.7% | 16.85 s | $6.46 |
| `full_trust_stack_plus_3vendor_flagship` | Hybrid | 100.0% | 90.7% | 0.907 | 0.0% | 100.0% | 8.3% | 16.85 s | $58.70 |
| `google_gemini_4_carbon_medium` | Frontier LLM (blind) | 94.0% | 96.7% | 0.907 | 0.8% | 94.6% | 4.9% | 26.46 s | $10.14 |
| `google_gemini_4_neon_low` | Frontier LLM (blind) | 88.7% | 98.7% | 0.873 | 6.5% | 91.4% | 6.6% | 13.31 s | $2.03 |
| `full_trust_stack_plus_openai_codex_gpt_6_2_astra_medium` | Hybrid | 100.0% | 84.7% | 0.847 | 0.0% | 100.0% | 7.8% | 4.76 s | $12.91 |
| `full_trust_stack_plus_anthropic_claude_opus_5_5_medium` | Hybrid | 100.0% | 82.7% | 0.827 | 0.0% | 100.0% | 14.6% | 3.76 s | $39.34 |
| `openai_codex_gpt_6_2_astra_medium` | Frontier LLM (blind) | 92.0% | 84.7% | 0.767 | 2.4% | 93.2% | 11.7% | 7.47 s | $20.27 |
| `anthropic_claude_opus_5_5_medium` | Frontier LLM (blind) | 92.7% | 82.7% | 0.753 | 1.6% | 93.7% | 16.0% | 5.91 s | $61.79 |
| `full_trust_stack` | Deterministic | 72.7% | 100.0% | 0.727 | 32.6% | 81.2% | 13.7% | 1.43 ms | $0.00 |
| `full_trust_stack_plus_3vendor_fast` | Hybrid | 100.0% | 68.7% | 0.687 | 0.0% | 100.0% | 15.6% | 8.48 s | $12.39 |
| `full_trust_stack_plus_openai_codex_gpt_6_2_sol_low` | Hybrid | 100.0% | 60.7% | 0.607 | 0.0% | 100.0% | 19.8% | 3.51 s | $3.23 |
| `full_trust_stack_plus_anthropic_claude_sonnet_5_5_low` | Hybrid | 100.0% | 56.0% | 0.560 | 0.0% | 100.0% | 24.4% | 2.35 s | $7.87 |
| `openai_codex_gpt_6_2_sol_low` | Frontier LLM (blind) | 94.0% | 60.7% | 0.547 | 0.0% | 94.3% | 22.5% | 5.52 s | $5.07 |
| `anthropic_claude_sonnet_5_5_low` | Frontier LLM (blind) | 94.0% | 56.0% | 0.500 | 0.0% | 94.3% | 24.0% | 3.69 s | $12.36 |
| `evidport_hazard_gate` | Deterministic | 21.3% | 93.3% | 0.147 | 74.0% | 56.3% | 42.7% | 0.16 ms | $0.00 |
| `lexical_only` | Deterministic | 6.0% | 99.3% | 0.053 | 92.7% | 51.5% | 47.3% | 0.16 ms | $0.00 |
| `naive_accept` | Deterministic | 0.0% | 100.0% | 0.000 | 100.0% | 50.0% | 50.0% | 0.00 ms | $0.00 |

### Empirical failure taxonomy highlights

- **Silent PDF corruptions & retractions defeat naked text-only LLMs:** Without `EvidPort` font-layer metadata or Europe PMC retraction snapshots, the 6 naked frontier LLMs catch **1.9%** of unwatermarked retracted-paper citations and **83.3%** of silent minus-sign drops on average, whereas `full_trust_stack` catches **100.0%** deterministically in `1.43 ms/item`.
- **Multi-hop cross-paragraph refutations defeat pure deterministic rules:** Single-span formal `BEV027` rules catch **0.0%** of multi-hop primary-screen-vs-orthogonal-control refutations in Track 2, whereas the `full_trust_stack_plus_3vendor_flagship` hybrid catches **100.0%**.
- **Stage-1 deterministic short-circuiting improves cost and latency:** Because `full_trust_stack` deterministically holds `36.3%` of candidates locally at `$0.00`, hybrid arms invoke Stage-2 LLMs on only `63.7%` of items—simultaneously lowering API cost and latency while strictly increasing recall.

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

Released under the [MIT License](LICENSE). Citation metadata is provided in [CITATION.cff](CITATION.cff). Manifest SHA-256: `22d789400097bb7b20e4fdb7c441cbd8f4a5566d2270ee485d896bd581f3aba2`.
