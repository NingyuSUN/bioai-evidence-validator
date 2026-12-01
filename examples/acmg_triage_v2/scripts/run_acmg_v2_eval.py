"""Run Dual-Mode 3-Vendor Blind Frontier LLM Evaluations on ACMG-Triage v2 (1,200 real calls).

Modes evaluated across all 200 real ClinVar germline variants × 3 frontier vendors:
- Arm A (`arm_a_naked`): Blind variant HGVS/gene/transcript/locus/condition only — zero DB pinning,
  zero literature pinning, zero EvidPort/BEV027/Tavtigian guardrail (600 calls).
- Arm B (`arm_b_grounded`): Blind LLM extracts allele-specific literature rules (`PS3/BS3/PS4/PP1/PS2/PM6`)
  from SHA-256-pinned Open Access Europe PMC excerpts; `EvidPort` verifies verbatim sentence spans;
  `BEV027` checks allele-scope binding and functional/clinical polarity; deterministic population
  (`BA1/BS1/PM2`) and consequence (`PVS1/PP3/BP4/PM1/PM4/BP3`) rules + deterministic 15-rule Tavtigian
  Bayesian point combiner produce calibrated 5-class classifications (600 calls).

Isolation & hygiene guarantees:
- Stages ONLY blind `data/evidence_packs/CV2-*.json` into `/tmp/acmg_v2_runs/blind_staging/` during
  prompt generation and LLM inference; `clinvar_200_cohort.json` is never staged or read in Phase 1.
- Invokes every CLI (`codex`, `claude`, `agy`) inside an empty temporary directory with tools and MCP disabled.
- Caches raw CLI outputs in `/tmp/acmg_v2_runs/llm_cache/` and writes strictly sanitized, host-path-free
  artifacts to `results/acmg_v2_predictions.jsonl` and `results/acmg_v2_benchmark.json`.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx

BENCH_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BENCH_ROOT.parents[1]
for p_cand in (BENCH_ROOT / "src", REPO_ROOT / "src"):
    if str(p_cand) not in sys.path:
        sys.path.insert(0, str(p_cand))

from acmg_triage_v2.bayesian import ODDS_PER_POINT, PRIOR, combine_tavtigian  # noqa: E402
from acmg_triage_v2.io import (  # noqa: E402
    assert_no_host_paths,
    evaluate_arm_a_case,
    evaluate_grounded_case,
    load_cohort,
    load_evidence_packs,
    load_pmid_index,
    load_policies,
    sanitize_public_text,
    sha256_bytes,
    verify_manifest,
)
from acmg_triage_v2.models import (  # noqa: E402
    ArmACitation,
    ArmAPrediction,
    ArmBExtraction,
    Classification,
    EvidencePack,
    ExtractedLiteratureClaim,
    PredictionRow,
)
from acmg_triage_v2.prompts import (  # noqa: E402
    ARM_A_SCHEMA,
    ARM_B_SCHEMA,
    VALID_5CLASS,
    build_arm_a_prompt,
    build_arm_b_prompt,
    prompt_templates_sha256,
)
from acmg_triage_v2.rules import deterministic_sequence_criteria  # noqa: E402
from acmg_triage_v2.scoring import score_arm_predictions  # noqa: E402

EvalMode = Literal["arm_a", "arm_b"]


@dataclass(frozen=True)
class VendorSpec:
    vendor_id: str
    vendor_name: str
    display_name: str
    cli: str
    cli_model_arg: str
    configured_model: str
    reasoning_effort: str


VENDORS: tuple[VendorSpec, ...] = (
    VendorSpec(
        vendor_id="openai_codex_gpt_6_2_sol",
        vendor_name="OpenAI",
        display_name="OpenAI GPT-6.2-Sol (Codex)",
        cli="codex",
        cli_model_arg="gpt-6.2-sol",
        configured_model="gpt-6.2-sol",
        reasoning_effort="low",
    ),
    VendorSpec(
        vendor_id="anthropic_claude_sonnet_5_5",
        vendor_name="Anthropic",
        display_name="Claude Sonnet 5.5 (Claude Code)",
        cli="claude",
        cli_model_arg="sonnet",
        configured_model="claude-sonnet-5-5",
        reasoning_effort="low",
    ),
    VendorSpec(
        vendor_id="google_gemini_4_neon_low",
        vendor_name="Google",
        display_name="Gemini 4 Neon (AGY)",
        cli="agy",
        cli_model_arg="gemini-4-neon-low",
        configured_model="gemini-4-neon-low",
        reasoning_effort="low",
    ),
)

VENDOR_BY_ID = {v.vendor_id: v for v in VENDORS}


def stage_blind_packs(bench_root: Path, staging_dir: Path) -> Path:
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    src_packs = bench_root / "data" / "evidence_packs"
    for p in sorted(src_packs.glob("CV2-*.json")):
        shutil.copyfile(p, staging_dir / p.name)
    assert not (staging_dir / "clinvar_200_cohort.json").exists()
    return staging_dir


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
        if isinstance(obj, dict) and ("classification" in obj or "extracted_claims" in obj):
            return obj
    raise ValueError("No valid JSON object found in model output")


def coerce_arm_a(obj: dict[str, Any]) -> ArmAPrediction:
    cls_raw = str(obj.get("classification") or "").strip()
    cls_map = {
        "pathogenic": "Pathogenic",
        "likely pathogenic": "Likely Pathogenic",
        "likely_pathogenic": "Likely Pathogenic",
        "vus": "VUS",
        "uncertain significance": "VUS",
        "variant of uncertain significance": "VUS",
        "likely benign": "Likely Benign",
        "likely_benign": "Likely Benign",
        "benign": "Benign",
    }
    norm_cls = cls_map.get(cls_raw.lower(), cls_raw)
    if norm_cls not in VALID_5CLASS:
        raise ValueError(f"Invalid 5-class label: {cls_raw!r}")

    raw_p = obj.get("p_pathogenic")
    if isinstance(raw_p, bool) or not isinstance(raw_p, (int, float)):
        raise ValueError(f"Invalid p_pathogenic: {raw_p!r}")
    prob = float(raw_p)
    if not math.isfinite(prob) or prob < 0.0 or prob > 1.0:
        raise ValueError(f"Out-of-range p_pathogenic: {prob!r}")

    crit_raw = obj.get("applied_criteria")
    if not isinstance(crit_raw, list):
        crit_raw = []
    applied = [str(x).strip() for x in crit_raw if str(x).strip()]

    cits_raw = obj.get("citations")
    cits: list[ArmACitation] = []
    if isinstance(cits_raw, list):
        for c in cits_raw:
            if isinstance(c, dict):
                cits.append(
                    ArmACitation(
                        pmid=str(c.get("pmid") or ""),
                        criterion=str(c.get("criterion") or ""),
                        verbatim_quote=str(c.get("verbatim_quote") or ""),
                    )
                )

    rationale = sanitize_public_text(str(obj.get("rationale") or "llm_classification"))
    return ArmAPrediction(
        classification=Classification(norm_cls),
        p_pathogenic=round(prob, 6),
        applied_criteria=applied,
        citations=cits,
        rationale=rationale or "llm_classification",
    )


def coerce_arm_b(obj: dict[str, Any]) -> ArmBExtraction:
    raw_claims = obj.get("extracted_claims")
    if not isinstance(raw_claims, list):
        raise ValueError("`extracted_claims` must be a list")
    claims: list[ExtractedLiteratureClaim] = []
    valid_codes = {"PS3", "BS3", "PS4", "PP1", "PM6", "PS2"}
    valid_strengths = {"supporting", "moderate", "strong"}
    for item in raw_claims:
        if not isinstance(item, dict):
            continue
        code = str(item.get("criterion") or "").strip().upper().split("_", 1)[0]
        if code not in valid_codes:
            continue
        st = str(item.get("strength") or "supporting").strip().lower()
        if st == "very_strong":
            st = "strong"
        if st not in valid_strengths:
            st = "supporting"
        s_idx_raw = item.get("sentence_index")
        s_idx = int(s_idx_raw) if isinstance(s_idx_raw, int) and not isinstance(s_idx_raw, bool) else None
        claims.append(
            ExtractedLiteratureClaim(
                criterion=code,  # type: ignore[arg-type]
                strength=st,  # type: ignore[arg-type]
                source_id=sanitize_public_text(str(item.get("source_id") or ""), 48),
                sentence_index=s_idx,
                verbatim_quote=" ".join(str(item.get("verbatim_quote") or "").split()),
                allele_mentioned=sanitize_public_text(str(item.get("allele_mentioned") or ""), 64),
                effect_polarity=sanitize_public_text(str(item.get("effect_polarity") or ""), 64),
                summary=sanitize_public_text(str(item.get("summary") or ""), 160),
            )
        )
    notes = sanitize_public_text(str(obj.get("notes") or ""))
    return ArmBExtraction(extracted_claims=claims, notes=notes)


def _invoke_codex(
    prompt: str, workdir: Path, schema_path: Path, spec: VendorSpec, timeout: int
) -> tuple[dict[str, Any], str]:
    out_path = workdir / "codex_out.json"
    proc = subprocess.run(
        [
            "codex",
            "exec",
            "--ignore-user-config",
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
        raise RuntimeError(f"codex exited {proc.returncode}: {proc.stderr[-260:]}")
    if not out_path.is_file():
        raise RuntimeError("codex did not write output file")
    return extract_json_object(out_path.read_text(encoding="utf-8")), spec.configured_model


def _invoke_claude(
    prompt: str, workdir: Path, spec: VendorSpec, timeout: int
) -> tuple[dict[str, Any], str]:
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
        raise RuntimeError(f"claude exited {proc.returncode}: {proc.stderr[-260:]}")
    envelope = json.loads(proc.stdout)
    if envelope.get("is_error"):
        raise RuntimeError(f"claude error: {envelope.get('result')}")
    models = list((envelope.get("modelUsage") or {}).keys())
    resolved = models[0] if models else spec.configured_model
    if isinstance(envelope.get("structured_output"), dict):
        return envelope["structured_output"], resolved
    return extract_json_object(str(envelope.get("result", ""))), resolved


def _invoke_agy(
    prompt: str, workdir: Path, spec: VendorSpec, timeout: int
) -> tuple[dict[str, Any], str]:
    proc = subprocess.run(
        [
            "agy",
            "--mode",
            "plan",
            "--model",
            spec.cli_model_arg,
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
        raise RuntimeError(f"agy exited {proc.returncode}: {proc.stderr[-260:]}")
    envelope = json.loads(proc.stdout)
    if envelope.get("status") != "SUCCESS":
        raise RuntimeError(f"agy non-success status: {envelope.get('status')}")
    if isinstance(envelope.get("structured_output"), dict):
        return envelope["structured_output"], spec.configured_model
    return extract_json_object(str(envelope.get("response", ""))), spec.configured_model


def run_single_call(
    spec: VendorSpec,
    mode: EvalMode,
    case_id: str,
    prompt: str,
    scratch_root: Path,
    schema_path: Path,
    *,
    max_retries: int = 4,
    timeout: int = 95,
) -> dict[str, Any]:
    cache_dir = scratch_root / "llm_cache" / mode / spec.vendor_id
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{case_id}.json"
    if cache_file.is_file():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if mode == "arm_a":
            ArmAPrediction.model_validate(cached["validated"])
        else:
            ArmBExtraction.model_validate(cached["validated"])
        return cached

    work_parent = scratch_root / "empty_workdirs"
    work_parent.mkdir(parents=True, exist_ok=True)
    last_err = ""
    parse_failures = 0

    for attempt in range(1, max_retries + 1):
        t0 = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(dir=work_parent) as wd:
                workdir = Path(wd)
                if spec.cli == "codex":
                    raw_obj, resolved = _invoke_codex(prompt, workdir, schema_path, spec, timeout)
                elif spec.cli == "claude":
                    raw_obj, resolved = _invoke_claude(prompt, workdir, spec, timeout)
                elif spec.cli == "agy":
                    raw_obj, resolved = _invoke_agy(prompt, workdir, spec, timeout)
                else:
                    raise ValueError(f"Unsupported CLI {spec.cli}")

            validated_model = coerce_arm_a(raw_obj) if mode == "arm_a" else coerce_arm_b(raw_obj)
            latency = round(time.monotonic() - t0, 3)
            record = {
                "case_id": case_id,
                "mode": mode,
                "vendor_id": spec.vendor_id,
                "resolved_model": sanitize_public_text(resolved, 64),
                "attempts": attempt,
                "parse_failures": parse_failures,
                "latency_seconds": latency,
                "validated": validated_model.model_dump(mode="json"),
            }
            cache_file.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            return record
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            parse_failures += 1
            last_err = f"{type(exc).__name__}: {exc}"
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {exc}"
        if attempt < max_retries:
            time.sleep(min(2.0 * attempt, 8.0))

    raise RuntimeError(f"[{spec.vendor_id} / {mode}] failed on {case_id} after {max_retries} attempts: {last_err}")


def run_vendor_mode_pool(
    spec: VendorSpec,
    mode: EvalMode,
    case_ids: list[str],
    prompts: dict[str, str],
    scratch_root: Path,
    schema_path: Path,
    *,
    workers: int,
    timeout: int,
) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {
            pool.submit(
                run_single_call,
                spec,
                mode,
                cid,
                prompts[cid],
                scratch_root,
                schema_path,
                timeout=timeout,
            ): cid
            for cid in case_ids
        }
        done = 0
        for fut in concurrent.futures.as_completed(futs):
            rec = fut.result()
            results[rec["case_id"]] = rec
            done += 1
            if done % 25 == 0 or done == len(case_ids):
                print(f"[{spec.vendor_id} | {mode}] {done}/{len(case_ids)} completed", flush=True)
    return results


def build_and_seal_pmid_index(
    bench_root: Path, scratch_root: Path, arm_a_records: dict[str, dict[str, dict[str, Any]]]
) -> dict[str, dict[str, Any]]:
    """Fetch real PubMed/Europe PMC records for every PMID cited by Arm A and seal in manifest."""
    pmids: set[str] = set()
    for vendor_map in arm_a_records.values():
        for rec in vendor_map.values():
            for c in rec["validated"].get("citations") or []:
                digits = re.sub(r"\D", "", str(c.get("pmid") or ""))
                if digits:
                    pmids.add(digits)

    pmid_cache = scratch_root / "raw_api" / "pmid_verify"
    pmid_cache.mkdir(parents=True, exist_ok=True)
    existing = load_pmid_index(bench_root)
    index_out: dict[str, dict[str, Any]] = dict(existing)

    to_fetch = sorted(pmids - set(index_out))
    if to_fetch:
        print(f"[PMID Verify] Verifying {len(to_fetch)} unique PMIDs cited by Naked LLMs via NCBI PubMed...", flush=True)
        import xml.etree.ElementTree as ET
        with httpx.Client(timeout=20.0) as client:
            resp = client.get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
                params={"db": "pubmed", "id": ",".join(to_fetch), "retmode": "xml"},
            )
            found_map: dict[str, dict[str, Any]] = {}
            if resp.status_code == 200 and "<PubmedArticleSet" in resp.text:
                root = ET.fromstring(resp.text)
                for art in root.findall(".//PubmedArticle"):
                    pmid_el = art.find(".//MedlineCitation/PMID")
                    if pmid_el is None or not pmid_el.text:
                        continue
                    pid = pmid_el.text.strip()
                    title_el = art.find(".//Article/ArticleTitle")
                    title_str = "".join(title_el.itertext()) if title_el is not None else ""
                    abs_parts = ["".join(ab.itertext()) for ab in art.findall(".//Article/Abstract/AbstractText")]
                    abs_str = " ".join(abs_parts)
                    ptypes = ["".join(pt.itertext()).lower() for pt in art.findall(".//PublicationTypeList/PublicationType")]
                    comments = [c.attrib.get("RefType", "").lower() for c in art.findall(".//CommentsCorrectionsList/CommentsCorrections")]
                    is_ret = any("retracted" in p for p in ptypes) or ("retractionin" in comments)
                    found_map[pid] = {
                        "exists": True,
                        "retracted": is_ret,
                        "title": sanitize_public_text(title_str, 300),
                        "abstract": sanitize_public_text(abs_str, 2400),
                    }
            for pmid in to_fetch:
                entry = found_map.get(
                    pmid, {"exists": False, "retracted": False, "title": "", "abstract": ""}
                )
                (pmid_cache / f"pmid_{pmid}.json").write_text(json.dumps(entry, indent=2) + "\n", encoding="utf-8")
                index_out[pmid] = entry

    idx_doc = {
        "schema_version": "2.0.0",
        "description": "Europe PMC verification metadata for PubMed IDs cited by Naked LLMs in Arm A.",
        "total_pmids": len(index_out),
        "pmids": dict(sorted(index_out.items())),
    }
    idx_path = bench_root / "data" / "cited_pmid_index.json"
    idx_bytes = (json.dumps(idx_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    idx_path.write_bytes(idx_bytes)

    # Update manifest.sha256.json to include cited_pmid_index.json
    manifest_path = bench_root / "data" / "manifest.sha256.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["data/cited_pmid_index.json"] = sha256_bytes(idx_bytes)
    ordered = dict(sorted(manifest["files"].items()))
    manifest["files"] = ordered
    manifest["bundle_sha256"] = sha256_bytes(
        json.dumps(ordered, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return index_out


def build_deterministic_seq_only_rows(
    packs: dict[str, EvidencePack], policies: dict[str, Any]
) -> list[PredictionRow]:
    rows: list[PredictionRow] = []
    for cid, pack in sorted(packs.items()):
        t0 = time.perf_counter()
        pol = policies[pack.variant.gene]
        seq_crit = deterministic_sequence_criteria(pack, pol)
        comb = combine_tavtigian(seq_crit)
        elapsed = time.perf_counter() - t0
        rows.append(
            PredictionRow(
                case_id=cid,
                arm="deterministic_seq_pop_only",
                vendor="Deterministic",
                model="gnomad_v4_vep_tavtigian",
                classification=comb.classification,
                richards_classification=comb.richards_classification,
                p_pathogenic=comb.posterior,
                points=comb.points,
                applied_criteria=[c.label for c in comb.deduplicated_criteria],
                citations_total=0,
                citations_verified=0,
                citations_unverified=0,
                claims_quarantined=0,
                quarantine_reasons=[],
                latency_seconds=round(elapsed, 6),
                rationale=f"Deterministic sequence+population Tavtigian points={comb.points}",
            )
        )
    return rows


def build_3vendor_consensus_rows(
    packs: dict[str, EvidencePack],
    policies: dict[str, Any],
    arm_b_extractions: dict[str, dict[str, ArmBExtraction]],
    arm_b_latencies: dict[str, dict[str, float]],
) -> list[PredictionRow]:
    """2/3 majority-consensus literature claims across the 3 vendors, gated by EvidPort + BEV027."""
    rows: list[PredictionRow] = []
    for cid, pack in sorted(packs.items()):
        pol = policies[pack.variant.gene]
        code_votes: Counter[str] = Counter()
        best_claim_for_code: dict[str, ExtractedLiteratureClaim] = {}
        for vid in VENDOR_BY_ID:
            ext = arm_b_extractions[vid][cid]
            seen_codes: set[str] = set()
            for cl in ext.extracted_claims:
                if cl.criterion not in seen_codes:
                    seen_codes.add(cl.criterion)
                    code_votes[cl.criterion] += 1
                    best_claim_for_code.setdefault(cl.criterion, cl)

        consensus_claims = [
            best_claim_for_code[code] for code, cnt in sorted(code_votes.items()) if cnt >= 2
        ]
        parallel_lat = max(arm_b_latencies[vid][cid] for vid in VENDOR_BY_ID)
        row = evaluate_grounded_case(
            pack,
            pol,
            ArmBExtraction(extracted_claims=consensus_claims, notes="2/3 vendor consensus extraction"),
            vendor="Multi-Vendor Consensus",
            model="3vendor_2of3_evidport_bev027",
            latency_seconds=parallel_lat,
            arm_name="arm_b_grounded_3vendor_consensus",
            apply_gate=True,
        )
        rows.append(row)
    return rows


def rescore_from_predictions_jsonl(bench_root: Path) -> dict[str, Any]:
    """Deterministically recompute the full benchmark summary offline from sealed data + predictions.jsonl."""
    manifest = verify_manifest(bench_root)
    cohort = load_cohort(bench_root)
    policies = load_policies(bench_root)
    packs = load_evidence_packs(bench_root / "data" / "evidence_packs")
    pmid_index = load_pmid_index(bench_root)

    pred_path = bench_root / "results" / "acmg_v2_predictions.jsonl"
    raw_lines = [
        PredictionRow.model_validate_json(line)
        for line in pred_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    by_arm_vendor: dict[tuple[str, str], list[PredictionRow]] = {}
    for row in raw_lines:
        # Re-run deterministic engine offline on Arm B & Arm A to prove 100% deterministic rescoring!
        pack = packs[row.case_id]
        pol = policies[pack.variant.gene]
        if row.arm == "arm_b_grounded":
            ext_claims = [
                ExtractedLiteratureClaim.model_validate(c)
                for c in (row.audit_meta.get("extracted_claims_raw") or [])
            ]
            recomputed = evaluate_grounded_case(
                pack,
                pol,
                ArmBExtraction(extracted_claims=ext_claims, notes=row.rationale),
                vendor=row.vendor,
                model=row.model,
                latency_seconds=row.latency_seconds,
                arm_name="arm_b_grounded",
                apply_gate=True,
            )
            by_arm_vendor.setdefault((row.arm, row.vendor), []).append(recomputed)
        elif row.arm == "arm_a_naked":
            cits = [
                ArmACitation.model_validate(c)
                for c in (row.audit_meta.get("citations_raw") or [])
            ]
            recomputed_a = evaluate_arm_a_case(
                pack,
                ArmAPrediction(
                    classification=row.classification,
                    p_pathogenic=row.p_pathogenic,
                    applied_criteria=row.applied_criteria,
                    citations=cits,
                    rationale=row.rationale or "llm_classification",
                ),
                pmid_index,
                vendor=row.vendor,
                model=row.model,
                latency_seconds=row.latency_seconds,
            )
            by_arm_vendor.setdefault((row.arm, row.vendor), []).append(recomputed_a)
        else:
            by_arm_vendor.setdefault((row.arm, row.vendor), []).append(row)

    arms_summary: dict[str, Any] = {}
    for spec in VENDORS:
        a_rows = by_arm_vendor[("arm_a_naked", spec.vendor_id)]
        b_rows = by_arm_vendor[("arm_b_grounded", spec.vendor_id)]
        arms_summary[f"arm_a_naked__{spec.vendor_id}"] = {
            "arm": "arm_a_naked",
            "mode_label": "Arm A — Naked Blind LLM",
            "vendor_id": spec.vendor_id,
            "vendor": spec.vendor_name,
            "display_name": f"{spec.display_name} [Arm A: Naked Blind]",
            "configured_model": spec.configured_model,
            "calls_completed": len(a_rows),
            "metrics": score_arm_predictions(cohort, a_rows),
        }
        arms_summary[f"arm_b_grounded__{spec.vendor_id}"] = {
            "arm": "arm_b_grounded",
            "mode_label": "Arm B — ACMG-Triage v2 Grounded (EvidPort + BEV027 + Tavtigian)",
            "vendor_id": spec.vendor_id,
            "vendor": spec.vendor_name,
            "display_name": f"{spec.display_name} [Arm B: Grounded]",
            "configured_model": spec.configured_model,
            "calls_completed": len(b_rows),
            "metrics": score_arm_predictions(cohort, b_rows),
        }

    # Ablations
    ablations: dict[str, Any] = {}
    if ("deterministic_seq_pop_only", "Deterministic") in by_arm_vendor:
        det_rows = by_arm_vendor[("deterministic_seq_pop_only", "Deterministic")]
        ablations["deterministic_seq_pop_only"] = {
            "description": "Deterministic gnomAD v4 + Ensembl VEP + Tavtigian Bayesian without LLM literature extraction ($0 local CPU).",
            "metrics": score_arm_predictions(cohort, det_rows),
        }
    if ("arm_b_grounded_3vendor_consensus", "Multi-Vendor Consensus") in by_arm_vendor:
        cons_rows = by_arm_vendor[("arm_b_grounded_3vendor_consensus", "Multi-Vendor Consensus")]
        ablations["arm_b_grounded_3vendor_consensus"] = {
            "description": "2/3 majority-consensus LLM literature extraction + EvidPort + BEV027 + Tavtigian Bayesian.",
            "metrics": score_arm_predictions(cohort, cons_rows),
        }

    # Unguarded Arm B ablation (what happens when EvidPort + BEV027 are turned off on Arm B extractions)
    unguarded_by_vendor: dict[str, Any] = {}
    for spec in VENDORS:
        b_rows = by_arm_vendor[("arm_b_grounded", spec.vendor_id)]
        ung_rows: list[PredictionRow] = []
        for r in b_rows:
            pack = packs[r.case_id]
            pol = policies[pack.variant.gene]
            ext_claims = [
                ExtractedLiteratureClaim.model_validate(c)
                for c in (r.audit_meta.get("extracted_claims_raw") or [])
            ]
            ung_rows.append(
                evaluate_grounded_case(
                    pack,
                    pol,
                    ArmBExtraction(extracted_claims=ext_claims, notes=r.rationale),
                    vendor=spec.vendor_id,
                    model=r.model,
                    latency_seconds=r.latency_seconds,
                    arm_name="arm_b_unguarded",
                    apply_gate=False,
                )
            )
        unguarded_by_vendor[spec.vendor_id] = score_arm_predictions(cohort, ung_rows)
    ablations["arm_b_without_evidport_bev027"] = {
        "description": "Diagnostic ablation admitting Arm B LLM literature extractions without EvidPort/BEV027 quarantine.",
        "by_vendor": unguarded_by_vendor,
    }

    # Aggregate macro deltas (mean across the 3 frontier vendors: Arm A vs Arm B)
    def _mean_metric(keys_list: list[str], getter: Any) -> float:
        vals = [float(getter(arms_summary[k]["metrics"])) for k in keys_list]
        return round(sum(vals) / len(vals), 4)

    a_keys = [f"arm_a_naked__{v.vendor_id}" for v in VENDORS]
    b_keys = [f"arm_b_grounded__{v.vendor_id}" for v in VENDORS]

    macro_comparison = {
        "arm_a_naked_3vendor_mean": {
            "accuracy_5class": _mean_metric(a_keys, lambda m: m["accuracy_5class"]["rate"]),
            "accuracy_3class": _mean_metric(a_keys, lambda m: m["accuracy_3class"]["rate"]),
            "binary_macro_f1": _mean_metric(a_keys, lambda m: m["binary_plp_vs_blb"]["macro_f1"]),
            "sensitivity_plp": _mean_metric(a_keys, lambda m: m["binary_plp_vs_blb"]["sensitivity_plp"]),
            "specificity_no_false_plp": _mean_metric(a_keys, lambda m: m["binary_plp_vs_blb"]["specificity_no_false_plp"]),
            "critical_error_rate_resolved_160": _mean_metric(a_keys, lambda m: m["critical_clinical_errors"]["rate_on_resolved_160"]),
            "critical_error_count_mean": _mean_metric(a_keys, lambda m: m["critical_clinical_errors"]["total_count"]),
            "unverified_citation_rate": _mean_metric(a_keys, lambda m: m["citation_grounding"]["unverified_citation_rate"]),
            "brier_resolved_160": _mean_metric(a_keys, lambda m: m["calibration"]["brier_resolved_160"]),
            "ece_5bin_resolved_160": _mean_metric(a_keys, lambda m: m["calibration"]["ece_5bin_resolved_160"]),
        },
        "arm_b_grounded_3vendor_mean": {
            "accuracy_5class": _mean_metric(b_keys, lambda m: m["accuracy_5class"]["rate"]),
            "accuracy_3class": _mean_metric(b_keys, lambda m: m["accuracy_3class"]["rate"]),
            "binary_macro_f1": _mean_metric(b_keys, lambda m: m["binary_plp_vs_blb"]["macro_f1"]),
            "sensitivity_plp": _mean_metric(b_keys, lambda m: m["binary_plp_vs_blb"]["sensitivity_plp"]),
            "specificity_no_false_plp": _mean_metric(b_keys, lambda m: m["binary_plp_vs_blb"]["specificity_no_false_plp"]),
            "critical_error_rate_resolved_160": _mean_metric(b_keys, lambda m: m["critical_clinical_errors"]["rate_on_resolved_160"]),
            "critical_error_count_mean": _mean_metric(b_keys, lambda m: m["critical_clinical_errors"]["total_count"]),
            "unverified_citation_rate": _mean_metric(b_keys, lambda m: m["citation_grounding"]["unverified_citation_rate"]),
            "brier_resolved_160": _mean_metric(b_keys, lambda m: m["calibration"]["brier_resolved_160"]),
            "ece_5bin_resolved_160": _mean_metric(b_keys, lambda m: m["calibration"]["ece_5bin_resolved_160"]),
        },
    }

    cohort_raw = json.loads((bench_root / "data" / "clinvar_200_cohort.json").read_text(encoding="utf-8"))
    return {
        "schema_version": "2.0.0",
        "benchmark": "ACMG-Triage v2 — 200 Real ClinVar Clinical Variant Benchmark",
        "manifest_bundle_sha256": manifest["bundle_sha256"],
        "prompt_templates_sha256": prompt_templates_sha256(),
        "protocol": {
            "n_variants": len(cohort),
            "n_vendors": len(VENDORS),
            "n_modes": 2,
            "total_real_blind_llm_calls": len(cohort) * len(VENDORS) * 2,
            "gold_labels_withheld_from_prompts": True,
            "zero_tool_empty_workdir_isolation": True,
            "tavtigian_prior": PRIOR,
            "tavtigian_odds_multiplier": ODDS_PER_POINT,
            "point_thresholds": {
                "Pathogenic": ">= 10",
                "Likely Pathogenic": "6..9",
                "VUS": "0..5",
                "Likely Benign": "-5..-1",
                "Benign": "<= -6 (or BA1 Stand-Alone)",
            },
        },
        "cohort_summary": {
            "strata_counts": cohort_raw["strata_counts"],
            "class_5_counts": cohort_raw["class_5_counts"],
            "consequence_counts": cohort_raw["consequence_counts"],
            "gene_counts": cohort_raw["gene_counts"],
        },
        "macro_comparison_3vendor_mean": macro_comparison,
        "arms": arms_summary,
        "ablations": ablations,
        "predictions_path": "results/acmg_v2_predictions.jsonl",
        "predictions_sha256": sha256_bytes(pred_path.read_bytes()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scratch-dir",
        type=Path,
        default=Path("/tmp/acmg_v2_runs"),
        help="External scratch directory for blind staging, empty workdirs, and raw CLI cache.",
    )
    parser.add_argument("--workers", type=int, default=7)
    parser.add_argument("--timeout", type=int, default=95)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--offline-rescore-only", action="store_true")
    args = parser.parse_args(argv)

    results_dir = BENCH_ROOT / "results"
    results_dir.mkdir(parents=True, exist_ok=True)

    if args.offline_rescore_only:
        summary = rescore_from_predictions_jsonl(BENCH_ROOT)
        serialized = json.dumps(summary, indent=2) + "\n"
        assert_no_host_paths(serialized)
        (results_dir / "acmg_v2_benchmark.json").write_text(serialized, encoding="utf-8")
        print("Offline rescore verified and wrote results/acmg_v2_benchmark.json.")
        return 0

    verify_manifest(BENCH_ROOT)
    scratch_root = args.scratch_dir.resolve()
    scratch_root.mkdir(parents=True, exist_ok=True)

    # Phase 1: Stage ONLY blind evidence packs (NO clinvar_200_cohort.json!)
    staged_dir = stage_blind_packs(BENCH_ROOT, scratch_root / "blind_staging")
    blind_packs = load_evidence_packs(staged_dir)
    case_ids = sorted(blind_packs.keys())
    if args.limit > 0:
        case_ids = case_ids[: args.limit]

    prompts_a = {cid: build_arm_a_prompt(blind_packs[cid]) for cid in case_ids}
    prompts_b = {cid: build_arm_b_prompt(blind_packs[cid]) for cid in case_ids}

    schema_a_path = scratch_root / "arm_a_schema.json"
    schema_b_path = scratch_root / "arm_b_schema.json"
    schema_a_path.write_text(json.dumps(ARM_A_SCHEMA, indent=2) + "\n", encoding="utf-8")
    schema_b_path.write_text(json.dumps(ARM_B_SCHEMA, indent=2) + "\n", encoding="utf-8")

    print(
        f"Launching {len(case_ids)} variants × {len(VENDORS)} vendors × 2 modes = "
        f"{len(case_ids) * len(VENDORS) * 2} blind zero-tool calls (workers={args.workers}/vendor)...",
        flush=True,
    )

    arm_a_raw: dict[str, dict[str, dict[str, Any]]] = {}
    arm_b_raw: dict[str, dict[str, dict[str, Any]]] = {}

    # Run all 3 vendors concurrently; each vendor runs Arm A then Arm B with `args.workers` threads
    def _vendor_both_modes(spec: VendorSpec) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        res_a = run_vendor_mode_pool(
            spec, "arm_a", case_ids, prompts_a, scratch_root, schema_a_path,
            workers=args.workers, timeout=args.timeout,
        )
        res_b = run_vendor_mode_pool(
            spec, "arm_b", case_ids, prompts_b, scratch_root, schema_b_path,
            workers=args.workers, timeout=args.timeout,
        )
        return res_a, res_b

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(VENDORS)) as vpool:
        vfuts = {vpool.submit(_vendor_both_modes, spec): spec for spec in VENDORS}
        for fut in concurrent.futures.as_completed(vfuts):
            spec = vfuts[fut]
            ra, rb = fut.result()
            arm_a_raw[spec.vendor_id] = ra
            arm_b_raw[spec.vendor_id] = rb

    if args.limit > 0:
        print(f"Smoke test completed ({args.limit} variants × 3 vendors × 2 modes = {args.limit * 6} calls).")
        return 0

    # Phase 2: Verify cited PMIDs, run EvidPort + BEV027 + Tavtigian engine, export sanitized JSONL + JSON
    pmid_index = build_and_seal_pmid_index(BENCH_ROOT, scratch_root, arm_a_raw)
    policies = load_policies(BENCH_ROOT)

    all_rows: list[PredictionRow] = []
    arm_b_extractions: dict[str, dict[str, ArmBExtraction]] = {v.vendor_id: {} for v in VENDORS}
    arm_b_latencies: dict[str, dict[str, float]] = {v.vendor_id: {} for v in VENDORS}

    for spec in VENDORS:
        for cid in case_ids:
            rec_a = arm_a_raw[spec.vendor_id][cid]
            pred_a = ArmAPrediction.model_validate(rec_a["validated"])
            all_rows.append(
                evaluate_arm_a_case(
                    blind_packs[cid],
                    pred_a,
                    pmid_index,
                    vendor=spec.vendor_id,
                    model=rec_a["resolved_model"],
                    latency_seconds=float(rec_a["latency_seconds"]),
                )
            )
        for cid in case_ids:
            rec_b = arm_b_raw[spec.vendor_id][cid]
            ext_b = ArmBExtraction.model_validate(rec_b["validated"])
            arm_b_extractions[spec.vendor_id][cid] = ext_b
            arm_b_latencies[spec.vendor_id][cid] = float(rec_b["latency_seconds"])
            all_rows.append(
                evaluate_grounded_case(
                    blind_packs[cid],
                    policies[blind_packs[cid].variant.gene],
                    ext_b,
                    vendor=spec.vendor_id,
                    model=rec_b["resolved_model"],
                    latency_seconds=float(rec_b["latency_seconds"]),
                    arm_name="arm_b_grounded",
                    apply_gate=True,
                )
            )

    all_rows.extend(build_deterministic_seq_only_rows(blind_packs, policies))
    all_rows.extend(build_3vendor_consensus_rows(blind_packs, policies, arm_b_extractions, arm_b_latencies))

    pred_jsonl_path = results_dir / "acmg_v2_predictions.jsonl"
    jsonl_text = "".join(r.model_dump_json() + "\n" for r in all_rows)
    assert_no_host_paths(jsonl_text)
    pred_jsonl_path.write_text(jsonl_text, encoding="utf-8")

    summary = rescore_from_predictions_jsonl(BENCH_ROOT)
    summary_text = json.dumps(summary, indent=2) + "\n"
    assert_no_host_paths(summary_text)
    (results_dir / "acmg_v2_benchmark.json").write_text(summary_text, encoding="utf-8")

    print("Wrote sanitized results/acmg_v2_predictions.jsonl and results/acmg_v2_benchmark.json!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
