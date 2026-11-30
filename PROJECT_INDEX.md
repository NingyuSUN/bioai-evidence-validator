# BioAI Evidence Validator — project index

## README and scope guide — 2026-11-30

The [README](README.md) now pairs a runnable v0.9.0 example with diagrams of the
validator, its six grounders and the three offline showcases. The
[limitations guide](docs/LIMITATIONS.md) documents metric denominators, the failed
external marker check, clinical scope and pending expert review.

The 63 repository, community-profile and distribution tests passed locally, along
with the public-tree scan, Ruff and mypy. The tagged quickstart record returned
`review_required` (BEV008) in the CLI and Python. All three SVGs rendered at 2×.
MkDocs was absent from the repository environment, so the strict build was skipped.

The revised README diagrams use 960 px canvases with a minimum font size of 13 px.
All three were rendered and checked for clipping and overlap at 860 px wide.

## Integrated offline showcases — 2026-11-30

The `feat/consolidate-bench-and-acmg` worktree adds two MIT-licensed showcases to the
validator checkout at `7ad6a2a`. Both use the local BEV027 implementation and the
span-aware quote checks in EvidPort `cbeaddb813cdfc55723c31fdf3f25629d3e84827`.

| Source snapshot | Measured result |
|---|---|
| [BioCuration-Bench v1.0.0](evaluation/biocuration_bench/README.md), imported from `78d5ea9`. The [manifest](evaluation/biocuration_bench/tasks/manifest.sha256.json) seals 90 items across provenance, semantic fidelity and curation policy. | `full_trust_stack` achieved macro Youden’s J **0.933**, recall **95.6%**, specificity **97.8%** and hallucination leakage **4.8%**, compared with **100%** for `naive_accept`. [Reference scores](evaluation/biocuration_bench/results/baseline_leaderboard.json) |
| [ACMG/AMP Evidence-Grounded Clinical Variant Triage v0.1.0](examples/acmg_triage/README.md), imported from `0b5344f`. The engine applies 15 criterion codes and exports a Markdown evidence card and JSON audit. | On 28 synthetic cases, five-class agreement rose from **22/28 to 28/28**. EvidPort, BEV027 and study eligibility checks quarantined seven invalid claims. False pathogenic or likely pathogenic calls on the six adversarial cases fell from **6/6 to 0/6**. [Cases and authored labels](examples/acmg_triage/src/acmg_triage/data/benchmark.yaml) |

The leaderboard, figures and scores reproduced byte for byte. The strict MkDocs build
serves the [static leaderboard](evaluation/biocuration_bench/docs/leaderboard/index.html)
at `leaderboard/`. The wheel and source archive contain the core package, schema, profiles
and packaging metadata. Both showcases run from source. Their measurements describe
authored synthetic cases. Clinical accuracy remains unmeasured.

Local verification on Python 3.12.14 passed 778 core tests, 29 BioCuration-Bench tests
and 155 ACMG tests, with zero failures or skips. The core run exercised the real MCP
stdio round trip. The golden contract fixture retained its original SHA-256. Ruff, mypy,
the public-tree and distribution scans, and the installed-wheel CLI checks passed.

The existing CI matrix exercises the core against its published EvidPort pin. The showcase
commands in the two READMEs use the newer local revision above. At verification time, the
latest advertised EvidPort main was `ca2235e`, the parent of that revision.

## Semantic support and gene–disease validity — 2026-11-30

The `feat/semantic-and-clingen` worktree contains the Unreleased implementations for
[#31](https://github.com/NingyuSUN/bioai-evidence-validator/issues/31) and
[#8](https://github.com/NingyuSUN/bioai-evidence-validator/issues/8).

- [Semantic support](docs/SEMANTIC_SUPPORT.md) is an opt-in review check for
  language, scope and numeric agreement between a claim and each verified supporting
  quote. It works with pinned literature snapshots, the EvidPort library and its
  local MCP consumer. An optional Python evaluator can report on inconclusive
  wording. An external judgment alone still routes to review. BEV027 is a review
  finding and follows the feedback loop's human-review route.
- The [gene–disease validity profile](community/profiles/gene-disease-validity/README.md)
  represents the seven ClinGen-style classifications and defines admission to a
  research summary and a human-reviewed catalog. Its synthetic cases exercise both
  admitted and held outcomes for each use.
- These synthetic checks establish engineering behavior. Measuring accuracy on
  published claims requires expert labels. The profile records assigned
  classifications and their provenance as part of a curation workflow.

Local verification on Python 3.12 with the pinned EvidPort revision passed 778
tests with zero failures or skips, including the 35 golden contract tests and
the real stdio round trip. Ruff, mypy, the public-tree scan and the wheel and
source archive scans passed.

## Golden contract vectors — 2026-11-27

Merged onto local `main` from `feat/golden-contract-vectors`; exercises the validator and the installed local EvidPort against 32 synthetic
vectors covering citation syntax, publication identity, quote admission and advisory memory. The suite also checks
the fixture's raw SHA-256, accepted identity rule versions and memory code mapping.
[Golden fixture](tests/fixtures/golden_contract_vectors_v1.json) and [contract tests](tests/test_golden_contract_vectors.py).

Local verification passed all 698 tests (including 35 contract tests and 19 public-tree tests, 0 skipped), Ruff, mypy, the public-tree scan, and the 3-vendor Stage-5 blind panel (`3/3` accept).
The CI and installation pin is updated to EvidPort `main` (`e89d5d71741bb183323b7c0e32ddd7434e2c44c5`), which includes quote suggestions and the advisory memory ledger.

## EvidPort identity rule version 3 — 2026-11-19

Branch `identity-rule-v3`, cut from public main `d1c1fc8`. Merged to main on 2026-11-19 with
[PR #50](https://github.com/NingyuSUN/bioai-evidence-validator/pull/50) (merge commit `e635b78`), after all
ten CI jobs passed on the branch.

| Field | Scope and evidence |
|---|---|
| Date | 2026-11-19, Asia/Tokyo. |
| Purpose | Keep confirming publication identity for papers that EvidPort checks under its corrected original-file rule. EvidPort's rule version 3 (branch `identity-rule-v3` of that repository) stops refusing a PDF whose page text repeats the paper's DOI broken by the layout, and sends degree records to identity review. This validator accepted version 2 only, so every paper checked under version 3 would have been reported with BEV015, identity not confirmed. |
| Inputs and code | Public main baseline above. `evidence_library.py` accepts the rule versions it lists, 2 and 3, and no other; one parametrised synthetic test. The independent EvidPort dependency is pinned to `fa5ef4bc3db8b7c2ac416a41539ed56ab033b4e2` in CI and the installation guides; that revision reached EvidPort's main by a regular merge ([NingyuSUN/evidport#5](https://github.com/NingyuSUN/evidport/pull/5)) before this branch was merged. |
| Result and checks | A verified identity under version 2 or 3 confirms the publication as before; an unlisted version (1, 4, missing) leaves it unconfirmed. Scoring, profiles and the other identity conditions (title match, no supplement front matter, DOI equal to the pinned metadata) are unchanged. 663 tests passed locally on Python 3.12 against the pinned EvidPort revision; Ruff, mypy and the public-tree check passed. |
| Evidence locations | [Library contract](docs/EVIDENCE_LIBRARY.md), [library tests](tests/test_evidence_library.py); EvidPort's project index entry "File identity rule version 3". |
| Limits | The validator relies on EvidPort's identity check and does not repeat it. Each of EvidPort's two corrections rests on one or two real files. The pin does not include EvidPort's later quoting-by-position change, which this validator does not call. |

## Independent-reading admission route — 2026-11-18

Branch `independent-reading-route-public`, cut from public main `707099e`. Merged to main on 2026-11-18 with
[PR #48](https://github.com/NingyuSUN/bioai-evidence-validator/pull/48) (merge commit `afd6fd6`); all ten
CI jobs passed on the branch.

| Field | Scope and evidence |
|---|---|
| Date | 2026-11-18, Asia/Tokyo. |
| Purpose | Reduce the number of quotations that need a person while keeping transcription checks: accept, on request, a quotation that EvidPort admits because the PDF text layer and an independent OCR reading of the same page region agree. |
| Inputs and code | Public main baseline above. `evidence_library.py`, `evidence_mcp.py` and `cli.py` gain the opt-in `--accept-independent-reading`; synthetic tests only. The independent EvidPort dependency is pinned to `f11526816f3f74929563f3422a866e4c27459ffd` in CI and the installation guides; that revision is on the EvidPort branch `independent-reading-verification` and must stay reachable (merge it with a regular merge, or move the pin). |
| Result and checks | With the option, the validator recomputes admission from the read-only library and reports `admission_route` (`human_review` or `independent_reading`) per check; a recorded rejection or revocation still blocks. Without it, behaviour is as before, except that a quotation the MCP server admits by independent reading is `review_required` (BEV015, marked `server_route_not_accepted`) instead of a protocol disagreement. A server relabelling the route as human review, or claiming a quotation the library does not hold, is still rejected. Local test, lint and type-check results are in the commit that adds this section. |
| Evidence locations | [Library contract](docs/EVIDENCE_LIBRARY.md), [library tests](tests/test_evidence_library.py), [MCP tests](tests/test_evidence_mcp.py); EvidPort's [machine verification notes](https://github.com/NingyuSUN/evidport/blob/independent-reading-verification/docs/MACHINE_VERIFICATION.md) describe the measurement behind the route. |
| Limits | Agreement between two readings settles transcription only, and two readings can share an error; it says nothing about context, entailment or scientific support. The accuracy check reported by EvidPort covers 12 papers and its page comparisons were made by an AI assistant, not a human reviewer. The route is off by default. |

The historical entries below retain the evidence for earlier public revisions.

## Local EvidPort MCP consumer on main — 2026-11-11

This revision merges [PR #47](https://github.com/NingyuSUN/bioai-evidence-validator/pull/47),
adding the optional local stdio bridge to the public main baseline `992b0c73c8b9de7096fee3495e0a57e0ad7dcb0a`. It retrieves an exact
citation and checks the response against the original library. Existing scoring,
profiles, source review gates and frozen benchmark inputs remain unchanged.

| Field | Scope and evidence |
|---|---|
| Date | 2026-11-11, Asia/Tokyo; complete local suite verified at 17:02 JST; package-boundary checks verified at 17:08 JST; interpreter regressions verified at 17:20 JST. Exact Git and remote CI times are available from the revision and its Actions runs. |
| Purpose | Publish the local MCP consumer and its tests with portable instructions, while keeping source papers, databases and machine configuration outside the repository. Replace benchmark CLI calls' fixed temporary directory with the operating system's temporary directory and quote WSL arguments safely. |
| Inputs and code | Public main baseline above; the reviewed MCP consumer, synthetic tests and SDK 2.3.0. The independent EvidPort dependency is pinned to `65c8626185eaa3c3e9e7b60db4c17b43a545d394` in CI and the installation guides. Execution occurs in this checkout; runtime inputs remain operator-selected. Existing benchmark inputs and accepted result files are unchanged; new temporary-path tests mock every model invocation. |
| Result and checks | The public candidate passed all 42 MCP consumer cases with the locked SDK and a separately installed public EvidPort candidate, including real stdio round trips. The real-paper engineering acceptance in EvidPort covered nine distinct papers, including three manual re-imports: exact unreviewed quotations stayed review-required, while fabricated quotations and wrong source hashes were rejected. This public candidate passed all 35 offline benchmark regression cases, including eight special-character path and cleanup cases, plus 19 public-tree guard cases, the public-tree scan, Ruff, type checking (17 source files), dependency compatibility, lock consistency and the strict documentation build. The guard skips only generated Markdown links; MkDocs checks those links and private-file/path checks remain enabled. The original complete candidate suite passed 611/611 tests, with zero failures, errors, skips or test warnings and 96.20% branch-aware coverage (95% minimum). Eight later portability cases, 19 publication-tree cases and seven package cases passed separately, covering 645 distinct cases before the interpreter fix. The three added interpreter cases and all 45 MCP cases then passed, bringing the expected full matrix to 648 tests. All five environments passed all 648 tests with 96.41% coverage and no failures, skips or test warnings in [corrected PR run 42986361434](https://github.com/NingyuSUN/bioai-evidence-validator/actions/runs/42986361434) for `ab3978ac7b2019b68c5a895947484650679af83b`. All nine repository jobs and the documentation build passed; 22 frozen result groups reproduced identically. |
| Cross-platform correction | The first [PR run](https://github.com/NingyuSUN/bioai-evidence-validator/actions/runs/42984772162) passed 645 tests on Windows, while each of four Linux environments passed 644 and failed the real stdio case. Resolving the virtual-environment Python symlink selected the base interpreter. Both command-path entry points now preserve the selected executable; three real-venv subprocess regressions cover absolute, PATH and config-relative commands. Configuration-file and working-directory resolution remain unchanged. No test was skipped or weakened. The corrected PR passed all five environments; the merged revision has its own main checks. |
| Package cleanup | An initial local source archive included 103 private execution-file members despite Git ignore rules. No affected package was uploaded. Explicit build exclusions removed them; the new archive gate rejects the original source archive and accepts both corrected archives. Git-tree and archive checks are separate CI gates. |
| Evidence locations | [MCP guide](docs/EVIDENCE_MCP.md), [library contract](docs/EVIDENCE_LIBRARY.md), [synthetic tests](tests/test_evidence_mcp.py), [sanitized real-paper acceptance](https://github.com/NingyuSUN/evidport/blob/main/evaluation/mcp-local-20261111.json) and [Actions](https://github.com/NingyuSUN/bioai-evidence-validator/actions). Private runtime receipts are not published. Cloud delivery is not applicable. |
| Git / synchronization | Regular two-parent merge of the tested `codex/local-mcp-public` branch. Runtime and tests are unchanged from `ab3978a`; this index records the verified PR outcome. Separate [main repository checks](https://github.com/NingyuSUN/bioai-evidence-validator/actions/workflows/ci.yml?query=branch%3Amain) and [main documentation deployment](https://github.com/NingyuSUN/bioai-evidence-validator/actions/workflows/docs.yml?query=branch%3Amain) must be checked for this exact merge. No private development history is imported or rewritten. Query this index's commit through Git rather than embedding its own future hash. |
| Limits | Known-positive retrieval and synthetic boundary tests establish engineering behavior, not full transcription accuracy, scientific support, clinical validity or a hallucination rate. Historical metadata was reused for the real-paper check; no new live-network acquisition was tested. Human review remains separate. |

The historical entries below retain the evidence for earlier public revisions.

## Historical implementation: EvidPort integration on main — 2026-11-11

This revision merges the reviewed public EvidPort integration into `main`, preserving
its four commits. [PR #46](https://github.com/NingyuSUN/bioai-evidence-validator/pull/46)
records the integration. Private development commits, papers, databases and parser
outputs are outside this merge. The optional CLI remains `validate --evidence-library`.

| Field | Verified basis and scope |
|---|---|
| Date | 2026-11-11, Asia/Tokyo; exact commit and CI timestamps are recorded by GitHub. |
| Purpose | Integrate the published evidence-library adapter into main and verify the merged revision. |
| Inputs and code | Main parent `8ebc4b14316d0ef9f3d248e62ac8b4521e82810e`; integration parent `f5d340054d80bc12d4990e554ed2f5740cbc776e`; EvidPort pinned to `a6f26ff29c966109e707cce180794731a7af9e8a`. Runtime, tests, workflows and frozen evaluation inputs are identical to the integration parent; only this index is updated during the merge. |
| Checks | The exact integration parent passed all nine jobs in [run 42788543540](https://github.com/NingyuSUN/bioai-evidence-validator/actions/runs/42788543540): each of five environments passed 569 tests with zero failures, skips or test warnings and 97.66% coverage; 22 frozen result groups reproduced identically. These are pre-merge results. The merged revision has its own main push checks, linked below. |
| Results and locations | Optional source/version/excerpt/review-state checks are documented in [EVIDENCE_LIBRARY.md](docs/EVIDENCE_LIBRARY.md). [Main repository checks](https://github.com/NingyuSUN/bioai-evidence-validator/actions/workflows/ci.yml?query=branch%3Amain) and [main documentation build/deployment](https://github.com/NingyuSUN/bioai-evidence-validator/actions/workflows/docs.yml?query=branch%3Amain) record the actual post-merge result for each exact commit. |
| Git / synchronization | Regular two-parent merge; no squash, rebase or rewritten history. The public main commit is available through PR #46 and the main branch. Use `git log -1 -- PROJECT_INDEX.md` for this index's commit rather than embedding its own future hash. Private working records are retained separately. |
| Limitations and next scope | CI checks engineering behavior and frozen-output reproducibility, not scientific validity, overall transcription accuracy or independent human review. Actual evidence still requires the recorded review gates. MCP and package-registry publication remain outside this merge. No scientific inputs, review decisions or scoring rules are changed. |

## Historical integration-branch verification

The dated records below describe the branch before its main merge; references to
an unmerged integration branch in those entries are historical.

## Strict resource-check fixes — 2026-11-10 (UTC)

The stricter [run for 35c6e2f](https://github.com/NingyuSUN/bioai-evidence-validator/actions/runs/42786495582)
correctly failed on pre-existing resource warnings: Python 3.14 reported 544 passing
and 13 failing tests, and fail-fast cancelled the other four verification jobs.
Those 13 failures include parameterized repetitions; they are not 13 changed
scientific results. The reproduction job still matched all 22 frozen output groups.

This follow-up closes CSV files, loaded workbooks and consumed HTTPError responses,
and limits the temporary semantic profile directory to validator initialization.
Read values, error/fallback classification, scientific inputs and scoring logic are
preserved. Nine real HTTP-response tests and three normal/error temporary-directory
tests were added. The respective strict local scopes passed 64 literature tests,
31 CSV/workbook tests and five semantic tests, with original frozen outputs unchanged.
Source and public candidate bytes for the changed files match.

The three warning classes remain errors. Verification jobs no longer cancel each
other, so all supported environments produce diagnostics. EvidPort stays pinned
to `a6f26ff29c966109e707cce180794731a7af9e8a`, whose two remote environments passed
265 tests with no test warnings. Full verification of this new validator revision
is recorded by [Actions](https://github.com/NingyuSUN/bioai-evidence-validator/actions?query=branch%3Acodex%2Fevidence-library-integration-public).
The source/candidate preparation records and prior failed logs remain archived.

## CI warning follow-up — 2026-11-10 (UTC)

The first published integration `f6bf5d21eb7936b471d3dff1b0f0d12bb8e9ead6`
passed [all nine jobs](https://github.com/NingyuSUN/bioai-evidence-validator/actions/runs/42783160589):
five environments each passed 557 tests, with no skips and 97.69% coverage;
22 frozen result/figure groups reproduced identically. This is engineering
reproducibility, not independent scientific validation.

Inspection of the passing logs revealed two concrete issues: unclosed acquisition
connections in EvidPort, and a Windows subprocess output-decoding exception in a
frozen-result test. The follow-up pins the resource-cleanup revision of EvidPort,
explicitly requests UTF-8 from that subprocess, and checks its complete output
against the existing frozen summary even under an inherited non-UTF-8 setting.
Frozen inputs, metrics and output files are unchanged.

The affected Windows Python 3.12 test module passed all 11 tests locally with
unhandled-thread warnings treated as errors. Source and candidate test bytes match.
The fixed EvidPort revision `a6f26ff29c966109e707cce180794731a7af9e8a` is already
published and pinned in this workflow. Its stricter matrix is tracked by
[EvidPort checks](https://github.com/NingyuSUN/evidport/actions/runs/42786324296).

ResourceWarning and unhandled thread/destructor warnings now fail CI instead of
leaving a passing test with lost output or leaked resources. Inspect
[the branch runs](https://github.com/NingyuSUN/bioai-evidence-validator/actions?query=branch%3Acodex%2Fevidence-library-integration-public)
for the current revision. This remains an integration branch, not a main merge.

## Publication round — 2026-11-10 (UTC)

The owner authorized publishing the independent evidence layer as
[EvidPort](https://github.com/NingyuSUN/evidport), followed by this integration
branch and CI monitoring/fixes. This round starts from local candidate
`331e91264c0edcf69179479162b062bc15e86cf6`. Publication naming and CI checkout
addresses are updated; the optional `--evidence-library` contract remains unchanged.
The workflow now also runs on pushes to `codex/evidence-library-integration-public`
so the requested branch checks do not depend on opening or merging a pull request.

The exact companion revision `ed5dd1826becca992a7e9f0bf5474f90b9c1df4d` was
verified on the EvidPort remote main before this branch's publication and is pinned
in `.github/workflows/ci.yml`. Its first remote run is
[EvidPort checks](https://github.com/NingyuSUN/evidport/actions/runs/42782858570).
Remote CI completion is not yet verified at this record; inspect
[Actions](https://github.com/NingyuSUN/bioai-evidence-validator/actions)
for the actual head. This is a branch publication, not a main-branch merge.
No new scientific input, raw paper, local database, or review approval is included.
Earlier completed checks and their limitations are preserved below.

Updated: 2026-11-10T07:47:06.073273+00:00 (UTC). Validation evidence was finalized on 2026-11-10.

## Current objective and code provenance

Add the optional, read-only `--evidence-library` consumer without importing the
unpublished embedded-database prototype or changing existing validation contracts.
The execution location is this checkout; the evidence library is a user-selected
local path. Cloud delivery is not applicable to this round.

- Repository URL: https://github.com/NingyuSUN/bioai-evidence-validator .
- Independently verified live upstream `main` baseline:
  `8ebc4b14316d0ef9f3d248e62ac8b4521e82810e`. Online verification was performed during this round; it is
  a time-bound baseline, not a claim that the remote will remain unchanged.
- Development source baseline: `df6318eb1a2c2a37aad0ec7be7c273dbd5d8270e`; reviewed
  working-tree changes supplied the new adapter and tests. Only the integration
  delta was transferred to the verified upstream baseline. The five intervening
  local legacy commits were not added to this publication branch.
- Final development source commit after the frozen tests: `54b5f736b5e6a3f2c88dfce1e005b5439170154d`.
  The earlier baseline and private population hashes above are preserved as provenance.
- Publication branch: `codex/evidence-library-integration-public`. Existing upstream history is preserved.
- Changes: optional adapter, minimal CLI wiring, matching tests, public guide/README,
  portable project entry points, and CI installation of an exact evidence commit.
  The private receipt records the intentional CLI/document/test transformations.
- The companion evidence candidate was committed locally as
  `d7c93cf8fb6c2dd1d44ea931908caec8fb3817f8`; CI is pinned to that exact revision.
  The companion repository and revision must be published before this branch's CI runs.
- Public entry points: [README](README.md), [integration guide](docs/EVIDENCE_LIBRARY.md),
  `src/bioevidence_validator/evidence_library.py` and `tests/test_evidence_library.py`.

## Verified engineering results

| Scope | Result |
|---|---|
| Independent evidence library, complete local test suite | 256 passed; 0 failed, 0 errors, 0 skipped |
| New validator integration tests with synthetic originals and reviews | 44 passed; 0 failed, 0 errors, 0 skipped |
| Selected existing validator core and repository checks | 220 passed; 0 failed, 0 errors, 0 skipped |

The test processes explicitly prioritized the two candidate source directories.
Both candidates passed Ruff; the validator passed mypy across 16 source files.
Both built a wheel and source archive offline. Separate wheel installation directories
passed import-location assertions and four CLI checks, using the existing validator
dependency environment. The checks covered library help, validator profiles, one
accepted record and one rejected record. No historical large benchmark was replayed.

These are engineering checks. They do not establish transcription accuracy across
papers, scientific support for a claim, hallucination reduction, or clinical validity.
Synthetic review approvals are test fixtures, not human approval of real evidence.

## Limits and publication state

- A fresh environment with the complete frozen production dependency set was **not
  verified**: required versions were unavailable in the offline cache. No network
  installation was used to bypass that limitation.
- CI YAML structure, the explicit dependency-import guard and locked PDF dependency
  export were checked locally. GitHub workflows and the remote platform matrix have
  **not run** in this round. No remote CI success or remote synchronization is claimed.
- Builds and wheel checks preceded the final index update and CI commit-pin replacement.
  Runtime code is unchanged. Rebuild source archives before distributing artifacts
  that must include the final index and pinned CI configuration.
- No push or remote publication was performed in this preparation/validation round.
  Publish the evidence repository and pinned revision first, then publish this
  integration branch. The local pin is not evidence of remote availability.
- Detailed test logs, package hashes, source/candidate checksums and preparation
  receipts are private records outside these public checkouts. Runtime originals,
  local stores and parser output belong in ignored directories.

## Validation scope and inherited artifacts

The 220 existing tests came from `test_cli.py`, `test_grounding.py`,
`test_fail_closed.py`, `test_engine.py`, `test_profiles.py`, `test_literature.py`,
`test_repository_files.py`, and `test_github_action.py`. The older full development
suite was stopped before completion and is not reported as a full-suite pass.
The 44 integration tests are additional to that selected core scope.

Existing upstream source collections and benchmark records remain upstream artifacts;
this integration did not add new paper bodies or rerun those scientific workflows.
The built source archive retains 209 inherited members matching paper-content suffixes
(`.xml.gz` or `papers.json.gz`). Both wheels contain no paper-content members.
This engineering check is not a new licensing or scientific validation of upstream data.

## Git status and next action

At this record, the candidate still rests on the verified upstream commit and its
integration changes await a scoped local commit. The companion candidate is locally
committed and its exact 40-character revision is set in `.github/workflows/ci.yml`.
After the integration commit, use `git log -1 --format=%H` for its actual SHA and
`git log -1 --format=%H -- PROJECT_INDEX.md` for this index's revision. Do not edit an
index repeatedly to include its own future hash. Verify remote synchronization and
CI results separately after any subsequently authorized publication.

## Preparation history — 2026-11-10

The initial candidate was created as a worktree from the live upstream baseline above.
The first copy had not yet run tests. It kept public upstream history while excluding
the local legacy prototype, private machine index and planning/pipeline investigation
from the integration delta. The final frozen snapshot then passed the tests and builds
recorded above. Final documentation and CI pin changes have separate private receipts.
