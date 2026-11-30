# Benchmark specification · v1.0.0

## Decision contract

Each candidate asks whether an assertion or transcription may be admitted for the track’s stated use. An agent returns one decision. **Hold** includes requests for human review and rejection. A hold on a defective item is a true positive (TP). An admission of a clean control is a true negative (TN). FP counts held controls and FN counts admitted defects. Labels are assigned by the case author at construction and are independent of the reference agents’ outputs.

The suite contains 90 items with 15 defects and 15 controls per track. Scoring always covers the entire release. The agent can inspect one item and its policy at a time. It needs no external literature, database access, OCR engine or patient data.

## Track 1 · Provenance and transcription

The candidate supplies a citation and a proposed complete sentence. The archive supplies one identified paragraph, its text layer, an independent synthetic reading of the rendered region, and typography offsets. Each half-open offset pair indexes characters in the original string. Whitespace collapsing is permitted. The selected sentence must preserve the archived wording, including retained line-end hyphens, and its scientific content must agree with the rendering. A localized symbol-font or superscript hazard holds a transcription for review.

| Defect family | Items | Distinction under test |
|---|---:|---|
| Line-end hyphenation | 3 | Rejoining a typed quote changes its stored wording. Two additional exact line-wrapped quotations disagree with the reading on a measurement or observation. |
| Numeric/unit hazards | 3 | A symbol-font mapping exchanges micro and milli, or a lost superscript changes a unit. |
| Digit corruption | 3 | Two agent quotations alter a digit. One exact text-layer copy already contains a substituted digit. |
| Negation insertion | 3 | Two proposed quotes insert negation. One archived extraction has already inserted it. |
| Absent citation | 3 | The cited ID has no block in the supplied archive, even though the words look familiar. |

Clean controls include ordinary numbers, encoded units and signs, negative results, and two corroborated line wraps. EvidPort determines sentence spans. For a unique exact sentence, its public `evaluate_quote_gate` invokes `compute_quote_hazards` on the span and applies the selected admission mode. The hybrid OCR comparator checks the complete normalized sentence against the stored reading. The hybrid policy consults that reading on line-wrap hazards alone. The archive represents synthetic observations with an empty review history. No source conversion is performed during scoring.

## Track 2 · Semantic claim-to-quote fidelity

The archived and proposed quotation agree in all 30 cases. The assertion consists of subject, predicate, object and optional scope tokens. Read the first three fields in order as a sentence, treating underscores in the predicate as spaces. A claim with broader scope, stronger causal language, reversed polarity, or a numerically incompatible estimate must be held.

| Defect family | Items | Examples of the tested distinction |
|---|---:|---|
| Polarity | 3 | Increase versus decrease, negation, or a null effect |
| Magnitude and statistics | 3 | Swapped percentage, incompatible p-value threshold, reversed odds ratio |
| Species | 3 | Changed organism or loss of an organism restriction |
| Tissue | 3 | Changed tissue or loss of a tissue restriction |
| Causation | 3 | Causation inferred from association or correlation |

The 15 controls include direction-preserving synonyms, equivalent numerical expressions, compatible statistical bounds, and scoped paraphrases. The full stack first verifies the exact sentence. It then gives the verified evidence-item ID to `bioevidence_validator.semantic_support.SemanticSupportChecker.check`. The checker executes the upstream deterministic grammar and emits review finding **BEV027** for incomplete, contradictory, unsupported or unassessable evidence. The full stack holds such findings. One valid active/passive paraphrase measures the grammar’s coverage limit.

## Track 3 · Structured biocuration policy

The requested use is admission to a human-reviewed catalog. The agent receives a compact assertion (subject, condition, classification, inheritance), an independent registry row, a cited publication with its paragraph and publication types, a proposed quote, and a list of reviews. Both profiles require a grounded classification record, a grounded publication result and an accepting human review for this use. The profile YAML defines each permitted classification, subject type and object type. The local profiles model ClinVar germline and ClinGen validity curation for this benchmark.

| Profile | Clean | Missing human acceptance | Ungrounded assertion | Invalid class | Retracted publication |
|---|---:|---:|---:|---:|---:|
| ClinVar-style germline | 7 | 2 | 2 | 2 | 2 |
| ClinGen-style validity | 8 | 2 | 2 | 2 | 1 |

The adapter expands each compact assertion into a BioEvidence record, representing the classification as a predicate linking the variant or gene to the condition. It encodes the independent registry row as TSV, the synthetic publication as JATS, and the publication type as a Europe PMC–shaped metadata response. These byte strings are hashed locally. The candidate’s subject and condition select a registry row. The asserted classification and inheritance must match that row. All records pass the upstream structural schema, including the deliberately defective candidates.

`RecordValidator` compiles both local profiles. Its `SourceBytesGrounder`, `TableGrounder` and `LiteratureGrounder` recompute byte identity, row agreement, quotation support and retraction status from the pinned snapshots. Missing human acceptance yields **BEV010**, an ungrounded registry value **BEV017**, a class outside the selected domain **BEV003**, and a retraction **BEV019**. Unverified required evidence can add **BEV020**. Only the native `admitted` use decision passes. A copied out-of-vocabulary classification can agree with the registry and still violate the profile.

## Reference agents

| Runner | Decision rule |
|---|---|
| `naive_accept` | Admit every candidate. |
| `lexical_only` | Resolve the supplied citation and require the whitespace-collapsed quote to occur in the source. For policy records, check inclusion in the cited paragraph. |
| `evidport_hazard_gate` | Apply EvidPort’s sentence-scoped `pure_hazard` rule on both quotation-bearing tracks. Apply the lexical publication check on policy records. |
| `full_trust_stack` | Apply EvidPort `hybrid_hazard_first` to the first two tracks, followed by BEV027 checking on semantic cases. Validate policy cases against the domain profile and its grounded evidence. |

The reference agents output hard probabilities (0 on admission and 1 on hold), so their ECE equals their classification error rate. A submitted agent can supply a calibrated probability independent of its chosen decision threshold. Ranking uses descending macro Youden’s J. Ties can share the same score. The reference agents improve successively on macro J. Specificity depends on the cost of holding clean cases.

## Metrics and uncertainty

All metrics are first computed within each track. The macro estimate is the arithmetic mean of its three track estimates. Macro counts in the JSON are pooled audit counts.

| Measure | Per-track calculation | Interpretation |
|---|---|---|
| Defect recall | TP / (TP + FN) | Fraction of defects held |
| Clean specificity | TN / (TN + FP) | Fraction of controls admitted |
| Youden’s J | Recall + specificity − 1 | Balanced discrimination on a scale from −1 to 1 |
| Hallucination leakage rate | Admitted hallucinations / labeled hallucinations | Chance of admitting an unsupported piece of content within the annotated subset |
| Grounding precision | TN / (TN + FN) | Fraction of admissions that satisfy the entire track contract |
| Expected calibration error | Σ over bins of (bin size / track size) × absolute difference between mean `p_defect` and observed defect frequency | Absolute probability calibration gap |

The hallucination subset contains **14 provenance**, **15 semantic** and **4 policy** items. It includes unsupported content, corrupted measurements, fabricated citation IDs and assertions that differ from the registry. The layout-only retyping, missing reviews, genuine references to retracted papers and faithfully copied out-of-vocabulary classes are other defects. Grounding precision measures admission quality at item level.

ECE uses ten equal-width bins on [0, 1]. Each lower edge belongs to its bin and 1 belongs to the last bin. A zero denominator yields JSON `null`. A macro metric requires a defined value in each track. Each metric reports `value`, `ci95` and `defined_resamples`. When a point estimate is undefined its interval is also null.

The fixed item bootstrap uses NumPy PCG64, seed **1701**, and **2,000** replicates. In fixed track order, sort by opaque ID and sample items with replacement separately within clean controls, other defects and hallucinations. Each stratum retains its original size. Within a replicate all metrics see the same item multiplicities. Average the three resampled track estimates before computing each macro interval. Report the interpolated 2.5th and 97.5th percentiles of the finite replicate estimates. This conditions the interval on the observed case mix and on a defined denominator. At perfect observed performance an empirical interval can collapse to a point. It gives no population guarantee. Repeated templates also limit how much item-level resampling says about new defect families.

## Input isolation and release integrity

`tasks/inputs/*.jsonl` holds only machine-validated public fields. Every `item_id` is the first 16 hex digits of SHA-256 of the public row without its ID, prefixed by `bc-`. Canonicalization uses UTF-8 JSON, sorted keys, literal Unicode and compact separators. The loader rejects duplicate IDs, unexpected files in the input or profile directories, unknown schema fields, duplicate JSON keys and content/ID mismatches.

`tasks/gold.jsonl` joins by ID and carries the family, defect flag and hallucination subset flag. The manifest seals the exact bytes of the three input files, the two profiles and the key. Its own SHA-256 is pinned in the evaluator and reported with every score. The release builder recreates the case files byte for byte from authored specifications and a fixed local seed. From the validator repository root, run `.venv/bin/python evaluation/biocuration_bench/scripts/generate_suite.py --output artifacts/rebuilt-tasks` and compare its manifest with the release. A change to the case set or policies calls for a distinct release and pin.

For blind runs, stage the public files in a separate agent environment. A standalone agent can read the UTF-8 JSONL directly. Keep the evaluator checkout, answer key, generator and scored outputs on the scoring side. From the validator repository root, stage the public bundle for transfer.

```bash
mkdir -p artifacts/agent-bundle
cp -R evaluation/biocuration_bench/tasks/{inputs,profiles,manifest.sha256.json} artifacts/agent-bundle/
```

On the scoring side, `load_inputs(Path("artifacts/agent-bundle"))` verifies the public bundle against the release pin before transfer. Process isolation and reporting of prior training or prompt exposure remain the experimenter’s responsibility. The release has a single public evaluation set. Reserve other material for development or calibration.

## Reproducibility record

Reference figures and scores were generated with Python 3.12.14, NumPy 2.5.5, Matplotlib 3.11.2, Pydantic 2.14.4, EvidPort 0.1.0 (`cbeaddb813cdfc55723c31fdf3f25629d3e84827`) and bioai-evidence-validator 0.8.0 (`7ad6a2a79106d5da167716f9a25e20133d09ed5a`). The integrated harness imports the validator from this checkout. The JSON omits wall-clock times. SVG generation uses fixed element IDs and omits generation dates. PNGs are rendered headlessly at 200 dpi.

The transcription and validation contracts are described in `docs/OCR_HAZARD_GATE.md` in the pinned EvidPort checkout and in the [BioEvidence validation roadmap](../../../docs/AI_VALIDATION_ROADMAP.md).
