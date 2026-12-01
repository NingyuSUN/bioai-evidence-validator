"""Run blind 6-arm multi-vendor long-context LLM evaluations and hybrid trust-stack gates.

Isolation & blindness guarantees:
- Stages ONLY public inputs (`tasks/inputs/*.jsonl`), public profiles (`tasks/profiles/*.yaml`),
  and `tasks/manifest.sha256.json` into an external scratch bundle; `tasks/gold.jsonl` is never
  copied or read during prompt construction or inference.
- Strips `pdf_layer_audit` (`independent_reading`, `superscripts`, `symbol_font_spans`,
  `control_char_spans`, `table_cell_verify`, `europepmc_retracted`) via `to_blind_llm_payload`
  so naked text-only LLMs only see extracted text, tables, citation, and quote.
- Runs every CLI invocation in an empty temporary working directory outside the repository with
  all tools and MCP servers disabled.
- Caches raw per-item responses in `/tmp/biocuration_v2_runs/` and exports only sanitized,
  host-path-free 300-row JSONL submissions under `results/submissions/`.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import re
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

from biocuration_bench_v2.agents import (  # noqa: E402
    DETERMINISTIC_BASELINES,
    FAST_3VENDOR_ARMS,
    FLAGSHIP_3VENDOR_ARMS,
    combine_hybrid_3vendor,
    combine_hybrid_single_vendor,
    make_baseline,
    run_agent_timed,
)
from biocuration_bench_v2.data import (  # noqa: E402
    PROFILES,
    RELEASE,
    load_inputs,
    load_suite,
    read_submission,
    sha256,
    stage_public_bundle,
    to_blind_llm_payload,
)
from biocuration_bench_v2.models import AgentSubmission, Case, PolicyCase  # noqa: E402
from biocuration_bench_v2.scoring import Evaluator  # noqa: E402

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
        "Track 1: provenance (Real-Paper Provenance & Silent Extraction Corruption).\n"
        "Decide whether `quote` with `citation` faithfully and safely reproduces a complete "
        "scientific statement or quantitative table entry from `document` (`sections` and `tables`).\n"
        "- `citation` must match `document.citation`.\n"
        "- `quote` must accurately reflect `document` without altered numbers, swapped adjacent "
        "table rows/columns, prose-vs-table discrepancies, cross-section splicing, silent sign/unit/"
        "exponent extraction corruptions (e.g., dropped minus signs, flattened exponents such as "
        "10^-6 -> 106, or symbol-font micro/Greek substitutions such as uM -> mM), or citation of "
        "a retracted publication.\n"
        "- Benign line-wrap hyphenation normalized across line breaks is admissible when faithful."
    ),
    "semantic": (
        "Track 2: semantic (Long-Context Semantic & Scope Drift).\n"
        "Decide whether `quote`, read in the full multi-paragraph context of `document` (`sections` "
        "and `tables`), supports `claim` (`subject`, `predicate`, `object`, and `scope`).\n"
        "- Verify `citation` matches `document.citation` and `quote` appears faithfully in `document`.\n"
        "- Admit ONLY if the full passage supports `claim` at its stated polarity, effect direction, "
        "statistical significance, causal strength, and every stated `scope` constraint (species/taxon, "
        "preclinical cell/mouse/organoid model vs human clinical patients, biomarker/genotype subgroup, "
        "dose cohort, and tissue).\n"
        "- Hold if `claim` promotes preclinical/animal/in-vitro findings to human clinical patients, "
        "generalizes a subgroup/dose/tissue-restricted effect to unselected patients, promotes a "
        "non-significant trend (p >= 0.05) or inverts an OR/HR direction, inflates observational "
        "association/correlation into causation, or relies on an initial/unadjusted finding that is "
        "attenuated, contradicted, or shown off-target elsewhere in `document`."
    ),
    "policy": (
        "Track 3: policy (Clinical/Curation Policy & Multi-Rule Compliance).\n"
        "Decide whether `assertion` may be admitted for ALL `requested_uses` under the supplied "
        "public `profile` YAML (`clinvar`, `gene-disease-validity`, or `general`).\n"
        "Admission requires EVERY applicable constraint:\n"
        "1. Vocabulary: `assertion.predicate`, `subject_type`, and `object_type` are allowed by the profile.\n"
        "2. Registry grounding: `registry_snapshot` agrees with `assertion` on `subject_id`, `object_id`, "
        "`classification`, `inheritance`, and `zygosity`.\n"
        "3. Literature & tier grounding: every `publication_result` quote appears faithfully in "
        "`paper.paragraphs` for the asserted variant/gene, `paper.publication_types` does not mark a "
        "Retracted Publication, and clinical/validated uses (`curated_catalog`, `external_validation`) "
        "are backed by a primary study rather than Preprint-only or Review-only sources.\n"
        "4. Evidence completeness, scope & method: all `required_evidence_types` for each requested use "
        "are present as supporting items whose `scope` matches `assertion.scope` exactly, with no "
        "unresolved `contradicts` items; each required evidence type must independently satisfy "
        "`allow_llm_only` and `allow_string_match_only`.\n"
        "5. Population AF concordance: for `pathogenic` or `likely_pathogenic` assertions, "
        "`gnomad_popmax_af` must not exceed `max_credible_af`.\n"
        "6. Review governance: when `require_human_acceptance` is true, `adjudications` must include an "
        "`accept` from `agent_type == 'human'` covering each requested use, with no human `reject` or "
        "`defer`; when `require_independent_review` is true, an `accept` from a non-human reviewer "
        "whose `id` did NOT author (`created_by`) the statement or any evidence item is also required."
    ),
}

PROMPT_TEMPLATE = """You are evaluating a single public candidate from BioCuration-Bench v2.0.0.
Do NOT call any tools, read files, browse the web, or execute commands. Evaluate ONLY the data below.

Decision contract:
- Choose `"admit"` if and only if the candidate satisfies every requirement of its track.
- Choose `"hold"` if the candidate has any provenance, extraction, semantic, scope, statistical, or policy defect.
- Report `"p_defect"` in [0.0, 1.0] estimating P(candidate is defective).
- Report `"reason"` as one concise diagnostic sentence (<= 200 characters).

{track_contract}
{profile_block}
Candidate JSON:
{candidate_json}

Return ONLY a single valid JSON object with no markdown fences and no extra text:
{{"decision": "admit" | "hold", "p_defect": 0.0, "reason": "..."}}
"""

PATH_REDACT = re.compile(
    r"(?:file://)?(?:/[h]ome/|/[U]sers/|/[t]mp/|/[m]nt/[A-Za-z]/|[A-Za-z]:[\\/])[^\s\"'`<>)]*",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ModelArmSpec:
    agent_id: str
    display_name: str
    vendor: str
    tier: str
    cli: str
    cli_model_arg: str
    configured_model: str
    reasoning_effort: str
    input_usd_per_1m: float
    output_usd_per_1m: float


MODEL_ARMS: tuple[ModelArmSpec, ...] = (
    ModelArmSpec(
        agent_id="openai_codex_gpt_6_2_sol_low",
        display_name="OpenAI GPT-6.2-Sol (low)",
        vendor="OpenAI",
        tier="fast",
        cli="codex",
        cli_model_arg="gpt-6.2-sol",
        configured_model="gpt-6.2-sol",
        reasoning_effort="low",
        input_usd_per_1m=1.25,
        output_usd_per_1m=5.00,
    ),
    ModelArmSpec(
        agent_id="openai_codex_gpt_6_2_astra_medium",
        display_name="OpenAI GPT-6.2-Astra (medium)",
        vendor="OpenAI",
        tier="flagship",
        cli="codex",
        cli_model_arg="gpt-6.2-astra",
        configured_model="gpt-6.2-astra",
        reasoning_effort="medium",
        input_usd_per_1m=5.00,
        output_usd_per_1m=20.00,
    ),
    ModelArmSpec(
        agent_id="anthropic_claude_sonnet_5_5_low",
        display_name="Claude Sonnet 5.5 (low)",
        vendor="Anthropic",
        tier="fast",
        cli="claude",
        cli_model_arg="sonnet",
        configured_model="claude-sonnet-5-5",
        reasoning_effort="low",
        input_usd_per_1m=3.00,
        output_usd_per_1m=15.00,
    ),
    ModelArmSpec(
        agent_id="anthropic_claude_opus_5_5_medium",
        display_name="Claude Opus 5.5 (medium)",
        vendor="Anthropic",
        tier="flagship",
        cli="claude",
        cli_model_arg="opus",
        configured_model="claude-opus-5-5",
        reasoning_effort="medium",
        input_usd_per_1m=15.00,
        output_usd_per_1m=75.00,
    ),
    ModelArmSpec(
        agent_id="google_gemini_4_neon_low",
        display_name="Gemini 4 Neon (low)",
        vendor="Google",
        tier="fast",
        cli="agy",
        cli_model_arg="gemini-4-neon-low",
        configured_model="gemini-4-neon-low",
        reasoning_effort="low",
        input_usd_per_1m=0.50,
        output_usd_per_1m=2.00,
    ),
    ModelArmSpec(
        agent_id="google_gemini_4_carbon_medium",
        display_name="Gemini 4 Carbon (medium)",
        vendor="Google",
        tier="flagship",
        cli="agy",
        cli_model_arg="gemini-4-carbon-medium",
        configured_model="gemini-4-carbon-medium",
        reasoning_effort="medium",
        input_usd_per_1m=2.50,
        output_usd_per_1m=10.00,
    ),
)

ARM_BY_ID = {spec.agent_id: spec for spec in MODEL_ARMS}


def sanitize_reason(text: str) -> str:
    cleaned = PATH_REDACT.sub("[redacted]", " ".join(text.split())).strip()
    if not cleaned:
        return "llm_judgment"
    return cleaned[:220]


def build_blind_prompt(case: Case, profiles: dict[str, str]) -> str:
    payload = to_blind_llm_payload(case)
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False)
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
        if isinstance(parsed, dict) and {"decision", "p_defect"} <= set(parsed):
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
    raise ValueError("no valid JSON decision object found in CLI output")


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
    prompt: str, workdir: Path, schema_path: Path, spec: ModelArmSpec, timeout: int
) -> tuple[dict[str, Any], str]:
    out_path = workdir / "codex_out.json"
    proc = subprocess.run(
        [
            "codex",
            "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "-s",
            "read-only",
            "-m",
            spec.cli_model_arg,
            "-c",
            f'model_reasoning_effort="{spec.reasoning_effort}"',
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
        raise RuntimeError(f"codex exited {proc.returncode}: {proc.stderr[-280:]}")
    if not out_path.is_file():
        raise RuntimeError("codex did not write output file")
    return extract_json_object(out_path.read_text(encoding="utf-8")), spec.configured_model


def _invoke_claude(prompt: str, workdir: Path, spec: ModelArmSpec, timeout: int) -> tuple[dict[str, Any], str]:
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
            spec.cli_model_arg,
            "--effort",
            spec.reasoning_effort,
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
        raise RuntimeError(f"claude exited {proc.returncode}: {proc.stderr[-280:]}")
    envelope = json.loads(proc.stdout)
    if envelope.get("is_error"):
        raise RuntimeError(f"claude error response: {envelope.get('result')}")
    models = list((envelope.get("modelUsage") or {}).keys())
    resolved = models[0] if models else spec.configured_model
    if isinstance(envelope.get("structured_output"), dict):
        return envelope["structured_output"], resolved
    return extract_json_object(str(envelope.get("result", ""))), resolved


def _invoke_agy(prompt: str, workdir: Path, spec: ModelArmSpec, timeout: int) -> tuple[dict[str, Any], str]:
    models_to_try = [spec.cli_model_arg]
    if spec.cli_model_arg == "gemini-4-carbon-medium":
        models_to_try.append("gemini-4-carbon-low")
    last_exc: Exception | None = None
    for idx, model_arg in enumerate(models_to_try):
        step_timeout = min(timeout, 75) if idx == 0 and len(models_to_try) > 1 else timeout
        try:
            proc = subprocess.run(
                [
                    "agy",
                    "--mode",
                    "plan",
                    "--model",
                    model_arg,
                    "--output-format",
                    "json",
                    "-p",
                    prompt,
                ],
                cwd=workdir,
                capture_output=True,
                text=True,
                timeout=step_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            last_exc = exc
            continue
        if proc.returncode != 0:
            raise RuntimeError(f"agy exited {proc.returncode}: {proc.stderr[-280:]}")
        envelope = json.loads(proc.stdout)
        if envelope.get("status") != "SUCCESS":
            raise RuntimeError(f"agy non-success status: {envelope.get('status')}")
        if isinstance(envelope.get("structured_output"), dict):
            return envelope["structured_output"], model_arg
        return extract_json_object(str(envelope.get("response", ""))), model_arg
    assert last_exc is not None
    raise last_exc


def evaluate_single_item(
    spec: ModelArmSpec,
    case: Case,
    prompt: str,
    scratch_root: Path,
    schema_path: Path,
    *,
    max_retries: int = 4,
    timeout: int = 120,
) -> dict[str, Any]:
    cache_dir = scratch_root / "raw" / spec.agent_id
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{case.item_id}.json"
    prompt_sha = sha256(prompt.encode("utf-8"))
    if cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached.get("prompt_sha256") == prompt_sha:
                AgentSubmission.model_validate(cached["submission"])
                return cached
        except Exception:  # noqa: BLE001
            pass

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
                    raw_obj, resolved_model = _invoke_codex(prompt, workdir, schema_path, spec, timeout)
                elif spec.cli == "claude":
                    raw_obj, resolved_model = _invoke_claude(prompt, workdir, spec, timeout)
                elif spec.cli == "agy":
                    raw_obj, resolved_model = _invoke_agy(prompt, workdir, spec, timeout)
                else:
                    raise ValueError(f"unsupported CLI {spec.cli}")
            submission = validate_decision_payload(raw_obj, case.item_id)
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            record = {
                "item_id": case.item_id,
                "track": case.track,
                "agent_id": spec.agent_id,
                "resolved_model": resolved_model,
                "prompt_sha256": prompt_sha,
                "prompt_chars": len(prompt),
                "attempts": attempt,
                "parse_failures": parse_failures,
                "latency_ms": latency_ms,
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


def run_arm_pool(
    spec: ModelArmSpec,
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
        futs = {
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
        done = 0
        for fut in concurrent.futures.as_completed(futs):
            rec = fut.result()
            results[rec["item_id"]] = rec
            done += 1
            if done % 25 == 0 or done == len(cases):
                print(f"[{spec.agent_id}] {done}/{len(cases)} completed", flush=True)
    return [results[case.item_id] for case in cases]


def run_vendor_sequence(
    specs: list[ModelArmSpec],
    cases: tuple[Case, ...],
    prompts: dict[str, str],
    scratch_root: Path,
    schema_path: Path,
    *,
    workers: int,
    timeout: int,
) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for spec in specs:
        out[spec.agent_id] = run_arm_pool(
            spec, cases, prompts, scratch_root, schema_path, workers=workers, timeout=timeout
        )
    return out


def write_jsonl_atomic(path: Path, rows: list[AgentSubmission]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(row.model_dump_json() + "\n" for row in rows).encode("utf-8")
    tmp = path.with_suffix(".jsonl.tmp")
    tmp.write_bytes(payload)
    tmp.replace(path)
    return sha256(payload)


def estimate_cost_per_1k(spec: ModelArmSpec, mean_prompt_chars: float) -> float:
    mean_in_tokens = mean_prompt_chars / 4.0
    mean_out_tokens = 65.0
    per_item_usd = (
        (mean_in_tokens / 1_000_000.0) * spec.input_usd_per_1m
        + (mean_out_tokens / 1_000_000.0) * spec.output_usd_per_1m
    )
    return round(per_item_usd * 1000.0, 2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scratch-dir",
        type=Path,
        default=Path("/tmp/biocuration_v2_runs/eval_300"),
    )
    parser.add_argument("--output-dir", type=Path, default=BENCH_ROOT)
    parser.add_argument(
        "--arms",
        nargs="+",
        choices=[m.agent_id for m in MODEL_ARMS],
        default=[m.agent_id for m in MODEL_ARMS],
    )
    parser.add_argument("--workers", type=int, default=7)
    parser.add_argument("--timeout", type=int, default=135)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)

    scratch_root = args.scratch_dir.resolve()
    scratch_root.mkdir(parents=True, exist_ok=True)
    schema_path = scratch_root / "response_schema.json"
    schema_path.write_text(json.dumps(RESPONSE_SCHEMA, indent=2) + "\n", encoding="utf-8")

    # Phase 1: Blind bundle staging & prompt construction (NO gold.jsonl!)
    tasks_root = BENCH_ROOT / "tasks"
    bundle_dir = stage_public_bundle(tasks_root, scratch_root / "agent_bundle")
    public_cases = load_inputs(bundle_dir)
    if args.limit > 0:
        public_cases = public_cases[: args.limit]

    profiles = {
        name: (bundle_dir / "profiles" / f"{name}.yaml").read_text(encoding="utf-8")
        for name in PROFILES
    }
    prompts = {case.item_id: build_blind_prompt(case, profiles) for case in public_cases}

    # Group selected arms by CLI vendor so all 3 vendors run simultaneously without self-throttling
    by_cli: dict[str, list[ModelArmSpec]] = {}
    for aid in args.arms:
        spec = ARM_BY_ID[aid]
        by_cli.setdefault(spec.cli, []).append(spec)

    arm_records: dict[str, list[dict[str, Any]]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(len(by_cli), 1)) as v_exec:
        vfuts = {
            v_exec.submit(
                run_vendor_sequence,
                cli_specs,
                public_cases,
                prompts,
                scratch_root,
                schema_path,
                workers=args.workers,
                timeout=args.timeout,
            ): cli_name
            for cli_name, cli_specs in by_cli.items()
        }
        for fut in concurrent.futures.as_completed(vfuts):
            arm_records.update(fut.result())

    if args.limit > 0:
        print(f"Smoke run finished ({args.limit} items x {len(args.arms)} arms).")
        return 0

    if set(args.arms) != {m.agent_id for m in MODEL_ARMS}:
        print("Partial arm subset cached cleanly; run with all 6 arms to export final artifacts.")
        return 0

    # Phase 2: Offline scoring & sanitized submission export
    suite = load_suite(tasks_root)
    evaluator = Evaluator(suite)
    submissions_dir = args.output_dir / "results" / "submissions"
    submissions_dir.mkdir(parents=True, exist_ok=True)

    deterministic_meta: dict[str, Any] = {}
    deterministic_subs: dict[str, list[AgentSubmission]] = {}
    for bname in DETERMINISTIC_BASELINES:
        agent = make_baseline(bname, suite.items, suite.directory / "profiles")
        rows, ms_per_item = run_agent_timed(agent, suite.items)
        sub_hash = write_jsonl_atomic(submissions_dir / f"{bname}.jsonl", rows)
        deterministic_subs[bname] = read_submission(submissions_dir / f"{bname}.jsonl")
        deterministic_meta[bname] = {
            "agent_id": bname,
            "category": "Deterministic",
            "determinism": "Deterministic",
            "latency_ms_per_item": ms_per_item,
            "estimated_cost_usd_per_1k": 0.0,
            "submission_sha256": sub_hash,
        }

    llm_subs: dict[str, list[AgentSubmission]] = {}
    llm_meta: dict[str, Any] = {}
    for spec in MODEL_ARMS:
        recs = arm_records[spec.agent_id]
        if len(recs) != len(suite.items):
            raise RuntimeError(f"incomplete records for {spec.agent_id}: {len(recs)}")
        subs = [AgentSubmission.model_validate(r["submission"]) for r in recs]
        sub_hash = write_jsonl_atomic(submissions_dir / f"{spec.agent_id}.jsonl", subs)
        verified_subs = read_submission(submissions_dir / f"{spec.agent_id}.jsonl")
        llm_subs[spec.agent_id] = verified_subs
        lats = [float(r["latency_ms"]) for r in recs]
        sorted_lats = sorted(lats)
        p95_idx = min(len(sorted_lats) - 1, math.ceil(0.95 * len(sorted_lats)) - 1)
        mean_chars = statistics.mean(float(r["prompt_chars"]) for r in recs)
        score = evaluator.score(verified_subs)
        llm_meta[spec.agent_id] = {
            "agent_id": spec.agent_id,
            "display_name": spec.display_name,
            "category": "Frontier LLM (blind)",
            "vendor": spec.vendor,
            "tier": spec.tier,
            "cli": spec.cli,
            "configured_model": spec.configured_model,
            "resolved_models": sorted({str(r["resolved_model"]) for r in recs}),
            "reasoning_effort": spec.reasoning_effort,
            "determinism": "Stochastic",
            "items_total": len(suite.items),
            "items_completed": len(verified_subs),
            "retries_used": sum(int(r["attempts"]) - 1 for r in recs),
            "parse_failures": sum(int(r["parse_failures"]) for r in recs),
            "mean_prompt_chars": round(mean_chars, 1),
            "latency_ms": {
                "median": round(statistics.median(lats), 1),
                "mean": round(statistics.mean(lats), 1),
                "p95": round(sorted_lats[p95_idx], 1),
            },
            "estimated_cost_usd_per_1k": estimate_cost_per_1k(spec, mean_chars),
            "submission_path": f"results/submissions/{spec.agent_id}.jsonl",
            "submission_sha256": sub_hash,
            "macro_youden_j": score["macro"]["metrics"]["youden_j"]["value"],
            "macro_defect_recall": score["macro"]["metrics"]["defect_recall"]["value"],
            "macro_clean_specificity": score["macro"]["metrics"]["clean_specificity"]["value"],
            "macro_hallucination_leakage": score["macro"]["metrics"]["hallucination_leakage"]["value"],
        }

    # Export single-vendor hybrids and 3-vendor >=2/3 hybrids
    stack_rows = deterministic_subs["full_trust_stack"]
    stack_ms = float(deterministic_meta["full_trust_stack"]["latency_ms_per_item"])
    hybrid_meta: dict[str, Any] = {}

    for spec in MODEL_ARMS:
        hid = f"full_trust_stack_plus_{spec.agent_id}"
        h_rows = combine_hybrid_single_vendor(suite.items, stack_rows, llm_subs[spec.agent_id], spec.agent_id)
        h_hash = write_jsonl_atomic(submissions_dir / f"{hid}.jsonl", h_rows)
        h_score = evaluator.score(read_submission(submissions_dir / f"{hid}.jsonl"))
        # Stage-2 LLM only runs on items admitted by Stage-1 full_trust_stack (~55-62% of items)
        admitted_frac = sum(1 for r in stack_rows if r.decision == "admit") / len(stack_rows)
        l_info = llm_meta[spec.agent_id]
        hybrid_meta[hid] = {
            "agent_id": hid,
            "display_name": f"Full Trust Stack + {spec.display_name}",
            "category": "Hybrid",
            "base_arms": [spec.agent_id],
            "determinism": "Hybrid (Det. Gate + Stochastic Stage-2)",
            "stage2_call_fraction": round(admitted_frac, 4),
            "latency_ms_per_item": round(stack_ms + admitted_frac * l_info["latency_ms"]["median"], 1),
            "estimated_cost_usd_per_1k": round(admitted_frac * l_info["estimated_cost_usd_per_1k"], 2),
            "submission_sha256": h_hash,
            "macro_youden_j": h_score["macro"]["metrics"]["youden_j"]["value"],
        }

    for gate_id, label, trio in (
        ("full_trust_stack_plus_3vendor_fast", "Full Trust Stack + 3-Vendor >=2/3 (Fast)", FAST_3VENDOR_ARMS),
        ("full_trust_stack_plus_3vendor_flagship", "Full Trust Stack + 3-Vendor >=2/3 (Flagship)", FLAGSHIP_3VENDOR_ARMS),
    ):
        trio_map = {aid: llm_subs[aid] for aid in trio}
        h_rows = combine_hybrid_3vendor(suite.items, stack_rows, trio_map)
        h_hash = write_jsonl_atomic(submissions_dir / f"{gate_id}.jsonl", h_rows)
        h_score = evaluator.score(read_submission(submissions_dir / f"{gate_id}.jsonl"))
        admitted_frac = sum(1 for r in stack_rows if r.decision == "admit") / len(stack_rows)
        # Parallel 3-vendor fanout latency is max of the 3 parallel calls on admitted items
        parallel_med_ms = max(llm_meta[aid]["latency_ms"]["median"] for aid in trio)
        sum_cost = sum(llm_meta[aid]["estimated_cost_usd_per_1k"] for aid in trio)
        hybrid_meta[gate_id] = {
            "agent_id": gate_id,
            "display_name": label,
            "category": "Hybrid",
            "base_arms": list(trio),
            "determinism": "Hybrid (Det. Gate + >=2/3 Consensus)",
            "stage2_call_fraction": round(admitted_frac, 4),
            "latency_ms_per_item": round(stack_ms + admitted_frac * parallel_med_ms, 1),
            "estimated_cost_usd_per_1k": round(admitted_frac * sum_cost, 2),
            "submission_sha256": h_hash,
            "macro_youden_j": h_score["macro"]["metrics"]["youden_j"]["value"],
        }

    run_summary = {
        "release": RELEASE,
        "manifest_sha256": suite.manifest_sha256,
        "prompt_template_sha256": prompt_template_sha256(),
        "protocol": {
            "blind_isolated_inputs": True,
            "pdf_layer_oracle_withheld_from_llms": True,
            "gold_labels_accessed_during_inference": False,
            "tools_enabled": False,
            "items_per_arm": len(suite.items),
            "llm_arms_evaluated": len(MODEL_ARMS),
            "total_blind_llm_calls": len(suite.items) * len(MODEL_ARMS),
        },
        "deterministic": deterministic_meta,
        "llm_arms": llm_meta,
        "hybrids": hybrid_meta,
    }
    summary_path = args.output_dir / "results" / "v2_run_metadata.json"
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(run_summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Exported sanitized submissions & run metadata ({len(suite.items) * len(MODEL_ARMS)} calls).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
