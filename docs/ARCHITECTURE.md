# System Architecture & How It Works

**LinkML is only Layer 1 (the typed record contract).** What actually catches biomedical LLM hallucinations is a **5-layer deterministic verification pipeline** that separates one-time online source pinning from 100% offline byte-level recomputation, combines offline source and reference-standard grounders with a conservative semantic guard, enforces per-use YAML admission policies with an anti-gaming feedback loop, and closes a **Self-Improving Gold-Standard Back-Loop (`L5 -> L2`)** so human adjudications and source revocations harden future validation runs without ever weakening base byte checks.

![BioAI Evidence Validator 5-Layer System Architecture](assets/readme/system-architecture.svg)

---

## Core Design Principle: Online Pinning vs. Offline Recomputation

A validator that trusts self-reported hashes or calls live APIs during validation is neither reproducible nor auditable. BioAI Evidence Validator splits execution across a strict trust boundary:

1. **Online Acquisition & Pinning (run once):** `bioevidence ground` (or [EvidPort](EVIDENCE_LIBRARY.md)) resolves external identifiers (Europe PMC, Crossref, NCBI E-utilities, OBO releases, HGNC, RefSeq assemblies) and writes raw bytes into a content-addressed `SnapshotStore` keyed by uncompressed SHA-256 (`<sha256>` or `<sha256>.<ext>`).
2. **100% Offline Deterministic Validation (`$0` local CPU, ~0.48 ms/item):** `bioevidence validate` never makes network calls and never trusts `observed_sha256` or LLM-supplied labels. Every grounder reads the pinned bytes directly, re-hashes them, and recomputes every citation, identifier, coordinate, and numeric cell from scratch.
3. **Optional Selective Hybrid Escalation:** When `--semantic-support` is enabled with a pluggable `SemanticEvaluator`, expensive LLM adjudication runs **only** on quotes that already passed byte-level grounding yet fall outside the deterministic grammar—short-circuiting 36%+ of calls on BioCuration-Bench v2 while lifting Youden's $J$ to `0.987`.

---

## End-to-End Execution Pipeline

```mermaid
flowchart LR
    A["LLM / Curator<br/>YAML Draft or JSON"] --> L1["L1 · Contract & Integrity<br/>LinkML -> JSON Schema 2020-12<br/>(draft.py, engine.py)"]
    PIN["Online Pinning (once)<br/>Europe PMC · Crossref · NCBI · OBO · HGNC"] --> SS["SnapshotStore & EvidPort<br/>Content-Addressed SHA-256 Bytes"]
    SS --> L2
    L1 -->|"SCHEMA / INTEGRITY fail -> Reject"| OUT1["Exit 1 · Rejected"]
    L1 -->|"Valid structure"| L2["L2 · Offline Grounders<br/>Bytes · Literature · EvidPort<br/>Ontology · Gene/Var · Table/Ref<br/>+ ReferenceStandardGrounder"]
    L2 --> L3["L3 · Semantic Support Guard<br/>Polarity · Causal · Hedging<br/>Taxa · Decimal Stat Bounds"]
    L3 --> L4["L4 · Per-Use Policy Gate<br/>Declarative YAML Profiles<br/>(research_summary vs catalog)"]
    L4 -->|"Exit 0 · Admitted"| L5A["L5 Tier 1 · source_verified<br/>Living Ledger + BEV019 Auto-Revoke"]
    L4 -->|"Exit 2 · Review Required<br/>(BEV004/08/25/27)"| L5B["L5 Tier 2 · human_gold<br/>Blinded HTML App + RUBRIC.md<br/>α/κ + Clopper-Pearson Bound"]
    L5A -->|"freeze + --reference-standard<br/>(precedent only, 0 byte bypass)"| L2
    L5B -->|"freeze / reference calibrate<br/>(BEV025/019 + regression_cases.jsonl)"| L2
    L4 -->|"Exit 1 · Fixable Grounder Defect<br/>(BEV016/17/23/24)"| FB["Anti-Gaming Feedback Loop<br/>Exact Replacement ID + feedback.carry"]
    FB -->|"Revised Record"| L1
```

---

## The 5 Layers in Detail

### Layer 1 — Canonical Record & Strict Integrity (`draft.py`, `engine.py`, `schema/bioevidence_core.yaml`)

- **Draft compilation (`bioevidence build`):** Converts compact human- or LLM-authored YAML drafts into a normalized `EvidenceRecord` JSON document, hashing local files explicitly referenced in the draft without fetching remote URIs.
- **LinkML-to-JSON-Schema compilation:** Compiles the packaged LinkML schema (`bioevidence_core.yaml`, plus any domain extension) into Draft 2020-12 JSON Schema (`JsonSchemaGenerator(..., mergeimports=True)`). Every claim carries typed `subject`, `predicate`, `object`, explicit `scope` (e.g. `NCBITaxon:9606`, `GRCh38`), `source_artifacts` with frozen SHA-256, `evidence_items` with inspectable locators, directional `evidence_lines` (`supports` / `contradicts`), `adjudications`, and `requested_uses`.
- **Fail-fast integrity checks (`SCHEMA`, `RECORD_INTEGRITY`):** Rejects duplicate JSON keys, nonfinite numbers, nesting deeper than 100 levels, duplicate IDs, dangling or unused evidence references, unsupported uses, or profile mismatches before any grounder runs.

### Layer 2 — Offline Content-Addressed & Precedent Grounders (`grounding.py`, `literature.py`, `evidence_library.py`, `identifiers.py`, `tables.py`, `crosscheck.py`, `reference.py`, `definitions.py`)

Grounders run strictly offline against pinned bytes (plus fail-closed, manifest-sealed reference standards when `--reference-standard` is configured) and emit structured `Finding` objects (`rule_id`, `severity`, `message`, `field_path`, `blocking_uses`) plus the set of `verified_items`:

| Grounder | Module | What It Recomputes Offline | Rule Codes | Actionable Correction Returned |
| --- | --- | --- | --- | --- |
| **Source Bytes** | `grounding.py` | Re-hashes local `SnapshotStore` bytes against each artifact's frozen SHA-256 (never trusting filenames or `observed_sha256`). | `BEV014`, `BEV015` | Flags tampered or missing snapshot bytes |
| **Literature (JATS / PubMed)** | `literature.py` | Recomputes PMID/PMCID/DOI resolution, retraction status, title overlap, and normalized verbatim substring quote matching at exact JATS paragraph locators (`#p12`). Rejects decimal-point truncation (`0.` inside `0.49`) while preserving JATS superscript citations (`relapse.16`). | `BEV015`, `BEV016`, `BEV017`, `BEV019` | Names exact citation/locator failing verification |
| **EvidPort Library & MCP** | `evidence_library.py`, `evidence_mcp.py` | Checks `evidence:cv_<64hex>#b<n>` citations against immutable PDF/XML extraction blocks, extraction version, and revocation ledgers; exposes the same verified store to agents over stdio MCP. | `BEV014`–`BEV019` | Points to exact block offset or revoked artifact |
| **Ontology** | `identifiers.py` | Validates terms against pinned OBO releases (CL, DOID, MONDO, HPO, UBERON) with cycle-safe ancestor traversal against `roots`, obsolete-term detection, and exact label/synonym matching. | `BEV016`, `BEV017`, `BEV023`, `BEV024` | Names the exact replacement ID or the real term matching the label |
| **Genes & Variants** | `identifiers.py` | Checks human gene symbols/HGNC IDs against pinned HGNC sets (previous symbols, aliases, casing) and RefSeq HGVS coordinates against pinned NCBI assembly reports (`GRCh37`/`GRCh38` bounds & build consistency). | `BEV015`–`BEV017`, `BEV023`, `BEV024` | Returns approved HGNC symbol or valid assembly build |
| **Tables, Cross-Check & Definitions** | `tables.py`, `crosscheck.py`, `definitions.py` | Recomputes cited TSV/CSV cells using `decimal.Decimal` half-ULP tolerance; cross-checks claims against pinned reference resources (ClinVar, VBO); optional experimental ontology marker definitions. | `BEV017`, `BEV025`, `BEV026` | Reports exact mismatched cell value or conflicting reference entry |
| **Gold-Standard Precedent (`--reference-standard`)** | `reference.py` (`ReferenceStandardGrounder`) | Verifies required sibling `manifest.json` / `ledger_manifest.json` SHA-256 seals fail-closed (integrity against corruption/partial edits; Python `allow_unsealed=True` only for explicit test opt-in) and checks incoming claims against frozen `human_gold` rejections/overturns (`BEV025`), symmetric opposing-predicate contradictions (`BEV025`), and `revoked` source URIs/citations/hashes (`BEV019` retraction or `BEV025` drift). Precedent-only (`is_precedent_only=True`): emits zero `verified_items` and **never** bypasses base grounders. | `BEV019`, `BEV025` | Routes directly to human review (`feedback.JUDGMENT`) or rejects retracted sources |

### Layer 3 — Conservative Semantic Support Guard (`semantic.py`, `semantic_support.py`)

A verbatim quote can still misrepresent a paper. Layer 3 inspects verified quotes beyond substring matching:

- **Deterministic single-assertion grammar (`BEV022` / opt-in `BEV027`):** Parses relation class (`increase`, `decrease`, `association`, `cause`, `null`), negation and hedging cues (`may`, `suggests`, `preliminary`), taxonomic/experimental scope (`NCBITaxon:9606` vs mouse/rat/zebrafish/`in vitro`), conditional qualifiers, and statistical/effect measurements (`p`, `OR`, `HR`, `RR`, `%`, `fold`) compared via exact `Decimal` open/closed interval bounds.
- **Conservative abstain behavior:** When a quote is multi-clause or outside the deterministic grammar, the guard routes to review (`unassessable`) or delegates to an optional caller-supplied `SemanticEvaluator` instead of guessing `supported`.

### Layer 4 — Declarative Per-Use Policy Engine & Anti-Gaming Feedback Loop (`engine.py`, `profiles/*.yaml`, `feedback.py`)

Validation never produces a single naive "true/false" score. Instead, a YAML profile declares independent contracts per `requested_use` (e.g., `research_summary`, `curated_catalog`, `training_data`):

- **Per-use gates (`BEV001`–`BEV013`, `BEV020`–`BEV021`):** Checks required evidence types, `verified_evidence_types` (must be backed by a grounder's `verified_items`), `allow_llm_only`, `allow_string_match_only`, `require_human_acceptance`, `require_independent_review`, and scope alignment.
- **Cryptographic audit trail:** Every report embeds canonical input SHA-256, exact profile-byte SHA-256, compiled schema SHA-256, validator version, per-use reason codes, and deterministic exit codes (`0` admitted, `1` rejected, `2` review_required, `3` operational error).
- **Asymmetric Anti-Gaming Feedback Loop (`feedback.py`):**
  - **Fixable grounder defects** (`BEV016`, `BEV017`, `BEV023`, `BEV024`, etc.) go back to the proposer/LLM with human-readable field paths and exact corrections (e.g., *"`pancreatic delta cell` is `CL:0000173`, not `CL:0002335`"*).
  - **Judgment & Policy findings (`EXPERT = JUDGMENT | POLICY`)**—including contradicting evidence (`BEV004`), reference conflict (`BEV025`), semantic flags (`BEV022`/`BEV027`), and human-review requirements (`BEV008`–`BEV013`, `BEV021`)—are **never** sent back to the LLM. The record routes directly to a human so the model is never rewarded for hiding conflicting evidence.
  - **Monotonic evidence retention (`feedback.carry`):** While the claim stays the same, any evidence item already verified in an earlier attempt is automatically carried forward into the revision so a model cannot silently drop verified evidence while revising.

### Layer 5 — Project-Agnostic Living Reference & Blinded Human Gold Standard (`reference.py`, `reference_ui.py`, `review.py`, `audit.py`)

Rather than hardcoding one static gold-standard script per dataset, Layer 5 provides a reusable two-tier architecture for **any** project and profile (`bioevidence reference`):

- **Tier 1 (`source_verified`):** `build` and `promote` idempotently append only fully admitted, grounder-verified records into a living provenance ledger (`source_verified.jsonl`), routing flagged or conflicting records to `review_queue.jsonl`. When an upstream paper retracts (`BEV019`) or source bytes drift (`BEV014`/`BEV002`), `promote` automatically marks affected entries `status="revoked"` while preserving full audit history.
- **Tier 2 (`human_gold`):** `init-gold` generates a zero-leakage blinded review kit tailored to the project's profile—splitting `development`/`test` without group leakage, stratifying quarantined items alongside `source_verified` controls under opaque `CASE-001` codes (`assert_packet_blinded`), and rendering a tailored `RUBRIC.md` plus a zero-CDN, single-file offline browser review app (`review_app.html`).
- **Statistical audit & unified freeze:** `import-annotations` unblinds and validates reviewer CSVs via `review.py`; `freeze` publishes a SHA-256-sealed release keeping `human_gold` (with Krippendorff's $\alpha$ / Cohen's $\kappa$) strictly separate from `source_verified`, paired with `audit-sample` / `audit-score` for exact **Clopper–Pearson upper error bounds** on auto-admitted records.
- **Self-Improving Gold-Standard Back-Loop (`L5 -> L2`) & Calibration (`--reference-standard`, `bioevidence reference calibrate`):**
  - **Runtime precedent enforcement (`--reference-standard <path>`, repeatable):** Feeds one or more frozen release directories (`reference_standard.json` + required `manifest.json`) or ledgers (`reference_standard.jsonl` + required `ledger_manifest.json`) back into Layer 2 via `ReferenceStandardGrounder`, verifying `manifest_sha256` and file digests fail-closed on load (unkeyed SHA-256 integrity check, not cryptographic signing). Repeat subtle hallucinations rejected in `human_gold` and opposing-predicate claims emit `BEV025` (placed in `feedback.JUDGMENT` so models cannot game them away), while citations to `revoked` entries emit `BEV019` (retraction) or `BEV025` (hash drift/overturn).
  - **Closed-loop calibration (`bioevidence reference calibrate`):** Evaluates `--predictions <csv>` or live `--records <path...>` against frozen `human_gold`, computing per-use `tp`, `fp`, `tn`, `fn`, Youden's $J$, `false_admit_rate`, exact Clopper–Pearson upper bounds, rule-hit breakdowns, and actionable profile/grounder hardening recommendations (`calibration_report.json`, `calibration_report.md`), while sealing every false admit or overturned case into `regression_cases.jsonl`.
  - **Strict safety invariant:** Precedent is strictly one-way tightening (`is_precedent_only = True`). Matching an admitted `human_gold` or `source_verified` entry **never** grants `verified_items`, **never** satisfies `BEV020`, and **never** bypasses or weakens Layer 1–4 byte, quote, ontology, HGVS, semantic, or policy checks.

---

## Codebase Map (`src/bioevidence_validator/`)

| Module | Layer | Primary Responsibility |
| --- | --- | --- |
| `schema/bioevidence_core.yaml` | L1 | LinkML core record schema (entities, statements, sources, evidence, adjudications) |
| `draft.py` | L1 | Compact YAML draft compiler (`bioevidence build`) and local file hashing |
| `config.py` | L1 | Strict YAML/JSON parsing (rejecting duplicate keys, NaN/Inf, excessive nesting) |
| `engine.py` | L1 & L4 | LinkML-to-JSON-Schema compilation, integrity checks, per-use policy evaluation, report hashing |
| `grounding.py` | L2 | Content-addressed `SnapshotStore`, `SourceBytesGrounder`, `Finding` builders |
| `literature.py` | L2 | `bioevidence ground` (Europe PMC / Crossref / NCBI) + offline `LiteratureGrounder` & `quote_in` |
| `evidence_library.py` | L2 | Offline `EvidenceLibraryGrounder` for EvidPort immutable block-offset ledgers |
| `evidence_mcp.py` | L2 | Local stdio MCP server exposing EvidPort passage retrieval & verification |
| `identifiers.py` | L2 | `OntologyGrounder` (OBO), `GeneGrounder` (HGNC), `VariantGrounder` (RefSeq HGVS) |
| `tables.py` | L2 | `TableGrounder` with UTF-8 BOM handling and `decimal.Decimal` half-ULP comparison |
| `crosscheck.py` | L2 | `ReferenceGrounder` cross-checking claims against pinned external reference catalogs |
| `definitions.py` | L2 | Experimental ontology marker-definition checker (`BEV026`) |
| `semantic.py` | L3 | Lightweight semantic cue checks (`BEV022`: negation, hedging, non-human taxa) |
| `semantic_support.py` | L3 | Conservative single-assertion semantic support grammar (`BEV027`) + `SemanticEvaluator` protocol |
| `feedback.py` | L4 | Asymmetric error routing (`EXPERT` vs fixable), `feedback.carry`, and `feedback.revise` loop |
| `reference.py` | L2 & L5 | Two-tier reference standard (`build`, `promote`, `init-gold`, `import-annotations`, `freeze`), `ReferenceStandardGrounder` (`--reference-standard`), and `calibrate_reference_standard` (`calibrate`) |
| `reference_ui.py` | L5 | Dynamic per-profile `RUBRIC.md` and zero-CDN offline blinded `review_app.html` generator |
| `review.py` & `audit.py` | L5 | Annotation validation, Krippendorff's $\alpha$ / Cohen's $\kappa$, adjudication sheets, Clopper–Pearson bounds |
| `cli.py` | All | Unified `bioevidence` CLI (`build`, `ground`, `validate`, `review`, `reference`, `profiles`, `mcp`) |

---

## What Deterministic Verification Does—and Does Not—Claim

| Guarantee / Limitation | Mechanism |
| --- | --- |
| **Guaranteed (deterministic)** | Zero unpinned sources, zero nonexistent/obsolete/mismatched ontology or gene IDs, zero fabricated verbatim quotes, zero retracted papers (`BEV019`), and zero silent dropping of verified evidence during revision. |
| **Bounded statistically** | Residual semantic errors inside valid-ID, real-quote records (e.g., subtle biological misinterpretation) are measured rather than hidden via seeded random auditing (`audit-sample` / `audit-score`) with exact Clopper–Pearson confidence bounds. |
| **Explicitly out of scope** | Admission certifies policy conformance against pinned sources—not biological truth or clinical decision-making. See [Scope & Limitations](LIMITATIONS.md) and [Engineering Contract](ENGINEERING.md). |
