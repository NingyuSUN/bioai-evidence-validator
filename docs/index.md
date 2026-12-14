# BioAI Evidence Validator

**A validation layer for AI-assisted biological curation: let models do the routine work, and send
experts only the records that need them.**

LLMs and agents now extract claims from papers, cite the literature and annotate single-cell clusters.
Their output looks right, and it often is not. Some typical errors:
- a Cell Ontology ID that names a different cell type;
- a real PMID that belongs to an unrelated paper;
- a quote that appears nowhere in the paper.

Bioevidence checks every AI-produced record against pinned sources and reference releases, and decides,
for each intended use, whether it is **admitted**, needs **review**, or is **rejected**. Errors the model
can fix go back to it with the exact correction; findings that need judgment go to a person. The
real-data experiments include six models from Anthropic, OpenAI and Google.

![AI validation results: in single-cell annotation of held-out clusters, the feedback loop raises answers compatible with the authors' term from 176 to 205 of 276 while sending 21 to a person; across four experiments, models alone produced invalid identifiers or citations in 10–76% of answers, and bioevidence admitted none](assets/ai_validation_results.svg)

```bash
pip install bioai-evidence-validator
```

From version 0.8.0 the package includes the grounders and the feedback loop described below.
Try it without installing anything:
[quickstart notebook on Colab](https://colab.research.google.com/github/NingyuSUN/bioai-evidence-validator/blob/main/examples/quickstart.ipynb).

## Architecture: How It Works

**LinkML is only Layer 1 (the typed record contract).** BioAI Evidence Validator runs a **5-layer deterministic verification pipeline** that separates one-time online source pinning (`bioevidence ground` / `EvidPort`) from 100% offline byte-level recomputation (`$0` local CPU, `0.48 ms/item`):

![BioAI Evidence Validator 5-Layer System Architecture](assets/readme/system-architecture.svg)

1. **L1 · Contract & Integrity (`draft.py`, `engine.py`):** Compiles YAML drafts or JSON records against LinkML → JSON Schema Draft 2020-12 and fast-fails on broken references, duplicate IDs, or profile mismatches.
2. **L2 · Offline Source & Precedent Grounders (`grounding.py`, `literature.py`, `evidence_library.py`, `identifiers.py`, `tables.py`, `crosscheck.py`, `reference.py`):** Re-hashes content-addressed `SnapshotStore` bytes (`BEV014`) and recomputes PMID/DOI resolution, retractions (`BEV019`), verbatim JATS/EvidPort quotes, OBO ontology roots/labels (`BEV016`/`017`/`023`/`024`), HGNC genes, RefSeq HGVS builds, `Decimal` half-ULP tables, ClinVar/VBO cross-checks (`BEV025`), and manifest-verified `--reference-standard` precedent (`ReferenceStandardGrounder`).
3. **L3 · Conservative Semantic Guard (`semantic.py`, `semantic_support.py`):** Checks verified quotes for polarity inversion, causal inflation, hedging, non-human scope creep, and `Decimal` statistical bounds (`BEV022`, `BEV027`), with an optional selective hybrid evaluator on ambiguous quotes.
4. **L4 · Per-Use Policy & Anti-Gaming Feedback (`engine.py`, `profiles/*.yaml`, `feedback.py`):** Decides each `requested_use` independently (`0` admitted, `1` rejected, `2` review_required). Fixable grounder errors go back to the model with exact replacement IDs while `feedback.carry` locks verified evidence; judgment/policy conflicts (`BEV004`/`025`/`027`/`008`–`013`) route strictly to humans.
5. **L5 · Living Reference, Blinded Gold & Back-Loop Calibration (`reference.py`, `reference_ui.py`, `review.py`, `audit.py`):** Auto-promotes admitted grounded records into a living `source_verified` ledger (`BEV019` auto-revocation), generates blinded `human_gold` kits (`RUBRIC.md` + zero-CDN offline HTML review app + Krippendorff's α/Cohen's κ), feeds sealed precedent back to L2 via `--reference-standard` (strictly one-way tightening—never bypassing base byte checks), and runs `bioevidence reference calibrate` to emit Clopper–Pearson bounds, hardening recommendations, and `regression_cases.jsonl`.

Read the full deep-dive and module map in [System Architecture](ARCHITECTURE.md) and the rule-by-rule [Engineering Contract](ENGINEERING.md).

Explore four offline evaluations with authored or audited labels. Eight deterministic (`$0` local CPU), realistic text-only blind 3-vendor frontier LLM and hybrid baselines score 90 sealed items in
[BioCuration-Bench v1](../evaluation/biocuration_bench/README.md), 18 arms (1,800 blind long-context calls across 6 frontier LLMs) score 300 real-paper items in
[BioCuration-Bench v2](../evaluation/biocuration_bench_v2/README.md), and the [Biomedical LLM Hallucination Atlas](../evaluation/hallucination_atlas/README.md) audits 1,800 open-ended 3-vendor claims across 100 real Open Access PMC papers. The
[ACMG/AMP triage example](../examples/acmg_triage/README.md) compares unguarded replay, three blind frontier LLMs and evidence-grounded Bayesian triage across 28 clinical variant vignettes, and [ACMG-Triage v2](../examples/acmg_triage_v2/README.md) scales that evaluation to 200 real ClinVar germline alleles (1,200 blind 3-vendor calls).

## Results at a glance

| Experiment | The model alone | With bioevidence |
|---|---|---|
| **[Single-cell cell-type annotation](../examples/singlecell_celltype/README.md)**: 6 models × 46 held-out clusters, protocol frozen before the run | 62 of 276 answers (22%) carry a Cell Ontology ID that does not match its label | No such answer admitted. In the feedback loop, answers compatible with the authors' term rise from **176 to 205**, wrong or invalid fall from 36% of answers to 20% of those admitted, and 8% go to a person |
| **[Claim extraction from full papers](../examples/civic_extraction/README.md)**: 6 models × 40 openly licensed papers, no claim given in advance, protocol frozen before the run | 198 of 714 extracted claims (28%) carry a wrong identifier, name or quote: from 3% for Claude Opus 5.5 to 48% for Claude Haiku 4.5 | None admitted. With feedback, **663** claims are admitted instead of 489, covering 77 of the 87 items CIViC curated from these papers |
| **[Literature claims without a source](../evaluation/llm_benchmark/README.md)**: 6 models × 18 CIViC claims | 38 of 50 answers cite an invalid paper or quote; 28 of 66 citations are real PMIDs of unrelated papers | 3 answers admitted, all with verified citations and the right decision |
| **[Literature agent with PubMed tools](../evaluation/llm_benchmark/README.md)**: 108 episodes | 8 of 77 first answers misquote their papers | 0 of 73 admitted answers carry an invalid citation; feedback rescues answers a plain gate would lose |
| **[ClinVar germline classifications](../examples/clinvar_germline/README.md)**: 5,026 variants, 2023 → 2026 | Schema-only checks admit 160 of 160 injected faults | 0 of 160 admitted; variants held back for a dissenting submission were 4–5× more likely to be reclassified three years later |
| **[ACMG-Triage v2 (200 real ClinVar variants)](../examples/acmg_triage_v2/README.md)**: 200 GRCh38 germline alleles (`80` P/LP, `80` B/LB, `40` VUS) × 3 vendors × 2 arms = 1,200 blind calls | Naked blind LLMs average **51.4%** binary F1, **2.7%** (`13/480`) critical clinical reversals (`B/LB <-> P/LP`), and **40.9%** (`55.8%` pooled) unverified citations | Grounding (`EvidPort + BEV027 + Tavtigian`) raises binary F1 to **69.1%**, cuts critical reversals by **84.6%** to **0.4%** (`2/480`; **0.0%** at `2/3` consensus), halves Brier (**0.170 → 0.082**), and admits **0.0%** unverified citations |

What it cannot do, also measured:
- **Semantic errors with valid identifiers and real evidence still get through.** For example, a memory T
  cell called naive: 20% of admitted single-cell annotations disagree with the authors' term, part of it
  label noise.
- **One check failed external validation.** A check built from Cell Ontology marker definitions flagged
  errors no better than chance on six new studies. Fed back to the models, it turned 15 correct answers
  into wrong ones. It is kept as experimental, with the cause documented in the
  [engineering contract](ENGINEERING.md#ontology-definitions-as-checks).

## End to end: LLM → tool calling → structured output → evaluation → failure handling

The agent benchmark runs the whole chain with every model:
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

![Funnel for the single-cell held-out clusters: of 276 first answers, 198 pass every check, 63 have a wrong identifier or marker and are sent back, 15 contradict themselves and go to a person; after feedback 255 are admitted and 21 go to a person; of the admitted, 205 agree with the authors' term and 50 disagree; the expert audit of admitted records is not yet run](assets/ai_validation_funnel.svg)

The same chain on claims that six models extracted on their own from 40 full papers ([case](../examples/civic_extraction/README.md)):

![Funnel for claims extracted from 40 papers by six models: of 714 first versions, 489 pass every check, 205 go back with the reason and 20 go to a person; after feedback 663 are admitted, none with an identifier or quote error; an independent model review accepts 628 and sends 35 to a person, and 437 of the accepted match a CIViC item; expert review is not yet run](assets/ai_extraction_funnel.svg)

**Failure handling**, each in the code and exercised in the runs:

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
| A long batch is interrupted | One file per episode | A rerun skips finished episodes |

How the checks work, rule by rule: [engineering contract](ENGINEERING.md).

## In one minute

Write the claim as a [draft](DRAFTS.md), build it into a full evidence record, and validate it against a
[profile](PROFILES.md):

```bash
bioevidence build examples/drafts/llm_claim.yaml --output record.json
bioevidence validate record.json --profile literature-claim    # exit 2: review required
```

The evidence came only from LLM extraction, and the `literature-claim` profile does not let a publication
result rest on that alone (`BEV008`). The manually curated version of the same claim is admitted. Exit codes:
**0** admitted, **1** rejected, **2** review required, **3** input or configuration error.

## Where to go next

| I want to… | Read |
|---|---|
| See the AI benchmarks | [LLM benchmark](../evaluation/llm_benchmark/README.md), [single-cell annotation](../examples/singlecell_celltype/README.md) |
| Judge whether it is fit for a use | [Validation dossier](VALIDATION_DOSSIER.md) |
| Write records quickly or from LLM output | [Drafts](DRAFTS.md) |
| Encode my domain's admission policy | [Profiles](PROFILES.md), [community profiles](../community/profiles/README.md) |
| Check records in pull requests | [GitHub Action](https://github.com/NingyuSUN/bioai-evidence-validator#quickstart) |
| Know exactly what is checked | [Engineering contract](ENGINEERING.md) |
| Map records to ECO, Biolink or VA-Spec | [Standards alignment](STANDARDS.md) |
| Evaluate on my own project | [Building a gold standard](GOLD_STANDARD.md) |
| Build a project-agnostic reference & gold-standard layer | [Two-tier reference guide](REFERENCE_STANDARD.md), [3-domain offline demo](../examples/reference_layer/README.md), [Blind Review App demo](https://ningyusun.github.io/bioai-evidence-validator/reference_review_demo/) |
| See what is next | [AI validation roadmap](AI_VALIDATION_ROADMAP.md) |
| Contribute | [Contributing](../CONTRIBUTING.md) |

Not for clinical use. Admission means a record meets the selected profile, not that a biological claim is
true.
