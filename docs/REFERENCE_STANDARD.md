# Two-Tier Reference & Gold-Standard Layer

The `bioevidence reference` workflow builds, maintains, reviews, freezes, and feeds back project-specific reference datasets across any biological domain without blurring automated provenance verification into independent human evaluation—and without ever weakening base byte-level verification.

![Two-Tier Reference and Gold-Standard Architecture](../examples/reference_layer/assets/reference-layer-overview.svg)

## Epistemic separation: two tiers, never conflated

Scientific curation projects routinely need both high-throughput verified reference assertions and held-out human gold labels. Treating machine-admitted assertions as "gold standard" inflates benchmark accuracy and hides shared blind spots. BioEvidence separates them into two explicit tiers:

| Tier | Identifier | How an entry enters | What it proves |
|---|---|---|---|
| **Tier 1** | `human_gold` | Blinded human reviewers independently label `mapping_label` and `admission_label` without seeing validator verdicts, rule codes, model names, or routing strata; disagreements are resolved with recorded adjudications | Independent human evaluation reference suitable for held-out method scoring (`bioevidence review score`) |
| **Tier 2** | `source_verified` | Deterministic `RecordValidator` + configured source grounders confirm `admission_status == "admitted"`, zero blocking/review findings, and verified source bytes/quotes | Machine-verified provenance against pinned primary sources (EvidPort block citations, OA JATS XML, registry snapshots); **never** labeled `human_gold` |

Both tiers carry canonical SHA-256 bindings (`record_sha256`, `profile_id`, `profile_sha256`, `requested_use`, `group_id`) so labels and ledger entries cannot silently drift across profile versions or tasks.

---

## Layer A — Living `source_verified` ledger (`build` & `promote`)

### Initial build

`bioevidence reference build` validates a JSON file, JSONL stream, or directory of `.json`/`.yaml` records (including compact drafts) against an explicit profile and optional grounders:

```sh
bioevidence reference build records.jsonl \
  --profile literature-claim \
  --snapshot-dir snapshots \
  --output-dir reference_ledger
```

- **Promoted to `reference_standard.jsonl` (`tier: "source_verified"`, `status: "active"`)**: Only `(record, requested_use)` pairs where `admission_status == "admitted"`, no error or review finding blocks that use, and—whenever grounders are configured—at least one verified source artifact or quote check succeeded.
- **Routed to `review_queue.jsonl`**: Conflicted, ungrounded, retracted, or policy-gated pairs (`BEV004`, `BEV015`, `BEV019`, `BEV020`, `BEV021`, `BEV022`, `BEV025`, `BEV027`, etc.) with exact `reason_codes` and `findings_summary`.
- **Provenance extracted per ledger entry**:
  - `record_sha256`, `profile_id`, `profile_sha256`, `requested_use`, `group_id`
  - `evidport_citations` (verbatim `evidence:cv_<64hex>#...` locators)
  - `publication_uris` (canonical `doi:`, `pmid:`, `pmcid:` identifiers)
  - `verified_quotes`, `source_hashes`, `grounders`, `semantic_support_status`, `recorded_at`
- **`ledger_manifest.json`**: Records active and revoked counts by tier and use, `profile_sha256`, and file SHA-256 digests.

### Idempotent incremental promotion & automatic revocation

As new papers, EvidPort stores, or database snapshots arrive, `bioevidence reference promote` updates an existing ledger without duplicating `(record_sha256, profile_sha256, requested_use)` entries—and re-sweeps active entries against refreshed source snapshots:

```sh
bioevidence reference promote new_batch.jsonl \
  --output-dir reference_ledger \
  --profile literature-claim \
  --snapshot-dir refreshed_snapshots
```

If a previously admitted source is later retracted (`BEV019`) or its snapshot hash drifts (`BEV002` / `BEV014`), `promote` flips the existing entry from `status: "active"` to `status: "revoked"` and records `revocation_reason` in place rather than silently deleting audit history.

---

## Layer B — Blinded human gold-standard kit (`init-gold` & `import-annotations`)

### Generating a project-tailored blinded packet

`bioevidence reference init-gold` turns candidate records and ANY BioEvidence profile into a ready-to-distribute human review kit plus private maintainer unblinding files:

```sh
bioevidence reference init-gold candidates.jsonl \
  --profile community/profiles/gene-disease-validity/profile.yaml \
  --snapshot-dir snapshots \
  --output-dir gold_kit \
  --review-size 40 \
  --calibration-size 8 \
  --control-ratio 0.25 \
  --seed 20260925
```

1. **Zero group leakage**: Records sharing a `group_id` (defaulting to `statement.subject.id` so every alias or claim on the same gene, variant, or concept stays together) are assigned as an indivisible unit to either `development` (`calibration` badge in the UI) or `test`.
2. **Stratified control mixing**: Mixes quarantined (`review_required` / flagged) groups with `source_verified` (`admitted`) controls in seeded random order and mints opaque `CASE-001`… codes so reviewers cannot infer how the engine routed a case.
3. **Generated artifacts**:
   - `reviewer_packet/packet.json` — strictly blinded case payload (verified free of `overall_status`, `admission_status`, `findings`, `reason_codes`, `tier`, `stratum`, and model names).
   - `reviewer_packet/RUBRIC.md` — rendered by `render_project_rubric()` directly from `profile["uses"]`, documenting the two independent annotation questions (`mapping_label` and `admission_label`), exact per-use evidence contracts, blinding rules, and handling of genuine uncertainty.
   - `reviewer_packet/review_app.html` — rendered by `render_review_app()` as a **single-file, zero-backend, 100% offline web application** (no CDN scripts, no external fonts, `</script>`-escaped JSON payload).
   - `reviewer_packet/blinded_annotations.blank.csv` — spreadsheet fallback with identical blinded columns.
   - `maintainer/key.json`, `maintainer/predictions.csv`, `maintainer/manifest.draft.json` — private unblinding key and baseline predictions formatted for `bioevidence review score` and `audit-sample` (withhold `maintainer/` from reviewers).

### Annotating in `review_app.html`

Reviewers open `reviewer_packet/review_app.html` directly in any local browser (offline):

- Enter `Reviewer ID`, `Qualification`, and ISO-8601 `Annotation Date` in the top bar; toggle the **Project Rubric** drawer (`r` or `?`) at any time.
- Filter or search cases in the left sidebar (`j`/`n` next case, `k`/`p` previous case, `1`/`2`/`3` for `mapping_label`: `correct` / `incorrect` / `uncertain`).
- Inspect the proposed statement, pinned source hashes, and verbatim quotes (with highlighted `evidence:cv_...` EvidPort block badges and one-click locator copy).
- Record separate rationales for `mapping_label` and each `requested_use`'s `admission_label` (`admitted` / `review_required` / `rejected`), check cited `evidence_refs_json`, and export RFC-4180 `blinded_annotations.csv` (or import an earlier CSV to resume; progress autosaves in `localStorage` keyed by `profile_sha256` alongside automatic active per-case `minutes_spent` timing).

### Unblinding and checking independent reviews

When reviewers return their signed `blinded_annotations.csv` files, the maintainer unblinds and validates them against `maintainer/key.json`:

```sh
bioevidence reference import-annotations reviewer_a.csv \
  --key gold_kit/maintainer/key.json \
  --output gold_kit/maintainer/annotations.csv

bioevidence reference import-annotations reviewer_b.csv \
  --key gold_kit/maintainer/key.json \
  --output gold_kit/maintainer/annotations.csv
```

`import-annotations` rejects unknown case codes, incomplete rows, invalid labels, or duplicate imports from the same reviewer, and validates the combined canonical `annotations.csv` through `bioevidence review check`. Measure inter-reviewer agreement and resolve disagreements before freezing:

```sh
bioevidence review agreement gold_kit/maintainer/annotations.csv
bioevidence review adjudication-sheet gold_kit/maintainer/annotations.csv \
  --output gold_kit/maintainer/adjudications.csv
```

See [GOLD_STANDARD.md](GOLD_STANDARD.md) for adjudication and held-out scoring rules.

---

## Unified two-tier freeze & Clopper–Pearson error bounds (`freeze`)

`bioevidence reference freeze` seals resolved `human_gold` labels together with active `source_verified` ledger entries (and optional random-sample audit results from `bioevidence review audit-sample` / `audit-score`) into an immutable release:

```sh
bioevidence reference freeze \
  --ledger reference_ledger \
  --annotations gold_kit/maintainer/annotations.csv \
  --adjudications gold_kit/maintainer/adjudications.csv \
  --dataset-id my-project-ref \
  --version 1.0.0 \
  --frozen-at 2026-12-01T00:00:00Z \
  --output-dir frozen_release
```

- Writes `reference_standard.json` and SHA-256 `manifest.json`.
- Keeps `tier: "human_gold"` and `tier: "source_verified"` counts and entries strictly partitioned—never upgrading unreviewed records to `human_gold`.
- Embeds pre-adjudication agreement statistics (Krippendorff's α, 95% bootstrap interval, and two-rater Cohen's κ) and, when audit files are supplied, the exact one-sided 95% Clopper–Pearson upper error bound on auto-admitted `source_verified` records.

---

## Layer C — Self-Improving Gold-Standard Back-Loop (`--reference-standard` & `calibrate`)

Freezing a release is not a dead-end archive. Layer 5 closes a deterministic `L5 -> L2` flywheel so every human adjudication, source revocation, and false-admit audit automatically hardens future validation runs.

### 1. Enforcing frozen precedent in Layer 2 (`--reference-standard`)

Pass `--reference-standard <path>` (repeatable, supporting layered shared and project standards via `--reference-standard <path>` or `--reference-standard=<path>`) to `bioevidence validate` (as well as `bioevidence reference build`, `promote`, `init-gold`, and `calibrate`), or instantiate `ReferenceStandardGrounder.from_path(path)` in Python:

```sh
bioevidence validate candidate.json \
  --profile literature-claim \
  --snapshot-dir snapshots \
  --reference-standard shared_frozen_release \
  --reference-standard project_frozen_release/reference_standard.json
```

`ReferenceStandardGrounder` accepts a frozen release directory (`reference_standard.json` + required `manifest.json`), a `reference_standard.json` file (with required sibling `manifest.json`), or a living `reference_standard.jsonl` ledger (file or directory + required sibling `ledger_manifest.json`). Both the manifest's canonical `manifest_sha256` seal and the target file's SHA-256 entry in `files` are verified **fail-closed** on load—raising `ValueError` if the sibling manifest, `manifest_sha256`, or file digest is missing or mismatched (`CLI --reference-standard` is always fail-closed; Python callers can load unsealed test fixtures only by passing `allow_unsealed=True`). Note that unkeyed SHA-256 seals verify **integrity** against accidental corruption or partial edits, not cryptographic authenticity against an adversary who rewrites both the release and its manifest. On every incoming record it runs three deterministic checks:

1. **Human-Gold Rejection / Overturn Memory (`BEV025`, severity `review`):** Matches incoming claims against `human_gold` entries where `admission_label == "rejected"` or `mapping_label == "incorrect"`—by canonical `record_sha256` (for an overlapping `requested_use`), canonical `(subject.id, predicate, object.id)` with compatible scope, or normalized `(source_uri_or_sha256, extracted_text)`—emitting `BEV025` with the `human_gold` `entry_id`, verdict, and reviewer rationale. Because `BEV025` belongs to `feedback.JUDGMENT`, agentic feedback loops route it straight to a human rather than letting an LLM reword around it.
2. **Gold / Reference Polarity Contradiction (`BEV025`, severity `review`):** Checks `(subject.id, object.id)` against symmetric opposing predicates (`OPPOSING_PREDICATE_PAIRS`—covering `sensitivity`/`resistance`, `pathogenic`/`benign`, `increases`/`decreases`, `activates`/`inhibits`, `supports`/`refutes`, `associated_with`/`not_associated_with`, `not_`/`does_not_` prefixes, and custom `opposites`) across `human_gold`-admitted and active `source_verified` entries.
3. **Revoked Reference Source Memory (`BEV019` / `BEV025`):** Flags any incoming record citing a canonical source identifier (`pmid:`, `pmcid:`, `doi:`, `evidence:cv_<64hex>#...`) or `sha256` marked `status == "revoked"` in the reference standard—emitting `BEV019` (`error`, rejected) when revoked for retraction or `BEV025` (`review`) when revoked for hash drift or overturn.

> [!IMPORTANT]
> **Strict Safety Invariant (One-Way Tightening Only).** `ReferenceStandardGrounder` sets `is_precedent_only = True` and never adds items to `verified_items`. Matching an admitted `human_gold` or active `source_verified` entry **never** bypasses or weakens Layer 1–4 schema/integrity checks, `SnapshotStore` byte re-hashing (`BEV014`), quote/locator checks (`BEV017`), ontology/HGNC/HGVS checks, semantic support (`BEV022`/`BEV027`), `verified_evidence_types` (`BEV020`), or profile human-review rules.

### 2. Closed-loop calibration & sealed regression guard (`bioevidence reference calibrate`)

`bioevidence reference calibrate` (Python API: `calibrate_reference_standard(...)`) scores baseline `--predictions <csv>` or live `--records <path...>` against frozen `human_gold` labels:

```sh
bioevidence reference calibrate frozen_release \
  --records candidates.jsonl \
  --profile literature-claim \
  --snapshot-dir snapshots \
  --reference-standard frozen_release \
  --confidence 0.95 \
  --output-dir calibration_out
```

Optional flags include `--split {all,calibration,development,test}` (default `all`), `--method <name>`, `--calibrated-at <iso8601>`, `--overwrite`, and all shared validation/grounder flags. It writes three deterministic artifacts in `--output-dir`:

- **`calibration_report.json`** — Overall and per-`requested_use` metrics against `human_gold` (`n_gold`, `tp`, `fp` false admits, `tn`, `fn` false rejects, `precision`, `recall`, `specificity`, `youden_j`, `false_admit_rate`, `admitted_error_rate`), exact one-sided **Clopper–Pearson upper error bounds** (`audit.clopper_pearson_upper`), `rule_code_breakdown` (`on_fp`, `on_fn`, `on_tn`), and actionable policy/grounder hardening `recommendations` (e.g., enabling `--reference-standard`, `allow_llm_only: false`, `allow_string_match_only: false`, `verified_evidence_types`, `--semantic-support`, `--snapshot-dir`, or `require_human_acceptance`).
- **`calibration_report.md`** — Human-readable calibration table, error bounds, and hardening checklist for PR or release review.
- **`regression_cases.jsonl`** — Every `human_gold` false-admit or overturned case sealed with its `record_sha256`, gold labels, and `expected_backloop_rule_ids` (`BEV025` or `BEV019` for retraction revocations) as a replayable CI regression benchmark.

In [Research Orchestrator](https://github.com/NingyuSUN/research-orchestrator), setting `reference_standard` under `[validator]` automatically passes `--reference-standard=<path>` on every `ro check-evidence`, `ro gate`, and `ro run` invocation.

---

## Worked 3-domain offline demo & closed back-loop flywheel

See [`examples/reference_layer/`](../examples/reference_layer/README.md) for a reproducible offline walkthrough running the same `bioevidence reference` engine and `review_app.html` UI across three distinct biomedical curation domains:

1. **Biomedical Literature Curation** (`literature-claim` profile with pinned JATS quotes, `evidence:cv_...` EvidPort block citations, and incremental `BEV019` retraction auto-revocation).
2. **Clinical Variant Triage** (`clinvar-germline` profile separating single-submitter, multi-submitter, expert-panel, and conflicting germline variant classifications).
3. **ClinGen Gene–Disease Validity** (`gene-disease-validity` community profile separating `research_summary` auto-promotion from human-gated `curated_catalog` review).
4. **Round-2 Closed Back-Loop & Calibration Flywheel** (re-validating a repeat subtle hallucination -> `BEV025`, an opposing-polarity claim -> `BEV025`, and a revoked retracted source -> `BEV019` with `--reference-standard`, plus running `bioevidence reference calibrate` across the `n_gold = 5` synthetic literature set—`1` negative gold unit—to cut false admits from `1 -> 0` with `recall 0.50 -> 0.25` after `BEV019` post-freeze retraction revocation and seal `regression_cases.jsonl`).
