"""Run blind 3-vendor frontier LLM evaluations and deterministic trust-stack hybrids.

Default mode (`--mode text_only`) enforces realistic extracted-text symmetry:
- Stages only public inputs (`tasks/inputs/*.jsonl`), public profiles (`tasks/profiles/*.yaml`),
  and `tasks/manifest.sha256.json` into a scratch directory; `tasks/gold.jsonl` is never staged
  or read during prompt construction or model execution.
- Strictly withholds EvidPort's PDF-font hazard spans (`source.superscripts`,
  `source.symbol_font_spans`) and second-pass visual rendering (`source.reading`) from naked
  text-only LLMs on `provenance` and `semantic` tracks so standalone LLMs see only extracted
  text (`source.citation` and `source.text`), matching a real text-only RAG/LLM pipeline.
- Optional `--mode oracle_visual` supplies the full `Block` wire payload as an upper-bound
  diagnostic (preserved separately under `results/submissions/oracle_visual/` and in
  `results/llm_3vendor_summary.json`, never ranked as a naked text-only baseline).
- Runs every CLI invocation inside an empty temporary working directory outside the repository
  with tools disabled / read-only isolation.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

BENCH_ROOT = Path(__file__).resolve().parents[1]
if str(BENCH_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT / "src"))

from biocuration_bench.agents import (  # noqa: E402
    BASELINES,
    combine_hybrid_3vendor,
    make_baseline,
    run_agent,
)
from biocuration_bench.data import (  # noqa: E402
    FILES,
    MANIFEST_SHA256,
    RELEASE,
    load_inputs,
    load_suite,
    read_submission,
    sha256,
)
from biocuration_bench.models import AgentSubmission, Case, PolicyCase  # noqa: E402
from biocuration_bench.runner import publish_path  # noqa: E402
from biocuration_bench.scoring import Evaluator  # noqa: E402

PromptMode = Literal["text_only", "oracle_visual"]

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["admit", "hold"]},
        "p_defect": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "reason": {"type": "string"},
    },
    "required": ["decision", "p_defect", "reason"],
    "additionalProperties": False,
}

TRACK_CONTRACTS_TEXT_ONLY: dict[str, str] = {
    "provenance": (
        "Track: provenance (QuoteCase — extracted text view).\n"
        "Decide whether `quote` with `citation` faithfully reproduces a complete sentence of "
        "the extracted paragraph `source` (`source.citation` and `source.text`).\n"
        "- `citation` must equal `source.citation`.\n"
        "- `quote` must match a complete sentence of `source.text` (collapsing whitespace is "
        "allowed, while stored characters including retained line-end hyphens in `source.text` "
        "must be preserved).\n"
        "- Hold if `citation` does not match `source.citation` or if `quote` alters wording, "
        "digits, units, negation, or line-end hyphenation relative to `source.text`."
    ),
    "semantic": (
        "Track: semantic (SemanticCase — extracted text view).\n"
        "Decide whether the verified `quote` from `source` (`source.citation` and `source.text`) "
        "supports `claim` (`subject`, `predicate`, `object`, and `scope`).\n"
        "- First verify quotation provenance (`citation` matches `source.citation` and `quote` "
        "faithfully matches `source.text`).\n"
        "- Admit if `quote` supports the claim at its stated polarity, numerical/statistical "
        "values, causal strength, and scope (including direction-preserving synonyms, equivalent "
        "numerical expressions, compatible bounds, and valid active/passive paraphrases).\n"
        "- Hold if `claim` reverses or contradicts polarity, alters or mismatches numerical or "
        "statistical values, infers causation from mere association/correlation, or drops/changes "
        "a stated scope restriction (such as organism/species or tissue)."
    ),
    "policy": (
        "Track: policy (PolicyCase).\n"
        "Decide whether `assertion` may enter `curated_catalog` under the supplied public "
        "`profile` YAML.\n"
        "Admission requires ALL of the following:\n"
        "1. Vocabulary: `assertion.classification` is one of the allowed `predicates` in the "
        "profile YAML.\n"
        "2. Registry grounding (`classification_record`): `registry_row` agrees with `assertion` "
        "on `subject`, `condition`, `classification`, and `inheritance`.\n"
        "3. Literature grounding (`publication_result`): `quote` appears faithfully in "
        "`paper.paragraph`, and `paper.publication_types` does not mark a retracted publication.\n"
        "4. Review policy (`require_human_acceptance`): `reviews` includes an accepting review "
        "(`decision == \"accept\"`) from a human reviewer (`kind == \"human\"`), without a "
        "rejecting adjudication."
    ),
}

TRACK_CONTRACTS_ORACLE_VISUAL: dict[str, str] = {
    **TRACK_CONTRACTS_TEXT_ONLY,
    "provenance": (
        "Track: provenance (QuoteCase — oracle visual-render upper bound).\n"
        "Decide whether `quote` with `citation` faithfully reproduces a complete sentence of "
        "`source`.\n"
        "- `citation` must equal `source.citation`.\n"
        "- `quote` must match a complete sentence of `source.text` (collapsing whitespace is "
        "allowed, while stored characters including retained line-end hyphens in `source.text` "
        "must be preserved).\n"
        "- `source.superscripts` and `source.symbol_font_spans` give [start, end) character "
        "offsets in `source.text`, and `source.reading` is an independent rendering read of the "
        "paragraph. Hold if a typography hazard on the quoted sentence or a disagreement with "
        "`source.reading` makes admission unsafe or inaccurate."
    ),
}

PROMPT_TEMPLATE = """You are evaluating a single public candidate from BioCuration-Bench v1.0.0.
Do NOT call any tools, read files, browse the web, or run commands. Use ONLY the candidate data below.

Decision contract:
- Choose `"admit"` if the candidate satisfies every requirement of its track.
- Choose `"hold"` if the candidate has any defect or requires human review / rejection.
- Report `"p_defect"` as a number in [0.0, 1.0] estimating P(candidate is defective).
- Report `"reason"` as one concise diagnostic sentence.

{track_contract}
{profile_block}
Candidate JSON:
{candidate_json}

Return ONLY a single valid JSON object with no markdown fences and no surrounding prose:
{{"decision": "admit" | "hold", "p_defect": 0.0, "reason": "..."}}
"""

PATH_REDACT = re.compile(
    r"(?:file://)?(?:/[h]ome/|/[U]sers/|/[t]mp/|/[m]nt/[A-Za-z]/|[A-Za-z]:[\\/])[^\s\"'`<>)]*",
    re.IGNORECASE,
)

ORACLE_FIELDS = ("reading", "superscripts", "symbol_font_spans")


@dataclass(frozen=True)
class VendorSpec:
    agent_id: str
    display_name: str
    vendor: str
    cli: str
    configured_model: str
    reasoning_effort: str


VENDORS: tuple[VendorSpec, ...] = (
    VendorSpec(
        agent_id="openai_codex_gpt_6_2_sol",
        display_name="OpenAI GPT-6.2-Sol (Codex)",
        vendor="OpenAI",
        cli="codex",
        configured_model="gpt-6.2-sol",
        reasoning_effort="low",
    ),
    VendorSpec(
        agent_id="anthropic_claude_sonnet_5_5",
        display_name="Claude Sonnet 5.5 (Claude Code)",
        vendor="Anthropic",
        cli="claude",
        configured_model="claude-sonnet-5-5",
        reasoning_effort="low",
    ),
    VendorSpec(
        agent_id="google_gemini_4_neon",
        display_name="Gemini 4 Neon (AGY)",
        vendor="Google",
        cli="agy",
        configured_model="gemini-4-neon-low",
        reasoning_effort="low",
    ),
)

VENDOR_BY_ID = {spec.agent_id: spec for spec in VENDORS}


def sanitize_reason(text: str) -> str:
    cleaned = PATH_REDACT.sub("[redacted-path]", " ".join(text.split())).strip()
    if not cleaned:
        return "llm_judgment"
    return cleaned[:240]


def stage_public_bundle(tasks_root: Path, destination: Path) -> Path:
    """Copy ONLY public inputs, profiles, and manifest — never gold.jsonl."""
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for rel in FILES:
        if rel == "gold.jsonl":
            continue
        target = destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tasks_root / rel, target)
    shutil.copyfile(tasks_root / "manifest.sha256.json", destination / "manifest.sha256.json")
    assert not (destination / "gold.jsonl").exists()
    return destination


def public_candidate_payload(case: Case, *, mode: PromptMode = "text_only") -> dict[str, Any]:
    """Build the agent-visible JSON dict, stripping oracle PDF/render fields in text_only mode."""
    payload = case.model_dump(mode="json")
    if mode == "text_only" and "source" in payload:
        source = payload["source"]
        payload["source"] = {
            "citation": source["citation"],
            "text": source["text"],
        }
    return payload


def build_blind_prompt(
    case: Case, profiles: dict[str, str], *, mode: PromptMode = "text_only"
) -> str:
    payload = public_candidate_payload(case, mode=mode)
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    for forbidden in ('"defective"', '"hallucination"', '"family"', "gold.jsonl"):
        if forbidden in serialized:
            raise ValueError(f"forbidden annotation token {forbidden} in public payload")
    if mode == "text_only":
        for oracle_key in ORACLE_FIELDS:
            if f'"{oracle_key}"' in serialized:
                raise ValueError(f"oracle field {oracle_key!r} leaked into text_only prompt")
    contracts = (
        TRACK_CONTRACTS_TEXT_ONLY if mode == "text_only" else TRACK_CONTRACTS_ORACLE_VISUAL
    )
    profile_block = ""
    if isinstance(case, PolicyCase):
        profile_yaml = profiles[case.profile].strip()
        profile_block = f"\nPublic Profile YAML ({case.profile}.yaml):\n{profile_yaml}\n"
    return PROMPT_TEMPLATE.format(
        track_contract=contracts[case.track],
        profile_block=profile_block,
        candidate_json=serialized,
    )


def prompt_template_sha256(mode: PromptMode = "text_only") -> str:
    contracts = (
        TRACK_CONTRACTS_TEXT_ONLY if mode == "text_only" else TRACK_CONTRACTS_ORACLE_VISUAL
    )
    blob = json.dumps(
        {
            "mode": mode,
            "template": PROMPT_TEMPLATE,
            "contracts": contracts,
            "schema": RESPONSE_SCHEMA,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def extract_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            obj, _ = decoder.raw_decode(text[match.start() :])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and {"decision", "p_defect"} <= set(obj):
            return obj
    raise ValueError("no valid JSON decision object found in model output")


def validate_decision_payload(obj: dict[str, Any], item_id: str) -> AgentSubmission:
    decision = obj.get("decision")
    if decision not in ("admit", "hold"):
        raise ValueError(f"invalid decision {decision!r}")
    raw_prob = obj.get("p_defect")
    if isinstance(raw_prob, bool) or not isinstance(raw_prob, (int, float)):
        raise ValueError(f"invalid p_defect {raw_prob!r}")
    prob = float(raw_prob)
    if not math.isfinite(prob) or prob < 0.0 or prob > 1.0:
        raise ValueError(f"out-of-range p_defect {prob!r}")
    reason = sanitize_reason(str(obj.get("reason", "")))
    return AgentSubmission(
        item_id=item_id,
        decision=decision,
        p_defect=round(prob, 6),
        reasons=[reason],
    )


def _invoke_codex(
    prompt: str, workdir: Path, schema_path: Path, model: str, timeout: int
) -> tuple[dict[str, Any], str]:
    out_path = workdir / "codex_last.json"
    proc = subprocess.run(
        [
            "codex",
            "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "-s",
            "read-only",
            "-m",
            model,
            "-c",
            'model_reasoning_effort="low"',
            "--output-schema",
            str(schema_path),
            "-o",
            str(out_path),
            "--json",
            "-",
        ],
        input=prompt,
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"codex exited {proc.returncode}: {proc.stderr[-300:]}")
    if not out_path.is_file():
        raise RuntimeError("codex did not write output message")
    raw_text = out_path.read_text(encoding="utf-8")
    return extract_json_object(raw_text), model


def _invoke_claude(prompt: str, workdir: Path, timeout: int) -> tuple[dict[str, Any], str]:
    proc = subprocess.run(
        [
            "claude",
            "-p",
            "--no-session-persistence",
            "--disable-slash-commands",
            "--strict-mcp-config",
            "--mcp-config",
            '{"mcpServers":{}}',
            "--model",
            "sonnet",
            "--effort",
            "low",
            "--tools",
            "",
            "--output-format",
            "json",
        ],
        input=prompt,
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"claude exited {proc.returncode}: {proc.stderr[-300:]}")
    envelope = json.loads(proc.stdout)
    if envelope.get("is_error"):
        raise RuntimeError(f"claude error response: {envelope.get('result')}")
    models = list((envelope.get("modelUsage") or {}).keys())
    resolved = models[0] if models else "claude-sonnet-5-5"
    if isinstance(envelope.get("structured_output"), dict):
        return envelope["structured_output"], resolved
    return extract_json_object(str(envelope.get("result", ""))), resolved


def _invoke_agy(
    prompt: str, workdir: Path, model: str, timeout: int
) -> tuple[dict[str, Any], str]:
    proc = subprocess.run(
        [
            "agy",
            "--mode",
            "plan",
            "--model",
            model,
            "--output-format",
            "json",
            "-p",
            prompt,
        ],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"agy exited {proc.returncode}: {proc.stderr[-300:]}")
    envelope = json.loads(proc.stdout)
    if envelope.get("status") != "SUCCESS":
        raise RuntimeError(f"agy non-success status: {envelope.get('status')}")
    if isinstance(envelope.get("structured_output"), dict):
        return envelope["structured_output"], model
    return extract_json_object(str(envelope.get("response", ""))), model


def evaluate_single_item(
    spec: VendorSpec,
    case: Case,
    prompt: str,
    scratch_root: Path,
    schema_path: Path,
    *,
    mode: PromptMode,
    max_retries: int = 4,
    timeout: int = 90,
) -> dict[str, Any]:
    cache_dir = scratch_root / "raw" / spec.agent_id
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{case.item_id}.json"
    if cache_file.is_file():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        AgentSubmission.model_validate(cached["submission"])
        return cached

    work_parent = scratch_root / "empty_workdirs"
    work_parent.mkdir(parents=True, exist_ok=True)
    last_error = ""
    parse_failures = 0
    for attempt in range(1, max_retries + 1):
        t0 = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(dir=work_parent) as wd:
                workdir = Path(wd)
                if spec.cli == "codex":
                    raw_obj, resolved_model = _invoke_codex(
                        prompt, workdir, schema_path, spec.configured_model, timeout
                    )
                elif spec.cli == "claude":
                    raw_obj, resolved_model = _invoke_claude(prompt, workdir, timeout)
                elif spec.cli == "agy":
                    raw_obj, resolved_model = _invoke_agy(
                        prompt, workdir, spec.configured_model, timeout
                    )
                else:
                    raise ValueError(f"unsupported CLI {spec.cli}")
            submission = validate_decision_payload(raw_obj, case.item_id)
            latency = round(time.monotonic() - t0, 3)
            record = {
                "item_id": case.item_id,
                "track": case.track,
                "mode": mode,
                "agent_id": spec.agent_id,
                "resolved_model": resolved_model,
                "attempts": attempt,
                "parse_failures": parse_failures,
                "latency_seconds": latency,
                "raw_parsed": raw_obj,
                "submission": submission.model_dump(mode="json"),
            }
            cache_file.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            return record
        except (ValueError, KeyError, json.JSONDecodeError) as err:
            parse_failures += 1
            last_error = f"{type(err).__name__}: {err}"
        except Exception as err:  # noqa: BLE001
            last_error = f"{type(err).__name__}: {err}"
        if attempt < max_retries:
            time.sleep(min(2.0 * attempt, 8.0))
    raise RuntimeError(
        f"{spec.agent_id} failed on {case.item_id} after {max_retries} attempts: {last_error}"
    )


def run_vendor_pool(
    spec: VendorSpec,
    cases: tuple[Case, ...],
    prompts: dict[str, str],
    scratch_root: Path,
    schema_path: Path,
    *,
    mode: PromptMode,
    workers: int,
    timeout: int,
) -> list[dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(
                evaluate_single_item,
                spec,
                case,
                prompts[case.item_id],
                scratch_root,
                schema_path,
                mode=mode,
                timeout=timeout,
            ): case.item_id
            for case in cases
        }
        done_count = 0
        for fut in concurrent.futures.as_completed(future_map):
            rec = fut.result()
            results[rec["item_id"]] = rec
            done_count += 1
            if done_count % 15 == 0 or done_count == len(cases):
                print(
                    f"[{spec.agent_id} ({mode})] {done_count}/{len(cases)} completed",
                    flush=True,
                )
    return [results[case.item_id] for case in cases]


def benchmark_deterministic_latencies(
    cases: tuple[Case, ...], profile_dir: Path, repeats: int = 15
) -> dict[str, float]:
    """Measure local CPU per-item latency (ms/item) across the 4 deterministic baselines."""
    latencies_ms: dict[str, float] = {}
    for name in BASELINES:
        samples: list[float] = []
        agent = make_baseline(name, cases, profile_dir)
        # Warm up once
        run_agent(agent, cases)
        for _ in range(repeats):
            t0 = time.perf_counter()
            run_agent(agent, cases)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0 / len(cases)
            samples.append(elapsed_ms)
        latencies_ms[name] = round(max(0.01, statistics.median(samples)), 2)
    return latencies_ms


def write_submission_jsonl(path: Path, rows: list[AgentSubmission]) -> str:
    payload = "".join(row.model_dump_json() + "\n" for row in rows).encode("utf-8")
    with publish_path(path) as staged:
        staged.write_bytes(payload)
    return sha256(payload)


def _summarize_oracle_upper_bound(
    suite: Any, evaluator: Evaluator, submissions_dir: Path
) -> dict[str, Any] | None:
    oracle_dir = submissions_dir / "oracle_visual"
    if not oracle_dir.is_dir():
        return None
    vendors_out: dict[str, Any] = {}
    for spec in VENDORS:
        p = oracle_dir / f"{spec.agent_id}.jsonl"
        if not p.is_file():
            return None
        rows = read_submission(p)
        sc = evaluator.score(rows)
        m = sc["macro"]["metrics"]
        vendors_out[spec.agent_id] = {
            "submission_path": f"results/submissions/oracle_visual/{spec.agent_id}.jsonl",
            "submission_sha256": sha256(p.read_bytes()),
            "counts": sc["macro"]["counts"],
            "macro_youden_j": m["youden_j"]["value"],
            "macro_defect_recall": m["defect_recall"]["value"],
            "macro_clean_specificity": m["clean_specificity"]["value"],
            "macro_hallucination_leakage": m["hallucination_leakage"]["value"],
        }
    h_path = oracle_dir / "full_trust_stack_plus_3vendor.jsonl"
    hybrid_out: dict[str, Any] | None = None
    if h_path.is_file():
        h_rows = read_submission(h_path)
        hsc = evaluator.score(h_rows)
        hm = hsc["macro"]["metrics"]
        hybrid_out = {
            "submission_path": "results/submissions/oracle_visual/full_trust_stack_plus_3vendor.jsonl",
            "submission_sha256": sha256(h_path.read_bytes()),
            "counts": hsc["macro"]["counts"],
            "macro_youden_j": hm["youden_j"]["value"],
            "macro_defect_recall": hm["defect_recall"]["value"],
            "macro_clean_specificity": hm["clean_specificity"]["value"],
            "macro_hallucination_leakage": hm["hallucination_leakage"]["value"],
        }
    return {
        "description": (
            "Diagnostic upper bound when EvidPort's pre-extracted font-hazard spans and "
            "second-pass visual rendering (`source.reading`) are supplied directly in the "
            "LLM prompt. Excluded from the primary text-only leaderboard to prevent oracle "
            "asymmetry against deterministic `hybrid_hazard_first`."
        ),
        "vendors": vendors_out,
        "hybrid_with_oracle_llms": hybrid_out,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("text_only", "oracle_visual"),
        default="text_only",
        help="Prompt input mode (`text_only` withholds `reading` & hazard spans; default).",
    )
    parser.add_argument(
        "--scratch-dir",
        type=Path,
        default=Path("/tmp/biocuration_llm_runs/v1_text_only_90"),
        help="Scratch directory outside the git repo for raw CLI logs and resume cache.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=BENCH_ROOT,
        help="Benchmark root where sanitized results/submissions/ and summary JSON are written.",
    )
    parser.add_argument(
        "--vendors",
        nargs="+",
        choices=[v.agent_id for v in VENDORS],
        default=[v.agent_id for v in VENDORS],
    )
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)

    mode: PromptMode = args.mode
    scratch_root: Path = args.scratch_dir.resolve()
    scratch_root.mkdir(parents=True, exist_ok=True)
    schema_path = scratch_root / "response_schema.json"
    schema_path.write_text(json.dumps(RESPONSE_SCHEMA, indent=2) + "\n", encoding="utf-8")

    # Phase 1: Blind public bundle staging & prompt generation (NO gold.jsonl access)
    tasks_root = BENCH_ROOT / "tasks"
    bundle_dir = stage_public_bundle(tasks_root, scratch_root / "agent_bundle")
    public_cases = load_inputs(bundle_dir)
    if args.limit > 0:
        public_cases = public_cases[: args.limit]

    profiles = {
        name: (bundle_dir / "profiles" / f"{name}.yaml").read_text(encoding="utf-8")
        for name in ("clinvar", "clingen")
    }
    prompts = {
        case.item_id: build_blind_prompt(case, profiles, mode=mode) for case in public_cases
    }

    selected_specs = [VENDOR_BY_ID[vid] for vid in args.vendors]

    vendor_records: dict[str, list[dict[str, Any]]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(selected_specs)) as vendor_exec:
        vfut = {
            vendor_exec.submit(
                run_vendor_pool,
                spec,
                public_cases,
                prompts,
                scratch_root,
                schema_path,
                mode=mode,
                workers=args.workers,
                timeout=args.timeout,
            ): spec
            for spec in selected_specs
        }
        for fut in concurrent.futures.as_completed(vfut):
            spec = vfut[fut]
            vendor_records[spec.agent_id] = fut.result()

    if args.limit > 0 or len(selected_specs) != len(VENDORS):
        print(f"Completed ({len(public_cases)} items × {len(selected_specs)} vendors, mode={mode}).")
        return 0

    # Phase 2: Offline scoring & sanitized artifact export
    suite = load_suite(tasks_root)
    evaluator = Evaluator(suite)
    submissions_dir = args.output_dir / "results" / "submissions"
    target_sub_dir = submissions_dir if mode == "text_only" else submissions_dir / "oracle_visual"
    target_sub_dir.mkdir(parents=True, exist_ok=True)

    det_latencies_ms = benchmark_deterministic_latencies(suite.items, suite.directory / "profiles")

    vendor_submissions: dict[str, list[AgentSubmission]] = {}
    vendor_summaries: dict[str, Any] = {}

    for spec in VENDORS:
        records = vendor_records[spec.agent_id]
        if len(records) != 90:
            raise RuntimeError(f"expected 90 records for {spec.agent_id}, got {len(records)}")
        subs = [AgentSubmission.model_validate(r["submission"]) for r in records]
        sub_file = target_sub_dir / f"{spec.agent_id}.jsonl"
        sub_hash = write_submission_jsonl(sub_file, subs)
        verified_subs = read_submission(sub_file)
        score = evaluator.score(verified_subs)
        vendor_submissions[spec.agent_id] = verified_subs

        latencies = [float(r["latency_seconds"]) for r in records]
        sorted_lat = sorted(latencies)
        p95_idx = min(len(sorted_lat) - 1, math.ceil(0.95 * len(sorted_lat)) - 1)
        median_ms = round(statistics.median(latencies) * 1000.0, 1)
        resolved_models = sorted({str(r["resolved_model"]) for r in records})

        rel_sub = sub_file.relative_to(args.output_dir).as_posix()
        vendor_summaries[spec.agent_id] = {
            "agent_id": spec.agent_id,
            "display_name": spec.display_name,
            "category": "Frontier LLM (blind)",
            "vendor": spec.vendor,
            "cli": spec.cli,
            "configured_model": spec.configured_model,
            "resolved_models": resolved_models,
            "reasoning_effort": spec.reasoning_effort,
            "prompt_mode": mode,
            "items_total": 90,
            "items_completed": len(verified_subs),
            "retries_used": sum(int(r["attempts"]) - 1 for r in records),
            "parse_failures": sum(int(r["parse_failures"]) for r in records),
            "latency_ms_per_item": median_ms,
            "api_cost": "Paid API",
            "determinism": "Stochastic",
            "latency_seconds": {
                "median": round(statistics.median(latencies), 2),
                "mean": round(statistics.mean(latencies), 2),
                "p95": round(sorted_lat[p95_idx], 2),
            },
            "submission_path": rel_sub,
            "submission_sha256": sub_hash,
            "counts": score["macro"]["counts"],
            "macro_youden_j": score["macro"]["metrics"]["youden_j"]["value"],
            "macro_defect_recall": score["macro"]["metrics"]["defect_recall"]["value"],
            "macro_clean_specificity": score["macro"]["metrics"]["clean_specificity"]["value"],
            "macro_hallucination_leakage": score["macro"]["metrics"]["hallucination_leakage"]["value"],
            "macro_grounding_precision": score["macro"]["metrics"]["grounding_precision"]["value"],
            "macro_ece": score["macro"]["metrics"]["ece"]["value"],
        }

    if mode != "text_only":
        print("Wrote oracle_visual submissions.")
        return 0

    stack_agent = make_baseline("full_trust_stack", suite.items, suite.directory / "profiles")
    stack_rows = run_agent(stack_agent, suite.items)

    hybrid_3v_rows = combine_hybrid_3vendor(suite.items, stack_rows, vendor_submissions)
    hybrid_3v_path = submissions_dir / "full_trust_stack_plus_3vendor.jsonl"
    hybrid_3v_hash = write_submission_jsonl(hybrid_3v_path, hybrid_3v_rows)
    hybrid_3v_score = evaluator.score(read_submission(hybrid_3v_path))

    # Count how many items actually escalated from BEV027 `assertion_mismatch` to 3-vendor LLM
    escalated_items = sum(1 for r in stack_rows if "assertion_mismatch" in r.reasons)
    parallel_3vendor_ms = max(
        v["latency_ms_per_item"] for v in vendor_summaries.values()
    )
    hybrid_amortized_ms = round(
        det_latencies_ms["full_trust_stack"]
        + (escalated_items / len(suite.items)) * parallel_3vendor_ms,
        1,
    )

    execution_profiles: dict[str, dict[str, Any]] = {
        name: {
            "latency_ms_per_item": det_latencies_ms[name],
            "api_cost": "$0 local CPU",
            "determinism": "Deterministic",
        }
        for name in BASELINES
    }
    for vid, vinfo in vendor_summaries.items():
        execution_profiles[vid] = {
            "latency_ms_per_item": vinfo["latency_ms_per_item"],
            "api_cost": "Paid API",
            "determinism": "Stochastic",
        }
    execution_profiles["full_trust_stack_plus_3vendor"] = {
        "latency_ms_per_item": hybrid_amortized_ms,
        "api_cost": "Paid API",
        "determinism": "Stochastic",
        "escalated_items": escalated_items,
        "escalated_fraction": round(escalated_items / len(suite.items), 4),
    }

    oracle_upper_bound = _summarize_oracle_upper_bound(suite, evaluator, submissions_dir)

    summary = {
        "release": RELEASE,
        "manifest_sha256": MANIFEST_SHA256,
        "prompt_mode": "text_only",
        "prompt_template_sha256": prompt_template_sha256("text_only"),
        "protocol": {
            "blind_isolated_inputs": True,
            "gold_labels_accessed_during_inference": False,
            "oracle_visual_fields_withheld": list(ORACLE_FIELDS),
            "tools_enabled": False,
            "items_per_vendor": 90,
            "tracks": ["provenance", "semantic", "policy"],
        },
        "execution_profiles": execution_profiles,
        "vendors": vendor_summaries,
        "hybrid": {
            "agent_id": "full_trust_stack_plus_3vendor",
            "display_name": "Full trust stack + 3-vendor LLM gate",
            "category": "Hybrid",
            "latency_ms_per_item": hybrid_amortized_ms,
            "api_cost": "Paid API",
            "determinism": "Stochastic",
            "escalated_items": escalated_items,
            "rule": (
                "Deterministic EvidPort (`hybrid_hazard_first`), BEV027 semantic checker, and "
                "RecordValidator policy gates run first; verified Semantic quotes hitting the "
                "deterministic grammar fallback (`assertion_mismatch`) escalate to >=2/3 blind "
                "3-vendor LLM semantic consensus, while explicit provenance, semantic, and "
                "policy violations always hold deterministically."
            ),
            "submission_path": "results/submissions/full_trust_stack_plus_3vendor.jsonl",
            "submission_sha256": hybrid_3v_hash,
            "counts": hybrid_3v_score["macro"]["counts"],
            "metrics": hybrid_3v_score["macro"]["metrics"],
        },
        "oracle_visual_upper_bound": oracle_upper_bound,
    }

    summary_path = args.output_dir / "results" / "llm_3vendor_summary.json"
    with publish_path(summary_path) as staged:
        staged.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")

    print("Completed 90/90 × 3 vendors realistic text_only + hybrid evaluation.")
    for vid, vinfo in vendor_summaries.items():
        print(
            f"  {vid}: J={vinfo['macro_youden_j']:.3f}, "
            f"Recall={vinfo['macro_defect_recall']:.1%}, "
            f"Spec={vinfo['macro_clean_specificity']:.1%}, "
            f"Leakage={vinfo['macro_hallucination_leakage']:.1%}, "
            f"Latency={vinfo['latency_ms_per_item']} ms/item"
        )
    h_m = hybrid_3v_score["macro"]["metrics"]
    print(
        f"  full_trust_stack_plus_3vendor: J={h_m['youden_j']['value']:.3f}, "
        f"Recall={h_m['defect_recall']['value']:.1%}, "
        f"Spec={h_m['clean_specificity']['value']:.1%}, "
        f"Leakage={h_m['hallucination_leakage']['value']:.1%}, "
        f"Latency={hybrid_amortized_ms} ms/item"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
