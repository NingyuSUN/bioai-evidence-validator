<h1 align="center">BioAI Evidence Validator</h1>

<p align="center">
  <b>A validation layer for AI-assisted biological curation.</b><br>
  Let models do the routine work, and send experts only the records that need them.
</p>

<p align="center">
  <a href="https://github.com/NingyuSUN/bioai-evidence-validator/actions/workflows/ci.yml"><img src="https://github.com/NingyuSUN/bioai-evidence-validator/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/bioai-evidence-validator/"><img src="https://img.shields.io/pypi/v/bioai-evidence-validator" alt="PyPI"></a>
  <a href="https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/pyproject.toml"><img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python 3.11+"></a>
  <a href="https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache-2.0"></a>
  <a href="https://colab.research.google.com/github/NingyuSUN/bioai-evidence-validator/blob/main/examples/quickstart.ipynb"><img src="https://colab.research.google.com/assets/colab-badge.svg" alt="Open in Colab"></a>
  <a href="https://ningyusun.github.io/bioai-evidence-validator/"><img src="https://img.shields.io/badge/docs-site-blue" alt="Docs"></a>
</p>

<p align="center">
  <a href="#quickstart">Quickstart</a> ·
  <a href="#results-at-a-glance">Results</a> ·
  <a href="#offline-showcases">Offline showcases</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#real-data-cases">Cases</a> ·
  <a href="#works-with-evidport">EvidPort</a> ·
  <a href="https://ningyusun.github.io/bioai-evidence-validator/">Docs</a> ·
  <a href="#limits">Limits</a>
</p>

---

LLMs and agents now extract claims from papers, cite the literature and annotate single-cell clusters.
Their output looks right, and it often is not. Some typical errors:
- a Cell Ontology ID that names a different cell type;
- a real PMID that belongs to an unrelated paper;
- a quote that appears nowhere in the paper.

Bioevidence checks every AI-produced record against pinned sources and reference releases, and decides,
for each intended use, whether it is **admitted**, needs **review**, or is **rejected**. Errors the model
can fix go back to it with the exact correction; findings that need judgment go to a person. The
real-data experiments include six models from Anthropic, OpenAI and Google.

![AI validation results: in single-cell annotation of held-out clusters, the feedback loop raises answers compatible with the authors' term from 176 to 205 of 276 while sending 21 to a person; across four experiments, models alone produced invalid identifiers or citations in 10–76% of answers, and bioevidence admitted none](https://raw.githubusercontent.com/NingyuSUN/bioai-evidence-validator/main/docs/assets/ai_validation_results.svg)

**Review the project:** [methods, measured results, contributions and reproducibility](docs/PROJECT_EVIDENCE.md).
This project compares model-only output, a validation gate and a feedback loop,
including a failed external test. Independent human evaluation remains open.

## Offline showcases

| Showcase | Result on authored synthetic cases |
|---|---|
| [BioCuration-Bench](evaluation/biocuration_bench/README.md) tests quote provenance, semantic support and curation policy on 90 SHA-256-sealed items. | `full_trust_stack` held 43 of 45 defects and admitted 44 of 45 clean controls. Across the three tracks, Youden’s J was **0.933**, recall **95.6%**, specificity **97.8%** and hallucination leakage **4.8%**, compared with **100%** leakage for `naive_accept`. [Static leaderboard](https://ningyusun.github.io/bioai-evidence-validator/leaderboard/) |
| [ACMG/AMP Evidence-Grounded Clinical Variant Triage](examples/acmg_triage/README.md) applies 15 rules, reports Richards classifications and Tavtigian-derived Bayesian points, and exports a clinician-readable evidence card. | Across 28 vignettes, five-class agreement with the authored labels rose from **22/28 to 28/28**. EvidPort quote checks, BEV027 semantic review and study eligibility checks quarantined seven invalid claims. False pathogenic or likely pathogenic calls fell from **6/6 to 0/6** on the adversarial cases. |

Both run from this checkout. The triage benchmark measures replay of synthetic cases for research and education.

## Quickstart

```bash
pip install bioai-evidence-validator
bioevidence validate examples/literature_claim/llm_only.json --profile literature-claim   # exit 2: review required
```

From version 0.8.0 the package also includes the literature, ontology, gene, variant, table and
reference grounders, and the feedback loop. For example, to check a cell-type annotation against a pinned
Cell Ontology release and the HGNC gene set:

```bash
bioevidence validate record.json --ontology cl.obo --term-root cell_type=CL:0000000 --genes hgnc_complete_set.txt
```

Wrap a model in the feedback loop:

```python
from pathlib import Path

from bioevidence_validator.engine import RecordValidator
from bioevidence_validator.feedback import revise
from bioevidence_validator.identifiers import GeneGrounder, Genes, Ontology, OntologyGrounder

validator = RecordValidator(profile="general", grounders=[
    OntologyGrounder([Ontology.from_obo(Path("cl.obo").read_bytes())], roots={"cell_type": ["CL:0000000"]}),
    GeneGrounder(Genes.from_hgnc(Path("hgnc_complete_set.txt").read_bytes())),
])

def propose(feedback: list[str]) -> dict | None:
    """Ask your model for a record; on later rounds, include the feedback in the prompt."""
    ...

attempts = revise(propose, validator, rounds=3)
print(attempts[-1].report["overall_status"])   # admitted, review_required or rejected
```

Exit codes: **0** admitted, **1** rejected, **2** review required, **3** input or configuration error.

To check records in a pull request, use the GitHub Action:

```yaml
- uses: NingyuSUN/bioai-evidence-validator@v0.9.0
  with:
    files: records/**/*.yaml
    format: draft
    profile: literature-claim
    fail-on: review
```

More: [draft format](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/docs/DRAFTS.md) (state each fact once, build the full record) ·
[create a profile](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/docs/PROFILES.md) ·
[engineering contract and rule codes](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/docs/ENGINEERING.md) ·
[documentation site](https://ningyusun.github.io/bioai-evidence-validator/).

## Results at a glance

| Experiment | The model alone | With bioevidence |
|---|---|---|
| **Single-cell cell-type annotation**: 6 models × 46 held-out clusters, protocol frozen before the run | 62 of 276 answers (22%) carry a Cell Ontology ID that does not match its label, e.g. "Paneth cell" filed under the ID of a pigment cell | No such answer admitted. In the feedback loop, answers compatible with the authors' term rise from **176 to 205**, wrong or invalid fall from 36% of answers to 20% of those admitted, and 8% go to a person |
| **Claim extraction from full papers**: 6 models × 40 openly licensed papers, no claim given in advance, protocol frozen before the run | 198 of 714 extracted claims (28%) carry a wrong identifier, name or quote: from 3% for Claude Opus 5.5 to 48% for Claude Haiku 4.5 | None admitted. With feedback, **663** claims are admitted instead of 489, covering 77 of the 87 items CIViC curated from these papers |
| **Literature claims without a source**: 6 models × 18 CIViC claims | 38 of 50 answers cite an invalid paper or quote; 28 of 66 citations are real PMIDs of unrelated papers | 3 answers admitted, all with verified citations and the right decision |
| **Literature agent with PubMed tools**: 108 episodes | 8 of 77 first answers misquote their papers | 0 of 73 admitted answers carry an invalid citation; feedback rescues answers a plain gate would lose |
| **ClinVar germline classifications**: 5,026 variants, 2023 → 2026 | Schema-only checks admit 160 of 160 injected faults | 0 of 160 admitted; variants held back for a dissenting submission were 4–5× more likely to be reclassified three years later |

What it cannot do, also measured:
- **Semantic errors with valid identifiers and real evidence still get through.** Examples are a memory T
  cell called naive, or an ILC3 called a Th17 cell: 20% of admitted single-cell annotations disagree with
  the authors' term, part of it label noise.
- **One check failed external validation.** A check built from Cell Ontology marker definitions, with
  thresholds set on development data, flagged errors no better than chance on six new studies. Fed back to
  the models, it turned 15 correct answers into wrong ones. The check is kept as experimental, and the
  cause (protein definitions that do not hold for transcripts) is documented.

Full protocols and numbers: [LLM benchmark](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/evaluation/llm_benchmark/README.md) ·
[single-cell case](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/examples/singlecell_celltype/README.md) ·
[extraction case](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/examples/civic_extraction/README.md) ·
[ClinVar case](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/examples/clinvar_germline/README.md).

## How it works

```mermaid
flowchart LR
    A["AI output<br/>(LLM or agent)"] --> R["Evidence record<br/>claim + sources + evidence"]
    R --> P["Profile rules<br/>per intended use"]
    R --> G["Grounders<br/>check against pinned sources"]
    P --> D{"Decision<br/>per use"}
    G --> D
    D -->|admitted| K["Knowledge base /<br/>training set"]
    D -->|fixable error| F["Feedback to the model<br/>with the exact correction"]
    F --> A
    D -->|needs judgment| H["Expert review"]
    D --> L["Audit report<br/>findings, versions, hashes"]
```

- **Records:** a claim (subject, predicate, object, scope) with the sources it rests on and typed evidence
  items. They are validated against a LinkML schema.
- **Profiles:** each profile states, per use, which evidence a claim needs before it is admitted. For
  example, LLM-extracted evidence may be enough for a research summary, while a knowledge base requires a
  human's acceptance. Profiles are YAML, so a new domain needs no engine changes.
- **Grounders:** they recompute what a record only asserts from pinned, content-addressed snapshots:

  | Grounder | Checks |
  |---|---|
  | Literature | PMID/DOI resolution, retraction, title, and every quote against open full text or the abstract |
  | Ontology | the term exists, is current, matches its label and is of the right kind (e.g. a cell type) |
  | Genes / variants | HGNC approved symbols, previous symbols and aliases; HGVS form, RefSeq version, genome build |
  | Tables | a cited data row exists with the values claimed (e.g. a marker gene of this cluster) |
  | Reference resources | a curated reference contradicts the claim (review only) |
  | Ontology definitions | measurements contradict a marker the claimed term is defined by (experimental) |

- **Feedback loop:** `feedback.revise` wraps any model or agent.
  - Fixable findings go back as precise reasons.
  - Conflicts and policy decisions go to a person unchanged.
  - Verified evidence cannot be withdrawn in a revision, so an agent cannot drop the evidence against
    its own answer.
- **Audit:** every report records the input, schema and profile hashes and versions. The
  [engineering contract](docs/ENGINEERING.md) lists each rule code and its severity, including BEV027 for semantic review.

## End to end: LLM → tool calling → structured output → evaluation → failure handling

The [agent benchmark](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/evaluation/llm_benchmark/agent_loop.py)
runs the whole chain with every model:
- the harness, not the model's CLI, executes the tools, so each step is logged;
- each model reply must match a JSON Schema;
- each submission is validated by bioevidence before anything is admitted.

```mermaid
sequenceDiagram
    participant H as Harness
    participant M as Model (Claude / GPT / Gemini CLI)
    participant T as Tools (PubMed, pinned papers)
    participant B as bioevidence
    H->>M: claim + tool list + JSON Schema for the reply
    M-->>H: {"action": "search", "query": ...}
    H->>T: esearch + efetch (cached, rate-limited)
    T-->>H: up to 8 hits: PMID, title, abstract snippet
    M-->>H: {"action": "read", "pmid": ...}
    H->>T: resolve, pin full text or abstract by SHA-256
    M-->>H: {"action": "submit", "decision": ..., "citations": [{pmid, title, quote, stance}]}
    H->>B: record built from the submission, validated with grounders
    alt admitted
        B-->>H: admitted, report with hashes
    else fixable finding
        B-->>H: reasons (e.g. "citation 1: The quote does not appear in the cited paper.")
        H->>M: the same task, with the reasons
    else needs judgment
        B-->>H: to a person (conflicting evidence, policy)
    end
```

A real run from the committed results: Claude Haiku 4.5, asked whether VHL mutation predicts response to anti-VEGF
antibodies in renal cell carcinoma.

| Step | Model output (schema-validated JSON) | Harness and bioevidence |
|---|---|---|
| 1 | `search`: "VHL mutation renal cell carcinoma anti-VEGF response" | PubMed returns up to 8 hits with titles and abstract snippets |
| 2 | `read`: PMID 28103578 | The paper is resolved and pinned by SHA-256; its text is returned |
| 3 | `submit`: decision `does_not_support`, one citation with a 67-word quote | **Rejected.** BEV017: the quote does not appear in the cited paper. BEV020: no verified quote, as the profile requires. The reasons go back to the model |
| 4 | `submit`: the same decision with three shorter quotes from the same paper | All three are found in the pinned text, so the record is **admitted**. Its decision matches CIViC's |

The same loop corrects identifiers in single-cell annotation. Claude Haiku 4.5 labeled a pancreatic cluster
"pancreatic delta cell" but gave the ID `CL:0002335`, which is a brown preadipocyte. The feedback it received:

> object label: The label 'pancreatic delta cell' is not the name of CL:0002335 ('brown preadipocyte').
> 'pancreatic delta cell' is the name of CL:0000173 (pancreatic D cell).

Its second answer, `CL:0000173`, was admitted and is exactly the authors' annotation.

Across all 276 held-out annotations, stage by stage:

![Funnel for the single-cell held-out clusters: of 276 first answers, 198 pass every check, 63 have a wrong identifier or marker and are sent back, 15 contradict themselves and go to a person; after feedback 255 are admitted and 21 go to a person; of the admitted, 205 agree with the authors' term and 50 disagree; the expert audit of admitted records is not yet run](https://raw.githubusercontent.com/NingyuSUN/bioai-evidence-validator/main/docs/assets/ai_validation_funnel.svg)

The same chain on claims that six models extracted on their own from 40 full papers ([case](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/examples/civic_extraction/README.md)):

![Funnel for claims extracted from 40 papers by six models: of 714 first versions, 489 pass every check, 205 go back with the reason and 20 go to a person; after feedback 663 are admitted, none with an identifier or quote error; an independent model review accepts 628 and sends 35 to a person, and 437 of the accepted match a CIViC item; expert review is not yet run](https://raw.githubusercontent.com/NingyuSUN/bioai-evidence-validator/main/docs/assets/ai_extraction_funnel.svg)

### Failure handling

Each of these is in the code and was exercised in the runs.

<details>
<summary><b>Twelve failure modes, how each is detected and what happens next</b></summary>

| Failure | Detected by | Handling |
|---|---|---|
| Malformed reply, or one that violates the schema | JSON Schema enforced by the CLI, then `check_step` / `check_answer` | One retry; then the step is logged as failed and the episode continues |
| The CLI uses its own tools (web, shell) | Tools are disabled where the CLI allows; otherwise tool events in its output stream | The answer is discarded and the call retried; the prompt also forbids tools |
| CLI error, timeout, no structured output | Subprocess timeout and output parsers | Logged per step and kept in the results (4 of 601 steps in the agent pilot) |
| PubMed rate limits, server errors | `Library.fetch` | Exponential backoff on 429 and 5xx, a response cache, a 100 MB download cap |
| Wrong paper, retracted paper, quote not in the paper | `LiteratureGrounder` (BEV016, BEV017, BEV019) | The reason goes back to the model; at most three submissions |
| ID of another term, obsolete term, gene alias | `OntologyGrounder`, `GeneGrounder` (BEV017, BEV023, BEV024) | The reason goes back, naming the correct identifier |
| The model's own evidence contradicts its answer | BEV004 | Sent to a person; not fed back, so the model is never asked to hide it. Flagged answers were wrong 82% of the time vs 33% ([routing evidence](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/evaluation/llm_benchmark/results/risk-signals/summary.md)) |
| A revision drops evidence that was verified | `feedback.carry` | The verified evidence is carried into the revision |
| Still not admitted after the last round | `feedback.revise` | Sent to a person |
| A model's account runs out of quota | The CLI's reply ("You've hit your session limit") | That model is stopped and its episodes are left for a later run, never recorded as failures; all Claude models share one call slot |
| Admitted but wrong | A seeded random audit (`bioevidence review audit-sample`, `audit-score`) | Each route's error rate with an exact upper bound; a [dry run](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/evaluation/llm_benchmark/results/celltype-audit/summary.md) shows the held-out route misses a 5% target |
| A long batch is interrupted | One file per episode | A rerun skips finished episodes (used when a 486-episode run hit a time limit) |

</details>

## Works with EvidPort

[EvidPort](https://github.com/NingyuSUN/evidport) is the companion evidence library: it keeps the
original PDFs, pinned extraction versions, page locations and the review ledger. With
`--evidence-library` the validator checks a quotation against that store itself: the original file
hash, the exact version and block, the quotation, and how it was admitted.

```sh
bioevidence validate record.json --profile literature-claim --evidence-library evidence
bioevidence validate record.json --profile literature-claim --evidence-library evidence --accept-independent-reading
```

| Quotation in the library | Default | With `--accept-independent-reading` |
|---|---|---|
| Recorded human original-page review | admitted | admitted |
| Text layer and an independent OCR reading of the page agree | review required | admitted, reported as `independent_reading` |
| Matches the text but nothing else | review required | review required |
| Not in the cited block, or a recorded rejection or revocation | not admitted | not admitted |

The second route is recomputed from the read-only library and is never labelled human review. It
settles transcription only; neither route establishes scientific support for a claim.

The optional MCP consumer retrieves a quotation from a local EvidPort server over stdio and checks
it again against the same library, so a server's claim is never taken on trust. DOI waiting lists,
free acquisition and manual PDF imports remain EvidPort operations. No full text means no quotation
to validate.

```sh
python -m pip install -e '.[mcp]'
python -m bioevidence_validator.evidence_mcp --server-config local-mcp.json --evidence-library evidence --record record.json --profile literature-claim --output validation-report.json
```

Guides: [evidence library integration](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/docs/EVIDENCE_LIBRARY.md) ·
[local MCP validation](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/docs/EVIDENCE_MCP.md). They use portable project-relative examples and
keep actual machine configuration out of Git.

## Real-data cases

| Case | Data | What it shows |
|---|---|---|
| [Single-cell cell-type annotation](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/examples/singlecell_celltype/README.md) | 12 CELLxGENE datasets (151 clusters), Cell Ontology, HGNC, HuBMAP ASCT+B | Identifier hallucination caught for every model; a feedback loop that improves annotations; a pre-registered external test of a new check that failed |
| [LLM literature benchmark](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/evaluation/llm_benchmark/README.md) | CIViC claims, PMC open-access papers, six models | Invented citations blocked; an agent loop with stances and a "conflicting" outcome; semantic checks |
| [CIViC literature grounding](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/examples/civic_literature/README.md) | CC BY / CC0 full texts and retracted papers, pinned from PMC | Quotes, titles and retractions verified against pinned bytes |
| [ClinVar germline, three years later](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/examples/clinvar_germline/README.md) | 5,026 variants from the 2023-09 release, followed to 2026-09 | The profile reproduces NCBI's review status in 98–99% of decisions; held-back variants were less stable; a closed trust boundary |
| [VBO canine name mapping](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/examples/vbo_canine/README.md) | A pinned public ontology release | 0 of 160 controlled faults and 0 of 48 forged sources admitted |

![ClinVar benchmark: share of 2023 pathogenic classifications reclassified or conflicting by 2026, with and without a dissenting submission, and false admissions under controlled faults and the trust boundary](https://raw.githubusercontent.com/NingyuSUN/bioai-evidence-validator/main/docs/assets/clinvar_germline_benchmark.svg)

## Reproduce every number

The [BioCuration-Bench instructions](evaluation/biocuration_bench/README.md#reproduce-locally)
rebuild its leaderboard. The [ACMG/AMP example](examples/acmg_triage/README.md#run-the-example)
replays the triage benchmark and exports a case report.

```bash
uv run --frozen --with matplotlib==3.11.2 python tools/reproduce.py
```

This command regenerates the real-data benchmark tables, summaries and figures offline in about three minutes,
and compares each with the repository byte for byte (text files with line endings normalised). It runs 22 steps,
also run in CI on every change:
- the three real-data cases;
- twelve LLM-benchmark result sets;
- the routing evidence and the audit dry run;
- the task files and the error taxonomy;
- the figures.

Model calls, agent runs and downloads are not repeated. What they produced is committed and pinned by
SHA-256: model answers, agent episodes, the verification of cited papers, and source snapshots. `--write` updates the
committed files and `--list` shows the steps.

## What this project demonstrates

- **Rigorous evaluation of LLMs and agents.**
  - Six models from three vendors, called through their CLIs with structured output, plus a tool-using
    agent with PubMed access.
  - Protocols are designed on pilot data and committed to git before the held-out and external splits are
    run.
  - Scoring is ontology-aware, with Wilson intervals.
  - Negative results are reported, including the run where a new check made things worse.
- **Biological data engineering.**
  - Single-cell marker statistics computed from raw counts (CELLxGENE).
  - The Cell Ontology, including its disjointness axioms and logical definitions, HGNC, NCBI assemblies,
    ClinVar submissions, CIViC evidence and PMC JATS full text.
  - All sources are pinned by SHA-256, with licences and attribution.
- **Production-quality software.**
  - A typed Python package on PyPI, with CLI exit codes for pipelines and a GitHub Action for CI.
  - Test coverage around 98%, with CI on Linux and Windows for Python 3.11–3.14.
  - A documentation site, and byte-for-byte replay of every committed benchmark table.
- **Designing for trust, not only accuracy.**
  - Decisions are made per intended use, with a measured trust boundary (controlled faults and forged
    sources).
  - Only facts are fed back to a model; anything that needs judgment goes to a person.

## Limits

- **Admission is not truth.** It means the record meets the selected profile: its evidence exists in the
  pinned sources and satisfies the use's rules. It does not mean the biological claim is true.
- **The references are curators' and authors' labels, not independent expert labels.** A blinded
  [expert-review kit](https://github.com/NingyuSUN/bioai-evidence-validator/tree/main/evaluation/clinvar_review)
  is ready (#23).
- **Sample sizes are small.** The literature benchmarks are pilot-scale (18 claims). Each single-cell split
  was run once.
- **Not for clinical use.**

What is and is not established, in the structure of FDA's draft AI credibility framework (question of interest,
context of use, model risk, credibility evidence, adequacy): the
[validation dossier](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/docs/VALIDATION_DOSSIER.md).

## Roadmap

Tracked in the [AI validation roadmap](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/docs/AI_VALIDATION_ROADMAP.md) (#26):
- expert review of the benchmark cases (#23), including the 60-claim sample from the extraction experiment (#21);
- scoring the six models' reviews of the 190 ClinVar cases against those expert labels. The models have reviewed
  them, and they often disagree with each other (#22);
- an expert audit of admitted records with `bioevidence review audit-sample` and `audit-score`, which bound
  the error rate of what still gets through. The tool and a dry run are done (#24); the audit needs experts.
- the [validation dossier](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/docs/VALIDATION_DOSSIER.md),
  structured after FDA's draft AI credibility framework, states what is established and what is not (#25).

## Contributing and citing

Bug reports, domain profiles and new benchmarks are welcome. See
[CONTRIBUTING.md](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/CONTRIBUTING.md) and
issues labelled [`good first issue`](https://github.com/NingyuSUN/bioai-evidence-validator/labels/good%20first%20issue);
report security problems as described in [SECURITY.md](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/SECURITY.md).
To cite this toolkit, use [`CITATION.cff`](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/CITATION.cff)
(GitHub's "Cite this repository" button).

Author: Ningyu Sun ([@NingyuSUN](https://github.com/NingyuSUN)) ·
[Changelog](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/CHANGELOG.md) ·
[Standards alignment](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/docs/STANDARDS.md) ·
[Error taxonomy](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/docs/ERROR_TAXONOMY.md) ·
[Design case study](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/docs/CASE_STUDY.md) ·
[Apache-2.0](https://github.com/NingyuSUN/bioai-evidence-validator/blob/main/LICENSE)
