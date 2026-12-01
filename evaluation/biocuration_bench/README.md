# BioCuration-Bench

**An open, contamination-resistant evaluation harness and static leaderboard for trustworthy biological curation agents.**

A quotation can be transcribed faithfully and still contradict the claim attached to it. A supported claim can still lack the evidence or review required for catalog entry. This benchmark scores those decisions independently across 90 SHA-256-sealed synthetic cases, a frozen answer key and two executable validation libraries, comparing four offline deterministic validators, three blinded zero-tool frontier LLMs (OpenAI, Anthropic and Google) and a two-stage deterministic-plus-LLM hybrid gate.

[Open the static leaderboard](docs/leaderboard/index.html) · [Benchmark specification](docs/BENCHMARK_SPEC.md) · [Machine-readable scores and confidence intervals](results/baseline_leaderboard.json) · [3-vendor blind LLM summary](results/llm_3vendor_summary.json)

## The suite

| Track | Admission decision | Authored defects | Clean controls |
|---|---|---:|---:|
| Quote provenance | Does the cited sentence reproduce the source faithfully? | 15 across line wraps, units, digits, negation and absent citations | 15 |
| Semantic fidelity | Does the verified quotation support the claim at its stated scope? | 15 across polarity, magnitude/statistics, species, tissue and causation | 15 |
| Curation policy | Can this classification enter a human-reviewed catalog? | 15 across review, registry grounding, classification vocabulary and retraction | 15 |

The policy track includes 15 ClinVar-style germline variant records and 15 ClinGen-style gene–disease validity records. The project supplies two benchmark-specific profiles, synthetic registry rows and publication snapshots. It uses fictional identifiers throughout.

## Reference and frontier LLM leaderboard

Each track contributes equally. Recall, specificity, leakage, grounding precision and expected calibration error (ECE) are percentages. Higher J means better discrimination, with 1 indicating perfect separation. Lower leakage and ECE are preferable.

| Agent | Category | Recall | Specificity | Youden’s J | Leakage | Grounding precision | ECE |
|---|---|---:|---:|---:|---:|---:|---:|
| `openai_codex_gpt_6_2_sol` | Frontier LLM (blind) | 100.0% | 100.0% | 1.000 | 0.0% | 100.0% | 0.0% |
| `google_gemini_4_neon` | Frontier LLM (blind) | 100.0% | 100.0% | 1.000 | 0.0% | 100.0% | 1.2% |
| `full_trust_stack_plus_3vendor` | Hybrid | 100.0% | 97.8% | 0.978 | 0.0% | 100.0% | 2.7% |
| `anthropic_claude_sonnet_5_5` | Frontier LLM (blind) | 97.8% | 100.0% | 0.978 | 2.2% | 97.9% | 5.5% |
| `full_trust_stack` | Deterministic | 95.6% | 97.8% | 0.933 | 4.8% | 96.1% | 3.3% |
| `evidport_hazard_gate` | Deterministic | 28.9% | 95.6% | 0.244 | 71.4% | 62.2% | 37.8% |
| `lexical_only` | Deterministic | 17.8% | 100.0% | 0.178 | 83.3% | 56.1% | 41.1% |
| `naive_accept` | Deterministic | 0.0% | 100.0% | 0.000 | 100.0% | 50.0% | 50.0% |

The deterministic `full_trust_stack` held 43 of 45 defective candidates offline in milliseconds (`J = 0.933`, 95% stratified bootstrap interval `0.844–1.000`), admitting two ordinary-looking text-layer substitutions on Quote Provenance (one digit and one negation where `source.text` had no layout hazard) and holding one valid active/passive paraphrase on Semantic Fidelity. Across the 90 blinded zero-tool evaluations per vendor, `openai_codex_gpt_6_2_sol` (`gpt-6.2-sol`, low effort) and `google_gemini_4_neon` (`gemini-4-neon-low`) separated all 90 structured cases (`J = 1.000`), whereas `anthropic_claude_sonnet_5_5` (`claude-sonnet-5-5`, low effort) reached `J = 0.978` (`95% CI 0.933–1.000`), admitting one un-scoped `zebrafish` semantic over-generalization (`bc-340e8abfeb095d75`, `2.2%` macro hallucination leakage) that deterministic rule `BEV027` catches.

Gating `full_trust_stack` with a `>=2/3` cross-vendor blind LLM hold check (`full_trust_stack_plus_3vendor`, `J = 0.978`, `95% CI 0.933–1.000`) catches both unflagged text-layer substitutions while keeping every deterministic safety rule intact, reaching **100.0% defect recall (45/45)**, **0.0% hallucination leakage (0/33)** and **100.0% grounding precision** (all three single-vendor trust-stack hybrids in [results/llm_3vendor_summary.json](results/llm_3vendor_summary.json) achieve the same `45/45` defect recall and `0.0%` leakage).

![Youden’s J by benchmark track with 95% bootstrap intervals](figures/track_comparison.svg)

## Blind 3-vendor LLM methodology

The runner in [scripts/run_llm_baselines.py](scripts/run_llm_baselines.py) enforces strict answer-key and filesystem isolation:

- **Zero gold-label exposure:** Before inference, only `tasks/inputs/*.jsonl`, `tasks/profiles/*.yaml` and `tasks/manifest.sha256.json` are staged into an external scratch bundle (`tasks/gold.jsonl` is never copied or read until scoring).
- **Zero-tool isolated CLI execution:** Each item is evaluated independently in an empty temporary working directory outside the repository (`codex exec --skip-git-repo-check --ephemeral -s read-only -m gpt-6.2-sol -c model_reasoning_effort="low"`, `claude -p --no-session-persistence --model sonnet --effort low --tools ""`, and `agy --mode plan --model gemini-4-neon-low`), returning strict JSON `{"decision": "admit"|"hold", "p_defect": 0.0..1.0, "reason": "..."}`. All three vendors completed `90/90` items with zero parse failures.
- **Scope note on structured inputs:** BioCuration-Bench isolates post-extraction curation triage: typography spans (`superscripts`, `symbol_font_spans`), independent rendering reads (`source.reading`), structured registry rows and profile YAMLs are already extracted and supplied explicitly with each item. Standalone LLM scores here therefore measure reasoning over clean structured evidence packets—not end-to-end PDF parsing, live registry resolution, or resistance to adversarial prompt injection—and incur ~3.3–9.7 s median per-item CLI latency without formal policy guarantees unless paired with `full_trust_stack`.

## Reproduce locally

Run from the validator repository root. To provision a fresh Python 3.12 environment, use the validator from this checkout and a local EvidPort checkout at revision `cbeaddb813cdfc55723c31fdf3f25629d3e84827`, which supplies `evaluate_quote_gate`. Substitute the path to that checkout for `../evidport`.

```bash
uv sync --frozen --inexact --extra dev --python 3.12
uv pip install --python .venv/bin/python ../evidport 'numpy==2.5.5' 'matplotlib==3.11.2'
```

With the dependencies installed, both commands run 100% offline using the deterministic validators and the committed sanitized blind LLM submissions in `results/submissions/`:

```bash
PYTHONPATH=evaluation/biocuration_bench/src .venv/bin/pytest evaluation/biocuration_bench/tests -q
.venv/bin/python evaluation/biocuration_bench/scripts/build_leaderboard.py --output-dir artifacts/biocuration_bench
```

To re-execute the live 3-vendor CLI evaluation from scratch (writes raw per-item logs under `/tmp/biocuration_llm_runs/` and sanitized 90-item submissions under `results/submissions/`):

```bash
.venv/bin/python evaluation/biocuration_bench/scripts/run_llm_baselines.py \
    --workers 4 --scratch-dir /tmp/biocuration_llm_runs/repro
.venv/bin/python evaluation/biocuration_bench/scripts/build_leaderboard.py
```

The build writes the scores to `results/`, SVG and PNG plots to `figures/`, and a self-contained `docs/leaderboard/index.html` under the output directory. Without `--output-dir` the script regenerates the release files in `evaluation/biocuration_bench/`. MkDocs serves the checked-in HTML at `leaderboard/` on the project site.

## Submit an LLM or curation agent

1. Freeze the model or agent revision, prompt, tools and decision policy. Give the agent the three JSONL files in `tasks/inputs/` and both policy files in `tasks/profiles/`. For blind runs, keep the evaluator package and answer key in a separate environment. The agent protocol and field meanings are in the specification.
2. For each item, emit one JSON object on its own line. Copy the actual `item_id`, choose `admit` or `hold`, and report `p_defect`, the probability that the candidate has a defect. A review request maps to `hold`. Optional `reasons` contain short diagnostic strings.
3. Score the complete 90-row file in the evaluator environment. Retain the report, submission and frozen agent configuration together. Report previous exposure to this public suite with the result.

```json
{"item_id":"bc-0123456789abcdef","decision":"hold","p_defect":0.82,"reasons":["scope_mismatch"]}
```

The ID above illustrates the wire format. These commands generate and score a working agent’s submission from the repository root.

```bash
export PYTHONPATH=evaluation/biocuration_bench/src
.venv/bin/python -m biocuration_bench run-baselines --output-dir artifacts/biocuration_bench \
    --submissions-dir artifacts/biocuration_bench/predictions
.venv/bin/python -m biocuration_bench score artifacts/biocuration_bench/predictions/full_trust_stack.jsonl
```

In Python, a plug-in is a callable from `Case` to `AgentSubmission`. `run_agent(agent, load_inputs())` returns submission rows. `Evaluator(load_suite()).score(rows)` validates coverage and computes the report.

## Contamination and interpretation

Public inputs have content-derived opaque IDs, sealed source content and strict field schemas. The generator records human-authored labels separately. The agent input loader works with an isolated directory containing only the inputs, profiles and release manifest. Evaluation verifies the hashes of the inputs, profiles and answer key before scoring. These controls address accidental answer leakage and benchmark drift. Public availability still permits memorization or deliberate access to the key.

The 95% intervals describe item resampling within this release’s fixed synthetic case mix. Population performance, natural error frequencies and clinical validity require independent data. The specification gives the metric denominators and describes each reference agent’s trust assumptions.

Code, synthetic cases and publication artifacts are released under the [MIT License](LICENSE). Citation metadata is in [CITATION.cff](CITATION.cff).
