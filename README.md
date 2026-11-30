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
  <a href="https://ningyusun.github.io/bioai-evidence-validator/leaderboard/"><b>Live Leaderboard</b></a> ·
  <a href="https://ningyusun.github.io/bioai-evidence-validator/"><b>Documentation</b></a> ·
  <a href="examples/acmg_triage/README.md"><b>ACMG Triage Showcase</b></a> ·
  <a href="https://ningyusun.github.io/evidport/"><b>EvidPort Workbench</b></a>
</p>

BioAI Evidence Validator checks AI-generated claims against pinned sources and decides whether each claim can enter a research summary or curated catalog.
Across 40 papers, **198 of 714** claims that six models first extracted had a wrong identifier, name or quotation.
After feedback, **0 of 663 admitted claims** had one of those errors. [Extraction results](examples/civic_extraction/README.md)

## Why BioAI Evidence Validator?

- **Catch a plausible citation to the wrong paper.** A real PMID can resolve even when the quoted sentence belongs elsewhere.
  The literature grounder checks the paper and the passage. EvidPort rejected all 12 fabricated quotations in its local MCP check.
  [Quote controls](https://github.com/NingyuSUN/evidport/blob/main/evaluation/mcp-local-20261111.json)
- **Give the model a correction it can use.** A model labeled a pancreatic delta cell with the ID for a brown preadipocyte.
  Given the Cell Ontology entry for its label, it returned the correct ID on the next attempt.
  [Single-cell benchmark](examples/singlecell_celltype/README.md)
- **Decide separately for each use.** A gene–disease classification can qualify for a research summary while a catalog
  still requires its evidence assessment and a curator’s acceptance. [Gene–disease profile](community/profiles/gene-disease-validity/README.md)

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
  <img src="docs/assets/readme/showcases-impact.svg" width="100%" alt="On authored cases the full trust stack scored 95.6% defect recall and 97.8% specificity. ACMG triage matched 28 of 28 reference labels. The ClinGen-style profile covers seven validity tiers.">
</p>

The three showcases above run from a source checkout. The first two score authored synthetic cases.
The ClinVar and VBO benchmarks below test the validator against pinned public releases.

| Showcase | What to inspect |
| --- | --- |
| [BioCuration-Bench Leaderboard](https://ningyusun.github.io/bioai-evidence-validator/leaderboard/) | Compare four agents across quote provenance, semantic fidelity and policy. The full stack held 43 of 45 defects. [Reproduce the scores](evaluation/biocuration_bench/README.md#reproduce-locally) |
| [ACMG/AMP Triage](examples/acmg_triage/README.md) | Follow a reversed assay claim from its source to the evidence card. With grounding, false pathogenic or likely pathogenic calls fell from 6/6 to 0/6 on the adversarial vignettes. |
| [ClinGen Gene–Disease Profile](community/profiles/gene-disease-validity/README.md) | Compare the research-summary and human-reviewed catalog decisions for the same assigned classification. |
| [ClinVar germline](examples/clinvar_germline/README.md) | Follow 5,026 variants across the 2023 and 2026 releases and examine the effect of dissenting submissions. |
| [VBO canine name mapping](examples/vbo_canine/README.md) | Inspect the ontology mappings and the controls. The validator admitted none of 160 injected faults or 48 forged sources. |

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
