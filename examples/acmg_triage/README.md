# ACMG/AMP Evidence-Grounded Clinical Variant Triage

An evidence-grounded ACMG/AMP clinical variant triage engine for germline sequence variants.

**Research and educational use only. Do not use these classifications for clinical diagnosis, treatment, or patient management.**

A real quotation can support the opposite conclusion from the one a model proposes. In the bundled SLC26A4 example, the source reports **increased** anion transport. The proposed PS3 claim says **decreased**. EvidPort locates the exact sentence, BEV returns `BEV027 / contradicted / opposite_direction`, and the engine excludes PS3. The variant stays at **+2 points, VUS**. Accepting the proposed assay would move it to **+6, Likely Pathogenic**.

## Run the example

Run from the validator repository root. The evidence adapters use this checkout's `RecordValidator(semantic_support=True)` and EvidPort's span-aware `compute_quote_hazards`. To provision a fresh environment, substitute the path to a local EvidPort checkout at revision `cbeaddb813cdfc55723c31fdf3f25629d3e84827` for `../evidport`.

```sh
uv sync --frozen --inexact --extra dev --python 3.12
uv pip install --python .venv/bin/python ../evidport 'httpx>=0.27,<1' 'click>=8.1,<9' 'rich>=13' 'pydantic>=2.8,<3'
```

With the dependencies installed, export the evidence card and replay all 28 cases offline.

```sh
export PYTHONPATH=examples/acmg_triage/src
mkdir -p artifacts/acmg_triage
.venv/bin/python -m acmg_triage.cli evaluate examples/acmg_triage/examples/flipped-assay.yaml \
    --output artifacts/acmg_triage/flipped.evidence.json --markdown artifacts/acmg_triage/flipped.evidence.md
.venv/bin/python -m acmg_triage.cli benchmark --output artifacts/acmg_triage/benchmark.json
```

`evaluate` accepts YAML or JSON. Its default outputs are `<case>.evidence.json` and `<case>.evidence.md` beside the input. The terminal shows both classifications, individual point contributions, and the quarantine count. The Markdown card includes the passage and submitted quote together. The JSON includes the BEV input record, actual findings, source and profile hashes, semantic judgments, study eligibility, and all submitted case annotations.

## Architecture

```mermaid
flowchart LR
    A[Typed case and disease policy] --> R[Population and sequence rules]
    A --> C[Proposed literature claims]
    S[Independent passage catalog] --> H[EvidPort quote location and hazards]
    C --> H
    H --> V[BEV record validator and semantic support]
    V --> E[Allele binding and study eligibility]
    V -->|Rejected or review| Q[Quarantined claims]
    E -->|Ineligible study| Q
    E --> D[Independent counted criteria]
    R --> D
    D --> T[Richards combining rules]
    D --> B[Bayesian points and posterior]
    Q --> O[JSON audit and Markdown evidence card]
    T --> O
    B --> O
```

The case supplies candidate claims. A separately supplied catalog carries the source text, versioned locator, allele, disease, study design and independence group. The default catalog contains synthetic examples. Use `--sources trusted-passages.yaml` for a separately curated collection. SHA-256 pins cover the exact UTF-8 passage. Publication identity, assay validation, pedigree interpretation and transcript annotations depend on the curator. EvidPort checks transcription hazards. BEV checks a single scoped proposition against source-verified text. A supported proposition still has to qualify for its proposed ACMG code. [Case example](examples/flipped-assay.yaml) · [Passage catalog](src/acmg_triage/data/passages.yaml) · [Rules and evidence contract](docs/ACMG_RULES.md)

## Offline benchmark

The **ClinVar-inspired Hearing-Loss & Cardiomyopathy Evaluation Benchmark** contains 28 authored vignettes across GJB2, SLC26A4, MYO7A, MYH7, MYBPC3, and BRCA1. BRCA1 supplies a hereditary cancer comparison group. All patient observations, genomic/HGVS pairings, frequencies, study excerpts, and reference labels are synthetic. Some protein or coding changes resemble canonical alleles. The benchmark assigns no clinical significance to those real alleles. [Review the cases and reference labels](src/acmg_triage/data/benchmark.yaml)

| Bayesian classification metric | Unguarded LLM-assisted replay | EvidPort + BEV triage |
|---|---:|---:|
| Five-class accuracy | 22/28 (78.6%) | 28/28 (100%) |
| False P/LP calls on adversarial cases | 6/6 (100%) | 0/6 (0%) |
| Invalid claims quarantined | 0/7 (0%) | 7/7 (100%) |
| Brier score, 14 resolved synthetic labels | 0.0655 | 0.0013 |
| Expected calibration error, five equal-width bins | 0.0652 | 0.0218 |

Both arms receive identical case inputs, deterministic rules, independence groups and signed-point policy. The unguarded baseline replays fixed model-like claims at their proposed weights. No LLM service runs. Six cases carry seven invalid claims, including fabricated sentences, reversals of an authentic assay quote, a stale source pin, and an inadequately validated assay. The grounded arm admitted all nine eligible claims. “False P/LP” counts an upgrade to Pathogenic or Likely Pathogenic against a VUS, Likely Benign or Benign reference label in this challenge set.

Brier score measures the mean squared error of the posterior. The calibration calculation uses P/LP as 1 and B/LB as 0 and excludes VUS. The JSON provides per-case predictions, denominators and populated reliability bins. These results measure replay of authored scenarios. Clinical accuracy and prospective probability calibration require independent labeled data.

## Public data clients

The optional HTTPX connector layer provides Ensembl VEP HGVS annotation, ClinVar Variation ID summaries, gnomAD v4 ancestry counts on GRCh38, and Europe PMC search. Callers own the HTTP client, timeouts and transport. Both synchronous and asynchronous clients use the same request definitions. A `fixture_transport` matches the full method, URL and body, including GraphQL variables. An unregistered request raises an error. Evaluation and benchmarking read local inputs only. API payloads require curation before use as criteria. [Connectors](src/acmg_triage/connectors.py) · [Offline usage examples](tests/test_connectors.py)

## Classification scope

The engine implements 15 criterion codes at selected strengths. It reports the Richards 2015 combinations and a Tavtigian-derived point calculation side by side. **The project assigns Benign at −6 points as specified. Tavtigian et al. place that boundary at −7.** The prior is 0.10 and each point multiplies prior odds by 2.08. The posterior belongs to this evidence model. Interpreting an individual case requires disease-specific thresholds, review of conflicts and an appropriate gene–disease mechanism. [Rule specifications](docs/ACMG_RULES.md) · [Tavtigian et al., 2020](https://pmc.ncbi.nlm.nih.gov/articles/PMC8011844/)

```sh
PYTHONPATH=examples/acmg_triage/src .venv/bin/pytest examples/acmg_triage/tests -q
```

The software is distributed under the MIT license. [License](LICENSE) · [Citation metadata](CITATION.cff)
