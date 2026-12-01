# Scope, Methodology & Limitations

## 1. Corpus Scope (100 Open Access PMC Articles)

- **Article selection.** `data/papers_100.json` contains **100 real Open Access `research-article` publications** (2023–2026) retrieved from NCBI PubMed Central (PMC) JATS XML across five domains (20 papers each): **Oncology**, **Immunology**, **Clinical Genetics / Genomics**, **Neurodegeneration & Aging**, and **Single-Cell / Systems Biology**. Reviews, editorials, errata, and retracted notices are excluded at harvest time.
- **Excerpt windowing.** Each paper pack pins the complete JATS XML **Abstract** together with **quantitative Results subsections** (~830–1,290 words per article; 3,859 `EvidPort`-indexed sentences total), sealed in [`data/manifest.sha256.json`](../data/manifest.sha256.json). Claims that would require inspecting supplementary spreadsheets, figure rasters, or Methods-only prose outside the supplied excerpt are outside the scope of this benchmark.
- **JATS XML vs publisher PDF text layers.** Because source excerpts are parsed from structured PMC JATS XML (with bibliographic reference superscripts stripped and scientific exponents preserved as `^`), `EvidPort` quote failures in this atlas measure **LLM transcription/paraphrase/fabrication drift** rather than upstream PDF font/OCR corruption. For PDF glyph and minus-sign extraction hazards, see the companion `EvidPort` and `BioCuration-Bench` evaluations.

## 2. Wild Claim Extraction Protocol

- **Text-only blind isolation.** Each frontier CLI (`codex` `gpt-6.2-sol`, `claude` `claude-sonnet-5-5`, and `agy` `gemini-4-neon-low`) is invoked inside an empty temporary directory outside the repository with all tools and MCP servers disabled. Models see only raw article metadata, Abstract prose, and Results paragraphs—never pre-segmented `EvidPort` sentence indices—mirroring standard RAG and automated literature-curation pipelines.
- **Single-prompt snapshot.** Extraction runs use low reasoning effort (`low`) and a standardized 6-claim JSON extraction contract (`C1`–`C6`). Prompt engineering with explicit sentence-index copying (as evaluated in `TargetDossier-Bench` Arm B) substantially reduces `quote_fabrication_or_alteration` rates relative to wild open-ended extraction.

## 3. Two-Layer Audit & Cross-Vendor Adjudication Caveats

- **Deterministic `EvidPort + BEV027` layer (`$0` local CPU).**
  - `EvidPort` (`sentence_span`, `align`, `evaluate_quote_gate`) provides exact character-level ground truth for verbatim quotation provenance: `align` normalizes dash/quote styles and line-end hyphenation while never substituting letters or digits. Sub-sentence truncations covering `<75%` of the host sentence are flagged as incomplete quotations (`EVD-TRUNC`), while altered words/digits (`EVD-ALTER`), ellipsis stitching (`EVD-STITCH`), and unmatched sentences (`EVD-FAB`) are rejected.
  - `BEV027` (`SemanticSupportChecker`) and companion deterministic checkers inspect single-sentence entailment, statistical numbers/P-values, preclinical-to-human model scope, explicit subgroup/dose qualifiers, hedging-to-causation shifts, and polarity reversals. Purely lexical/regex rules can raise conservative flags on benign metric reformulations or miss multi-sentence discourse caveats.
- **Cyclic cross-vendor adjudication.** To avoid self-preference bias, no vendor ever judges its own claims (`OpenAI -> Anthropic`, `Anthropic -> Google`, `Google -> OpenAI`). While cross-vendor adjudication catches subtle discourse-level scope omissions and filters benign deterministic paraphrases, LLM referees remain stochastic evaluators rather than human domain biocurators. All objective `EvidPort` provenance failures (`evidport_admitted == false`) remain strictly enforced regardless of LLM referee opinion.

## 4. Metric Denominators

- **Any-tag vs primary-tag failure rates.** A single defective claim can exhibit multiple failure modes simultaneously (for example, stripping a parenthetical dose from `verbatim_quote` while omitting that dose from `claim_text`). `failure_taxonomy_any` reports the fraction of all extracted claims carrying each tag (summing to `>= hallucination_or_defect_rate`), whereas `failure_taxonomy_primary` assigns exactly one primary tag per defective claim (`sum == hallucination_or_defect_rate`).
- **Floating-point determinism.** All means, calibration metrics (Brier score, 10-bin ECE), and macro-averages in [`src/hallucination_atlas/scoring.py`](../src/hallucination_atlas/scoring.py) use `math.fsum` for byte-identical reproducibility across Python 3.11 and Python 3.12.

## 5. Non-Clinical Use Notice

This repository is a software verification and AI4Science benchmark artifact. Extracted claims, automated audits, and interactive explorer views are not intended for clinical decision-making, medical diagnosis, or regulatory submission.
