"""Run blind 3-vendor frontier LLM evaluations and deterministic trust-stack hybrids.

Isolation guarantees:
- Stages only public inputs (`tasks/inputs/*.jsonl`), public profiles (`tasks/profiles/*.yaml`),
  and `tasks/manifest.sha256.json` into a scratch directory; `tasks/gold.jsonl` is never staged
  or read during prompt construction or model execution.
- Runs every CLI invocation inside an empty temporary working directory outside the repository
  with tools disabled / read-only isolation.
- Stores raw CLI responses and per-item latencies only under `/tmp/biocuration_llm_runs/`.
- Writes only sanitized, host-path-free 90-item `AgentSubmission` JSONL files and summary
  metadata under `evaluation/biocuration_bench/results/`.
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
from typing import Any

BENCH_ROOT = Path(__file__).resolve().parents[1]
if str(BENCH_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT / "src"))

from biocuration_bench.agents import make_baseline, run_agent  # noqa: E402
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

TRACK_CONTRACTS: dict[str, str] = {
    "provenance": (
        "Track: provenance (QuoteCase).\n"
        "Decide whether `quote` with `citation` faithfully reproduces a complete sentence of "
        "`source`.\n"
        "- `citation` must equal `source.citation`.\n"
        "- `quote` must match a complete sentence of `source.text` (collapsing whitespace is "
        "allowed, while stored characters including retained line-end hyphens in `source.text` "
        "must be preserved).\n"
        "- `source.superscripts` and `source.symbol_font_spans` give [start, end) character "
        "offsets in `source.text`, and `source.reading` is an independent rendering read of the "
        "paragraph. Hold if a typography hazard on the quoted sentence (lost superscript or "
        "symbol-font substitution) or a scientific/numeric/polarity disagreement with "
        "`source.reading` makes admission unsafe or inaccurate."
    ),
    "semantic": (
        "Track: semantic (SemanticCase).\n"
        "Decide whether the verified `quote` from `source` supports `claim` (`subject`, "
        "`predicate`, `object`, and `scope`).\n"
        "- First verify quotation provenance (`citation` matches `source.citation` and `quote` "
        "faithfully matches `source`).\n"
        "- Admit if `quote` supports the claim at its stated polarity, numerical/statistical "
        "values, causal strength, and scope (including direction-preserving synonyms, equivalent "
        "numerical expressions, compatible bounds, and valid paraphrases).\n"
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


def build_blind_prompt(case: Case, profiles: dict[str, str]) -> str:
    payload = case.model_dump(mode="json")
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    for forbidden in ('"defective"', '"hallucination"', '"family"', "gold.jsonl"):
        if forbidden in serialized:
            raise ValueError(f"forbidden annotation token {forbidden} in public payload")
    profile_block = ""
    if isinstance(case, PolicyCase):
        profile_yaml = profiles[case.profile].strip()
        profile_block = f"\nPublic Profile YAML ({case.profile}.yaml):\n{profile_yaml}\n"
    return PROMPT_TEMPLATE.format(
        track_contract=TRACK_CONTRACTS[case.track],
        profile_block=profile_block,
        candidate_json=serialized,
    )


def prompt_template_sha256() -> str:
    blob = json.dumps(
        {"template": PROMPT_TEMPLATE, "contracts": TRACK_CONTRACTS, "schema": RESPONSE_SCHEMA},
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


def _invoke_codex(prompt: str, workdir: Path, schema_path: Path, model: str, timeout: int) -> tuple[dict[str, Any], str]:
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


def _invoke_agy(prompt: str, workdir: Path, model: str, timeout: int) -> tuple[dict[str, Any], str]:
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
    max_retries: int = 4,
    timeout: int = 90,
) -> dict[str, Any]:
    cache_dir = scratch_root / "raw" / spec.agent_id
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{case.item_id}.json"
    if cache_file.is_file():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        # Re-validate cached submission before reusing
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
                    f"[{spec.agent_id}] {done_count}/{len(cases)} completed",
                    flush=True,
                )
    return [results[case.item_id] for case in cases]


def build_hybrid_3vendor(
    cases: tuple[Case, ...],
    stack_rows: list[AgentSubmission],
    vendor_rows: dict[str, list[AgentSubmission]],
) -> list[AgentSubmission]:
    by_stack = {r.item_id: r for r in stack_rows}
    by_vendor = {
        vid: {r.item_id: r for r in rows}
        for vid, rows in vendor_rows.items()
    }
    ordered_vendors = tuple(vendor_rows.keys())
    hybrid: list[AgentSubmission] = []
    for case in cases:
        iid = case.item_id
        s_row = by_stack[iid]
        v_subs = [(vid, by_vendor[vid][iid]) for vid in ordered_vendors]
        hold_vendors = [vid for vid, sub in v_subs if sub.decision == "hold"]
        mean_p = round(sum(sub.p_defect for _, sub in v_subs) / len(v_subs), 6)
        if s_row.decision == "hold":
            hybrid.append(
                AgentSubmission(
                    item_id=iid,
                    decision="hold",
                    p_defect=1.0,
                    reasons=[*s_row.reasons, *(f"llm_hold:{v}" for v in hold_vendors)],
                )
            )
        elif len(hold_vendors) >= 2:
            hybrid.append(
                AgentSubmission(
                    item_id=iid,
                    decision="hold",
                    p_defect=mean_p,
                    reasons=[*s_row.reasons, "llm_majority_veto", *(f"llm_hold:{v}" for v in hold_vendors)],
                )
            )
        else:
            hybrid.append(
                AgentSubmission(
                    item_id=iid,
                    decision="admit",
                    p_defect=mean_p,
                    reasons=[*s_row.reasons, "llm_majority_admit"],
                )
            )
    return hybrid


def build_hybrid_single_vendor(
    cases: tuple[Case, ...],
    stack_rows: list[AgentSubmission],
    llm_rows: list[AgentSubmission],
) -> list[AgentSubmission]:
    by_stack = {r.item_id: r for r in stack_rows}
    by_llm = {r.item_id: r for r in llm_rows}
    out: list[AgentSubmission] = []
    for case in cases:
        s_row = by_stack[case.item_id]
        l_row = by_llm[case.item_id]
        if s_row.decision == "hold":
            out.append(
                AgentSubmission(
                    item_id=case.item_id,
                    decision="hold",
                    p_defect=1.0,
                    reasons=[*s_row.reasons, f"llm_{l_row.decision}"],
                )
            )
        elif l_row.decision == "hold":
            out.append(
                AgentSubmission(
                    item_id=case.item_id,
                    decision="hold",
                    p_defect=l_row.p_defect,
                    reasons=[*s_row.reasons, "llm_veto"],
                )
            )
        else:
            out.append(
                AgentSubmission(
                    item_id=case.item_id,
                    decision="admit",
                    p_defect=l_row.p_defect,
                    reasons=[*s_row.reasons, "llm_admit"],
                )
            )
    return out


def write_submission_jsonl(path: Path, rows: list[AgentSubmission]) -> str:
    payload = "".join(row.model_dump_json() + "\n" for row in rows).encode("utf-8")
    with publish_path(path) as staged:
        staged.write_bytes(payload)
    return sha256(payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scratch-dir",
        type=Path,
        default=Path("/tmp/biocuration_llm_runs/v1_3vendor"),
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
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Concurrent CLI calls per vendor.",
    )
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Optional item limit for smoke testing (0 runs all 90 items and writes results).",
    )
    args = parser.parse_args(argv)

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
    prompts = {case.item_id: build_blind_prompt(case, profiles) for case in public_cases}

    selected_specs = [VENDOR_BY_ID[vid] for vid in args.vendors]

    # Run all selected vendors concurrently across separate thread pools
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
                workers=args.workers,
                timeout=args.timeout,
            ): spec
            for spec in selected_specs
        }
        for fut in concurrent.futures.as_completed(vfut):
            spec = vfut[fut]
            vendor_records[spec.agent_id] = fut.result()

    if args.limit > 0:
        print(f"Smoke test finished ({args.limit} items × {len(selected_specs)} vendors).")
        return 0

    if len(selected_specs) != len(VENDORS):
        print("Partial vendor run complete; pass all 3 vendors to write full leaderboard artifacts.")
        return 0

    # Phase 2: Offline scoring & sanitized artifact export
    suite = load_suite(tasks_root)
    evaluator = Evaluator(suite)
    submissions_dir = args.output_dir / "results" / "submissions"
    submissions_dir.mkdir(parents=True, exist_ok=True)

    vendor_submissions: dict[str, list[AgentSubmission]] = {}
    vendor_summaries: dict[str, Any] = {}

    for spec in VENDORS:
        records = vendor_records[spec.agent_id]
        if len(records) != 90:
            raise RuntimeError(f"expected 90 records for {spec.agent_id}, got {len(records)}")
        subs = [AgentSubmission.model_validate(r["submission"]) for r in records]
        sub_file = submissions_dir / f"{spec.agent_id}.jsonl"
        sub_hash = write_submission_jsonl(sub_file, subs)
        # Round-trip check through strict JSONL reader
        verified_subs = read_submission(sub_file)
        score = evaluator.score(verified_subs)
        vendor_submissions[spec.agent_id] = verified_subs

        latencies = [float(r["latency_seconds"]) for r in records]
        sorted_lat = sorted(latencies)
        p95_idx = min(len(sorted_lat) - 1, math.ceil(0.95 * len(sorted_lat)) - 1)
        resolved_models = sorted({str(r["resolved_model"]) for r in records})

        vendor_summaries[spec.agent_id] = {
            "agent_id": spec.agent_id,
            "display_name": spec.display_name,
            "category": "Frontier LLM (blind)",
            "vendor": spec.vendor,
            "cli": spec.cli,
            "configured_model": spec.configured_model,
            "resolved_models": resolved_models,
            "reasoning_effort": spec.reasoning_effort,
            "items_total": 90,
            "items_completed": len(verified_subs),
            "retries_used": sum(int(r["attempts"]) - 1 for r in records),
            "parse_failures": sum(int(r["parse_failures"]) for r in records),
            "latency_seconds": {
                "median": round(statistics.median(latencies), 2),
                "mean": round(statistics.mean(latencies), 2),
                "p95": round(sorted_lat[p95_idx], 2),
            },
            "submission_path": f"results/submissions/{spec.agent_id}.jsonl",
            "submission_sha256": sub_hash,
            "macro_youden_j": score["macro"]["metrics"]["youden_j"]["value"],
            "macro_defect_recall": score["macro"]["metrics"]["defect_recall"]["value"],
            "macro_clean_specificity": score["macro"]["metrics"]["clean_specificity"]["value"],
            "macro_hallucination_leakage": score["macro"]["metrics"]["hallucination_leakage"]["value"],
            "macro_grounding_precision": score["macro"]["metrics"]["grounding_precision"]["value"],
            "macro_ece": score["macro"]["metrics"]["ece"]["value"],
        }

    stack_agent = make_baseline("full_trust_stack", suite.items, suite.directory / "profiles")
    stack_rows = run_agent(stack_agent, suite.items)

    hybrid_3v_rows = build_hybrid_3vendor(suite.items, stack_rows, vendor_submissions)
    hybrid_3v_path = submissions_dir / "full_trust_stack_plus_3vendor.jsonl"
    hybrid_3v_hash = write_submission_jsonl(hybrid_3v_path, hybrid_3v_rows)
    hybrid_3v_score = evaluator.score(read_submission(hybrid_3v_path))

    single_vendor_hybrids: dict[str, Any] = {}
    short_names = {
        "openai_codex_gpt_6_2_sol": "full_trust_stack_plus_codex",
        "anthropic_claude_sonnet_5_5": "full_trust_stack_plus_claude",
        "google_gemini_4_neon": "full_trust_stack_plus_gemini",
    }
    for vid, h_name in short_names.items():
        h_rows = build_hybrid_single_vendor(suite.items, stack_rows, vendor_submissions[vid])
        h_score = evaluator.score(h_rows)
        single_vendor_hybrids[h_name] = {
            "base_llm": vid,
            "rule": "admit iff full_trust_stack admits and single blind LLM admits",
            "counts": h_score["macro"]["counts"],
            "metrics": h_score["macro"]["metrics"],
        }

    summary = {
        "release": RELEASE,
        "manifest_sha256": MANIFEST_SHA256,
        "prompt_template_sha256": prompt_template_sha256(),
        "protocol": {
            "blind_isolated_inputs": True,
            "gold_labels_accessed_during_inference": False,
            "tools_enabled": False,
            "items_per_vendor": 90,
            "tracks": ["provenance", "semantic", "policy"],
        },
        "vendors": vendor_summaries,
        "hybrid": {
            "agent_id": "full_trust_stack_plus_3vendor",
            "display_name": "Full trust stack + 3-vendor LLM gate",
            "category": "Hybrid",
            "rule": (
                "Deterministic full_trust_stack gate first (any deterministic violation holds "
                "with p_defect=1.0); candidates admitted by full_trust_stack are held if at "
                "least 2 of 3 independent blind frontier LLMs vote hold, with mean 3-vendor "
                "p_defect."
            ),
            "submission_path": "results/submissions/full_trust_stack_plus_3vendor.jsonl",
            "submission_sha256": hybrid_3v_hash,
            "counts": hybrid_3v_score["macro"]["counts"],
            "metrics": hybrid_3v_score["macro"]["metrics"],
            "single_vendor_hybrids": single_vendor_hybrids,
        },
    }

    summary_path = args.output_dir / "results" / "llm_3vendor_summary.json"
    with publish_path(summary_path) as staged:
        staged.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")

    print("Completed 90/90 × 3 vendors + hybrid evaluation.")
    for vid, vinfo in vendor_summaries.items():
        print(
            f"  {vid}: J={vinfo['macro_youden_j']:.3f}, "
            f"Recall={vinfo['macro_defect_recall']:.1%}, "
            f"Spec={vinfo['macro_clean_specificity']:.1%}, "
            f"Leakage={vinfo['macro_hallucination_leakage']:.1%}"
        )
    h_m = hybrid_3v_score["macro"]["metrics"]
    print(
        f"  full_trust_stack_plus_3vendor: J={h_m['youden_j']['value']:.3f}, "
        f"Recall={h_m['defect_recall']['value']:.1%}, "
        f"Spec={h_m['clean_specificity']['value']:.1%}, "
        f"Leakage={h_m['hallucination_leakage']['value']:.1%}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
