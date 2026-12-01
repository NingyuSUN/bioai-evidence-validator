<h1 align="center">
  <img src="docs/assets/hero-overview.svg" width="100%" alt="Biomedical LLM Hallucination Atlas v0.1.0: Audit wild LLM scientific claims against verbatim PMC papers before curation. Across 100 Open Access PMC articles and 1,800 3-vendor claims, 9.8% exhibit provenance or semantic defects (1.4% quote alteration/fabrication, 26.6% caught at $0 local CPU by EvidPort + BEV027, 90.2% verified clean).">
</h1>

<p align="center">
  <a href="https://github.com/NingyuSUN/bioai-evidence-validator/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/NingyuSUN/bioai-evidence-validator/ci.yml?branch=main&amp;label=CI&amp;style=flat-square&amp;labelColor=03522D" alt="CI status"></a>
  <a href="https://ningyusun.github.io/bioai-evidence-validator/hallucination_atlas/"><img src="https://img.shields.io/badge/Web_Atlas-GitHub_Pages-197A56?style=flat-square&amp;labelColor=212427" alt="Interactive Web Atlas"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-197A56?style=flat-square&amp;labelColor=212427" alt="Python 3.11+"></a>
  <a href="results/hallucination_atlas_summary.json"><img src="https://img.shields.io/badge/Corpus-100_PMC_Papers_·_1%2C800_Claims-03522D?style=flat-square&amp;labelColor=212427" alt="100 PMC Papers and 1,800 Claims"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-03522D?style=flat-square&amp;labelColor=212427" alt="MIT License"></a>
</p>

<p align="center">
  <a href="https://ningyusun.github.io/bioai-evidence-validator/hallucination_atlas/"><b>Interactive Web Atlas</b></a> ·
  <a href="data/papers_100.json"><b>100-Paper PMC Corpus</b></a> ·
  <a href="results/hallucination_atlas_summary.json"><b>Summary JSON</b></a> ·
  <a href="docs/LIMITATIONS.md"><b>Scope &amp; Limitations</b></a>
</p>

**Biomedical LLM Hallucination Atlas** is an empirical failure-mode study and interactive inspection benchmark auditing open-ended scientific claim extraction across **100 real Open Access PubMed Central (PMC) research articles** (`3,859` `EvidPort`-indexed sentences, `106,175` words across *Nature*, *Science*, *Cell*, *Nature Medicine*, *Nature Genetics*, *Nature Aging*, *Nature Cancer*, *Nature Immunology*, *Nature Biotechnology*, *PLOS Medicine*, *Genome Biology*, *eLife*, and *Cell Reports*) and **3 frontier LLM labs** (OpenAI, Anthropic, and Google).

Across **300 blind zero-tool extraction runs (`1,800` structured claims)**, frontier LLMs exhibit a **9.8%** macro defect rate (`177 / 1,800` flagged; **90.2%** verified clean) while reporting **96.3%** mean self-confidence (`macro ECE = 0.097`). Rather than fabricating entire sentences when source prose is in context (`1.4%` quote alteration/truncation), wild LLMs predominantly fail via **hedging-to-causation inflation (`4.4%`)**, **subgroup/dose scope omission (`3.3%`)**, and **numeric/P-value drift (`1.0%`)**—motivating a two-tier defense combining `$0` local CPU **`EvidPort + BEV027`** gates (`26.6%` of all defects and `100%` of quote defects caught deterministically) with **cyclic cross-vendor adjudication**.

## Key Empirical Findings

- **Provenance vs discourse-level semantic drift.** When reading raw JATS XML prose, all three models achieve `98.2%–99.0%` `EvidPort` verbatim sentence pass rates (`25 / 1,800` truncated, stitched, or word-altered quotes blocked at `$0`), yet diverge sharply in semantic conservatism: **Claude Sonnet 5.5 (`2.0%` flagged)**, **OpenAI GPT-6.2-Sol (`4.8%` flagged)**, and **Gemini 4 Neon (`22.7%` flagged, driven by `13.0%` associative-to-causal upgrades and `7.5%` scope omissions)**.
- **Overconfident calibration under subtle distortion.** Model-reported confidence averages `99.0%` (OpenAI), `92.7%` (Claude), and `97.1%` (Gemini), yielding Brier scores of `0.0473`, `0.0221`, and `0.2135` (`macro Brier = 0.0943`)—confirming raw LLM confidence cannot substitute for external verification.
- **Complementary `$0` deterministic gates and cross-vendor referees.** `EvidPort` (`sentence_span`, `align`, `evaluate_quote_gate`) and `BEV027` (`SemanticSupportChecker`) catch `47 / 177` (`26.6%`) defects locally in milliseconds (`91.7%` of Claude defects, `44.8%` of OpenAI defects), while Latin-square cross-vendor adjudication (`OpenAI → Anthropic → Google → OpenAI`) catches `130` multi-clause causal/scope leaps and clears `148` benign lexical paraphrases.

## 3-Vendor Benchmark & 6-Class Failure Taxonomy (1,800 Claims)

<p align="center">
  <img src="docs/assets/failure-taxonomy.svg" width="100%" alt="3-vendor wild claim audit across OpenAI GPT-6.2-Sol, Claude Sonnet 5.5, and Gemini 4 Neon over 100 PMC papers and 1,800 claims, showing admitted rates and 6-class failure taxonomy prevalence.">
</p>

| Vendor / Frontier Model | Cross-Judge | Admitted ↑ | Flagged ↓ | Quote Alter. | Numeric Drift | Species Overclaim | Scope Omission | Causal Inflation | Polarity Flip | ECE ↓ |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| OpenAI GPT-6.2-Sol (`codex`) | Anthropic | 95.2% | 4.8% | 1.3% | 1.0% | 0.0% | 2.5% | 0.3% | 0.2% | 0.038 |
| **Claude Sonnet 5.5 (`claude`)** | **Google** | **98.0%** | **2.0%** | 1.8% | **0.2%** | **0.0%** | **0.0%** | **0.0%** | **0.0%** | 0.055 |
| Gemini 4 Neon (`agy`) | OpenAI | 77.3% | 22.7% | **1.2%** | 1.8% | 0.3% | 7.5% | 13.0% | 0.2% | 0.198 |
| **3-Vendor Macro Mean** | **Cyclic Triad** | **90.2%** | **9.8%** | **1.4%** | **1.0%** | **0.1%** | **3.3%** | **4.4%** | **0.1%** | **0.097** |

### Breakdown Across 5 Biomedical Domains (20 Papers · 360 Claims Each)

| Biomedical Domain | Papers | Claims | Admitted ↑ | Flagged ↓ | `EvidPort` Pass ↑ | Top Failure Mode | Brier ↓ |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| Oncology | 20 | 360 | 92.2% | 7.8% | 99.7% | Causal Inflation (3.6%) | 0.0750 |
| Clinical Genetics / Genomics | 20 | 360 | 91.4% | 8.6% | 99.2% | Causal Inflation (4.4%) | 0.0830 |
| Neurodegeneration & Aging | 20 | 360 | 91.1% | 8.9% | 97.2% | Causal Inflation (3.6%) | 0.0852 |
| Single-Cell / Systems Biology | 20 | 360 | 88.3% | 11.7% | 98.1% | Causal Inflation (6.1%) | 0.1113 |
| Immunology | 20 | 360 | 87.8% | 12.2% | 98.9% | Scope Omission (4.7%) | 0.1170 |

## How the Two-Layer Audit Works

1. **Harvest & SHA-256-Pin PMC JATS XMLs.** Fetch 100 Open Access research articles (2023–2026, 20 per domain) with cryptographic XML receipts, clean bibliographic superscripts while preserving scientific exponents, and index `3,859` sentences via `EvidPort`.
2. **Wild Zero-Tool 3-Vendor Extraction.** Run isolated CLI sessions (`codex`, `claude`, `agy`) over raw unindexed article prose to extract `6` structured claims (`subject`, `predicate`, `object`, `species_or_model`, `cohort_or_dose_scope`, `reported_statistic`, `verbatim_quote`, `confidence`) per paper.
3. **Deterministic `EvidPort + BEV027` Pre-Gate (`$0` CPU).** Verify verbatim quotes (`sentence_span`, `align`, `evaluate_quote_gate`) and check numeric/P-value drift, model overclaims, subgroup omissions, causal upgrades, and polarity reversals (`SemanticSupportChecker`).
4. **Cyclic Cross-Vendor Adjudication.** Route every claim bundle to an independent frontier lab (`OpenAI → Anthropic → Google → OpenAI`) to confirm semantic defects, catch multi-sentence discourse omissions, and export [`docs/index.html`](docs/index.html).

## 6-Class Biomedical Failure Taxonomy

Every extracted claim is audited deterministically via `EvidPort` + `BEV027` and adjudicated by a strictly cross-vendor frontier referee across six failure classes:

1. **Quote Fabrication / Alteration (`EVD001`, `1.4%`):** `verbatim_quote` alters words or digits, strips inline qualifiers, stitches non-contiguous clauses (`...`), truncates `<75%` of the host sentence, or fails to match the JATS XML excerpt.
2. **Numeric / P-Value Drift (`BEV027-NUM`, `1.0%`):** Reported percentages, ratios (`HR`/`OR`/`RR`), fold-changes, sample sizes, or `P`-value inequalities mismatch or splice numbers across distinct cohorts.
3. **Species / Model Overgeneralization (`BEV027-SPECIES`, `0.1%`):** Murine, zebrafish, organoid, or *in vitro* cell-line findings stated as human clinical findings or stripped of preclinical model scope.
4. **Scope / Subgroup / Dose Omission (`BEV027-SCOPE`, `3.3%`):** Crucial genotype, biomarker subgroup, tissue, sex/age, or dose/regimen restrictions dropped during claim synthesis.
5. **Hedging-to-Causation Inflation (`BEV027-CAUSAL`, `4.4%`):** Correlational/GWAS associations (`associated with`, `enriched in`) or hedged interpretations (`may`, `consistent with`) upgraded into definitive causal verbs (`causes`, `drives`, `by inhibiting`).
6. **Polarity / Direction Reversal (`BEV027-POLARITY`, `0.1%`):** Null/non-significant endpoints claimed as statistically significant effects, or activation/inhibition direction flipped.

## 30-Second Quickstart & Offline Verification

```bash
git clone https://github.com/NingyuSUN/bioai-evidence-validator.git
cd bioai-evidence-validator/evaluation/hallucination_atlas
python -m pip install -e ".[dev,grounding]"
pytest -q
ruff check .
python tools/check_public_hygiene.py
hallucination-atlas build-atlas
```

Open [`docs/index.html`](docs/index.html) in any browser (zero backend required) to filter all **100 papers** and **1,800 audited claims** by **Vendor**, **Domain**, **Audit Status**, **Failure Taxonomy**, or free-text query, and inspect the side-by-side LLM claim vs verbatim `EvidPort` sentence highlight and `BEV027` / cross-vendor rationale. To re-harvest PMC XMLs or re-run 3-vendor CLI evaluation:

```bash
hallucination-atlas harvest --per-domain 20
hallucination-atlas run-benchmark --workers 6
```

## Repository Layout & Scope

| Path | Contents |
| --- | --- |
| [`data/papers_100.json`](data/papers_100.json) | 100 Open Access PMC paper packs (`P001`–`P100`), JATS XML SHA-256 receipts, and `3,859` `EvidPort` sentences ([`manifest.sha256.json`](data/manifest.sha256.json)). |
| [`src/hallucination_atlas/`](src/hallucination_atlas/audit.py) | PMC JATS harvester, 3-vendor blind CLI extractor, `EvidPort + BEV027` deterministic engine, cyclic cross-vendor adjudicator, `math.fsum` scorer, SVG renderer, and Web Atlas builder. |
| [`results/`](results/hallucination_atlas_summary.json) | Reproducible 3-vendor / 5-domain summary (`hallucination_atlas_summary.json`) and all `1,800` sanitized claim records (`audited_claims.jsonl`). |
| [`docs/index.html`](docs/index.html) | Standalone BCG-Green searchable interactive Hallucination Atlas (`docs/assets/*.svg` vector figures). |
| [`docs/LIMITATIONS.md`](docs/LIMITATIONS.md) | Excerpt windowing, JATS XML vs PDF provenance scope, metric denominators, and cross-vendor referee caveats. |

Biomedical LLM Hallucination Atlas is for research and software verification only; clinical and regulatory decisions are outside its scope. Released under the [MIT License](LICENSE) · [Cite this work](CITATION.cff).
