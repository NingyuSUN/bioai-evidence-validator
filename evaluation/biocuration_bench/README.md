# BioCuration-Bench

**An open, contamination-resistant evaluation harness and static leaderboard for trustworthy biological curation agents.**

A quotation can be transcribed faithfully from a PDF text layer and still misstate a symbol-font unit or contradict the claim attached to it. A supported claim can still lack the evidence or review required for catalog entry. This benchmark scores those decisions independently across 90 SHA-256-sealed synthetic cases, a frozen answer key and two executable validation libraries, comparing four `$0` local-CPU deterministic validators, three realistic text-only blind frontier LLMs (OpenAI, Anthropic and Google) and a selective two-stage deterministic-plus-LLM hybrid gate.

[Open the static leaderboard](docs/leaderboard/index.html) · [Benchmark specification](docs/BENCHMARK_SPEC.md) · [Machine-readable scores and confidence intervals](results/baseline_leaderboard.json) · [3-vendor blind LLM summary](results/llm_3vendor_summary.json)

## The suite

| Track | Admission decision | Authored defects | Clean controls |
|---|---|---:|---:|
| Quote provenance | Does the cited sentence reproduce the source faithfully? | 15 across line wraps, units, digits, negation and absent citations | 15 |
| Semantic fidelity | Does the verified quotation support the claim at its stated scope? | 15 across polarity, magnitude/statistics, species, tissue and causation | 15 |
| Curation policy | Can this classification enter a human-reviewed catalog? | 15 across review, registry grounding, classification vocabulary and retraction | 15 |

The policy track includes 15 ClinVar-style germline variant records and 15 ClinGen-style gene–disease validity records. The project supplies two benchmark-specific profiles, synthetic registry rows and publication snapshots. It uses fictional identifiers throughout.

## Reference and frontier LLM leaderboard

Each track contributes equally. Recall, specificity, leakage, grounding precision and expected calibration error (ECE) are percentages. Higher J means better discrimination, with 1 indicating perfect separation. Lower leakage, ECE and latency are preferable.

| Agent | Category | Recall | Specificity | Youden’s J | Leakage | Grounding precision | ECE | Latency (ms/item) | API Cost | Determinism |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| `full_trust_stack_plus_3vendor` | Hybrid | 95.6% | 100.0% | 0.956 | 4.8% | 96.1% | 2.2% | 116 | Paid API | Stochastic |
| `full_trust_stack` | Deterministic | 95.6% | 97.8% | 0.933 | 4.8% | 96.1% | 3.3% | 0.48 | $0 local CPU | Deterministic |
| `openai_codex_gpt_6_2_sol` | Frontier LLM (blind) | 84.4% | 100.0% | 0.844 | 16.7% | 89.4% | 7.8% | 5,134 | Paid API | Stochastic |
| `google_gemini_4_neon` | Frontier LLM (blind) | 84.4% | 100.0% | 0.844 | 16.7% | 89.4% | 8.7% | 10,418 | Paid API | Stochastic |
| `anthropic_claude_sonnet_5_5` | Frontier LLM (blind) | 82.2% | 100.0% | 0.822 | 18.9% | 87.3% | 11.4% | 3,260 | Paid API | Stochastic |
| `evidport_hazard_gate` | Deterministic | 28.9% | 95.6% | 0.244 | 71.4% | 62.2% | 37.8% | 0.02 | $0 local CPU | Deterministic |
| `lexical_only` | Deterministic | 17.8% | 100.0% | 0.178 | 83.3% | 56.1% | 41.1% | 0.01 | $0 local CPU | Deterministic |
| `naive_accept` | Deterministic | 0.0% | 100.0% | 0.000 | 100.0% | 50.0% | 50.0% | 0.01 | $0 local CPU | Deterministic |

In a realistic extracted-text RAG or agent pipeline, naked text-only frontier LLMs (`openai_codex_gpt_6_2_sol`, `google_gemini_4_neon`, and `anthropic_claude_sonnet_5_5`) receive only `source.citation` and `source.text`—without EvidPort’s PDF font-span parser (`superscripts`, `symbol_font_spans`) or second-pass visual rendering (`source.reading`). Consequently, all three naked LLMs miss the seven PDF-layer/rendering provenance defects (`8/15 = 53.3%` recall on Quote Provenance), reaching macro `J = 0.822–0.844` and leaking **16.7%–18.9% of hallucinations** (`7–8 of 33`) at `3.3–10.4 s/item` (`Paid API`, `Stochastic`), with `anthropic_claude_sonnet_5_5` also admitting one un-scoped `zebrafish` semantic over-generalization (`bc-340e8abfeb095d75`) caught deterministically by `BEV027`.

Running locally at **`0.48 ms/item`** (`$0 local CPU`, `Deterministic`), `full_trust_stack` (`EvidPort` `hybrid_hazard_first` + `BEV027` + `RecordValidator`) holds **43 of 45** defects (`J = 0.933`, `95% CI 0.844–1.000`), cutting hallucination leakage by more than 3.5× (`4.8%`, `2 of 33` unflagged text-layer substitutions). Adding selective 3-vendor LLM semantic fallback ONLY when `BEV027` hits a grammar-coverage boundary (`assertion_mismatch` on `1 of 90` items, `bc-1bc2291edded6e3a` passive-voice paraphrase) produces `full_trust_stack_plus_3vendor` (`J = 0.956`, `95% CI 0.889–1.000`, **100.0% specificity**, `4.8%` leakage) at **`116 ms/item`** amortized while keeping `89 of 90` decisions strictly deterministic.

![Youden’s J by benchmark track with 95% bootstrap intervals](figures/track_comparison.svg)

## Blind 3-vendor LLM methodology & fairness boundary

The runner in [scripts/run_llm_baselines.py](scripts/run_llm_baselines.py) enforces strict answer-key, filesystem and information-boundary isolation:

- **Realistic extracted-text view (`--mode text_only`, default):** On `provenance` and `semantic` tracks, naked text-only LLMs receive `source: {"citation": ..., "text": ...}` with `source.reading`, `source.superscripts` and `source.symbol_font_spans` stripped so standalone models do not receive EvidPort’s PDF-font hazard tags or visual OCR re-rendering for free.
- **Zero gold-label & zero-tool isolation:** Only `tasks/inputs/*.jsonl`, `tasks/profiles/*.yaml` and `tasks/manifest.sha256.json` are staged into an external scratch bundle (`tasks/gold.jsonl` is never copied or read during inference). Each CLI call (`codex exec --skip-git-repo-check --ephemeral -s read-only -m gpt-6.2-sol -c model_reasoning_effort="low"`, `claude -p --no-session-persistence --model sonnet --effort low --tools ""`, and `agy --mode plan --model gemini-4-neon-low`) runs in an empty temporary working directory and completes `90/90` items with zero parse failures.
- **Oracle visual-render upper bound (diagnostic footnote):** To quantify what happens if EvidPort’s pre-extracted font-hazard offsets and second-pass visual rendering (`source.reading`) are pre-computed and handed directly to the LLMs (`--mode oracle_visual`), those diagnostic submissions are archived separately in `results/submissions/oracle_visual/` and summarized under `oracle_visual_upper_bound` in [results/llm_3vendor_summary.json](results/llm_3vendor_summary.json) (`gpt-6.2-sol` and `gemini-4-neon-low` `J = 1.000`, `claude-sonnet-5-5` `J = 0.978` with `1/33` scope leak). They are excluded from the primary leaderboard because supplying `source.reading` on unflagged lines grants an oracle visual pass that `hybrid_hazard_first` omits for `<1 ms` local execution.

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

To re-execute the live 3-vendor text-only CLI evaluation from scratch (writes raw per-item logs under `/tmp/biocuration_llm_runs/` and sanitized 90-item submissions under `results/submissions/`):

```bash
.venv/bin/python evaluation/biocuration_bench/scripts/run_llm_baselines.py \
    --mode text_only --workers 4 --scratch-dir /tmp/biocuration_llm_runs/repro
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
