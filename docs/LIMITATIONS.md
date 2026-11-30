# Scope and limitations

BioAI Evidence Validator evaluates a record for a named use under a selected profile. An admission
means the record met that use’s rules with the evidence and grounders supplied. A reviewer still
has to decide whether a source supports the biological interpretation. The toolkit is for research
and education only. Clinical diagnosis, treatment, patient management and regulatory decisions are
outside its scope. [Validation dossier](VALIDATION_DOSSIER.md)

## What the headline figures measure

| Result | Denominator and interpretation |
| --- | --- |
| **28% raw extraction errors** | Six models extracted claims from 40 held-out, openly licensed papers that CIViC had curated. Of 714 first versions, 198 had at least one wrong identifier, name or quotation. Per-model rates ranged from 3% to 48%. [Extraction protocol and scores](../examples/civic_extraction/README.md) |
| **0% unverified errors admitted** | After feedback, 0 of 663 admitted claims had one of those identifier, name or quotation errors. The claims covered 77 of 87 CIViC items. Another 205 admitted claims had no CIViC counterpart. Their scientific correctness remains unknown. [Extraction results](PROJECT_EVIDENCE.md) |
| **100% fabricated quotes rejected** | In a separate local EvidPort MCP check, all 12 fabricated quotations were rejected across nine distinct papers, including three manual re-imports. All 12 matching but unreviewed quotations still required review. This checks known inputs and reports no human approvals. [EvidPort acceptance record](https://github.com/NingyuSUN/evidport/blob/main/evaluation/mcp-local-20261111.json) |
| **BioCuration-Bench J = 0.933** | Each of three synthetic tracks contributes equally to macro Youden’s J. The full stack held 43/45 defects and admitted 44/45 clean controls. The 4.8% leakage figure averages within-track rates. Pooled across tracks, 2/33 annotated hallucinations passed. [Reference results](../evaluation/biocuration_bench/README.md) |

## Where source checks fall short

**A passage can say the opposite of the claim.** The opt-in BEV027 check compares a verified supporting
quotation with the claim’s direction, scope and numbers. Ambiguous wording, multiple endpoints,
confounding and study interpretation can require a reader. An external evaluator’s judgment alone
still routes to review. The rate of semantic errors on real literature awaits blinded expert labels.
[Semantic support](SEMANTIC_SUPPORT.md)

**A transcription decision applies to a particular passage and version.** By default, EvidPort requires
a recorded original-page review for the exact quotation. With `--accept-independent-reading`, agreement
between the text layer and independent OCR of the same region can also qualify as `independent_reading`.
The two readings can share an error. A rejection or revocation still blocks the quote. The MCP consumer
rechecks the response against the local library, and a missing full text leaves no library quotation
to validate. Human reviewer identities are locally declared. Retraction checks use metadata frozen at
acquisition. [Library contract](EVIDENCE_LIBRARY.md) · [Local MCP](EVIDENCE_MCP.md)

**Valid identifiers can still describe the wrong cell.** On 46 held-out clusters, six models produced
276 annotations. After feedback, 50 of 255 admitted annotations (19.6%) disagreed with the study
authors’ term. Examples included a memory T cell called naive and an ILC3 called a Th17 cell.
Label noise may account for some disagreements. Its share is unknown. An audit dry run using the
authors’ labels found 14 errors in 59 sampled admissions and missed its 5% target.
[Single-cell results](../examples/singlecell_celltype/README.md) · [Audit dry run](../evaluation/llm_benchmark/results/celltype-audit/summary.md)

**The experimental ontology-definition check failed its external test.** Thresholds set on the
development data flagged errors no better than chance on six additional studies. Protein-level
marker definitions did not transfer reliably to transcript measurements. Giving those findings to
the models changed 15 correct answers into wrong ones. Compatible answers fell from 278/486 with the
model alone to 242/486 with the check and feedback. [External protocol and results](../evaluation/llm_benchmark/README.md#external-split-protocol-3-the-definition-check-did-not-transfer)

## Interpreting the offline showcases

- **BioCuration-Bench** uses 90 authored, SHA-256-sealed items. The full stack missed a digit substitution
  and a negation substitution, and held one supported paraphrase. Confidence intervals describe resampling
  within this case mix. Real-world defect prevalence and future agent performance require independent data.
  Hashes detect drift, but anyone can read or memorize the public answer key.
  [Benchmark specification](../evaluation/biocuration_bench/docs/BENCHMARK_SPEC.md)
- **ACMG/AMP triage** replays fixed, model-like claims against 28 synthetic vignettes. The 22/28 to 28/28
  result measures five-class agreement with authored labels. The 6/6 to 0/6 false pathogenic or likely
  pathogenic calls refer to the six adversarial cases. Both arms use the same inputs and scoring rules.
  The example implements 15 criterion codes at selected strengths and uses a project-specific Benign
  threshold of −6 points (the cited Tavtigian boundary is −7). Prospective calibration and clinical
  performance remain unmeasured. [Triage benchmark](../examples/acmg_triage/README.md) · [Rule definitions](../examples/acmg_triage/docs/ACMG_RULES.md)
- **ClinGen-style gene–disease validity** records an existing classification and the species and
  inheritance scope in which it was assigned. The seven tiers include disputed and refuted relationships.
  A catalog admission can therefore document evidence against an association. ClinGen scoring, independent
  verification of inheritance, reviewer authentication and clinical panel eligibility are outside this profile.
  The included review decisions are synthetic. [Gene–disease profile](../community/profiles/gene-disease-validity/README.md)

## Independent review and reproducibility

The literature pilot covered 18 claims. Its held-out literature set has yet to run. Each single-cell split
ran once, and repeated answers on a paper or cluster share a biological input. Counts of model answers
therefore exceed the number of independent samples. Reference labels come from curators or study authors.
The longitudinal ClinVar case follows changes in submitted classifications, and the ClinVar and VBO fault
controls test deliberately altered records. These designs do not measure natural error frequencies.
[LLM benchmark](../evaluation/llm_benchmark/README.md) · [ClinVar](../examples/clinvar_germline/README.md) · [VBO](../examples/vbo_canine/README.md)

Independent experts have yet to label the 60-claim extraction sample, adjudicate the 190-case ClinVar
packet or audit a sample of admitted records. Six models reviewed the ClinVar packet, with disagreements
between them. The audit tooling, blinded review kits and model judgments are available. Human time
savings and final curation quality remain unmeasured. [Expert-review kit](../evaluation/clinvar_review/README.md) · [Evaluation roadmap](AI_VALIDATION_ROADMAP.md)

Offline replay rebuilds benchmark scores and figures from frozen model answers, agent episodes and pinned
sources. Fresh model calls, literature acquisition and expert review are separate evaluations. The
BioCuration-Bench and ACMG examples run from the repository with the EvidPort revision listed in their
guides. The package includes the core validator, schema and built-in profiles.
[Reproduction contract](ENGINEERING.md#reproduction)
