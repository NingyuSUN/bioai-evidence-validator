# Changelog

## Unreleased

## 1.0.0 — Real-paper benchmarks, project-agnostic reference layer, and deterministic gold-standard back-loop

### Gold-Standard Back-Loop & Two-Tier Reference Layer (Layer 5 -> Layer 2)
- Add the project-agnostic **two-tier Reference & Blinded Gold-Standard Layer** (`bioevidence reference build | promote | init-gold | import-annotations | freeze`, `reference_ui.py`), combining a living Tier 1 `source_verified` ledger (with automatic `BEV019` retraction/hash-drift revocation) and a blinded Tier 2 `human_gold` offline HTML review packet (inter-rater Krippendorff's alpha / Cohen's kappa and reproducible 3-domain demo in `examples/reference_layer/`).
- Wire the deterministic **Gold-Standard Back-Loop (`L5 -> L2`)**:
  - Add fail-closed `ReferenceStandardGrounder` (`is_precedent_only=True`) and repeatable `--reference-standard <path>` across `bioevidence validate` and `bioevidence reference` subcommands, intercepting repeated human-gold rejections/overturns (`BEV025`, routed straight to humans via `feedback.JUDGMENT`), polarity contradictions (`BEV025`), and revoked/retracted sources (`BEV019` / `BEV025`) without ever weakening Layer 1–4 byte, quote, identifier, or policy checks.
  - Seal `ledger_manifest.json` with canonical `manifest_sha256` and require verified sibling manifests fail-closed on CLI load.
  - Add `bioevidence reference calibrate` to evaluate records or predictions against frozen `human_gold`, emit `calibration_report.json` / `calibration_report.md` with exact Clopper–Pearson upper error bounds and hardening advice, and seal replayable `regression_cases.jsonl`.

### Real-Paper Multi-Vendor Benchmarks (4,800 Blind Frontier LLM Calls)
- Add **BioCuration-Bench v2** (`evaluation/biocuration_bench_v2/`): 300 SHA-256-sealed real-paper items (105 Open Access PMC XMLs, 1,800 blind 3-vendor calls across OpenAI, Anthropic, and Google); `full_trust_stack + gemini_4_neon_low` reaches **Youden's J = 0.987** (`100%` recall, `0.0%` hallucination leakage, `$1.29/1k`) while short-circuiting **36.3%** (`109/300`) of LLM calls at `$0` local CPU vs `J = 0.500–0.907` (`1.9%` retraction recall) for naked LLMs.
- Add **ACMG-Triage v2** (`examples/acmg_triage_v2/`): 200 real GRCh38 ClinVar alleles across 19 genes (1,200 blind 3-vendor calls); `EvidPort + BEV027 + Tavtigian` lifts binary `P/LP vs B/LB` macro-F1 from **51.4% to 69.1%**, cuts critical clinical reversals by **84.6%** (**2.7% to 0.4%**; **0.0%** at `2/3` vendor consensus), halves Brier (**0.170 to 0.082**), and cuts admitted unverified citations from **40.9% to 0.0%**.
- Add the **Biomedical LLM Hallucination Atlas** (`evaluation/hallucination_atlas/`): 100 Open Access PMC papers (1,800 wild 3-vendor claims) surfacing **9.8%** (`177/1,800`) provenance/semantic defects with `100%` of quote defects caught at `$0` local CPU by `EvidPort + BEV027`.
- Add 3-vendor frontier LLM evaluations to BioCuration-Bench v1 and ACMG/AMP v1 with text-only fairness alignment.

### Core Hardening, Cross-Platform Reliability & Architecture Docs
- Handle scientific notation cleanly in `TableGrounder` numeric comparisons (#52); harden quote decimal boundaries while preserving JATS superscript citations, harden SHA-256 casing, cyclic OBO graphs, audit inputs, and cross-platform Windows UTF-8 / resource-handle hygiene across Python 3.11–3.14.
- Add the 5-layer system architecture walkthrough and 960px BCG-green visual diagrams (`README.md`, `docs/ARCHITECTURE.md`, `docs/REFERENCE_STANDARD.md`, `docs/LIMITATIONS.md`).

## 0.9.0 — Semantic support, ClinGen profile, BioCuration-Bench and ACMG triage

- Add the integrated **BioCuration-Bench** evaluation harness (`evaluation/biocuration_bench/`),
  sealing 90 synthetic items across provenance, semantic fidelity, and curation policy tracks
  with four offline reference baselines (`full_trust_stack` Youden's J = 0.933, 95.6% defect
  recall, 97.8% clean specificity, 4.8% hallucination leakage vs 100% naive accept) and a
  static leaderboard published via MkDocs (`leaderboard/`).
- Add the **ACMG/AMP evidence-grounded clinical variant triage** showcase (`examples/acmg_triage/`),
  evaluating 15 ACMG/AMP rules with Richards and Tavtigian Bayesian point scoring while
  routing every literature criterion through EvidPort and `BEV027` semantic support
  (28-case synthetic hearing-loss and cardiomyopathy benchmark: accuracy 22/28 → 28/28,
  false pathogenic/likely pathogenic calls 6/6 → 0/6).
- Add opt-in `--semantic-support` to validation and the local EvidPort MCP consumer (#31).
  Verified supporting quotes get structured checks for direction, negation, scope and
  numeric agreement. BEV027 routes uncertain or conflicting evidence to review.
  Python callers can supply an evaluator for inconclusive wording.
- Add the ClinGen-style `gene-disease-validity` community profile (#8), covering seven
  classifications with synthetic cases for research summaries and a human-reviewed catalog.

- Add the opt-in `--accept-independent-reading` route to `bioevidence validate --evidence-library` and to the
  EvidPort MCP consumer. A quotation that EvidPort admits because the PDF text layer and an independent OCR
  reading of the same page region agree can pass without a recorded human review. The validator recomputes
  this from the read-only library, reports `admission_route` for every check, never labels it human review,
  and keeps a recorded rejection or revocation blocking. Without the option nothing is admitted on this route:
  through the MCP consumer such a quotation stays `review_required` and is marked
  `server_route_not_accepted`. The pinned EvidPort revision moves to the one that provides the route.

- Preserve virtual-environment Python launchers for local MCP subprocesses on Linux, including PATH and configuration-relative commands.

- Explicitly exclude local execution materials from distribution packages and check archive contents in CI.
- Add a public-tree CI check for private documents, local evidence artifacts and
  personal workstation paths, while retaining strict MkDocs checks for generated
  documentation links.

- Use the operating system's temporary directory for benchmark CLI calls and
  preserve spaces and shell characters in WSL paths and model arguments. Temporary
  prompts and schemas are removed after success or failure; frozen benchmark
  inputs and results are unchanged.

- Add the optional EvidPort MCP consumer (`python -m bioevidence_validator.evidence_mcp`).
  Exact source, version, page/region, quotation and review state are independently checked
  against the local library. Malformed responses, forged approvals and source mismatches
  cannot bypass the existing review gate. DOI acquisition and manual PDF intake remain
  in EvidPort; actual configuration and source documents stay outside the public repo.

- Add model reviewers for the blinded ClinVar review packet (#17, #22). `model_reviewers.py` gives the six benchmark
  models exactly what experts get, one isolated session per case, with tools disabled or detected, stops a model
  whose account is out of quota, and lets Claude run on a different install than Codex and Antigravity. All six
  reviewed all 190 cases with no tool use. `analyze_models.py` reports inter-model agreement now (alpha 0.49–0.53
  for the clinical and expert uses: the models often split), and, once the expert labels exist, scores per subset,
  error correlation, whether unanimous models are right, and a decision rule fixed before any label. Per-case model
  labels stay private until the expert review is complete; the published summary holds only what cannot unblind a
  reviewer.
- Add the real extraction experiment (#21, `examples/civic_extraction`, `evaluation/llm_benchmark/extraction_loop.py`).
  Six models extract clinical evidence claims on their own from 50 openly licensed papers that CIViC curated (10
  pilot, 40 test; protocol frozen before the test split). Each claim, written in the fields of `draft-schema`,
  goes through build, rules, grounding (the pinned paper, HGNC, the Disease Ontology), feedback, and an independent
  model review. Test split: 198 of 714 first versions had a wrong identifier, name or quote (3% for Claude Opus
  5.5, 48% for Claude Haiku 4.5); with feedback 663 claims were admitted instead of 489, none with such an error.
  A seeded 60-claim sample with a labelling kit for the error taxonomy awaits experts.
- Ontology hints offer names containing all the label's words before similar spellings, and gene findings name
  the identifier of the symbol cited, so feedback points at the right term (both found in the extraction pilot).
- The model harness stops a model whose account is out of quota instead of recording failed episodes, and can
  run Claude through either Claude Code install (`--claude-host`).
- Add audit sampling (`audit`; `bioevidence review audit-sample` and `audit-score`, #24). A seeded random
  sample of auto-admitted records, sized from a target (`--target 0.01` audits 299 records: no error found
  bounds the rate below 1% at 95%), with blind controls from the other routes and a manifest kept from the
  auditors. Scoring reports each route's share of records, error rate with Wilson and exact one-sided
  (Clopper–Pearson) bounds, and share of expert time from `minutes_spent`.
- Add the routing evidence (`evaluation/llm_benchmark/risk_signals.py`): whether each signal that sends a
  record to a person predicts a wrong answer. BEV004, the only one on by default, is shown on every split
  (82% vs 33% wrong on the single-cell held-out split); the opt-in signals BEV022, BEV025 and BEV026 are not.
- Add an audit dry run on the single-cell held-out results with the authors' labels as a stand-in auditor:
  14 errors in 59 sampled auto-admitted records, below 34.6% at 95%; the census rate, 19.6%, lies inside.
  `tools/reproduce.py` now runs 20 steps.
- Add the validation dossier (`docs/VALIDATION_DOSSIER.md`), structured after the seven steps of FDA's
  draft AI credibility framework: question of interest, context of use, model risk, credibility plan,
  execution, results with deviations, and adequacy. Identifier and citation integrity of admitted records
  is established (0 of 721); semantic correctness is not, pending an expert audit.
- Add `tools/reproduce.py`: one command regenerates every committed benchmark table, summary and figure
  offline (18 steps, about three minutes) and compares each with the repository; CI runs it on every
  change. It caught the ClinVar and VBO figures still captioned v0.7.0 after the release, now fixed.
- Add the funnel figure (`docs/assets/ai_validation_funnel.svg`): single-cell held-out answers, stage
  by stage, from the first check through feedback to what was admitted and how it compares with the
  authors' terms. Cell-type summaries now record these stages.
## 0.8.0 — AI validation: grounding, generic grounders, the feedback loop and benchmarks

Bioevidence now checks AI output against pinned sources and reference releases, feeds fixable
errors back to the model, and is measured with six models on literature and single-cell tasks.

- Add the Cell Ontology definition check (`definitions`): the presence and absence marker axioms of a
  claimed term, own and inherited, mapped to genes and compared with the subject's measurements; a
  contradiction sends the record to review (BEV026). `Ontology` now reads logical-definition relations
  and gene names of protein terms. The single-cell case adds per-cluster definition panels and an
  external split of six datasets from other studies (81 clusters). Run there with thresholds frozen on
  the first six datasets (protocol 3), the check did not transfer. It flagged wrong annotations no better
  than chance (47% against 42%), because several protein definitions (mast cell CCR3, neutrophil
  CEACAM8, NK cells lacking CD3 epsilon) do not hold for transcripts. Fed back in the loop, its findings
  turned 15 correct answers into wrong ones. Identifier errors (70 of 479 answers) were still all caught.
  The check is marked experimental; its findings still go back to the proposer in the feedback loop.
- Add the single-cell cell-type annotation case (`examples/singlecell_celltype`): marker tables derived
  from six CELLxGENE datasets annotated by their authors, with the Cell Ontology, HGNC and ASCT+B pinned.
  Benchmark scenario 3 runs six models on it, alone and in the feedback loop. In the pilot, 35 of 138 first
  answers gave a Cell Ontology ID that belongs to another term; none was admitted. Wrong or invalid
  annotations fell from 43% of answers to 18% of those admitted behind the gate, at the cost of half
  the annotations going to a person. The ASCT+B cross-check proved to be noise as a conflict source.
  Protocol 2 (contradicting markers only for mixed clusters, no ASCT+B), frozen before the 46 held-out
  clusters were run: identifier errors in 62 of 276 answers, none admitted; in the feedback loop,
  answers compatible with the authors' term rose from 176 to 205, wrong or invalid fell from 36% of
  answers to 20% of those admitted, and 8% of annotations went to a person.
- Add generic grounders that check what a record cites against pinned reference releases, with
  messages that say what to fix: `OntologyGrounder` (ontology terms: existence, obsoletion, label,
  kind), `GeneGrounder` (HGNC symbols, previous symbols and aliases), `VariantGrounder` (HGVS form,
  RefSeq accession, genome build, position), `TableGrounder` (rows and values of a pinned table) and
  `ReferenceGrounder` (a curated reference resource that contradicts the claim or its evidence).
  New codes BEV023 (obsolete or superseded identifier), BEV024 (malformed or wrong kind) and BEV025
  (reference conflict, review only). `bioevidence validate` gains `--ontology`, `--term-root`,
  `--genes` and `--assembly-report`.
- Add `feedback`, the validate–feedback–revise loop around any proposer: fixable findings go back as
  reasons, conflicts and policy decisions go to a person unchanged, and verified evidence is carried
  through revisions.
- Benchmark scenario 2 (`agent_loop.py`): an agent searches PubMed, reads papers and submits a
  decision with citations; bioevidence checks each submission and returns its reasons, and the agent
  may revise. Five of six models cited only what they had read; Claude Haiku 4.5 misquoted in 8 of
  16 first submissions, the gate stopped all eight, and after feedback 4 were admitted. No answer
  with an invalid citation was admitted (0/73); 4 of 108 episodes went to a human.
- Benchmark scenario 2b: each citation carries its stance toward the claim and the agent may decide
  "conflicting". Stances become evidence lines, so disagreeing evidence sends a record to an expert
  (BEV004) whatever the agent decided; verified citations stay in the record through revisions.
  Wrong decisions admitted without review fell from 15 to 10 of 108, and 10 records went to an
  expert as conflicting, 8 of them on the five contested claims. The rest need the counter-evidence
  to be found: on FGFR3 G697C all six agents missed it.

- Benchmark scenario 1: the literature tasks asked as a user would ask a chatbot, without rules, source
  or tools. With only PMID and title, 32 of 49 model answers held an invented quote; with the claim
  only, 38 of 50 cited at least one invalid paper or quote (28 of 66 citations were real PMIDs of
  unrelated papers). Bioevidence admitted only the three answers whose citations all verified.
- Literature grounding verifies a quote against the pinned PubMed abstract when a paper has no open
  full text; `bioevidence ground` pins the abstract, and a record's source hash names it. The literature hallucination metric now counts
  invented quotes only; answers without a quote are reported separately.

- Add semantic checks (#31). A use may require independent review: an accepting non-human
  reviewer that created none of the evidence, whose absence, deferral or rejection sends the use
  to review (BEV021). `semantic.CueChecker` flags negated, hedged or non-human quotes (BEV022).
  In the benchmark pilot, a reviewer from another vendor exposed direction flips on clear text
  (59–63 of 63) but caught 1 of 5 natural misreadings, which sat on mixed evidence; cues flagged
  22 of 63 correct answers.
- Add an LLM benchmark (`evaluation/llm_benchmark`): six models (frontier and fast tiers of Claude, GPT
  and Gemini) answer ClinVar and literature tasks with and without the source, and each answer is
  scored alone and after bioevidence validation and grounding. Pilot sets only: with the source,
  models quoted faithfully (165/165 literature quotes); without it they almost always abstained, and
  grounding stopped the one reworded quote. The remaining errors were semantic (5/72 literature
  answers the wrong way round on 2 tasks, with verbatim quotes), which text grounding cannot catch.
- Add literature grounding (#20). `bioevidence ground` (network) resolves cited PMIDs, PMCIDs and
  DOIs with Europe PMC, Crossref or NCBI E-utilities and pins the resolver response and any
  open-access JATS full text; `LiteratureGrounder` (offline) checks identity, retraction, title
  and every quote against those bytes. New codes BEV019 (retracted source) and BEV020 (evidence a
  profile requires to be verified is not); profiles may list `verified_evidence_types`.
  Snapshot stores read gzip-compressed snapshots.
- Add the CIViC literature case (`examples/civic_literature`): open-access CIViC papers (CC BY or
  CC0) and retracted papers pinned from PMC, with the issue's AI-specific negative controls
  measured on real text.
- Add the AI validation roadmap (`docs/AI_VALIDATION_ROADMAP.md`, tracked in #26).
- Add an error taxonomy of 20 failure modes (`evaluation/error_taxonomy.yaml`, rendered to
  `docs/ERROR_TAXONOMY.md`): each with its expected catching layer and a status checked
  against the committed benchmark results.
- The ClinVar case commits `results/faults.jsonl`, its per-case controlled-fault and
  trust-boundary outcomes.
- Add source grounding (#19): optional grounders recompute from pinned source snapshots what a
  record only asserts, with new rule codes BEV014–BEV018. `SnapshotStore` and the generic
  `SourceBytesGrounder` live in `bioevidence_validator.grounding`; `bioevidence validate
  --snapshot-dir` recomputes source hashes from local files. Reports without grounders are
  unchanged.
- The VBO and ClinVar cases add domain grounders and a fourth method, full validator plus
  grounding. New trust-boundary controls: a real but wrong VBO target, an unpinned VBO source,
  and ClinVar records that omit dissent. Trust-boundary false admissions fall from 48/48 to
  0/48 (VBO) and 32/32 to 0/32 (ClinVar), with no change to any real-source decision.
- Error taxonomy statuses are now judged with grounding: no failure mode is left exposed.
- Add Python 3.14 to the supported package classifiers and Linux CI test matrix.
- Add admitted and rejected `dataset-label` draft examples, covered by draft and
  installed-wheel checks.

## 0.7.0 — Expert review, quality checks, community and documentation site

- Add `bioevidence review` (`check`, `agreement`, `adjudication-sheet`, `score`, `freeze`)
  implementing the gold-standard protocol: strict annotation checks, Krippendorff's α with
  bootstrap interval and Cohen's κ (both cross-checked against reference implementations),
  adjudication of disagreements, scoring on the test split with hash-bound joins, and frozen
  manifests. It never produces labels.
- Add a blinded ClinVar expert-review kit (`evaluation/clinvar_review/`): all 95 variants where
  the validator and NCBI disagree plus 95 stratum-matched controls, an Excel workbook with
  dropdowns, a reviewer rubric, a private key, and an importer into the protocol format.
- CI runs ruff and mypy, and enforces a 95% test-coverage minimum (currently 98%).
- Add CONTRIBUTING, CODE_OF_CONDUCT (Contributor Covenant 2.1), SECURITY, issue forms and a
  pull request template.
- Add `community/profiles/`: contributed domain profiles whose example cases are built,
  validated and checked against expected outcomes in CI; `_template/` to copy.
- Add a documentation site (MkDocs, strict link checking) published to GitHub Pages.
- The canine 0.3 implementation is also preserved at the `canine-0.3` tag.
- No change to validation decisions or report format; both benchmarks reproduce 0.6.0 exactly
  apart from `validator_version`.

## 0.6.0 — ClinVar case and standards alignment

- Add a second real-data case: ClinVar germline classifications. 5,026 sampled variants
  from the 2023-09 release are built from per-submission evidence and validated with a
  ClinVar-style profile; decisions are compared with NCBI's own 2023-09 review status and
  with each classification's 2026-09 outcome, plus controlled faults and a trust-boundary
  cohort. Frozen, hash-pinned sample; rebuild script verifies the three upstream files.
- Add `docs/STANDARDS.md`, mapping the record model to ECO, Biolink 4.4.4, GA4GH VA-Spec
  1.0.1 and PROV-O, with mapping strength and caveats.
- Annotate `ExtractionMethod` values with ECO meanings in the LinkML schema. The compiled
  JSON Schema, and therefore every report's `schema_sha256`, is unchanged.
- The VBO benchmark summary changes only `validator_version`.

## 0.5.0 — Drafts, LLM draft schema and GitHub Action

- Add compact YAML/JSON drafts: `bioevidence build` and `build_record()` derive identifiers,
  group evidence lines and hash named local files, without supplying scope, method, times
  or review decisions. Strict parsing rejects unknown, missing and out-of-choice fields.
- Add `bioevidence draft-schema` and `draft_json_schema()`: a per-profile JSON Schema for
  drafts, e.g. for LLM structured output.
- Add a composite GitHub Action that validates records or drafts in pull requests, with a
  job summary, file annotations and count outputs.
- Add a Colab quickstart notebook and draft examples.
- Export `build_record`, `load_draft`, `draft_json_schema` and `validate_record` from the package root.

## 0.4.1 — Required-evidence quality and real-source evaluation

- Apply extraction-method quality gates to each required evidence type independently.
- Prevent unrelated manual/parser evidence from admitting an LLM-only required result.
- Add an attributed, frozen VBO canine name-mapping case and source rebuild script.
- Evaluate 72 real-source names, 160 controlled faults, and 16 explicit trust-boundary cases separately.
- Preserve generic main and the legacy canine-breed branch.
- Publish to PyPI from version tags; add package metadata and citation file.
- Reject CLI input nested deeper than 100 levels (exit 3) on every platform and Python version.

## 0.4.0 — Domain-neutral main

- Preserve canine 0.3 functionality on the `canine-breed` branch.
- Replace canine defaults with a generic entity/relation/evidence schema and strict YAML profiles.
- Add general, literature-claim, dataset-label, and custom assay examples.
- Bind human adjudications to statements and uses; enforce evidence scope and reference integrity.
- Replace `--policy` with `--profile`; add profile discovery and generic audit fields.
- Remove the canine SQLite command from main. See `docs/MIGRATION-0.4.md` for breaking changes.

## 0.3.0 — Evidence and snapshot contract hardening

- Require resolved supporting evidence, selected-candidate consistency and
  compatible claim predicates; block relationship claims from sample/frequency label use.
- Enforce scope exclusions from concept scope, use only supporting scope evidence,
  reject blank provenance and unresolved references in unused evidence.
- Reject incomplete/duplicate/unknown policy configuration; custom schemas cannot
  relax the packaged structural baseline. Snapshot validation context per batch.
- Reject duplicate database IDs, WAL/SHM/journal sidecars, malformed manifests
  and unrecognized boolean evidence. Include resolution-row provenance,
  limits/accounting and batch hashes; publish the completion summary last.
- Preserve earlier policy files, synthetic examples and operational CLI exit codes.

## 0.2.0 — Evidence admission contracts and reproducible CLI

- Version schema/policy 0.2; preserve policy 0.1 and record generated-schema hashes.
- Prevent withdrawn statements or conflicting human judgments from silently being admitted.
- Reject missing, empty, malformed, duplicated or unknown requested uses.
- Make structural and identity errors block the entire record, including unknown uses.
- Require evidence collections and reject duplicate IDs before dictionary lookup.
- Return structured operational CLI errors; parse UTF-8 strictly and write reports atomically.
- Add regression tests, a Linux/Windows CI workflow and an installed-wheel smoke check.
- Include the Apache-2.0 license already declared in project metadata.
