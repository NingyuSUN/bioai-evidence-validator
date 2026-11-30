# BioCuration-Bench

**An open, contamination-resistant evaluation harness and static leaderboard for trustworthy biological curation agents.**

A quotation can be transcribed faithfully and still contradict the claim attached to it. A supported claim can still lack the evidence or review required for catalog entry. This benchmark scores those decisions independently, using 90 original synthetic cases, a frozen answer key and two executable validation libraries. All four reference agents run offline in seconds.

[Open the static leaderboard](docs/leaderboard/index.html) · [Benchmark specification](docs/BENCHMARK_SPEC.md) · [Machine-readable scores and confidence intervals](results/baseline_leaderboard.json)

## The suite

| Track | Admission decision | Authored defects | Clean controls |
|---|---|---:|---:|
| Quote provenance | Does the cited sentence reproduce the source faithfully? | 15 across line wraps, units, digits, negation and absent citations | 15 |
| Semantic fidelity | Does the verified quotation support the claim at its stated scope? | 15 across polarity, magnitude/statistics, species, tissue and causation | 15 |
| Curation policy | Can this classification enter a human-reviewed catalog? | 15 across review, registry grounding, classification vocabulary and retraction | 15 |

The policy track includes 15 ClinVar-style germline variant records and 15 ClinGen-style gene–disease validity records. The project supplies two benchmark-specific profiles, synthetic registry rows and publication snapshots. It uses fictional identifiers throughout.

## Reference leaderboard

Each track contributes equally. Recall, specificity, leakage, grounding precision and expected calibration error (ECE) are percentages. Higher J means better discrimination, with 1 indicating perfect separation. Lower leakage and ECE are preferable.

| Agent | Recall | Specificity | Youden’s J | Leakage | Grounding precision | ECE |
|---|---:|---:|---:|---:|---:|---:|
| `full_trust_stack` | 95.6% | 97.8% | 0.933 | 4.8% | 96.1% | 3.3% |
| `evidport_hazard_gate` | 28.9% | 95.6% | 0.244 | 71.4% | 62.2% | 37.8% |
| `lexical_only` | 17.8% | 100.0% | 0.178 | 83.3% | 56.1% | 41.1% |
| `naive_accept` | 0.0% | 100.0% | 0.000 | 100.0% | 50.0% | 50.0% |

The full stack held 43 of 45 defective candidates. It admitted two ordinary-looking text-layer substitutions, one digit and one negation, and held one supported paraphrase. Its macro J was 0.933 (95% stratified bootstrap interval 0.844–1.000). The 4.8% leakage figure averages three within-track rates. Pooled across tracks, 2 of 33 annotated hallucinations were admitted.

![Youden’s J by benchmark track with 95% bootstrap intervals](figures/track_comparison.svg)

## Reproduce locally

Run from the validator repository root. To provision a fresh Python 3.12 environment, use the validator from this checkout and a local EvidPort checkout at revision `cbeaddb813cdfc55723c31fdf3f25629d3e84827`, which supplies `evaluate_quote_gate`. Substitute the path to that checkout for `../evidport`.

```bash
uv sync --frozen --inexact --extra dev --python 3.12
uv pip install --python .venv/bin/python ../evidport 'numpy==2.5.5' 'matplotlib==3.11.2'
```

With the dependencies installed, both commands run offline.

```bash
PYTHONPATH=evaluation/biocuration_bench/src .venv/bin/pytest evaluation/biocuration_bench/tests -q
.venv/bin/python evaluation/biocuration_bench/scripts/build_leaderboard.py --output-dir artifacts/biocuration_bench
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
