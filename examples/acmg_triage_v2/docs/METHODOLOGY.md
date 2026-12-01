# ACMG-Triage v2: Methodology, Protocol & Limitations

**Research and benchmark evaluation use only. Never use benchmark outputs for clinical diagnosis, genetic counseling, or patient care.**

## 1. Benchmark Design & Cohort Stratification

`ACMG-Triage v2` evaluates clinical germline sequence variant interpretation across **200 real human ClinVar variants** spanning 19 established Mendelian and hereditary cancer genes (`APC`, `ATM`, `BRCA1`, `BRCA2`, `CFTR`, `FBN1`, `GJB2`, `KCNQ1`, `LDLR`, `MLH1`, `MSH2`, `MYBPC3`, `MYO7A`, `PAH`, `PALB2`, `PTEN`, `SCN1A`, `SLC26A4`, `TP53`) on `GRCh38`:

- **Expert-Panel Pathogenic / Likely Pathogenic (`n = 80`)**: 3-star (`reviewed by expert panel`) and 4-star (`practice guideline`) germline alleles spanning truncating/canonical-splice (`PVS1`) and missense/splice-region/indel mechanisms.
- **Expert-Panel Benign / Likely Benign (`n = 80`)**: 3-star and 4-star germline alleles spanning stand-alone/strong population frequencies (`BA1`, `BS1`), calibrated benign predictors (`BP4`), silent synonymous variants, and functionally neutral (`BS3`) alleles.
- **Challenging VUS & Conflicting Borderline (`n = 40`)**: 3-star expert-panel `Uncertain significance` and conflicting germline interpretations where evidence remains insufficient or discordant (`0..5` Tavtigian points or opposing pathogenic/benign signals).

Case identifiers (`CV2-001` through `CV2-200`) are assigned after sorting alphabetically by `(gene, locus_grch38, hgvs_c)` so case ordering carries zero stratum signal.

## 2. Public Evidence Grounding & Anti-Leakage Controls

Every variant is paired with a compact, SHA-256-sealed evidence pack (`data/evidence_packs/CV2-*.json`) built from three live public sources:

1. **gnomAD v4.1 (`GRCh38`)**: Combined exome and genome allele counts, allele numbers, and continental non-founder `PopMax` allele frequencies (`afr`, `amr`, `eas`, `nfe`, `sas` with `AN >= 2,000`).
2. **Ensembl VEP (`GRCh38`)**: `MANE Select` / canonical transcript mapping, exon structure, and continuous numerical predictor scores (`REVEL`, `AlphaMissense`, `CADD Phred`, `SIFT`, `PolyPhen`, `SpliceAI` max delta). Categorical `AlphaMissense` class strings (`likely_pathogenic` / `likely_benign`) are stripped to `null`.
3. **Europe PMC Open Access Literature**: Real non-retracted Open Access functional-assay and clinical cohort excerpts (`PMID` / `PMCID`), indexed at sentence granularity with `EvidPort` (`evidport.quoting.sentences` and `compute_quote_hazards`). Sentences mentioning `ClinVar`, `ClinGen`, `Expert Panel`, `ENIGMA`, `VCEP`, `ACMG`, or explicit pathogenicity tier labels are filtered prior to hashing so passages expose empirical measurements without database classification leakage.

Gold ClinVar classifications, Variation IDs, accessions, and review-star ratings reside exclusively in `data/clinvar_200_cohort.json`, which is never staged or read during prompt construction or LLM execution.

## 3. Dual-Mode 3-Vendor Blind Evaluation (`1,200` Calls)

Each of the 3 frontier vendor CLIs (`codex` `gpt-6.2-sol`, `claude` `claude-sonnet-5-5`, `agy` `gemini-4-neon-low`) is invoked with tool use and MCP servers disabled inside an empty temporary directory outside the repository:

- **Arm A — Naked Blind LLM (`600` calls)**: Receives only `{case_id, gene, transcript, hgvs_c, hgvs_p, locus_grch38, assembly, condition, inheritance}` plus the Tavtigian point-scale specification. Emits a 5-class call, `p_pathogenic`, claimed ACMG criteria, and supporting PubMed citations/quotes. Cited PMIDs are audited offline against Europe PMC metadata (`data/cited_pmid_index.json`) and `EvidPort` sentence alignment.
- **Arm B — `ACMG-Triage v2` Grounded (`600` calls)**: Receives the variant identifiers and SHA-256-pinned Open Access passages to extract allele-specific literature criteria (`PS3`, `BS3`, `PS4`, `PP1`, `PM6`, `PS2`). Extracted claims pass through:
  1. **`EvidPort` Provenance Gate (`BEV014`/`BEV015`/`BEV017`)**: Verifies `source_id`, passage UTF-8 `sha256`, verbatim sentence/span match, and zero blocking typography hazards.
  2. **`BEV027` Allele-Scope & Polarity Gate**: Verifies target-allele binding (quarantining sibling-allele crosstalk when gene-context passages test a different mutation) and functional/case polarity via `SemanticSupportChecker` + `ACMGSemanticEvaluator`.
  3. **Deterministic 15-Rule Tavtigian Bayesian Combiner**: Combines gated literature criteria with deterministic population (`BA1`, `BS1`, `PM2`) and sequence/computational (`PVS1`, Pejaver 2022 `PP3`/`BP4`, `PM1`, `PM4`, `BP3`) criteria using `prior = 0.10` and `odds_multiplier = 2.08` per point (`P >= 10`, `LP 6..9`, `VUS 0..5`, `LB -5..-1`, `B <= -6`).

## 4. Limitations & Threats to Validity

- **Open Access Literature Coverage**: Europe PMC full-text extraction covers Open Access articles only. Variants whose decisive functional, segregation (`PP1`), *de novo* (`PS2`/`PM6`), or *in trans* (`PM3`) evidence appears exclusively in paywalled articles or internal clinical lab submissions (`SCV` records) may remain conservative `VUS` (`0..5` points) under Arm B even when ClinVar Expert Panels hold private case-level evidence to reach `P/LP` or `B/LB`.
- **Gene-Level Threshold Approximations**: `data/disease_policies.json` encodes representative ClinGen VCEP thresholds per gene (`BA1`, `BS1`, `PM2`, `PVS1`, `PM1` domains) but does not implement every bespoke VCEP sub-exception (such as founder-allele `PM3` homozygote tables or splicing RNA-assay-specific `PVS1` overrides).
- **Single-Run Low-Reasoning Snapshot**: Frontier LLMs are evaluated at `reasoning_effort = "low"` with tools disabled to isolate parametric drift versus deterministic evidence grounding at matched inference budget.
