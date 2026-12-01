<p align="center">
  <img src="figures/acmg_v2_accuracy_safety.svg" alt="ACMG-Triage v2 — 200-Variant ClinVar 3-Vendor Accuracy and Clinical Safety" width="100%">
</p>

<p align="center">
  <a href="results/acmg_v2_benchmark.json"><img src="https://img.shields.io/badge/ClinVar_Cohort-200_Real_Alleles-03522D?style=flat-square" alt="200 Real ClinVar Alleles"></a>
  <a href="results/acmg_v2_predictions.jsonl"><img src="https://img.shields.io/badge/Blind_LLM_Calls-1%2C200_(3_Vendors)-197A56?style=flat-square" alt="1,200 Blind Calls"></a>
  <a href="data/manifest.sha256.json"><img src="https://img.shields.io/badge/SHA--256-Sealed_Evidence_Packs-03522D?style=flat-square" alt="SHA-256 Sealed"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-197A56?style=flat-square" alt="MIT License"></a>
</p>

# ACMG-Triage v2

**Research and benchmark evaluation use only. Do not use these outputs for clinical diagnosis, genetic counseling, or patient care.**

**ACMG-Triage v2** scales clinical germline variant evaluation from synthetic vignettes to **200 real human ClinVar germline alleles** across 19 Mendelian and hereditary cancer genes (`BRCA1`, `BRCA2`, `TP53`, `PTEN`, `MLH1`, `MSH2`, `APC`, `PALB2`, `ATM`, `LDLR`, `MYBPC3`, `KCNQ1`, `FBN1`, `SCN1A`, `CFTR`, `PAH`, `GJB2`, `SLC26A4`, `MYO7A`) on `GRCh38`, paired with SHA-256-sealed **gnomAD v4.1** population frequencies, **Ensembl VEP** functional/splicing predictors (`REVEL`, `AlphaMissense`, `CADD`, `SpliceAI`), and **Europe PMC Open Access** literature indexed with `EvidPort` sentence spans.

Across **1,200 blinded zero-tool frontier LLM evaluations** (`200 variants × 3 vendors × 2 arms`, with ClinVar labels strictly withheld), pairing LLM literature extraction with `EvidPort` quote verification, `BEV027` allele-scope/polarity checks, and a deterministic 15-rule Tavtigian Bayesian combiner lifts 3-vendor mean binary `P/LP vs B/LB` macro-F1 from **51.4%** to **69.1%** (`+17.7 pp`), raises 5-class accuracy from **34.0%** to **41.0%** (`3-class: 46.2% -> 57.7%`), cuts critical clinical reversals (`Benign/LB <-> Pathogenic/LP` on 160 3-star/4-star alleles) by **84.6%** (**2.7%** to **0.4%**; **0.0%** under `2/3` vendor consensus), halves Brier calibration error (**0.170** to **0.082**), and reduces admitted unverified literature citations from **40.9%** (`55.8%` pooled) to **0.0%**.

[Benchmark Summary JSON](results/acmg_v2_benchmark.json) · [1,200-Call Predictions JSONL](results/acmg_v2_predictions.jsonl) · [Methodology & Limitations](docs/METHODOLOGY.md) · [SHA-256 Manifest](data/manifest.sha256.json)

## Dual-Mode 3-Vendor Leaderboard (200 ClinVar Variants · 1,200 Blind Calls)

| Evaluation Arm & Model | 5-Class Acc | 3-Class Acc | P/LP vs B/LB F1 | P/LP Sens / Spec | Critical Errors (`n=160`) | Unverified Citations | Quarantined | Brier | 5-Bin ECE | Median Latency |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `GPT-6.2-Sol` — Arm A (Naked) | 21.5% (43) | 30.0% (60) | 23.9% | 23.8% / 100.0% | 0.63% (1/160) | 0.0% (0/0) | — | 0.2790 | 27.3% | 6.70 s |
| `GPT-6.2-Sol` — **Arm B (Grounded)** | **41.0% (82)** | **58.0% (116)** | **69.7%** | 42.5% / **100.0%** | **0.00% (0/160)** | **0.0% (0/6)** | 12 | **0.0816** | **9.4%** | 5.55 s |
| `Claude Sonnet 5.5` — Arm A (Naked) | 40.0% (80) | 48.0% (96) | 59.2% | 46.2% / 96.2% | 2.50% (4/160) | 34.6% (9/26) | — | 0.1095 | 3.7% | 5.25 s |
| `Claude Sonnet 5.5` — **Arm B (Grounded)** | **41.0% (82)** | **57.5% (115)** | **68.8%** | 41.2% / **98.8%** | **0.63% (1/160)** | **0.0% (0/6)** | 9 | **0.0827** | 9.4% | 4.21 s |
| `Gemini 4 Neon` — Arm A (Naked) | 40.5% (81) | 60.5% (121) | 71.3% | 58.8% / 95.0% | 5.00% (8/160) | 88.2% (15/17) | — | 0.1207 | 9.6% | 21.52 s |
| `Gemini 4 Neon` — **Arm B (Grounded)** | **41.0% (82)** | 57.5% (115) | 68.8% | 41.2% / **98.8%** | **0.63% (1/160)** | **0.0% (0/7)** | 10 | **0.0827** | **9.4%** | 13.85 s |
| **3-Vendor Mean — Arm A (Naked)** | 34.0% | 46.2% | 51.4% | 42.9% / 97.1% | 2.7% (13/480) | 40.9% (24/43) | — | 0.1697 | 13.5% | 11.16 s |
| **3-Vendor Mean — Arm B (Grounded)** | **41.0%** | **57.7%** | **69.1%** | 41.7% / **99.2%** | **0.4% (2/480)** | **0.0% (0/19)** | **31** | **0.0823** | **9.4%** | **7.87 s** |
| **2/3 Vendor Consensus — Grounded** | **41.0% (82)** | **57.5% (115)** | **69.0%** | 41.2% / **100.0%** | **0.00% (0/160)** | **0.0%** | — | **0.0818** | **9.4%** | 13.85 s |
| Deterministic `Seq + Pop` Only (`$0` CPU) | 42.0% (84) | 58.0% (116) | 69.0% | 41.2% / 100.0% | 0.00% (0/160) | — | — | 0.0809 | 8.4% | < 1 ms |

<p align="center">
  <img src="figures/acmg_v2_calibration_confusion.svg" alt="ACMG-Triage v2 — Architecture, Calibration, and Confusion Matrices" width="100%">
</p>

## Key Empirical Findings

- **Parametric memory trades coverage against dangerous clinical reversals:** Deprived of database pinning, `GPT-6.2-Sol` defaults conservatively to `VUS` on `173/200` variants (`5.0%` B/LB recall, `23.9%` F1), whereas `Gemini 4 Neon` recalls more canonical alleles (`71.3%` F1) at the cost of **8/160 (`5.0%`) critical clinical reversals** (`4` Benign/LB called P/LP, `4` Pathogenic/LP called B/LB) and **88.2% (`15/17`) unverified PubMed citations**.
- **`EvidPort + BEV027` eliminates unverified literature admissions (`0.0%`):** Even when supplied real Open Access PMC passages in Arm B, unguarded LLMs emit **58.8%–66.7% (`31/50` pooled)** invalid claims (sibling-allele crosstalk on gene-context papers, unsupported `PS4`/`BS3` polarity, or altered quotes). `EvidPort + BEV027` quarantines all `31` defective claims while admitting `19/19` source-verified allele-specific extractions.
- **Concrete residual boundary (`CV2-171`, `SCN1A c.2722G>A`):** The lone single-vendor Arm B reversal on Claude and Gemini (`1/160`) arises from a verbatim-verified single-proband sentence in `PMID:39202364` (*"The proband inherited a maternal heterozygous missense variant in SCN1A..."*), where maternal transmission from an unaffected parent (`BS2`/`BS4`) and ClinGen's `>=2` unrelated proband threshold require family-level adjudication; `2/3` vendor consensus resolves it to `VUS` (**0/160 critical errors**).

## Offline Verification & Reproduction

Run offline SHA-256 manifest verification, zero-leakage prompt checks, deterministic rescoring, and SVG hygiene tests from the repository root:

```bash
PYTHONPATH=examples/acmg_triage_v2/src .venv/bin/pytest examples/acmg_triage_v2/tests -q
.venv/bin/python examples/acmg_triage_v2/scripts/run_acmg_v2_eval.py --offline-rescore-only
.venv/bin/python examples/acmg_triage_v2/scripts/build_figures.py
```

 Cohort & evidence bundle SHA-256: `05fbed4d80ed047846aef51e27a39ebf17aaf1d551333305e0d12b92f7644660`. Released under the [MIT License](LICENSE). See [CITATION.cff](CITATION.cff) and [docs/METHODOLOGY.md](docs/METHODOLOGY.md).
