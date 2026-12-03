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

## How Verification Works

<p align="center">
  <img src="docs/assets/readme/grounding-architecture.svg" width="100%" alt="A LinkML record connects to six grounders. The selected use policy admits it, routes it to review or returns a fixable error to the proposer.">
</p>

1. **Describe the claim.** A LinkML record names the subject, predicate, object and scope.
   Each evidence item identifies a source and a location that a reviewer can inspect.
2. **Check the source.** Choose the grounders for the data at hand. They check paper identity and quotes,
   ontology terms, genes and variants, table rows, reference resources and experimental ontology definitions.
3. **Apply the policy.** A YAML profile defines the evidence and review each use requires.
   Opt in with `--semantic-support` to route a verified quote with uncertain or conflicting meaning to review under BEV027.
4. **Return a reason.** Each decision carries rule codes and the report records input, schema and profile hashes.
   `feedback.revise` sends fixable findings back to the proposer and carries verified evidence into the revision.

[Rule codes and feedback contract](docs/ENGINEERING.md)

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
| [Profiles](docs/PROFILES.md) | Define the evidence types, scope and human acceptance required for a use. |
| [Semantic support](docs/SEMANTIC_SUPPORT.md) | Interpret BEV027 findings about direction, scope and numerical agreement. |
| [EvidPort evidence library](docs/EVIDENCE_LIBRARY.md) | Check a quote against the original file, extraction version, location and review ledger. |
| [Local MCP validation](docs/EVIDENCE_MCP.md) | Retrieve a passage over stdio and check it against the same library. |
| [Limitations](docs/LIMITATIONS.md) | Read the metric denominators, failed external test and outstanding expert evaluations. |
| [Changelog](CHANGELOG.md) | Find release-specific features and compatibility notes. |

[Contributing](CONTRIBUTING.md) · [Report a security issue](SECURITY.md) · [Cite the project](CITATION.cff)
