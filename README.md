<h1 align="center">
  <img src="docs/assets/readme/hero-banner.svg" width="100%" alt="BioAI Evidence Validator v0.9.0. Deterministic gate catches 100% of flawed AI bio claims: 198 of 714 first claims had an identifier, name or quotation error, and 0 of 663 admitted claims had one after feedback. 12 of 12 fabricated quotations caught. BioCuration-Bench J = 0.933.">
</h1>

<p align="center">
  <a href="https://pypi.org/project/bioai-evidence-validator/0.9.0/"><img src="https://img.shields.io/badge/PyPI-v0.9.0-197A56?style=flat-square&amp;labelColor=212427" alt="PyPI v0.9.0"></a>
  <a href="https://github.com/NingyuSUN/bioai-evidence-validator/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/NingyuSUN/bioai-evidence-validator/ci.yml?branch=main&amp;label=CI&amp;style=flat-square&amp;labelColor=03522D" alt="CI on main"></a>
  <a href="https://ningyusun.github.io/bioai-evidence-validator/"><img src="https://img.shields.io/badge/docs-leaderboard-03522D?style=flat-square&amp;labelColor=212427" alt="Docs and leaderboard"></a>
  <a href="https://github.com/NingyuSUN/bioai-evidence-validator/blob/v0.9.0/pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-197A56?style=flat-square&amp;labelColor=212427" alt="Python 3.11+"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-03522D?style=flat-square&amp;labelColor=212427" alt="Apache-2.0 license"></a>
</p>

<p align="center">
  <a href="#architecture"><b>Architecture (How It Works)</b></a> ·
  <a href="https://ningyusun.github.io/bioai-evidence-validator/leaderboard_v2/"><b>Leaderboard v2 (300 Papers)</b></a> ·
  <a href="https://ningyusun.github.io/bioai-evidence-validator/hallucination_atlas/"><b>Hallucination Atlas (100 PMC)</b></a> ·
  <a href="examples/acmg_triage_v2/README.md"><b>ACMG Triage v2 (200 ClinVar)</b></a> ·
  <a href="https://ningyusun.github.io/bioai-evidence-validator/"><b>Docs</b></a> ·
  <a href="https://ningyusun.github.io/evidport/"><b>EvidPort Workbench</b></a>
</p>

BioAI Evidence Validator checks AI-generated claims against pinned sources and decides whether each claim can enter a research summary or curated catalog.
Across 40 papers, **198 of 714** claims that six models first extracted had a wrong identifier, name or quotation.
After feedback, **0 of 663 admitted claims** had one of those errors. [Extraction results](examples/civic_extraction/README.md)

## Why BioAI Evidence Validator?

- **Catch a plausible citation to the wrong paper.** A real PMID can resolve even when the quoted sentence belongs elsewhere. The literature grounder checks the paper and the passage; EvidPort rejected all 12 fabricated quotations in its local MCP check. [Quote controls](https://github.com/NingyuSUN/evidport/blob/main/evaluation/mcp-local-20261111.json)
- **Give the model a correction it can use.** A model labeled a pancreatic delta cell with the ID for a brown preadipocyte. Given the Cell Ontology entry for its label, it returned the correct ID on the next attempt. [Single-cell benchmark](examples/singlecell_celltype/README.md)
- **Decide separately for each use.** A gene–disease classification can qualify for a research summary while a catalog still requires its evidence assessment and a curator’s acceptance. [Gene–disease profile](community/profiles/gene-disease-validity/README.md)

<a id="quickstart"></a>

## 30-Second Quickstart

Install the package and try a synthetic claim with a quotation extracted by a model.

```sh
pip install bioai-evidence-validator
curl -fsSLO https://raw.githubusercontent.com/NingyuSUN/bioai-evidence-validator/v0.9.0/examples/literature_claim/llm_only.json
bioevidence validate llm_only.json --profile literature-claim
```

The example returns **`review_required`** (exit 2). The research-summary policy holds records
whose only evidence came from LLM extraction. In Python, inspect the reason for that use.

```python
import json
from pathlib import Path
from bioevidence_validator import validate_record

record = json.loads(Path("llm_only.json").read_text(encoding="utf-8"))
report = validate_record(record, profile="literature-claim")
print(report["use_decisions"][0]["reason_codes"])  # ['BEV008']
```

In a GitHub Actions job, add this step after checkout to apply the same policy to your drafts.

```yaml
- uses: NingyuSUN/bioai-evidence-validator@v0.9.0
  with:
    files: records/**/*.yaml
    format: draft
    profile: literature-claim
    fail-on: review
```

The CLI returns 0 for admission, 1 for rejection, 2 for review and 3 for an input or configuration error.
[Draft format](docs/DRAFTS.md) · [Quickstart notebook](examples/quickstart.ipynb)

<a id="architecture"></a>

## Architecture & How It Works

**LinkML is only Layer 1 (the typed record contract).** What actually stops biomedical LLM hallucinations is a **5-layer deterministic verification pipeline** that separates one-time online source pinning (`bioevidence ground` / `EvidPort`) from 100% offline byte-level recomputation (`$0` local CPU, `0.48 ms/item`):

<p align="center">
  <img src="docs/assets/readme/system-architecture.svg" width="100%" alt="BioAI Evidence Validator 5-layer architecture: online source pinning into a content-addressed SHA-256 SnapshotStore feeds Layer 1 LinkML contract and integrity, Layer 2 six offline source grounders, Layer 3 conservative semantic support, Layer 4 declarative per-use policy with an anti-gaming feedback loop, and Layer 5 a living source_verified and blinded human_gold reference layer.">
</p>

| Layer | Core Modules | What It Computes & Enforces | Rule Codes / Output |
| --- | --- | --- | --- |
| **L1 · Contract & Integrity** | `draft.py`, `engine.py`, `schema/` | Compiles compact YAML drafts or JSON against the LinkML schema rendered to JSON Schema Draft 2020-12. Rejects duplicate IDs, dangling references, unused evidence, nonfinite numbers, or profile mismatches before any downstream check runs. | `SCHEMA`, `RECORD_INTEGRITY` (fail-fast reject) |
| **L2 · Six Offline Grounders** | `grounding.py`, `literature.py`, `evidence_library.py`, `identifiers.py`, `tables.py`, `crosscheck.py` | Re-hashes local `SnapshotStore` bytes (`SourceBytesGrounder`); checks PMID/PMCID/DOI resolution, retraction, and normalized JATS paragraph quotes (`LiteratureGrounder`); verifies `evidence:cv_<sha>#b<n>` blocks & stdio MCP (`EvidPort`); validates OBO ontology roots/labels, HGNC symbols, RefSeq HGVS builds, `Decimal` half-ULP table cells, and ClinVar/VBO cross-checks. | `BEV014`–`BEV019`, `BEV023`–`BEV025` + exact replacement IDs |
| **L3 · Semantic Support Guard** | `semantic.py`, `semantic_support.py` | Goes beyond verbatim substring matching to catch polarity inversion, causal inflation (*associated with* → *causes*), hedging, taxonomic/scope creep (mouse/in-vitro cited as human), and `Decimal` statistical interval drift (`p`, `OR`, `HR`, `RR`, `%`, `fold`), with an optional hybrid `SemanticEvaluator` hook on ambiguous quotes only. | `BEV022`, `BEV027` (conservative abstain → review) |
| **L4 · Per-Use Policy & Anti-Gaming Loop** | `engine.py`, `profiles/*.yaml`, `feedback.py` | Evaluates each `requested_use` independently (`research_summary` vs `curated_catalog` vs `training_data`) against declarative YAML contracts and emits input/schema/profile SHA-256 audit hashes. Routes **fixable grounder errors** back to the LLM with exact corrections while sending **judgment & policy conflicts** straight to humans. | `BEV001`–`BEV013`, `BEV020`–`BEV021`; Exit `0` / `1` / `2` |
| **L5 · Living Reference & Gold Standard** | `reference.py`, `reference_ui.py`, `review.py`, `audit.py` | **Tier 1 (`source_verified`)** auto-promotes only admitted grounded records and auto-revokes on `BEV019` retraction or hash drift. **Tier 2 (`human_gold`)** generates per-profile `RUBRIC.md`, zero-leakage blinded packets, and a standalone offline HTML review app with Krippendorff's α / Cohen's κ and Clopper–Pearson error bounds. | `bioevidence reference <build\|promote\|init-gold\|freeze>` |

### Why the Feedback Loop Cannot Be Gamed (`feedback.py`)

- **Fixable defects go back to the model:** Wrong ontology IDs (`BEV017`/`BEV023`), malformed HGVS (`BEV024`), or unverified quotes go back with the exact field path and replacement term (e.g., *"`pancreatic delta cell` is `CL:0000173`, not `CL:0002335`"*).
- **Judgment & policy findings NEVER go back to the model:** Self-contradicting evidence (`BEV004`), reference conflicts (`BEV025`), semantic warnings (`BEV022`/`BEV027`), and human-review policies (`BEV008`–`BEV013`) route straight to a human—so the LLM is never incentivized to drop or rewrite contradicting evidence.
- **Monotonic evidence retention (`feedback.carry`):** Evidence verified in an earlier round is locked into subsequent revisions for the same claim, preventing a model from silently discarding verified evidence while revising.

### Walkthrough: One LLM Claim Through All 5 Layers

1. **Draft & Pin:** An LLM proposes `ABL1` (`HGNC:76`) predicts imatinib resistance in ALL, citing `PMID:28103578` with a mismatched disease ID (`DOID:9119`, acute myeloid leukemia) and a paraphrased quote. `bioevidence ground` pins the PMC JATS XML once by SHA-256.
2. **Offline Grounding (`L1 → L2`):** Schema passes (`L1`), then `OntologyGrounder` flags `BEV017` (*"acute lymphoblastic leukemia is `DOID:9952`, not `DOID:9119`"*) and `LiteratureGrounder` flags `BEV017` (*"quote not found in JATS text"*).
3. **Guided Revision & Semantic Guard (`L4 feedback → L3`):** `feedback.revise` returns only those two fixable errors; the model corrects `DOID:9952` and supplies a verbatim JATS quote. `L2` verifies both; `L3` confirms polarity, human scope, and stats under `BEV027`.
4. **Per-Use Decision & Promotion (`L4 → L5`):** `research_summary` is **admitted** (`exit 0`) and promoted to Tier 1 `source_verified`, while `curated_catalog` stays `review_required` (`exit 2`, `BEV010`) and enters the blinded Tier 2 `human_gold` review app.

[Full Architecture & Codebase Map](docs/ARCHITECTURE.md) · [Engineering Contract & All 27 Rule Codes](docs/ENGINEERING.md)

## Proven Impact & Integrated Showcases

<p align="center">
  <img src="docs/assets/readme/showcases-impact.svg" width="100%" alt="On 90 sealed BioCuration-Bench items, naked text-only blind frontier LLMs score J = 0.822 to 0.844 with 16.7% to 18.9% hallucination leakage; the $0 local-CPU deterministic trust stack reaches J = 0.933 and 4.8% leakage in 0.48 ms, and the selective 3-vendor hybrid reaches J = 0.956 with 100% specificity. On 28 ACMG/AMP cases, grounded triage reaches 28/28 (100.0%) with 0/6 false P/LP calls versus 21/28 to 27/28 for naked frontier LLMs. Seven ClinGen validity tiers separate research and catalog uses.">
</p>

The first two showcases compare deterministic `$0` local-CPU gates against realistic text-only blind frontier LLMs from OpenAI (`gpt-6.2-sol`), Anthropic (`claude-sonnet-5-5`) and Google (`gemini-4-neon-low`); the ClinVar and VBO benchmarks test pinned public releases.

| Showcase | What to inspect |
| --- | --- |
| [BioCuration-Bench v2 (Real Papers)](https://ningyusun.github.io/bioai-evidence-validator/leaderboard_v2/) | 300 sealed real-paper items (105 PMC XMLs, 1,800 blind long-context calls across 6 LLM arms): naked LLMs spread `J = 0.500–0.907` (1.9% recall on retracted citations); `full_trust_stack + gemini_4_neon_low` reaches **`J = 0.987` (100% recall, 0.0% leakage, `$1.29/1k`)** while short-circuiting 36.3% of LLM calls. [Details](evaluation/biocuration_bench_v2/README.md) |
| [BioCuration-Bench v1 Leaderboard](https://ningyusun.github.io/bioai-evidence-validator/leaderboard/) | Compare 8 baselines on 90 sealed items: naked text-only blind LLMs (`J = 0.822–0.844`, `16.7%–18.9%` leakage at `3.3–10.4 s/item`) vs `$0` local-CPU `full_trust_stack` (`J = 0.933`, `4.8%` leakage in `0.48 ms/item`) and `full_trust_stack_plus_3vendor` hybrid (`J = 0.956`, `100.0%` specificity, `116 ms/item`). [Reproduce](evaluation/biocuration_bench/README.md#reproduce-locally) |
| [Biomedical LLM Hallucination Atlas](https://ningyusun.github.io/bioai-evidence-validator/hallucination_atlas/) | Interactive searchable web atlas auditing **1,800 wild claims** across **100 real Open Access PMC papers** and 3 frontier labs: **9.8% (`177/1,800`)** flagged (`4.4%` causal inflation, `3.3%` scope omission, `1.4%` quote alteration, `1.0%` numeric drift); `$0` `EvidPort + BEV027` catches `100%` of quote defects and `26.6%` of all defects locally. [Details](evaluation/hallucination_atlas/README.md) |
| [ACMG-Triage v2 (200 Real ClinVar Variants)](examples/acmg_triage_v2/README.md) | 200 real GRCh38 ClinVar germline alleles across 19 genes (1,200 blind 3-vendor calls): `EvidPort + BEV027 + Tavtigian` lifts P/LP vs B/LB macro-F1 from **51.4% to 69.1%**, cuts critical clinical reversals by **84.6%** (**2.7% to 0.4%**; **0.0%** at `2/3` consensus), halves Brier (**0.170 to 0.082**), and cuts unverified citations from **40.9% to 0.0%**. |
| [ACMG/AMP Triage](examples/acmg_triage/README.md) | Compare unguarded replay (`22/28`, `6/6` false P/LP) and naked 3-vendor LLMs (`21/28`–`27/28`, boundary drift without deterministic scoring) against `EvidPort + BEV027` grounded triage (**28/28, 100.0%**, **0/6** false P/LP, `Brier = 0.0013`). |
| [ClinGen Gene–Disease Profile](community/profiles/gene-disease-validity/README.md) | Compare the research-summary and human-reviewed catalog decisions for the same assigned classification. |
| [ClinVar germline](examples/clinvar_germline/README.md) | Follow 5,026 variants across pinned ClinVar snapshots and examine how dissenting submissions predict later reclassification. |
| [VBO canine name mapping](examples/vbo_canine/README.md) | Inspect the ontology mappings and controls: zero of 160 injected faults or 48 forged sources admitted. |
| [Project-Agnostic Reference & Gold-Standard Layer](examples/reference_layer/README.md) | Build a living `source_verified` provenance ledger (with `BEV019` retraction auto-revocation), generate blinded human review kits + standalone offline [Blind Review App demo](https://ningyusun.github.io/bioai-evidence-validator/reference_review_demo/), and freeze SHA-256-sealed two-tier releases across Literature/EvidPort, ClinVar, and ClinGen. [User guide](docs/REFERENCE_STANDARD.md) |

To replay the extraction and single-cell scores offline from a checkout with the frozen dependencies installed, run

```sh
uv run --frozen python tools/reproduce.py --only extraction-test celltype-test
```

## Documentation & Scope

Admission means the record met a policy for a particular use. Biological interpretation still requires judgment.
The toolkit and triage examples are for research and education only. Clinical use is outside their scope.

| Guide | What it covers |
| --- | --- |
| [System architecture](docs/ARCHITECTURE.md) | 5-layer pipeline, online vs. offline trust boundary, anti-gaming feedback loop, and full module map. |
| [Profiles](docs/PROFILES.md) | Define the evidence types, scope and human acceptance required for a use. |
| [Semantic support](docs/SEMANTIC_SUPPORT.md) | Interpret BEV027 findings about direction, scope and numerical agreement. |
| [EvidPort evidence library](docs/EVIDENCE_LIBRARY.md) | Check a quote against the original file, extraction version, location and review ledger. |
| [Local MCP validation](docs/EVIDENCE_MCP.md) | Retrieve a passage over stdio and check it against the same library. |
| [Limitations](docs/LIMITATIONS.md) | Read the metric denominators, failed external test and outstanding expert evaluations. |
| [Changelog](CHANGELOG.md) | Find release-specific features and compatibility notes. |

[Contributing](CONTRIBUTING.md) · [Report a security issue](SECURITY.md) · [Cite the project](CITATION.cff)
