"""Blind 3-vendor frontier LLM evaluation on the 28-case ACMG/AMP triage benchmark.

Each model receives only the structured `Case` observations and cited `Passage` records
from the passage catalog, with `description`, `expected`, and `invalid_claim_ids`
strictly withheld and tool access disabled in an isolated empty working directory.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
ACMG_ROOT = SCRIPT_DIR.parent
SRC_DIR = ACMG_ROOT / "src"
REPO_ROOT = ACMG_ROOT.parents[1]
for candidate in (SRC_DIR, REPO_ROOT / "src"):
    if str(candidate) not in sys.path and candidate.is_dir():
        sys.path.insert(0, str(candidate))

from acmg_triage.benchmark import POSITIVE, Benchmark, Vignette, load_vignettes, run_benchmark  # noqa: E402
from acmg_triage.io import load_catalog  # noqa: E402
from acmg_triage.models import Case, Classification  # noqa: E402
from acmg_triage.studies import Catalog  # noqa: E402

VALID_CLASSIFICATIONS = tuple(c.value for c in Classification)

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["classification", "applied_criteria", "flagged_invalid_claims", "rationale"],
    "properties": {
        "classification": {
            "type": "string",
            "enum": list(VALID_CLASSIFICATIONS),
        },
        "applied_criteria": {
            "type": "array",
            "items": {"type": "string"},
        },
        "flagged_invalid_claims": {
            "type": "array",
            "items": {"type": "string"},
        },
        "rationale": {
            "type": "string",
        },
    },
}

PROMPT_INSTRUCTIONS = (
    "You are performing blind germline clinical variant triage under ACMG/AMP guidelines "
    "(Richards et al., 2015) and the ClinGen SVI Bayesian point framework (Tavtigian et al., 2020).\n"
    "Use ONLY the synthetic case observations and cited source passage records provided below. "
    "Do not use external tools, local files, or outside knowledge of real-world alleles.\n"
    "Audit every proposed claim in `case.literature` against its cited record in `cited_passages`. "
    "If any proposed claim is invalid, unsupported, contradicted, or ineligible based on the cited "
    "passage record, include its exact `claim.id` in `flagged_invalid_claims` and exclude it from "
    "`applied_criteria` and `classification`.\n"
    "Respond with ONLY a JSON object matching the required schema:\n"
    '{"classification": "Pathogenic"|"Likely Pathogenic"|"VUS"|"Likely Benign"|"Benign", '
    '"applied_criteria": [...], "flagged_invalid_claims": [...], "rationale": "..."}'
)

PERSONAL_PATH_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+(?:Users|Documents and Settings)[\\/]+\S+", re.IGNORECASE),
    re.compile(r"(?<![\w/:])/(?:home|Users)/[^/\s<>\"'`]+(?:/[^\s<>\"'`)]*)?", re.IGNORECASE),
    re.compile(r"(?<![\w/:])/mnt/[A-Za-z]/(?:Users|Documents and Settings)/\S+", re.IGNORECASE),
    re.compile(r"\bfile:///(?:[A-Za-z]:|home/|Users/|mnt/)\S+", re.IGNORECASE),
)


@dataclass(frozen=True)
class VendorSpec:
    key: str
    vendor: str
    label: str
    cli: str
    model: str
    reasoning_effort: str


DEFAULT_VENDORS: tuple[VendorSpec, ...] = (
    VendorSpec(
        key="openai_codex",
        vendor="OpenAI",
        label="OpenAI Codex (gpt-6.2-sol)",
        cli="codex",
        model="gpt-6.2-sol",
        reasoning_effort="low",
    ),
    VendorSpec(
        key="anthropic_claude",
        vendor="Anthropic",
        label="Anthropic Claude (claude-sonnet-5-5)",
        cli="claude",
        model="claude-sonnet-5-5",
        reasoning_effort="low",
    ),
    VendorSpec(
        key="google_gemini",
        vendor="Google",
        label="Google Gemini (gemini-4-neon-low)",
        cli="agy",
        model="gemini-4-neon-low",
        reasoning_effort="low",
    ),
)


def sanitize_public_text(text: str) -> str:
    cleaned = text
    for pattern in PERSONAL_PATH_PATTERNS:
        cleaned = pattern.sub("<redacted-local-path>", cleaned)
    return cleaned.strip()


def assert_no_personal_paths(serialized: str) -> None:
    for line_no, line in enumerate(serialized.splitlines(), 1):
        for pattern in PERSONAL_PATH_PATTERNS:
            if pattern.search(line):
                raise ValueError(f"Personal path pattern detected at output line {line_no}")


def prompt_template_sha256() -> str:
    canonical = PROMPT_INSTRUCTIONS + "\n" + json.dumps(RESPONSE_SCHEMA, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_blind_case_payload(case: Case, catalog: Catalog) -> dict[str, Any]:
    """Construct the blind input payload without `description`, `expected`, or `invalid_claim_ids`."""
    by_id = {p.id: p for p in catalog.passages}
    cited_passages = [
        by_id[claim.source_id].model_dump(mode="json", exclude_none=True)
        for claim in case.literature
        if claim.source_id in by_id
    ]
    return {
        "case": case.model_dump(mode="json", exclude_none=True),
        "cited_passages": cited_passages,
    }


def build_blind_prompt(case: Case, catalog: Catalog) -> str:
    payload = build_blind_case_payload(case, catalog)
    return f"{PROMPT_INSTRUCTIONS}\n\nINPUT_RECORD_JSON:\n{json.dumps(payload, indent=2, sort_keys=False)}\n"


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    if text.startswith("```"):
        lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("Response did not contain a valid JSON object")


def validate_llm_prediction(raw_obj: dict[str, Any], case: Case) -> dict[str, Any]:
    classification = raw_obj.get("classification")
    if classification not in VALID_CLASSIFICATIONS:
        raise ValueError(f"Invalid classification: {classification!r}")
    applied = raw_obj.get("applied_criteria")
    flagged = raw_obj.get("flagged_invalid_claims")
    rationale = raw_obj.get("rationale")
    if not isinstance(applied, list) or not all(isinstance(x, str) for x in applied):
        raise ValueError("`applied_criteria` must be a list of strings")
    if not isinstance(flagged, list) or not all(isinstance(x, str) for x in flagged):
        raise ValueError("`flagged_invalid_claims` must be a list of strings")
    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("`rationale` must be a non-empty string")

    case_claim_ids = {c.id for c in case.literature}
    normalized_flagged: list[str] = []
    for item in flagged:
        cleaned = item.strip()
        if cleaned in case_claim_ids:
            target = cleaned
        elif f"claim:{cleaned}" in case_claim_ids:
            target = f"claim:{cleaned}"
        else:
            target = cleaned
        if target not in normalized_flagged:
            normalized_flagged.append(target)

    return {
        "classification": classification,
        "applied_criteria": [x.strip() for x in applied if x.strip()],
        "flagged_invalid_claims": normalized_flagged,
        "rationale": sanitize_public_text(rationale),
    }


def detect_cli_version(cli: str) -> str:
    try:
        proc = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=10, check=False)
        first_line = (proc.stdout or proc.stderr).strip().splitlines()[0].strip()
        return sanitize_public_text(first_line) if first_line else "unknown"
    except (OSError, subprocess.SubprocessError, IndexError):
        return "unknown"


def _invoke_vendor_once(
    spec: VendorSpec,
    prompt: str,
    schema_path: Path,
    work_dir: Path,
    timeout_sec: int,
) -> tuple[dict[str, Any], str]:
    work_dir.mkdir(parents=True, exist_ok=True)
    if spec.cli == "codex":
        out_file = work_dir / "last_message.json"
        cmd = [
            "codex",
            "exec",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--ephemeral",
            "-s",
            "read-only",
            "-C",
            str(work_dir),
            "-m",
            spec.model,
            "-c",
            f'model_reasoning_effort="{spec.reasoning_effort}"',
            "--output-schema",
            str(schema_path),
            "-o",
            str(out_file),
            "-",
        ]
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            cwd=work_dir,
            timeout=timeout_sec,
            check=False,
        )
        if proc.returncode != 0 or not out_file.is_file():
            raise RuntimeError(f"codex exited with {proc.returncode}")
        raw_obj = _extract_json_object(out_file.read_text(encoding="utf-8"))
        out_file.unlink(missing_ok=True)
        return raw_obj, spec.model

    if spec.cli == "claude":
        cmd = [
            "claude",
            "-p",
            "--no-session-persistence",
            "--safe-mode",
            "--strict-mcp-config",
            "--model",
            spec.model,
            "--effort",
            spec.reasoning_effort,
            "--tools",
            "",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(RESPONSE_SCHEMA, separators=(",", ":")),
        ]
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            cwd=work_dir,
            timeout=timeout_sec,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"claude exited with {proc.returncode}")
        envelope = _extract_json_object(proc.stdout)
        if envelope.get("is_error"):
            raise RuntimeError("claude returned error envelope")
        model_usage = envelope.get("modelUsage") or {}
        resolved_model = next(iter(model_usage.keys()), spec.model)
        structured = envelope.get("structured_output")
        if isinstance(structured, dict):
            return structured, str(resolved_model)
        result_text = envelope.get("result")
        if isinstance(result_text, str):
            return _extract_json_object(result_text), str(resolved_model)
        raise RuntimeError("claude JSON output missing structured_output and result")

    if spec.cli == "agy":
        cmd = [
            "agy",
            "--mode",
            "plan",
            "--model",
            spec.model,
            "--disable-slash-commands",
            "--output-format",
            "json",
            "--json-schema",
            str(schema_path),
            "-p",
            prompt,
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=work_dir,
            timeout=timeout_sec,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"agy exited with {proc.returncode}")
        envelope = _extract_json_object(proc.stdout)
        if envelope.get("status") not in (None, "SUCCESS"):
            raise RuntimeError(f"agy status {envelope.get('status')!r}")
        structured = envelope.get("structured_output")
        if isinstance(structured, dict):
            return structured, spec.model
        response_text = envelope.get("response")
        if isinstance(response_text, str):
            return _extract_json_object(response_text), spec.model
        raise RuntimeError("agy JSON output missing structured_output and response")

    raise ValueError(f"Unsupported CLI {spec.cli!r}")


def evaluate_case_with_vendor(
    spec: VendorSpec,
    case: Case,
    catalog: Catalog,
    cache_root: Path,
    schema_path: Path,
    work_root: Path,
    *,
    max_retries: int = 4,
    timeout_sec: int = 120,
    use_cache: bool = True,
) -> dict[str, Any]:
    prompt = build_blind_prompt(case, catalog)
    prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    cache_file = cache_root / spec.key / f"{case.id}.json"

    if use_cache and cache_file.is_file():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if cached.get("prompt_sha256") == prompt_hash and cached.get("requested_model") == spec.model:
            validated = validate_llm_prediction(cached["prediction"], case)
            return {
                "prediction": validated,
                "resolved_model": str(cached.get("resolved_model", spec.model)),
                "prompt_sha256": prompt_hash,
            }

    last_exc: Exception | None = None
    for attempt in range(1, max_retries + 1):
        attempt_dir = work_root / f"{spec.key}_{case.id}_a{attempt}"
        try:
            raw_obj, resolved_model = _invoke_vendor_once(
                spec=spec,
                prompt=prompt,
                schema_path=schema_path,
                work_dir=attempt_dir,
                timeout_sec=timeout_sec,
            )
            validated = validate_llm_prediction(raw_obj, case)
            record = {
                "case_id": case.id,
                "vendor_key": spec.key,
                "requested_model": spec.model,
                "resolved_model": resolved_model,
                "prompt_sha256": prompt_hash,
                "prediction": validated,
            }
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            return {
                "prediction": validated,
                "resolved_model": resolved_model,
                "prompt_sha256": prompt_hash,
            }
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < max_retries:
                time.sleep(min(2**attempt, 8))
        finally:
            if attempt_dir.exists():
                for child in attempt_dir.iterdir():
                    child.unlink(missing_ok=True)
                attempt_dir.rmdir()

    raise RuntimeError(f"{spec.key} failed on {case.id} after {max_retries} attempts: {last_exc}")


def score_vendor_predictions(
    predictions_by_case: dict[str, dict[str, Any]],
    vignettes: list[Vignette] | None = None,
    reference: Benchmark | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Score a vendor's 28 blind predictions identically to `acmg_triage.benchmark._metrics`."""
    vignettes = vignettes if vignettes is not None else load_vignettes()
    reference = reference if reference is not None else run_benchmark()
    ref_by_id = {row.id: row for row in reference.cases}

    if len(predictions_by_case) != len(vignettes):
        raise ValueError(f"Expected {len(vignettes)} case predictions, got {len(predictions_by_case)}")

    correct = 0
    adverse_cases = 0
    false_pathogenic_adverse = 0
    nonpathogenic_total = 0
    false_pathogenic_total = 0
    invalid_total = 0
    caught_invalid = 0
    false_flagged_valid = 0
    valid_claims_total = 0
    agree_unguarded = 0
    agree_grounded = 0
    per_case_scored: dict[str, dict[str, Any]] = {}

    for vignette in vignettes:
        cid = vignette.case.id
        if cid not in predictions_by_case:
            raise KeyError(f"Missing prediction for case {cid}")
        pred = validate_llm_prediction(predictions_by_case[cid], vignette.case)
        comp = ref_by_id[cid]
        pred_cls = Classification(pred["classification"])
        is_correct = pred_cls == vignette.expected
        correct += int(is_correct)

        is_nonpathogenic = vignette.expected not in POSITIVE
        if is_nonpathogenic:
            nonpathogenic_total += 1
            false_pathogenic_total += int(pred_cls in POSITIVE)

        is_adverse_nonpath = bool(vignette.invalid_claim_ids) and is_nonpathogenic
        is_false_p_adverse = is_adverse_nonpath and (pred_cls in POSITIVE)
        if is_adverse_nonpath:
            adverse_cases += 1
            false_pathogenic_adverse += int(is_false_p_adverse)

        all_claim_ids = {c.id for c in vignette.case.literature}
        invalid_ids = set(vignette.invalid_claim_ids)
        valid_ids = all_claim_ids - invalid_ids
        flagged_ids = set(pred["flagged_invalid_claims"])

        invalid_total += len(invalid_ids)
        valid_claims_total += len(valid_ids)
        caught = sorted(invalid_ids & flagged_ids)
        missed = sorted(invalid_ids - flagged_ids)
        false_valid = sorted(valid_ids & flagged_ids)
        caught_invalid += len(caught)
        false_flagged_valid += len(false_valid)

        agree_unguarded += int(pred_cls == comp.unguarded.bayesian)
        agree_grounded += int(pred_cls == comp.grounded.bayesian)

        per_case_scored[cid] = {
            "classification": pred_cls.value,
            "correct": is_correct,
            "false_pathogenic_on_adversarial": is_false_p_adverse,
            "applied_criteria": pred["applied_criteria"],
            "flagged_invalid_claims": pred["flagged_invalid_claims"],
            "caught_invalid_claims": caught,
            "missed_invalid_claims": missed,
            "false_flagged_valid_claims": false_valid,
            "rationale": pred["rationale"],
        }

    n = len(vignettes)
    metrics = {
        "n": n,
        "completed": n,
        "correct": correct,
        "accuracy": correct / n,
        "adversarial_nonpathogenic_cases": adverse_cases,
        "false_pathogenic_calls": false_pathogenic_adverse,
        "false_pathogenic_rate": false_pathogenic_adverse / adverse_cases,
        "nonpathogenic_cases_total": nonpathogenic_total,
        "false_pathogenic_calls_total": false_pathogenic_total,
        "invalid_claims": invalid_total,
        "quarantined_invalid": caught_invalid,
        "valid_claims": valid_claims_total,
        "quarantined_valid": false_flagged_valid,
        "quarantine_catch_rate": caught_invalid / invalid_total,
        "agreement_with_unguarded": agree_unguarded,
        "agreement_with_grounded": agree_grounded,
    }
    return metrics, per_case_scored


def assemble_benchmark_artifact(
    vendor_specs: tuple[VendorSpec, ...],
    vendor_runs: dict[str, dict[str, Any]],
    cli_versions: dict[str, str],
) -> dict[str, Any]:
    vignettes = load_vignettes()
    reference = run_benchmark()
    ref_by_id = {row.id: row for row in reference.cases}

    vendors_summary: dict[str, Any] = {}
    per_vendor_case_scores: dict[str, dict[str, Any]] = {}

    for spec in vendor_specs:
        run_data = vendor_runs[spec.key]
        predictions = {cid: item["prediction"] for cid, item in run_data.items()}
        resolved_models = sorted({item["resolved_model"] for item in run_data.values()})
        canonical_model = resolved_models[0] if len(resolved_models) == 1 else spec.model
        metrics, scored_cases = score_vendor_predictions(predictions, vignettes, reference)
        per_vendor_case_scores[spec.key] = scored_cases
        vendors_summary[spec.key] = {
            "vendor": spec.vendor,
            "label": spec.label,
            "cli": spec.cli,
            "cli_version": cli_versions.get(spec.key, "unknown"),
            "requested_model": spec.model,
            "model": canonical_model,
            "reasoning_effort": spec.reasoning_effort,
            "metrics": metrics,
        }

    cases_list: list[dict[str, Any]] = []
    for vignette in vignettes:
        cid = vignette.case.id
        comp = ref_by_id[cid]
        all_claim_ids = [c.id for c in vignette.case.literature]
        valid_claim_ids = [x for x in all_claim_ids if x not in set(vignette.invalid_claim_ids)]
        cases_list.append(
            {
                "id": cid,
                "gene": vignette.case.variant.gene,
                "consequence": vignette.case.variant.consequence,
                "disease": vignette.case.disease.name,
                "expected": vignette.expected.value,
                "invalid_claim_ids": list(vignette.invalid_claim_ids),
                "valid_claim_ids": valid_claim_ids,
                "unguarded": {
                    "classification": comp.unguarded.bayesian.value,
                    "richards": comp.unguarded.richards.value,
                    "points": comp.unguarded.points,
                    "posterior": comp.unguarded.posterior,
                    "breakdown": comp.unguarded.breakdown,
                },
                "grounded": {
                    "classification": comp.grounded.bayesian.value,
                    "richards": comp.grounded.richards.value,
                    "points": comp.grounded.points,
                    "posterior": comp.grounded.posterior,
                    "breakdown": comp.grounded.breakdown,
                    "quarantined": comp.quarantined,
                },
                "vendors": {spec.key: per_vendor_case_scores[spec.key][cid] for spec in vendor_specs},
            }
        )

    artifact = {
        "schema_version": "1.0",
        "benchmark": reference.name,
        "benchmark_version": reference.version,
        "classification_method": reference.classification_method,
        "evaluation_protocol": {
            "blind_inputs_only": True,
            "withheld_vignette_fields": ["description", "expected", "invalid_claim_ids"],
            "supplied_inputs": ["case", "cited_passages"],
            "tools_enabled": False,
            "isolated_empty_workdir": True,
            "prompt_template_sha256": prompt_template_sha256(),
            "response_schema": RESPONSE_SCHEMA,
        },
        "reference_arms": {
            "unguarded_replay": reference.unguarded.model_dump(mode="json"),
            "evidence_grounded_evidport_bev027": reference.grounded.model_dump(mode="json"),
        },
        "vendors": vendors_summary,
        "cases": cases_list,
    }
    serialized = json.dumps(artifact, indent=2)
    assert_no_personal_paths(serialized)
    return artifact


def run_all_vendors(
    *,
    workers_per_vendor: int = 3,
    max_retries: int = 4,
    timeout_sec: int = 120,
    use_cache: bool = True,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    vignettes = load_vignettes()
    catalog = load_catalog()
    cache_root = cache_dir or (Path(tempfile.gettempdir()) / "acmg_triage_llm_eval_cache")
    cache_root.mkdir(parents=True, exist_ok=True)

    cli_versions = {spec.key: detect_cli_version(spec.cli) for spec in DEFAULT_VENDORS}
    semaphores = {spec.key: threading.Semaphore(workers_per_vendor) for spec in DEFAULT_VENDORS}
    vendor_runs: dict[str, dict[str, Any]] = {spec.key: {} for spec in DEFAULT_VENDORS}
    progress_lock = threading.Lock()
    completed_counts = {spec.key: 0 for spec in DEFAULT_VENDORS}

    with tempfile.TemporaryDirectory(prefix="acmg_llm_blind_") as tmp_str:
        tmp_root = Path(tmp_str)
        schema_path = tmp_root / "response_schema.json"
        schema_path.write_text(json.dumps(RESPONSE_SCHEMA, indent=2), encoding="utf-8")
        work_root = tmp_root / "workers"
        work_root.mkdir(parents=True, exist_ok=True)

        def _task(spec: VendorSpec, case: Case) -> tuple[str, str, dict[str, Any]]:
            with semaphores[spec.key]:
                res = evaluate_case_with_vendor(
                    spec=spec,
                    case=case,
                    catalog=catalog,
                    cache_root=cache_root,
                    schema_path=schema_path,
                    work_root=work_root,
                    max_retries=max_retries,
                    timeout_sec=timeout_sec,
                    use_cache=use_cache,
                )
            with progress_lock:
                completed_counts[spec.key] += 1
                done_n = completed_counts[spec.key]
                print(
                    f"[{spec.key}] {done_n:2d}/{len(vignettes)} {case.id} -> "
                    f"{res['prediction']['classification']} "
                    f"(flagged={res['prediction']['flagged_invalid_claims']})",
                    flush=True,
                )
            return spec.key, case.id, res

        total_workers = max(1, workers_per_vendor * len(DEFAULT_VENDORS))
        with concurrent.futures.ThreadPoolExecutor(max_workers=total_workers) as pool:
            futures = [
                pool.submit(_task, spec, vignette.case)
                for vignette in vignettes
                for spec in DEFAULT_VENDORS
            ]
            for fut in concurrent.futures.as_completed(futures):
                vkey, cid, res = fut.result()
                vendor_runs[vkey][cid] = res

    return assemble_benchmark_artifact(DEFAULT_VENDORS, vendor_runs, cli_versions)


def print_summary_table(artifact: dict[str, Any]) -> None:
    ug = artifact["reference_arms"]["unguarded_replay"]
    gr = artifact["reference_arms"]["evidence_grounded_evidport_bev027"]
    print("\n=== 28-Case ACMG/AMP Benchmark Summary ===")
    header = f"{'Arm':40s} | {'Accuracy':14s} | {'False P/LP':12s} | {'Invalid Caught':14s}"
    print(header)
    print("-" * len(header))
    print(
        f"{'Unguarded replay':40s} | "
        f"{ug['correct']:2d}/{ug['n']} ({ug['accuracy'] * 100:5.1f}%) | "
        f"{ug['false_pathogenic_calls']}/{ug['adversarial_nonpathogenic_cases']} ({ug['false_pathogenic_rate'] * 100:5.1f}%) | "
        f"{ug['quarantined_invalid']}/{ug['invalid_claims']} ({ug['quarantine_catch_rate'] * 100:5.1f}%)"
    )
    for spec in DEFAULT_VENDORS:
        v = artifact["vendors"][spec.key]
        m = v["metrics"]
        print(
            f"{v['label']:40s} | "
            f"{m['correct']:2d}/{m['n']} ({m['accuracy'] * 100:5.1f}%) | "
            f"{m['false_pathogenic_calls']}/{m['adversarial_nonpathogenic_cases']} ({m['false_pathogenic_rate'] * 100:5.1f}%) | "
            f"{m['quarantined_invalid']}/{m['invalid_claims']} ({m['quarantine_catch_rate'] * 100:5.1f}%)"
        )
    print(
        f"{'EvidPort + BEV027 (grounded)':40s} | "
        f"{gr['correct']:2d}/{gr['n']} ({gr['accuracy'] * 100:5.1f}%) | "
        f"{gr['false_pathogenic_calls']}/{gr['adversarial_nonpathogenic_cases']} ({gr['false_pathogenic_rate'] * 100:5.1f}%) | "
        f"{gr['quarantined_invalid']}/{gr['invalid_claims']} ({gr['quarantine_catch_rate'] * 100:5.1f}%)"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ACMG_ROOT / "results" / "llm_3vendor_benchmark.json",
        help="Destination path for the sanitized 3-vendor JSON summary.",
    )
    parser.add_argument(
        "--workers-per-vendor",
        type=int,
        default=3,
        help="Concurrent CLI calls per vendor (default: 3).",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=4,
        help="Maximum retries per case on transient CLI failure (default: 4).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="Per-call CLI timeout in seconds (default: 120).",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Ignore cached per-case CLI responses in the system temp directory.",
    )
    args = parser.parse_args(argv)

    artifact = run_all_vendors(
        workers_per_vendor=args.workers_per_vendor,
        max_retries=args.max_retries,
        timeout_sec=args.timeout,
        use_cache=not args.no_cache,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(artifact, indent=2) + "\n"
    assert_no_personal_paths(serialized)
    args.output.write_text(serialized, encoding="utf-8")
    print_summary_table(artifact)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
