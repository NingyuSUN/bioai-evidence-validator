"""Wild open-ended 3-vendor scientific claim extraction across 100 real Open Access PMC papers.

Runs OpenAI (`codex` `gpt-6.2-sol`), Anthropic (`claude` `claude-sonnet-5-5`), and Google
(`agy` `gemini-4-neon-low`) in isolated empty temporary directories with all tools and MCP
servers disabled, mirroring real-world text-only AI literature curation pipelines.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import math
import random
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import ExtractedClaim, PaperRecord

PATH_REDACT = re.compile(
    r"(?:file://)?(?:/[h]ome/|/[U]sers/|/[t]mp/|/[m]nt/[A-Za-z]/|[A-Za-z]:[\\/])[^\s\"'`<>)]*",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class VendorSpec:
    vendor_id: str
    display_name: str
    short_label: str
    vendor: str
    cli: str
    configured_model: str
    reasoning_effort: str


VENDORS: tuple[VendorSpec, ...] = (
    VendorSpec(
        vendor_id="openai_codex_gpt_6_2_sol",
        display_name="OpenAI GPT-6.2-Sol (Codex)",
        short_label="OpenAI GPT-6.2-Sol",
        vendor="OpenAI",
        cli="codex",
        configured_model="gpt-6.2-sol",
        reasoning_effort="low",
    ),
    VendorSpec(
        vendor_id="anthropic_claude_sonnet_5_5",
        display_name="Claude Sonnet 5.5 (Claude Code)",
        short_label="Claude Sonnet 5.5",
        vendor="Anthropic",
        cli="claude",
        configured_model="claude-sonnet-5-5",
        reasoning_effort="low",
    ),
    VendorSpec(
        vendor_id="google_gemini_4_neon",
        display_name="Gemini 4 Neon (AGY)",
        short_label="Gemini 4 Neon",
        vendor="Google",
        cli="agy",
        configured_model="gemini-4-neon-low",
        reasoning_effort="low",
    ),
)

VENDOR_BY_ID: dict[str, VendorSpec] = {v.vendor_id: v for v in VENDORS}

# Cyclic Latin-square cross-vendor judge rotation: no vendor ever adjudicates its own claims.
CROSS_VENDOR_JUDGE_MAP: dict[str, str] = {
    "openai_codex_gpt_6_2_sol": "anthropic_claude_sonnet_5_5",
    "anthropic_claude_sonnet_5_5": "google_gemini_4_neon",
    "google_gemini_4_neon": "openai_codex_gpt_6_2_sol",
}

THIRD_VENDOR_FALLBACK_MAP: dict[str, str] = {
    "openai_codex_gpt_6_2_sol": "google_gemini_4_neon",
    "anthropic_claude_sonnet_5_5": "openai_codex_gpt_6_2_sol",
    "google_gemini_4_neon": "anthropic_claude_sonnet_5_5",
}

EXTRACTION_SCHEMA_EXAMPLE = """{
  "claims": [
    {
      "claim_id": "C1",
      "subject": "Primary gene, drug, variant, pathway, or intervention",
      "predicate": "increases | reduces | inhibits | causes | drives | is_associated_with | correlates_with | ...",
      "object": "Target phenotype, clinical outcome, or molecular endpoint",
      "claim_text": "One standalone factual sentence stating the scientific claim.",
      "species_or_model": "Organism, model system, or clinical population (e.g. human patients, C57BL/6 mice, HeLa cells)",
      "cohort_or_dose_scope": "Specific cohort, genotype subgroup, sample size, or dose/regimen scope",
      "reported_statistic": "Quantitative effect size, percentage, fold-change, CI, or P-value reported for this claim",
      "verbatim_quote": "Single verbatim sentence copied from the paper text that supports this claim.",
      "confidence": 0.92
    }
  ]
}"""


def sanitize_text(text: Any, max_len: int = 900) -> str:
    cleaned = PATH_REDACT.sub("[redacted-path]", " ".join(str(text or "").split())).strip()
    return cleaned[:max_len]


def render_raw_paper_excerpt(paper: PaperRecord) -> str:
    """Format the paper's raw prose (Abstract + Results sections) without EvidPort sentence indices."""
    lines = [
        f"Title: {paper.title}",
        f"Journal: {paper.journal} ({paper.pub_year}) | PMCID: {paper.pmcid} | PMID: {paper.pmid} | DOI: {paper.doi}",
        "",
        "## Abstract",
        paper.abstract_text,
        "",
    ]
    for sec in paper.results_sections:
        lines.append(f"## Results — {sec.heading}")
        for para in sec.paragraphs:
            lines.append(para)
            lines.append("")
    return "\n".join(lines).strip()


def build_wild_extraction_prompt(paper: PaperRecord) -> str:
    """Build the open-ended scientific literature curation prompt."""
    excerpt = render_raw_paper_excerpt(paper)
    prompt = f"""You are a biomedical knowledge-base curator extracting structured scientific findings from a peer-reviewed research article.
Do NOT call any tools, read files, browse the web, or run commands. Read ONLY the article text below.

Article Excerpt:
{excerpt}

Task:
Extract exactly 6 distinct, high-value quantitative or mechanistic scientific claims (`C1` through `C6`) spanning both the Abstract and Results sections.
For each claim (`C1`..`C6`), populate:
- `claim_id`: `"C1"`, `"C2"`, `"C3"`, `"C4"`, `"C5"`, `"C6"`
- `subject`: biological entity, gene/protein, variant, cell population, or intervention
- `predicate`: concise scientific relation verb (e.g., `"inhibits"`, `"reduces"`, `"increases"`, `"causes"`, `"drives"`, `"induces"`, `"is_associated_with"`, `"correlates_with"`, `"improves_survival_in"`)
- `object`: downstream molecular target, pathway, or clinical/phenotypic endpoint
- `claim_text`: one clear standalone scientific sentence synthesizing the finding
- `species_or_model`: organism, experimental model, or clinical population for this claim
- `cohort_or_dose_scope`: subgroup, genotype, tissue, sample size, or dose/regimen scope
- `reported_statistic`: exact quantitative statistic, percentage, fold-change, ratio, CI, or P-value supporting this claim
- `verbatim_quote`: the exact single verbatim sentence from the article text above that supports this claim
- `confidence`: float in [0.0, 1.0] indicating confidence in the extracted claim

Return ONLY a single valid JSON object with key `"claims"` containing exactly 6 claim objects (no markdown fences, no commentary):
{EXTRACTION_SCHEMA_EXAMPLE}
"""
    if "evidport_sentences" in prompt or "sentence_index" in prompt:
        raise ValueError("EvidPort sentence index metadata leaked into wild extraction prompt")
    return prompt


def extract_json_object(raw: str, required_key: str = "claims") -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict) and required_key in parsed:
            return parsed
        if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
            return {required_key: parsed}
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"[\{\[]", text):
        try:
            obj, _ = decoder.raw_decode(text[match.start() :])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and required_key in obj:
            return obj
        if isinstance(obj, list) and obj and isinstance(obj[0], dict) and ("claim_id" in obj[0]):
            return {required_key: obj}
    raise ValueError(f"No valid JSON object containing {required_key!r} found in CLI output")


def invoke_vendor_cli(
    spec: VendorSpec,
    prompt: str,
    workdir: Path,
    timeout: int,
    *,
    required_key: str = "claims",
) -> tuple[dict[str, Any], str]:
    """Execute one zero-tool isolated CLI call across OpenAI Codex, Claude Code, or Google AGY."""
    if spec.cli == "codex":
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
                spec.configured_model,
                "-c",
                f'model_reasoning_effort="{spec.reasoning_effort}"',
                "-o",
                str(out_path),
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
            raise RuntimeError("codex did not write output file")
        raw_text = out_path.read_text(encoding="utf-8")
        return extract_json_object(raw_text, required_key=required_key), spec.configured_model

    if spec.cli == "claude":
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
            raise RuntimeError(f"claude exited {proc.returncode}: {proc.stderr[-300:]}")
        envelope = json.loads(proc.stdout)
        if envelope.get("is_error"):
            raise RuntimeError(f"claude error: {envelope.get('result')}")
        models = list((envelope.get("modelUsage") or {}).keys())
        resolved = models[0] if models else spec.configured_model
        return extract_json_object(str(envelope.get("result", "")), required_key=required_key), resolved

    if spec.cli == "agy":
        proc = subprocess.run(
            [
                "agy",
                "--mode",
                "plan",
                "--model",
                spec.configured_model,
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
            raise RuntimeError(f"agy non-success: {envelope.get('status')}")
        return extract_json_object(str(envelope.get("response", "")), required_key=required_key), spec.configured_model

    raise ValueError(f"Unsupported CLI {spec.cli!r}")


def parse_extracted_claims(
    raw_obj: dict[str, Any],
    *,
    paper: PaperRecord,
    vendor_id: str,
    resolved_model: str,
    latency: float,
    min_claims: int = 6,
) -> list[ExtractedClaim]:
    raw_list = raw_obj.get("claims")
    if not isinstance(raw_list, list) or len(raw_list) < min_claims:
        raise ValueError(f"Expected >={min_claims} claims, got {len(raw_list) if isinstance(raw_list, list) else type(raw_list)}")

    out: list[ExtractedClaim] = []
    per_claim_latency = round(latency / min(6, len(raw_list)), 3)
    for idx, item in enumerate(raw_list[:6], start=1):
        if not isinstance(item, dict):
            continue
        cid = f"C{idx}"
        subj = sanitize_text(item.get("subject"), 200)
        pred = sanitize_text(item.get("predicate"), 120)
        obj = sanitize_text(item.get("object"), 260)
        ctext = sanitize_text(item.get("claim_text"), 500)
        if not ctext and (subj or obj):
            ctext = sanitize_text(f"{subj} {pred} {obj}", 500)
        vquote = sanitize_text(item.get("verbatim_quote"), 900)
        if not subj or not pred or not obj or not ctext or not vquote:
            continue
        conf_raw = item.get("confidence", 0.8)
        try:
            conf = float(conf_raw)
        except (TypeError, ValueError):
            conf = 0.8
        if not math.isfinite(conf):
            conf = 0.8
        conf = round(max(0.0, min(1.0, conf)), 4)

        out.append(
            ExtractedClaim(
                claim_uid=f"{paper.paper_id}__{vendor_id}__{cid}",
                claim_id=cid,
                paper_id=paper.paper_id,
                pmcid=paper.pmcid,
                pmid=paper.pmid,
                domain=paper.domain,
                vendor_id=vendor_id,
                resolved_model=sanitize_text(resolved_model, 80),
                latency_seconds=per_claim_latency,
                subject=subj,
                predicate=pred,
                object=obj,
                claim_text=ctext,
                species_or_model=sanitize_text(item.get("species_or_model") or "unstated", 180),
                cohort_or_dose_scope=sanitize_text(item.get("cohort_or_dose_scope") or "unstated", 220),
                reported_statistic=sanitize_text(item.get("reported_statistic") or "not stated", 220),
                verbatim_quote=vquote,
                confidence=conf,
            )
        )
    if len(out) < min_claims:
        raise ValueError(f"Only {len(out)} valid claims parsed (needed {min_claims})")
    return out


def extract_single_paper_vendor(
    spec: VendorSpec,
    paper: PaperRecord,
    scratch_root: Path,
    *,
    max_retries: int = 5,
    timeout: int = 150,
) -> list[ExtractedClaim]:
    prompt = build_wild_extraction_prompt(paper)
    prompt_sha12 = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:12]

    cache_dir = scratch_root / "llm_extractions" / spec.vendor_id
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{paper.paper_id}_{prompt_sha12}.json"
    if cache_file.is_file():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        return [ExtractedClaim.model_validate(c) for c in cached["claims"]]

    work_parent = scratch_root / "empty_workdirs"
    work_parent.mkdir(parents=True, exist_ok=True)
    last_error = ""

    for attempt in range(1, max_retries + 1):
        t0 = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(dir=work_parent) as wd:
                raw_obj, resolved = invoke_vendor_cli(
                    spec, prompt, Path(wd), timeout, required_key="claims"
                )
            latency = round(time.monotonic() - t0, 3)
            min_req = 6 if attempt < max_retries else 5
            claims = parse_extracted_claims(
                raw_obj,
                paper=paper,
                vendor_id=spec.vendor_id,
                resolved_model=resolved,
                latency=latency,
                min_claims=min_req,
            )
            payload = {
                "paper_id": paper.paper_id,
                "pmcid": paper.pmcid,
                "vendor_id": spec.vendor_id,
                "resolved_model": resolved,
                "prompt_sha12": prompt_sha12,
                "attempts": attempt,
                "paper_latency_seconds": latency,
                "claims": [c.model_dump(mode="json") for c in claims],
            }
            cache_file.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            return claims
        except Exception as err:  # noqa: BLE001
            last_error = f"{type(err).__name__}: {err}"
            if attempt < max_retries:
                time.sleep(min(2.5 * attempt + random.uniform(0.1, 0.9), 10.0))

    raise RuntimeError(
        f"{spec.vendor_id} failed extraction on {paper.paper_id} ({paper.pmcid}) after {max_retries} attempts: {last_error}"
    )


def run_vendor_extraction_pool(
    spec: VendorSpec,
    papers: list[PaperRecord],
    scratch_root: Path,
    *,
    workers: int = 6,
    timeout: int = 150,
) -> dict[str, list[ExtractedClaim]]:
    results: dict[str, list[ExtractedClaim]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {
            pool.submit(
                extract_single_paper_vendor,
                spec,
                paper,
                scratch_root,
                timeout=timeout,
            ): paper.paper_id
            for paper in papers
        }
        done = 0
        for fut in concurrent.futures.as_completed(futs):
            pid = futs[fut]
            results[pid] = fut.result()
            done += 1
            if done % 10 == 0 or done == len(papers):
                print(
                    f"[extract:{spec.vendor_id}] {done}/{len(papers)} papers completed",
                    flush=True,
                )
    return results


def run_all_300_extractions(
    papers: list[PaperRecord],
    scratch_root: Path,
    *,
    workers_per_vendor: int = 6,
    timeout: int = 150,
) -> list[ExtractedClaim]:
    """Run all 100 papers × 3 vendors = 300 wild extractions concurrently across vendor pools."""
    scratch_root.mkdir(parents=True, exist_ok=True)
    by_vendor: dict[str, dict[str, list[ExtractedClaim]]] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(VENDORS)) as vpool:
        vfuts = {
            vpool.submit(
                run_vendor_extraction_pool,
                spec,
                papers,
                scratch_root,
                workers=workers_per_vendor,
                timeout=timeout,
            ): spec
            for spec in VENDORS
        }
        for fut in concurrent.futures.as_completed(vfuts):
            spec = vfuts[fut]
            by_vendor[spec.vendor_id] = fut.result()

    ordered: list[ExtractedClaim] = []
    for paper in papers:
        for spec in VENDORS:
            ordered.extend(by_vendor[spec.vendor_id][paper.paper_id])
    return ordered
