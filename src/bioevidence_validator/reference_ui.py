"""Project-agnostic rubric Markdown and offline blind review web app renderer.

Renders two artifacts from any loaded BioEvidence profile and blinded review packet:
1. ``RUBRIC.md`` via ``render_project_rubric``: explains the two independent annotation
   questions, blinding invariants, handling of genuine uncertainty, and exact per-use
   contracts declared in ``profile["uses"]``.
2. ``review_app.html`` via ``render_review_app``: a standalone, zero-backend, 100% offline
   BCG-Green web application for blinded human annotation and RFC-4180 CSV export.
"""
from __future__ import annotations

import hashlib
import html
import json
from typing import Any

BLINDED_CSV_COLUMNS: tuple[str, ...] = (
    "case_code",
    "requested_use",
    "mapping_label",
    "mapping_rationale",
    "admission_label",
    "admission_rationale",
    "evidence_refs_json",
    "minutes_spent",
    "reviewer_id",
    "reviewer_qualification",
    "annotated_at",
)

FORBIDDEN_BLIND_KEYS: frozenset[str] = frozenset({
    "overall_status",
    "admission_status",
    "predicted_status",
    "findings",
    "findings_summary",
    "reason_codes",
    "rule_id",
    "tier",
    "stratum",
    "model",
    "model_name",
    "llm_model",
    "validator_version",
    "ground_truth",
    "expected_status",
    "adjudications",
    "semantic_support_status",
    "validation_report",
})


def _fmt_list(values: Any, *, empty: str = "any schema-valid value (unrestricted by profile)") -> str:
    if not isinstance(values, list) or not values:
        return empty
    return ", ".join(f"`{v}`" for v in values if isinstance(v, str) and v.strip())


def _bool_badge(value: Any) -> str:
    return "Yes (`true`)" if bool(value) else "No (`false`)"


def _escape_json_for_script(payload: Any) -> str:
    """Serialize *payload* to JSON safe for embedding inside an HTML ``<script>`` element.

    Replaces ``<``, ``>``, ``&``, ``U+2028``, and ``U+2029`` with ``\\uXXXX`` escapes so an
    embedded string such as ``</script><script>alert(1)</script>`` or ``<!--`` can never
    close the surrounding script block while remaining 100% standard JSON for ``JSON.parse``.
    """
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _clean_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip()


def _clean_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if item is not None and str(item).strip()]


def _sanitize_entity(entity: Any) -> dict[str, str]:
    if not isinstance(entity, dict):
        return {"id": "", "label": "", "entity_type": ""}
    entity_type = _clean_str(entity.get("entity_type") or entity.get("type"))
    return {
        "id": _clean_str(entity.get("id")),
        "label": _clean_str(entity.get("label")),
        "entity_type": entity_type,
    }


def sanitize_blind_packet(packet: dict[str, Any], *, profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """Project *packet* onto the strict blind review whitelist.

    Strips any validator verdicts, rule codes, model names, tiers, strata, or ground-truth
    fields even if an upstream caller passes an unstripped dictionary.
    """
    if not isinstance(packet, dict):
        raise ValueError("packet must be a mapping")
    raw_cases = packet.get("cases")
    if not isinstance(raw_cases, list):
        raise ValueError("packet['cases'] must be a list of case mappings")

    profile_uses = list(profile.get("uses", {}).keys()) if isinstance(profile, dict) else []
    packet_uses = _clean_str_list(packet.get("requested_uses")) or profile_uses

    clean_cases: list[dict[str, Any]] = []
    for idx, raw_case in enumerate(raw_cases, start=1):
        if not isinstance(raw_case, dict):
            raise ValueError(f"packet['cases'][{idx - 1}] must be a mapping")
        case_code = _clean_str(raw_case.get("case_code"), f"CASE-{idx:03d}")
        raw_split = _clean_str(raw_case.get("split"), "test").lower()
        split = raw_split if raw_split in {"calibration", "development", "test"} else "test"
        case_uses = _clean_str_list(raw_case.get("requested_uses")) or list(packet_uses)

        raw_stmt = raw_case.get("statement")
        stmt_in: dict[str, Any] = raw_stmt if isinstance(raw_stmt, dict) else {}
        statement = {
            "subject": _sanitize_entity(stmt_in.get("subject")),
            "predicate": _clean_str(stmt_in.get("predicate")),
            "object": _sanitize_entity(stmt_in.get("object")),
            "scope": _clean_str_list(stmt_in.get("scope")),
        }

        raw_sources = raw_case.get("sources")
        if isinstance(raw_sources, list):
            sources_in: list[Any] = raw_sources
        else:
            alt_sources = raw_case.get("source_artifacts")
            sources_in = alt_sources if isinstance(alt_sources, list) else []
        sources: list[dict[str, str]] = []
        for s_idx, src in enumerate(sources_in, start=1):
            if not isinstance(src, dict):
                continue
            sources.append({
                "id": _clean_str(src.get("id"), f"source-{s_idx}"),
                "title": _clean_str(src.get("title")),
                "source_type": _clean_str(src.get("source_type") or src.get("type")),
                "uri": _clean_str(src.get("uri")),
                "version": _clean_str(src.get("version")),
                "sha256": _clean_str(src.get("sha256")),
            })

        raw_evidence = raw_case.get("evidence")
        if isinstance(raw_evidence, list):
            evidence_in: list[Any] = raw_evidence
        else:
            alt_evidence = raw_case.get("evidence_items")
            evidence_in = alt_evidence if isinstance(alt_evidence, list) else []
        evidence: list[dict[str, Any]] = []
        for e_idx, ev in enumerate(evidence_in, start=1):
            if not isinstance(ev, dict):
                continue
            evidence.append({
                "id": _clean_str(ev.get("id"), f"evidence-{e_idx}"),
                "source_artifact_id": _clean_str(ev.get("source_artifact_id") or ev.get("source")),
                "locator": _clean_str(ev.get("locator")),
                "extracted_text": _clean_str(ev.get("extracted_text") or ev.get("quote")),
                "evidence_type": _clean_str(ev.get("evidence_type") or ev.get("type")),
                "direction": _clean_str(ev.get("direction"), "supports"),
                "scope": _clean_str_list(ev.get("scope")),
            })

        clean_cases.append({
            "case_code": case_code,
            "split": split,
            "record_sha256": _clean_str(raw_case.get("record_sha256")),
            "requested_uses": case_uses,
            "statement": statement,
            "sources": sources,
            "evidence": evidence,
        })

    profile_id = _clean_str(packet.get("profile_id") or (profile or {}).get("id"), "unknown-profile")
    profile_version = _clean_str(packet.get("profile_version") or (profile or {}).get("version"), "0.0.0")
    profile_sha256 = _clean_str(packet.get("profile_sha256"))
    if not profile_sha256 and isinstance(profile, dict):
        canonical_profile = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode("utf-8")
        profile_sha256 = hashlib.sha256(canonical_profile).hexdigest()

    return {
        "contract_version": int(packet.get("contract_version") or 1),
        "project_name": _clean_str(packet.get("project_name"), profile_id),
        "profile_id": profile_id,
        "profile_version": profile_version,
        "profile_sha256": profile_sha256,
        "requested_uses": packet_uses,
        "cases": clean_cases,
    }


def _sanitize_profile_for_ui(profile: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(profile, dict) or not isinstance(profile.get("uses"), dict) or not profile["uses"]:
        raise ValueError("profile must be a valid BioEvidence profile mapping with non-empty 'uses'")
    uses_out: dict[str, dict[str, Any]] = {}
    for use_name, use_cfg in profile["uses"].items():
        if not isinstance(use_cfg, dict):
            continue
        uses_out[str(use_name)] = {
            "required_evidence_types": _clean_str_list(use_cfg.get("required_evidence_types")),
            "verified_evidence_types": _clean_str_list(use_cfg.get("verified_evidence_types")),
            "allow_llm_only": bool(use_cfg.get("allow_llm_only", False)),
            "allow_string_match_only": bool(use_cfg.get("allow_string_match_only", False)),
            "require_independent_review": bool(use_cfg.get("require_independent_review", False)),
            "require_human_acceptance": bool(use_cfg.get("require_human_acceptance", False)),
        }
    return {
        "id": _clean_str(profile.get("id"), "profile"),
        "version": _clean_str(profile.get("version"), "0.0.0"),
        "description": _clean_str(profile.get("description")),
        "predicates": _clean_str_list(profile.get("predicates")),
        "subject_types": _clean_str_list(profile.get("subject_types")),
        "object_types": _clean_str_list(profile.get("object_types")),
        "uses": uses_out,
    }


def render_project_rubric(profile: dict[str, Any], *, project_name: str = "") -> str:
    """Render a project-tailored ``RUBRIC.md`` from any loaded BioEvidence profile dictionary."""
    clean_profile = _sanitize_profile_for_ui(profile)
    pid = clean_profile["id"]
    pver = clean_profile["version"]
    title_target = project_name.strip() or pid

    lines: list[str] = [
        f"# Blinded Human Review Rubric — {title_target}",
        "",
        f"- **Profile ID**: `{pid}` (version `{pver}`)",
        f"- **Profile Description**: {clean_profile['description'] or 'No description provided.'}",
        f"- **Allowed Subject Types**: {_fmt_list(clean_profile['subject_types'])}",
        f"- **Allowed Predicates**: {_fmt_list(clean_profile['predicates'])}",
        f"- **Allowed Object Types**: {_fmt_list(clean_profile['object_types'])}",
        "",
        "## 1. Blinding Rules & Epistemic Independence",
        "",
        "1. **Strict Blinding**: Reviewers inspect only opaque case codes (`CASE-001`, …), split badges "
        "(`calibration` vs `test`), the proposed biological statement, pinned source artifacts, and "
        "extracted evidence items/quotes. Validator verdicts, rule codes (`BEV*`), model names, and "
        "`source_verified` vs `quarantined` routing strata are withheld.",
        "2. **Independent Judgment**: Do not consult validator outputs, LLM explanations, or fellow "
        "reviewers before exporting your signed `blinded_annotations.csv`.",
        "3. **Calibration vs Test Cases**: Cases marked `calibration` (`development` split) align rubric "
        "interpretation prior to scoring; cases marked `test` form the held-out evaluation reference.",
        "",
        "## 2. Two Independent Annotation Questions",
        "",
        "Every `(case_code, requested_use)` unit requires **two separate labels** and **two separate rationales**:",
        "",
        "| Field | Allowed Labels | Reviewer Question |",
        "|---|---|---|",
        "| `mapping_label` | `correct`, `incorrect`, `uncertain` | Does the proposed `subject` — `predicate` — "
        "`object` statement accurately represent the cited biological assertion within the stated `scope`? |",
        "| `admission_label` | `admitted`, `review_required`, `rejected` | Is the supplied evidence sufficient "
        "to admit this statement for the specific `requested_use` under the written contract below? |",
        "",
        "- **Decouple truth from sufficiency**: A biologically `correct` statement must still be marked "
        "`review_required` or `rejected` for a strict use if required evidence types, verbatim provenance, "
        "or independent corroboration are missing.",
        "- **Preserve genuine uncertainty**: Never force `uncertain` into `incorrect`. Use `uncertain` when "
        "the primary source is ambiguous, incomplete, or genuinely unresolved in scope, and explain why in "
        "`mapping_rationale`. An `uncertain` mapping is not automatically identical to `review_required`; "
        "justify `admission_label` independently.",
        "",
        "## 3. Per-Use Admission Contracts",
        "",
        "| Requested Use | Required Evidence Types | Verified Evidence Types | Allow LLM-Only | "
        "Allow String-Match-Only | Require Independent Review | Require Human Acceptance |",
        "|---|---|---|---|---|---|---|",
    ]

    for use_name, use_cfg in clean_profile["uses"].items():
        req_ev = _fmt_list(use_cfg["required_evidence_types"], empty="none specified (any supporting evidence)")
        ver_ev = _fmt_list(use_cfg["verified_evidence_types"], empty="none")
        lines.append(
            f"| `{use_name}` | {req_ev} | {ver_ev} | {_bool_badge(use_cfg['allow_llm_only'])} | "
            f"{_bool_badge(use_cfg['allow_string_match_only'])} | "
            f"{_bool_badge(use_cfg['require_independent_review'])} | "
            f"{_bool_badge(use_cfg['require_human_acceptance'])} |"
        )

    lines.append("")
    for use_name, use_cfg in clean_profile["uses"].items():
        req_ev = _fmt_list(use_cfg["required_evidence_types"], empty="none specified (any supporting evidence)")
        ver_ev = _fmt_list(use_cfg["verified_evidence_types"], empty="none declared")
        lines.extend([
            f"### Use: `{use_name}`",
            "",
            f"- **Required evidence types (`required_evidence_types`)**: {req_ev}",
            f"- **Source-verified evidence types (`verified_evidence_types`)**: {ver_ev}",
            f"- **LLM-only extraction allowed (`allow_llm_only`)**: {_bool_badge(use_cfg['allow_llm_only'])}",
            f"- **String-match-only evidence allowed (`allow_string_match_only`)**: "
            f"{_bool_badge(use_cfg['allow_string_match_only'])}",
            f"- **Independent review required (`require_independent_review`)**: "
            f"{_bool_badge(use_cfg['require_independent_review'])}",
            f"- **Human acceptance required (`require_human_acceptance`)**: "
            f"{_bool_badge(use_cfg['require_human_acceptance'])}",
        ])
        guidance_notes: list[str] = []
        if use_cfg["required_evidence_types"]:
            guidance_notes.append(
                "Verify that supporting evidence items cover every required type listed above within a matching "
                "`scope`."
            )
        if use_cfg["verified_evidence_types"]:
            guidance_notes.append(
                "For evidence types listed under `verified_evidence_types`, confirm that the verbatim quote and "
                "locator (including `evidence:cv_...` EvidPort block anchors where provided) directly substantiate "
                "the claim."
            )
        if not use_cfg["allow_llm_only"]:
            guidance_notes.append(
                "Unverified LLM-only assertions without grounded primary-source evidence must not be marked `admitted`."
            )
        if not use_cfg["allow_string_match_only"]:
            guidance_notes.append(
                "Lexical/string-match-only matches without substantive biological evidence must not be marked "
                "`admitted`."
            )
        if use_cfg["require_independent_review"]:
            guidance_notes.append(
                "This use requires independent review corroboration before admission; route single-party or "
                "uncorroborated assertions to `review_required` or `rejected`."
            )
        if use_cfg["require_human_acceptance"]:
            guidance_notes.append(
                "Runtime policy routes this use through human acceptance (`require_human_acceptance: true`). "
                "As the independent reference reviewer, mark `admitted` when the supplied primary evidence "
                "substantively merits catalog/training acceptance, `review_required` when evidence is incomplete "
                "or conflicted, and `rejected` when contradicted or invalid."
            )
        if guidance_notes:
            lines.append("- **Decision guidance**: " + " ".join(guidance_notes))
        lines.append("")

    lines.extend([
        "## 4. Handling Conflicts, Scope Mismatches & Citations",
        "",
        "- **Contradicting evidence**: If any credible evidence item carries `direction: contradicts` or "
        "unresolved expert dissent, do not mark `admitted`; choose `review_required` (if genuinely contested) "
        "or `rejected` (if refuted).",
        "- **Scope alignment**: Check taxon, genome build, inheritance mode, and clinical/experimental context "
        "tokens on both `statement.scope` and `evidence.scope`.",
        "- **Evidence references (`evidence_refs_json`)**: Select at least one evidence item ID (or source ID) "
        "that informed your judgment on every row.",
        "- **Export**: Enter your `reviewer_id`, `reviewer_qualification`, and ISO-8601 `annotated_at` timestamp "
        "in the top bar, verify 100% case completion, and export `blinded_annotations.csv`.",
        "",
    ])
    return "\n".join(lines)


def render_review_app(packet: dict[str, Any], *, profile: dict[str, Any], rubric_markdown: str) -> str:
    """Render a standalone, zero-backend, 100% offline BCG-Green ``review_app.html``."""
    clean_profile = _sanitize_profile_for_ui(profile)
    clean_packet = sanitize_blind_packet(packet, profile=clean_profile)
    packet_digest = hashlib.sha256(
        json.dumps(clean_packet, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:12]

    app_payload = {
        "packet": clean_packet,
        "profile": clean_profile,
        "rubric_markdown": str(rubric_markdown or ""),
        "packet_digest": packet_digest,
        "csv_columns": list(BLINDED_CSV_COLUMNS),
    }
    safe_json = _escape_json_for_script(app_payload)
    page_title = html.escape(
        f"Blind Review — {clean_packet['project_name']} ({clean_packet['profile_id']} v{clean_packet['profile_version']})",
        quote=True,
    )

    return _HTML_TEMPLATE.replace("__PAGE_TITLE__", page_title).replace("__SAFE_APP_JSON__", safe_json)


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__PAGE_TITLE__</title>
<style>
  :root {
    --bcg-deep: #03522D;
    --bcg-mid: #197A56;
    --bcg-bright: #29BA74;
    --bcg-mint: #D7FDEA;
    --ink: #212427;
    --ink-muted: #525860;
    --surface: #FFFFFF;
    --bg: #F4F7F5;
    --border: #D8E2DC;
    --warn-bg: #FEF6E7;
    --warn-ink: #8A5300;
    --err-bg: #FDECEC;
    --err-ink: #9E1C1C;
    --font-sans: "Segoe UI", -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif;
    --font-mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, "Liberation Mono", monospace;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    height: 100%;
    background: var(--bg);
    color: var(--ink);
    font-family: var(--font-sans);
    font-size: 14px;
    line-height: 1.5;
  }
  .app-shell {
    display: flex;
    flex-direction: column;
    height: 100vh;
    overflow: hidden;
  }
  /* Top Header */
  .topbar {
    background: var(--bcg-deep);
    color: var(--surface);
    padding: 10px 18px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    border-bottom: 3px solid var(--bcg-bright);
    flex-shrink: 0;
  }
  .brand-group {
    display: flex;
    align-items: center;
    gap: 12px;
    min-width: 240px;
  }
  .brand-mark {
    width: 12px;
    height: 28px;
    background: var(--bcg-bright);
    border-radius: 2px;
    flex-shrink: 0;
  }
  .brand-title {
    font-size: 16px;
    font-weight: 700;
    letter-spacing: -0.01em;
    margin: 0;
  }
  .brand-sub {
    font-size: 12px;
    color: var(--bcg-mint);
    font-family: var(--font-mono);
  }
  .blind-pill {
    background: rgba(215, 253, 234, 0.14);
    border: 1px solid var(--bcg-bright);
    color: var(--bcg-mint);
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.03em;
    text-transform: uppercase;
  }
  .reviewer-controls {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .field-inline {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .field-inline label {
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--bcg-mint);
    font-weight: 600;
  }
  .field-inline input {
    background: rgba(255, 255, 255, 0.96);
    color: var(--ink);
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 5px 8px;
    font-size: 12.5px;
    font-family: var(--font-sans);
    min-width: 138px;
  }
  .field-inline input:focus {
    outline: 2px solid var(--bcg-bright);
  }
  .btn {
    cursor: pointer;
    border-radius: 5px;
    padding: 7px 12px;
    font-size: 12.5px;
    font-weight: 600;
    font-family: var(--font-sans);
    border: 1px solid transparent;
    transition: background 0.12s ease, border-color 0.12s ease, color 0.12s ease;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .btn-outline-light {
    background: rgba(255, 255, 255, 0.09);
    color: var(--surface);
    border-color: rgba(215, 253, 234, 0.45);
  }
  .btn-outline-light:hover {
    background: rgba(255, 255, 255, 0.18);
  }
  .btn-export {
    background: var(--bcg-bright);
    color: var(--bcg-deep);
    font-weight: 700;
  }
  .btn-export:hover {
    background: var(--bcg-mint);
  }
  .btn-ghost {
    background: var(--surface);
    color: var(--ink);
    border-color: var(--border);
  }
  .btn-ghost:hover {
    border-color: var(--bcg-mid);
    color: var(--bcg-deep);
  }
  /* Main Body Layout */
  .main-layout {
    display: grid;
    grid-template-columns: 310px 1fr;
    flex: 1;
    min-height: 0;
    position: relative;
  }
  /* Sidebar */
  .sidebar {
    background: var(--surface);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  .sidebar-top {
    padding: 14px;
    border-bottom: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .progress-row {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    font-size: 12.5px;
    font-weight: 600;
    color: var(--bcg-deep);
  }
  .progress-track {
    height: 8px;
    background: #E7EFEA;
    border-radius: 999px;
    overflow: hidden;
  }
  .progress-fill {
    height: 100%;
    background: linear-gradient(90deg, var(--bcg-mid), var(--bcg-bright));
    width: 0%;
    transition: width 0.2s ease;
  }
  .search-input {
    width: 100%;
    padding: 7px 10px;
    border: 1px solid var(--border);
    border-radius: 5px;
    font-size: 13px;
    font-family: var(--font-sans);
  }
  .search-input:focus {
    outline: 2px solid var(--bcg-mid);
    border-color: transparent;
  }
  .filter-pills {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
  }
  .filter-pill {
    cursor: pointer;
    padding: 3px 8px;
    font-size: 11.5px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--ink-muted);
    font-weight: 600;
  }
  .filter-pill.active {
    background: var(--bcg-deep);
    color: var(--surface);
    border-color: var(--bcg-deep);
  }
  .case-list {
    flex: 1;
    overflow-y: auto;
    padding: 8px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .case-item {
    cursor: pointer;
    padding: 10px 11px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--surface);
    text-align: left;
    transition: border-color 0.12s ease, background 0.12s ease;
  }
  .case-item:hover {
    border-color: var(--bcg-mid);
  }
  .case-item.active {
    background: var(--bcg-mint);
    border-color: var(--bcg-deep);
    box-shadow: inset 3px 0 0 var(--bcg-deep);
  }
  .case-item-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    margin-bottom: 4px;
  }
  .case-code {
    font-family: var(--font-mono);
    font-weight: 700;
    font-size: 12.5px;
    color: var(--bcg-deep);
  }
  .split-badge {
    font-size: 10.5px;
    font-weight: 700;
    text-transform: uppercase;
    padding: 1px 7px;
    border-radius: 999px;
    letter-spacing: 0.03em;
  }
  .split-calibration {
    background: var(--warn-bg);
    color: var(--warn-ink);
    border: 1px solid #F3D08A;
  }
  .split-test {
    background: #E8F4EE;
    color: var(--bcg-deep);
    border: 1px solid #B6DEC9;
  }
  .status-dot {
    display: inline-block;
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: #CBD5E1;
    flex-shrink: 0;
  }
  .status-dot.done {
    background: var(--bcg-bright);
  }
  .status-dot.partial {
    background: #F59E0B;
  }
  .case-preview {
    font-size: 12px;
    color: var(--ink-muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .sidebar-footer {
    padding: 10px 14px;
    border-top: 1px solid var(--border);
    background: #F9FBFA;
    font-size: 11.5px;
    color: var(--ink-muted);
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  kbd {
    font-family: var(--font-mono);
    font-size: 11px;
    padding: 1px 5px;
    border: 1px solid var(--border);
    border-radius: 3px;
    background: var(--surface);
    color: var(--bcg-deep);
    font-weight: 600;
  }
  /* Workspace */
  .workspace {
    overflow-y: auto;
    padding: 20px 26px 48px;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }
  .status-banner {
    display: none;
    padding: 10px 14px;
    border-radius: 6px;
    font-size: 13px;
    font-weight: 600;
  }
  .status-banner.info {
    display: block;
    background: var(--bcg-mint);
    color: var(--bcg-deep);
    border: 1px solid var(--bcg-mid);
  }
  .status-banner.error {
    display: block;
    background: var(--err-bg);
    color: var(--err-ink);
    border: 1px solid #F1B2B2;
  }
  .case-header-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    background: var(--surface);
    padding: 14px 18px;
    border-radius: 8px;
    border: 1px solid var(--border);
  }
  .case-header-left {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }
  .case-title {
    font-size: 20px;
    font-weight: 700;
    color: var(--bcg-deep);
    font-family: var(--font-mono);
    margin: 0;
  }
  .hash-chip {
    font-family: var(--font-mono);
    font-size: 11.5px;
    background: var(--bg);
    color: var(--ink-muted);
    padding: 3px 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
  }
  .timer-box {
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: 12.5px;
    color: var(--ink-muted);
  }
  .timer-pill {
    font-family: var(--font-mono);
    font-weight: 700;
    color: var(--bcg-deep);
    background: var(--bcg-mint);
    padding: 4px 10px;
    border-radius: 999px;
    border: 1px solid var(--bcg-mid);
  }
  .autosave-note {
    font-size: 11.5px;
    color: var(--bcg-mid);
    font-weight: 600;
  }
  /* Cards */
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 16px 18px;
  }
  .card-heading {
    margin: 0 0 12px;
    font-size: 13px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--bcg-deep);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .statement-grid {
    display: grid;
    grid-template-columns: 1fr auto 1fr;
    gap: 12px;
    align-items: stretch;
  }
  @media (max-width: 980px) {
    .main-layout { grid-template-columns: 1fr; }
    .statement-grid { grid-template-columns: 1fr; }
  }
  .entity-box {
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 12px 14px;
  }
  .entity-role {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    color: var(--ink-muted);
    letter-spacing: 0.04em;
  }
  .entity-label {
    font-size: 16px;
    font-weight: 700;
    color: var(--ink);
    margin: 3px 0;
  }
  .entity-meta {
    font-family: var(--font-mono);
    font-size: 12px;
    color: var(--bcg-mid);
  }
  .predicate-box {
    display: flex;
    flex-direction: column;
    justify-content: center;
    align-items: center;
    padding: 8px 16px;
    background: var(--bcg-deep);
    color: var(--surface);
    border-radius: 6px;
    font-family: var(--font-mono);
    font-weight: 700;
    font-size: 13.5px;
  }
  .scope-row {
    margin-top: 12px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }
  .chip {
    font-family: var(--font-mono);
    font-size: 11.5px;
    padding: 2px 8px;
    border-radius: 4px;
    background: #EAF2EE;
    color: var(--bcg-deep);
    border: 1px solid #C8DDD2;
  }
  /* Sources & Evidence */
  .source-list, .evidence-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .source-item {
    padding: 10px 12px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: #FAFDFB;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .source-title-row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font-weight: 700;
    color: var(--ink);
  }
  .source-meta {
    font-family: var(--font-mono);
    font-size: 11.5px;
    color: var(--ink-muted);
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
  }
  .evidence-card {
    border: 1px solid var(--border);
    border-left: 4px solid var(--bcg-mid);
    border-radius: 6px;
    padding: 12px 14px;
    background: var(--surface);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .evidence-card.evidport {
    border-left-color: var(--bcg-bright);
    background: #FBFFFD;
  }
  .evidence-top {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .evidence-check-label {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    font-weight: 700;
    font-family: var(--font-mono);
    font-size: 12.5px;
    color: var(--bcg-deep);
    cursor: pointer;
  }
  .locator-badge {
    cursor: pointer;
    font-family: var(--font-mono);
    font-size: 11.5px;
    padding: 3px 8px;
    border-radius: 4px;
    border: 1px solid var(--bcg-mid);
    background: var(--bg);
    color: var(--bcg-deep);
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .locator-badge.evidport-badge {
    background: var(--bcg-mint);
    border-color: var(--bcg-deep);
    font-weight: 700;
  }
  .dir-supports { background: #E3F9ED; color: var(--bcg-deep); border: 1px solid #9EE2BE; }
  .dir-contradicts { background: var(--err-bg); color: var(--err-ink); border: 1px solid #F1B2B2; }
  .dir-neutral { background: #F1F5F9; color: #334155; border: 1px solid #CBD5E1; }
  .quote-block {
    margin: 0;
    padding: 10px 14px;
    background: #F4FAF7;
    border-left: 3px solid var(--bcg-bright);
    border-radius: 0 5px 5px 0;
    font-size: 13.5px;
    color: var(--ink);
    white-space: pre-wrap;
    word-break: break-word;
  }
  /* Decision Controls */
  .choice-group {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 10px;
  }
  .choice-btn {
    cursor: pointer;
    padding: 8px 14px;
    border-radius: 6px;
    border: 1.5px solid var(--border);
    background: var(--surface);
    color: var(--ink);
    font-weight: 700;
    font-size: 13px;
    font-family: var(--font-sans);
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .choice-btn:hover {
    border-color: var(--bcg-mid);
  }
  .choice-btn.selected-positive {
    background: var(--bcg-deep);
    color: var(--surface);
    border-color: var(--bcg-deep);
  }
  .choice-btn.selected-warn {
    background: #B45309;
    color: var(--surface);
    border-color: #B45309;
  }
  .choice-btn.selected-negative {
    background: #991B1B;
    color: var(--surface);
    border-color: #991B1B;
  }
  .rationale-input {
    width: 100%;
    min-height: 62px;
    padding: 8px 10px;
    border: 1px solid var(--border);
    border-radius: 6px;
    font-family: var(--font-sans);
    font-size: 13px;
    resize: vertical;
  }
  .rationale-input:focus {
    outline: 2px solid var(--bcg-mid);
    border-color: transparent;
  }
  .use-decision-card {
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 14px;
    background: #FAFDFB;
    margin-top: 10px;
  }
  .use-header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 8px;
  }
  .use-name {
    font-family: var(--font-mono);
    font-size: 14px;
    font-weight: 700;
    color: var(--bcg-deep);
  }
  .nav-footer {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding-top: 6px;
  }
  /* Rubric Drawer */
  .rubric-drawer {
    position: fixed;
    top: 0;
    right: 0;
    width: min(620px, 92vw);
    height: 100vh;
    background: var(--surface);
    border-left: 3px solid var(--bcg-deep);
    box-shadow: -8px 0 28px rgba(3, 82, 45, 0.16);
    z-index: 50;
    display: none;
    flex-direction: column;
  }
  .rubric-drawer.open {
    display: flex;
  }
  .rubric-drawer-header {
    background: var(--bcg-deep);
    color: var(--surface);
    padding: 14px 18px;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .rubric-drawer-body {
    padding: 18px 22px 36px;
    overflow-y: auto;
    font-size: 13.5px;
    line-height: 1.6;
  }
  .rubric-drawer-body h1 { font-size: 19px; color: var(--bcg-deep); margin-top: 0; }
  .rubric-drawer-body h2 { font-size: 15.5px; color: var(--bcg-deep); border-bottom: 1px solid var(--border); padding-bottom: 4px; margin-top: 20px; }
  .rubric-drawer-body h3 { font-size: 14px; color: var(--bcg-mid); margin-top: 14px; }
  .rubric-drawer-body code { font-family: var(--font-mono); background: var(--bg); padding: 1px 5px; border-radius: 3px; font-size: 12px; }
  .rubric-drawer-body table { width: 100%; border-collapse: collapse; margin: 10px 0; font-size: 12px; }
  .rubric-drawer-body th, .rubric-drawer-body td { border: 1px solid var(--border); padding: 6px 8px; text-align: left; }
  .rubric-drawer-body th { background: var(--bcg-mint); color: var(--bcg-deep); }
</style>
</head>
<body>
<div class="app-shell">
  <header class="topbar">
    <div class="brand-group">
      <div class="brand-mark" aria-hidden="true"></div>
      <div>
        <h1 class="brand-title" id="project-title">Blind Review</h1>
        <div class="brand-sub" id="profile-meta"></div>
      </div>
      <span class="blind-pill" title="Validator verdicts, rule codes, tiers, and model names are stripped">Blind Mode</span>
    </div>
    <div class="reviewer-controls">
      <div class="field-inline">
        <label for="reviewer-id">Reviewer ID</label>
        <input id="reviewer-id" type="text" placeholder="e.g. rev_curator_01" autocomplete="off">
      </div>
      <div class="field-inline">
        <label for="reviewer-qualification">Qualification</label>
        <input id="reviewer-qualification" type="text" placeholder="e.g. PhD Biocuration" autocomplete="off">
      </div>
      <div class="field-inline">
        <label for="annotated-at">Annotation Date (ISO)</label>
        <input id="annotated-at" type="text" placeholder="YYYY-MM-DDTHH:MM:SSZ" autocomplete="off">
      </div>
      <button type="button" class="btn btn-outline-light" id="btn-toggle-rubric" title="Shortcut: ? or r">Project Rubric</button>
      <button type="button" class="btn btn-outline-light" id="btn-import-csv">Import CSV</button>
      <input id="csv-file-input" type="file" accept=".csv,text/csv" style="display:none">
      <button type="button" class="btn btn-export" id="btn-export-csv">Export blinded_annotations.csv</button>
    </div>
  </header>

  <div class="main-layout">
    <aside class="sidebar" aria-label="Blinded case navigation">
      <div class="sidebar-top">
        <div class="progress-row">
          <span id="progress-label">0 / 0 completed</span>
          <span id="unit-progress-label">0 / 0 use-rows</span>
        </div>
        <div class="progress-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" id="progress-bar-wrap">
          <div class="progress-fill" id="progress-fill"></div>
        </div>
        <input id="case-search" class="search-input" type="search" placeholder="Filter case code, entity, quote...">
        <div class="filter-pills" id="filter-pills">
          <button type="button" class="filter-pill active" data-filter="all">All</button>
          <button type="button" class="filter-pill" data-filter="incomplete">Incomplete</button>
          <button type="button" class="filter-pill" data-filter="completed">Completed</button>
          <button type="button" class="filter-pill" data-filter="calibration">Calibration</button>
          <button type="button" class="filter-pill" data-filter="test">Test</button>
        </div>
      </div>
      <div class="case-list" id="case-list"></div>
      <div class="sidebar-footer">
        <div><kbd>j</kbd>/<kbd>n</kbd> Next &middot; <kbd>k</kbd>/<kbd>p</kbd> Prev &middot; <kbd>r</kbd> Rubric</div>
        <div><kbd>1</kbd> correct &middot; <kbd>2</kbd> incorrect &middot; <kbd>3</kbd> uncertain</div>
      </div>
    </aside>

    <main class="workspace" id="workspace">
      <div id="status-banner" class="status-banner" role="status"></div>
      <div id="case-container"></div>
    </main>
  </div>
</div>

<aside class="rubric-drawer" id="rubric-drawer" aria-label="Project Rubric">
  <div class="rubric-drawer-header">
    <strong>Project Annotation Rubric</strong>
    <button type="button" class="btn btn-outline-light" id="btn-close-rubric">Close</button>
  </div>
  <div class="rubric-drawer-body" id="rubric-body"></div>
</aside>

<script id="blind-app-payload" type="application/json">__SAFE_APP_JSON__</script>
<script>
(function () {
  "use strict";

  const payloadEl = document.getElementById("blind-app-payload");
  const APP = JSON.parse(payloadEl ? payloadEl.textContent : "{}");
  const PACKET = APP.packet || { cases: [], requested_uses: [] };
  const PROFILE = APP.profile || { uses: {} };
  const CASES = Array.isArray(PACKET.cases) ? PACKET.cases : [];
  const STORAGE_KEY = "bioevidence_blind_review_" + (PACKET.profile_sha256 || "nohash") + "_" + (APP.packet_digest || "v1");

  let state = {
    reviewer_id: "",
    reviewer_qualification: "",
    annotated_at: new Date().toISOString().replace(/\\.\\d{3}Z$/, "Z"),
    active_index: 0,
    filter: "all",
    search: "",
    seconds_by_case: {},
    decisions: {}
  };

  function defaultDecision(caseObj) {
    const refs = (caseObj.evidence || []).map(function (e) { return e.id; }).filter(Boolean);
    const fallbackRefs = refs.length ? refs : (caseObj.sources || []).map(function (s) { return s.id; }).filter(Boolean);
    const usesMap = {};
    (caseObj.requested_uses || PACKET.requested_uses || []).forEach(function (u) {
      usesMap[u] = { admission_label: "", admission_rationale: "" };
    });
    return {
      mapping_label: "",
      mapping_rationale: "",
      evidence_refs: fallbackRefs,
      uses: usesMap
    };
  }

  function ensureCaseState(caseObj) {
    if (!state.decisions[caseObj.case_code]) {
      state.decisions[caseObj.case_code] = defaultDecision(caseObj);
    } else {
      const cur = state.decisions[caseObj.case_code];
      if (!Array.isArray(cur.evidence_refs)) cur.evidence_refs = [];
      if (!cur.uses || typeof cur.uses !== "object") cur.uses = {};
      (caseObj.requested_uses || PACKET.requested_uses || []).forEach(function (u) {
        if (!cur.uses[u]) cur.uses[u] = { admission_label: "", admission_rationale: "" };
      });
    }
    if (typeof state.seconds_by_case[caseObj.case_code] !== "number") {
      state.seconds_by_case[caseObj.case_code] = 0;
    }
    return state.decisions[caseObj.case_code];
  }

  function loadSavedState() {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") {
          state.reviewer_id = parsed.reviewer_id || state.reviewer_id;
          state.reviewer_qualification = parsed.reviewer_qualification || state.reviewer_qualification;
          state.annotated_at = parsed.annotated_at || state.annotated_at;
          state.active_index = typeof parsed.active_index === "number" ? parsed.active_index : 0;
          state.seconds_by_case = parsed.seconds_by_case || {};
          state.decisions = parsed.decisions || {};
        }
      }
    } catch (_err) {
      /* localStorage unavailable in strict sandboxed viewers; continue in memory */
    }
    CASES.forEach(ensureCaseState);
    if (state.active_index < 0 || state.active_index >= CASES.length) state.active_index = 0;
  }

  function saveState() {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify({
        reviewer_id: state.reviewer_id,
        reviewer_qualification: state.reviewer_qualification,
        annotated_at: state.annotated_at,
        active_index: state.active_index,
        seconds_by_case: state.seconds_by_case,
        decisions: state.decisions
      }));
      const note = document.getElementById("autosave-indicator");
      if (note) note.textContent = "Saved locally";
    } catch (_err) {
      /* ignore quota/sandbox errors */
    }
  }

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function normalizedSplitLabel(split) {
    return split === "development" || split === "calibration" ? "calibration" : "test";
  }

  function caseStatus(caseObj) {
    const dec = ensureCaseState(caseObj);
    const uses = caseObj.requested_uses || PACKET.requested_uses || [];
    if (!uses.length) return "empty";
    let filledUses = 0;
    uses.forEach(function (u) {
      if (dec.uses[u] && dec.uses[u].admission_label) filledUses += 1;
    });
    const hasMapping = Boolean(dec.mapping_label);
    const hasRefs = Array.isArray(dec.evidence_refs) && dec.evidence_refs.length > 0;
    if (hasMapping && hasRefs && filledUses === uses.length) return "done";
    if (hasMapping || filledUses > 0 || dec.mapping_rationale) return "partial";
    return "empty";
  }

  function showBanner(msg, kind) {
    const el = document.getElementById("status-banner");
    if (!el) return;
    if (!msg) {
      el.className = "status-banner";
      el.textContent = "";
      return;
    }
    el.className = "status-banner " + (kind === "error" ? "error" : "info");
    el.textContent = msg;
  }

  function formatDuration(sec) {
    const total = Math.max(0, Math.floor(sec || 0));
    const m = Math.floor(total / 60);
    const s = total % 60;
    return String(m).padStart(2, "0") + ":" + String(s).padStart(2, "0");
  }

  function minutesSpent(caseCode) {
    const secs = state.seconds_by_case[caseCode] || 0;
    return Math.max(0.01, Math.round((secs / 60) * 100) / 100).toFixed(2);
  }

  /* Simple safe Markdown renderer for Rubric drawer */
  function renderMarkdown(md) {
    const lines = String(md || "").split(/\\r?\\n/);
    const out = [];
    let inList = false;
    let inTable = false;
    function inlineFmt(text) {
      return escapeHtml(text)
        .replace(/`([^`]+)`/g, "<code>$1</code>")
        .replace(/\\*\\*([^*]+)\\*\\*/g, "<strong>$1</strong>");
    }
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const trimmed = line.trim();
      if (!trimmed) {
        if (inList) { out.push("</ul>"); inList = false; }
        if (inTable) { out.push("</tbody></table>"); inTable = false; }
        continue;
      }
      if (trimmed.startsWith("|") && trimmed.endsWith("|")) {
        if (inList) { out.push("</ul>"); inList = false; }
        const cells = trimmed.slice(1, -1).split("|").map(function (c) { return c.trim(); });
        if (cells.every(function (c) { return /^:?-{2,}:?$/.test(c); })) continue;
        if (!inTable) {
          out.push("<table><thead><tr>" + cells.map(function (c) { return "<th>" + inlineFmt(c) + "</th>"; }).join("") + "</tr></thead><tbody>");
          inTable = true;
        } else {
          out.push("<tr>" + cells.map(function (c) { return "<td>" + inlineFmt(c) + "</td>"; }).join("") + "</tr>");
        }
        continue;
      }
      if (inTable) { out.push("</tbody></table>"); inTable = false; }
      if (trimmed.startsWith("### ")) {
        if (inList) { out.push("</ul>"); inList = false; }
        out.push("<h3>" + inlineFmt(trimmed.slice(4)) + "</h3>");
      } else if (trimmed.startsWith("## ")) {
        if (inList) { out.push("</ul>"); inList = false; }
        out.push("<h2>" + inlineFmt(trimmed.slice(3)) + "</h2>");
      } else if (trimmed.startsWith("# ")) {
        if (inList) { out.push("</ul>"); inList = false; }
        out.push("<h1>" + inlineFmt(trimmed.slice(2)) + "</h1>");
      } else if (trimmed.startsWith("- ") || /^\\d+\\.\\s/.test(trimmed)) {
        if (!inList) { out.push("<ul>"); inList = true; }
        const itemText = trimmed.replace(/^(-|\\d+\\.)\\s+/, "");
        out.push("<li>" + inlineFmt(itemText) + "</li>");
      } else {
        if (inList) { out.push("</ul>"); inList = false; }
        out.push("<p>" + inlineFmt(trimmed) + "</p>");
      }
    }
    if (inList) out.push("</ul>");
    if (inTable) out.push("</tbody></table>");
    return out.join("\\n");
  }

  function matchesCase(caseObj) {
    const st = caseStatus(caseObj);
    const sp = normalizedSplitLabel(caseObj.split);
    if (state.filter === "completed" && st !== "done") return false;
    if (state.filter === "incomplete" && st === "done") return false;
    if (state.filter === "calibration" && sp !== "calibration") return false;
    if (state.filter === "test" && sp !== "test") return false;
    if (state.search) {
      const q = state.search.toLowerCase();
      const stmt = caseObj.statement || {};
      const hay = [
        caseObj.case_code,
        stmt.predicate,
        stmt.subject && stmt.subject.id,
        stmt.subject && stmt.subject.label,
        stmt.object && stmt.object.id,
        stmt.object && stmt.object.label
      ].concat((caseObj.evidence || []).map(function (e) { return (e.locator || "") + " " + (e.extracted_text || ""); }))
       .join(" ")
       .toLowerCase();
      if (hay.indexOf(q) === -1) return false;
    }
    return true;
  }

  function renderSidebar() {
    let completedCases = 0;
    let totalUnits = 0;
    let completedUnits = 0;
    CASES.forEach(function (c) {
      const dec = ensureCaseState(c);
      const uses = c.requested_uses || PACKET.requested_uses || [];
      totalUnits += uses.length;
      uses.forEach(function (u) {
        if (dec.mapping_label && dec.evidence_refs.length && dec.uses[u] && dec.uses[u].admission_label) {
          completedUnits += 1;
        }
      });
      if (caseStatus(c) === "done") completedCases += 1;
    });

    document.getElementById("progress-label").textContent = completedCases + " / " + CASES.length + " completed";
    document.getElementById("unit-progress-label").textContent = completedUnits + " / " + totalUnits + " use-rows";
    const pct = CASES.length ? Math.round((completedCases / CASES.length) * 100) : 0;
    document.getElementById("progress-fill").style.width = pct + "%";

    const listEl = document.getElementById("case-list");
    const itemsHtml = [];
    CASES.forEach(function (c, idx) {
      if (!matchesCase(c)) return;
      const st = caseStatus(c);
      const sp = normalizedSplitLabel(c.split);
      const stmt = c.statement || {};
      const subj = (stmt.subject && (stmt.subject.label || stmt.subject.id)) || "?";
      const obj = (stmt.object && (stmt.object.label || stmt.object.id)) || "?";
      itemsHtml.push(
        '<button type="button" class="case-item' + (idx === state.active_index ? " active" : "") + '" data-idx="' + idx + '">' +
          '<div class="case-item-top">' +
            '<span class="case-code">' + escapeHtml(c.case_code) + '</span>' +
            '<span style="display:inline-flex;align-items:center;gap:6px;">' +
              '<span class="split-badge split-' + sp + '">' + sp + '</span>' +
              '<span class="status-dot ' + (st === "done" ? "done" : (st === "partial" ? "partial" : "")) + '"></span>' +
            '</span>' +
          '</div>' +
          '<div class="case-preview">' + escapeHtml(subj + " → " + (stmt.predicate || "") + " → " + obj) + '</div>' +
        '</button>'
      );
    });
    listEl.innerHTML = itemsHtml.length ? itemsHtml.join("") : '<div style="padding:14px;color:#525860;">No matching cases.</div>';
    listEl.querySelectorAll(".case-item").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.active_index = Number(btn.getAttribute("data-idx"));
        saveState();
        renderSidebar();
        renderWorkspace();
      });
    });
  }

  function renderWorkspace() {
    const container = document.getElementById("case-container");
    if (!CASES.length) {
      container.innerHTML = '<div class="card">No blinded cases in packet.</div>';
      return;
    }
    const c = CASES[state.active_index];
    const dec = ensureCaseState(c);
    const sp = normalizedSplitLabel(c.split);
    const stmt = c.statement || {};
    const subj = stmt.subject || {};
    const obj = stmt.object || {};
    const scopeChips = (stmt.scope || []).map(function (tok) {
      return '<span class="chip">' + escapeHtml(tok) + '</span>';
    }).join("");

    const sourcesHtml = (c.sources || []).map(function (s) {
      const shortSha = s.sha256 ? s.sha256.slice(0, 16) + "…" : "unpinned";
      return (
        '<div class="source-item">' +
          '<div class="source-title-row">' +
            '<span>' + escapeHtml(s.title || s.id) + '</span>' +
            '<span class="chip">' + escapeHtml(s.source_type || "source") + '</span>' +
          '</div>' +
          '<div class="source-meta">' +
            '<span>ID: ' + escapeHtml(s.id) + '</span>' +
            (s.uri ? '<span>URI: ' + escapeHtml(s.uri) + '</span>' : '') +
            (s.version ? '<span>Version: ' + escapeHtml(s.version) + '</span>' : '') +
            '<span title="' + escapeHtml(s.sha256) + '">SHA-256: ' + escapeHtml(shortSha) + '</span>' +
          '</div>' +
        '</div>'
      );
    }).join("");

    const evidenceHtml = (c.evidence || []).map(function (ev) {
      const isEvidPort = /^evidence:cv_[0-9a-f]{16,}/i.test(ev.locator || "") || (ev.locator || "").indexOf("evidence:cv_") === 0;
      const checked = dec.evidence_refs.indexOf(ev.id) !== -1 ? " checked" : "";
      const dir = (ev.direction || "supports").toLowerCase();
      const dirClass = dir === "contradicts" ? "dir-contradicts" : (dir === "neutral" ? "dir-neutral" : "dir-supports");
      const evScopes = (ev.scope || []).map(function (t) { return '<span class="chip">' + escapeHtml(t) + '</span>'; }).join("");
      return (
        '<div class="evidence-card' + (isEvidPort ? " evidport" : "") + '">' +
          '<div class="evidence-top">' +
            '<label class="evidence-check-label">' +
              '<input type="checkbox" class="ev-ref-checkbox" value="' + escapeHtml(ev.id) + '"' + checked + '>' +
              '<span>' + escapeHtml(ev.id) + '</span>' +
            '</label>' +
            '<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;">' +
              (ev.evidence_type ? '<span class="chip">' + escapeHtml(ev.evidence_type) + '</span>' : '') +
              '<span class="chip ' + dirClass + '">' + escapeHtml(dir) + '</span>' +
              (ev.locator ? (
                '<button type="button" class="locator-badge' + (isEvidPort ? ' evidport-badge' : '') + '" data-copy-locator="' + escapeHtml(ev.locator) + '" title="Click to copy locator">' +
                  (isEvidPort ? 'EvidPort &middot; ' : 'Locator &middot; ') + escapeHtml(ev.locator) + ' &copy;' +
                '</button>'
              ) : '') +
            '</div>' +
          '</div>' +
          (ev.extracted_text
            ? '<blockquote class="quote-block">' + escapeHtml(ev.extracted_text) + '</blockquote>'
            : '<div style="font-size:12.5px;color:#525860;font-style:italic;">No verbatim quote supplied (structured/locator assertion only).</div>') +
          '<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:11.5px;color:#525860;">' +
            (ev.source_artifact_id ? '<span>Source: <code>' + escapeHtml(ev.source_artifact_id) + '</code></span>' : '') +
            evScopes +
          '</div>' +
        '</div>'
      );
    }).join("");

    const mapChoices = [
      { key: "1", val: "correct", cls: "selected-positive" },
      { key: "2", val: "incorrect", cls: "selected-negative" },
      { key: "3", val: "uncertain", cls: "selected-warn" }
    ].map(function (opt) {
      const sel = dec.mapping_label === opt.val ? " " + opt.cls : "";
      return '<button type="button" class="choice-btn map-choice-btn' + sel + '" data-map-val="' + opt.val + '">' +
        '<kbd>' + opt.key + '</kbd> ' + opt.val + '</button>';
    }).join("");

    const usesList = c.requested_uses || PACKET.requested_uses || [];
    const usesHtml = usesList.map(function (u) {
      const uDec = dec.uses[u] || { admission_label: "", admission_rationale: "" };
      const uCfg = (PROFILE.uses && PROFILE.uses[u]) || {};
      const reqTypes = Array.isArray(uCfg.required_evidence_types) && uCfg.required_evidence_types.length
        ? "Required: " + uCfg.required_evidence_types.join(", ")
        : "Required: any supporting";
      const flags = [];
      if (uCfg.verified_evidence_types && uCfg.verified_evidence_types.length) flags.push("verified quote/source");
      if (uCfg.require_independent_review) flags.push("independent review");
      if (uCfg.require_human_acceptance) flags.push("human acceptance policy");
      const admButtons = [
        { val: "admitted", cls: "selected-positive" },
        { val: "review_required", cls: "selected-warn" },
        { val: "rejected", cls: "selected-negative" }
      ].map(function (opt) {
        const sel = uDec.admission_label === opt.val ? " " + opt.cls : "";
        return '<button type="button" class="choice-btn adm-choice-btn' + sel + '" data-use="' + escapeHtml(u) + '" data-adm-val="' + opt.val + '">' + opt.val + '</button>';
      }).join("");
      return (
        '<div class="use-decision-card">' +
          '<div class="use-header">' +
            '<span class="use-name">Use: ' + escapeHtml(u) + '</span>' +
            '<span class="chip">' + escapeHtml(reqTypes + (flags.length ? " · " + flags.join(" · ") : "")) + '</span>' +
          '</div>' +
          '<div class="choice-group">' + admButtons + '</div>' +
          '<textarea class="rationale-input adm-rationale-input" data-use="' + escapeHtml(u) + '" placeholder="Admission rationale for ' + escapeHtml(u) + ' (explain sufficiency, missing evidence, or conflict)...">' + escapeHtml(uDec.admission_rationale || "") + '</textarea>' +
        '</div>'
      );
    }).join("");

    const shortRecordHash = c.record_sha256 ? c.record_sha256.slice(0, 16) + "…" : "n/a";
    container.innerHTML =
      '<div class="case-header-bar">' +
        '<div class="case-header-left">' +
          '<h2 class="case-title">' + escapeHtml(c.case_code) + '</h2>' +
          '<span class="split-badge split-' + sp + '">' + sp + ' split</span>' +
          '<span class="hash-chip" title="' + escapeHtml(c.record_sha256) + '">record_sha256: ' + escapeHtml(shortRecordHash) + '</span>' +
        '</div>' +
        '<div class="timer-box">' +
          '<span class="autosave-note" id="autosave-indicator">Saved locally</span>' +
          '<span class="timer-pill" id="active-timer-pill" title="Active review time recorded in minutes_spent">Time: ' + formatDuration(state.seconds_by_case[c.case_code]) + ' (' + minutesSpent(c.case_code) + 'm)</span>' +
        '</div>' +
      '</div>' +

      '<section class="card">' +
        '<h3 class="card-heading"><span>Proposed Statement</span><span>Case ' + (state.active_index + 1) + ' of ' + CASES.length + '</span></h3>' +
        '<div class="statement-grid">' +
          '<div class="entity-box">' +
            '<div class="entity-role">Subject (' + escapeHtml(subj.entity_type || "entity") + ')</div>' +
            '<div class="entity-label">' + escapeHtml(subj.label || subj.id || "—") + '</div>' +
            '<div class="entity-meta">' + escapeHtml(subj.id || "") + '</div>' +
          '</div>' +
          '<div class="predicate-box">' + escapeHtml(stmt.predicate || "—") + '</div>' +
          '<div class="entity-box">' +
            '<div class="entity-role">Object (' + escapeHtml(obj.entity_type || "entity") + ')</div>' +
            '<div class="entity-label">' + escapeHtml(obj.label || obj.id || "—") + '</div>' +
            '<div class="entity-meta">' + escapeHtml(obj.id || "") + '</div>' +
          '</div>' +
        '</div>' +
        '<div class="scope-row"><strong style="font-size:12px;color:#525860;">Scope:</strong>' + (scopeChips || '<span class="chip">unscoped</span>') + '</div>' +
      '</section>' +

      '<section class="card">' +
        '<h3 class="card-heading">' +
          '<span>Evidence Items &amp; Pinned Sources (' + (c.evidence || []).length + ' evidence, ' + (c.sources || []).length + ' sources)</span>' +
          '<span style="display:inline-flex;gap:6px;">' +
            '<button type="button" class="btn btn-ghost" id="btn-select-all-ev" style="padding:3px 8px;font-size:11.5px;">Check all refs</button>' +
            '<button type="button" class="btn btn-ghost" id="btn-clear-all-ev" style="padding:3px 8px;font-size:11.5px;">Clear refs</button>' +
          '</span>' +
        '</h3>' +
        '<div class="evidence-list">' + (evidenceHtml || '<div>No evidence items attached.</div>') + '</div>' +
        '<div style="margin-top:14px;"><strong style="font-size:12px;color:#03522D;text-transform:uppercase;">Pinned Source Artifacts</strong></div>' +
        '<div class="source-list" style="margin-top:8px;">' + (sourcesHtml || '<div>No source artifacts attached.</div>') + '</div>' +
      '</section>' +

      '<section class="card">' +
        '<h3 class="card-heading"><span>Question 1 &mdash; Mapping Correctness (mapping_label)</span></h3>' +
        '<div class="choice-group">' + mapChoices + '</div>' +
        '<textarea id="mapping-rationale-input" class="rationale-input" placeholder="Mapping rationale (does the subject-predicate-object claim match the cited concept &amp; scope?)...">' + escapeHtml(dec.mapping_rationale || "") + '</textarea>' +
      '</section>' +

      '<section class="card">' +
        '<h3 class="card-heading"><span>Question 2 &mdash; Per-Use Admission Sufficiency (admission_label)</span></h3>' +
        usesHtml +
      '</section>' +

      '<div class="nav-footer">' +
        '<button type="button" class="btn btn-ghost" id="btn-prev-case"' + (state.active_index === 0 ? " disabled" : "") + '>&larr; Previous Case (k)</button>' +
        '<button type="button" class="btn btn-export" id="btn-next-case"' + (state.active_index >= CASES.length - 1 ? " disabled" : "") + '>Next Case (j) &rarr;</button>' +
      '</div>';

    /* Bind interactive handlers */
    container.querySelectorAll("[data-copy-locator]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const loc = btn.getAttribute("data-copy-locator") || "";
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(loc).then(function () {
            showBanner("Copied locator: " + loc, "info");
          }).catch(function () {});
        }
      });
    });

    container.querySelectorAll(".ev-ref-checkbox").forEach(function (cb) {
      cb.addEventListener("change", function () {
        const selected = [];
        container.querySelectorAll(".ev-ref-checkbox:checked").forEach(function (el) {
          selected.push(el.value);
        });
        dec.evidence_refs = selected;
        saveState();
        renderSidebar();
      });
    });

    const selectAllBtn = document.getElementById("btn-select-all-ev");
    if (selectAllBtn) {
      selectAllBtn.addEventListener("click", function () {
        dec.evidence_refs = (c.evidence || []).map(function (e) { return e.id; }).filter(Boolean);
        saveState();
        renderSidebar();
        renderWorkspace();
      });
    }
    const clearAllBtn = document.getElementById("btn-clear-all-ev");
    if (clearAllBtn) {
      clearAllBtn.addEventListener("click", function () {
        dec.evidence_refs = [];
        saveState();
        renderSidebar();
        renderWorkspace();
      });
    }

    container.querySelectorAll(".map-choice-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        dec.mapping_label = btn.getAttribute("data-map-val") || "";
        saveState();
        renderSidebar();
        renderWorkspace();
      });
    });

    const mapRat = document.getElementById("mapping-rationale-input");
    if (mapRat) {
      mapRat.addEventListener("input", function () {
        dec.mapping_rationale = mapRat.value;
        saveState();
        renderSidebar();
      });
    }

    container.querySelectorAll(".adm-choice-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const u = btn.getAttribute("data-use") || "";
        if (!dec.uses[u]) dec.uses[u] = { admission_label: "", admission_rationale: "" };
        dec.uses[u].admission_label = btn.getAttribute("data-adm-val") || "";
        saveState();
        renderSidebar();
        renderWorkspace();
      });
    });

    container.querySelectorAll(".adm-rationale-input").forEach(function (ta) {
      ta.addEventListener("input", function () {
        const u = ta.getAttribute("data-use") || "";
        if (!dec.uses[u]) dec.uses[u] = { admission_label: "", admission_rationale: "" };
        dec.uses[u].admission_rationale = ta.value;
        saveState();
      });
    });

    const prevBtn = document.getElementById("btn-prev-case");
    if (prevBtn) prevBtn.addEventListener("click", function () { stepCase(-1); });
    const nextBtn = document.getElementById("btn-next-case");
    if (nextBtn) nextBtn.addEventListener("click", function () { stepCase(1); });
  }

  function stepCase(delta) {
    const next = state.active_index + delta;
    if (next >= 0 && next < CASES.length) {
      state.active_index = next;
      saveState();
      renderSidebar();
      renderWorkspace();
    }
  }

  /* RFC-4180 CSV Serialization & Parsing */
  function csvCell(val) {
    const s = String(val == null ? "" : val);
    if (/[",\\r\\n]/.test(s)) {
      return '"' + s.replace(/"/g, '""') + '"';
    }
    return s;
  }

  function normalizeIsoTimestamp(raw) {
    const trimmed = String(raw || "").trim();
    if (!trimmed) return new Date().toISOString().replace(/\\.\\d{3}Z$/, "Z");
    if (/^\\d{4}-\\d{2}-\\d{2}$/.test(trimmed)) return trimmed + "T00:00:00Z";
    return trimmed;
  }

  function exportCsv() {
    const reviewerId = state.reviewer_id.trim();
    const reviewerQual = state.reviewer_qualification.trim();
    const annotatedAt = normalizeIsoTimestamp(state.annotated_at);
    if (!reviewerId || !reviewerQual) {
      showBanner("Enter both Reviewer ID and Qualification in the top bar before exporting CSV.", "error");
      return;
    }
    const cols = APP.csv_columns || [
      "case_code", "requested_use", "mapping_label", "mapping_rationale",
      "admission_label", "admission_rationale", "evidence_refs_json",
      "minutes_spent", "reviewer_id", "reviewer_qualification", "annotated_at"
    ];
    const rows = [cols.join(",")];
    let incompleteCount = 0;

    CASES.forEach(function (c) {
      const dec = ensureCaseState(c);
      const uses = c.requested_uses || PACKET.requested_uses || [];
      const fallbackRef = ((c.evidence && c.evidence[0] && c.evidence[0].id) || (c.sources && c.sources[0] && c.sources[0].id) || c.case_code);
      const refsList = dec.evidence_refs && dec.evidence_refs.length ? dec.evidence_refs : [fallbackRef];
      const mins = minutesSpent(c.case_code);

      uses.forEach(function (u) {
        const uDec = dec.uses[u] || { admission_label: "", admission_rationale: "" };
        if (!dec.mapping_label || !uDec.admission_label) incompleteCount += 1;
        const record = {
          case_code: c.case_code,
          requested_use: u,
          mapping_label: dec.mapping_label || "",
          mapping_rationale: dec.mapping_rationale || "",
          admission_label: uDec.admission_label || "",
          admission_rationale: uDec.admission_rationale || "",
          evidence_refs_json: JSON.stringify(refsList),
          minutes_spent: mins,
          reviewer_id: reviewerId,
          reviewer_qualification: reviewerQual,
          annotated_at: annotatedAt
        };
        rows.push(cols.map(function (col) { return csvCell(record[col]); }).join(","));
      });
    });

    const csvBytes = rows.join("\\n") + "\\n";
    const blob = new Blob([csvBytes], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "blinded_annotations.csv";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);

    if (incompleteCount > 0) {
      showBanner("Exported blinded_annotations.csv with " + incompleteCount + " incomplete row(s). Complete all rows before running import-annotations.", "error");
    } else {
      showBanner("Exported complete blinded_annotations.csv (" + (rows.length - 1) + " rows).", "info");
    }
  }

  function parseCsv(text) {
    const cleaned = String(text || "").replace(/^\\uFEFF/, "");
    const rows = [];
    let cur = [];
    let field = "";
    let inQuotes = false;
    for (let i = 0; i < cleaned.length; i++) {
      const ch = cleaned[i];
      if (inQuotes) {
        if (ch === '"') {
          if (cleaned[i + 1] === '"') { field += '"'; i += 1; }
          else { inQuotes = false; }
        } else {
          field += ch;
        }
      } else if (ch === '"') {
        inQuotes = true;
      } else if (ch === ",") {
        cur.push(field);
        field = "";
      } else if (ch === "\\n" || ch === "\\r") {
        if (ch === "\\r" && cleaned[i + 1] === "\\n") i += 1;
        cur.push(field);
        field = "";
        if (cur.some(function (cell) { return cell !== ""; })) rows.push(cur);
        cur = [];
      } else {
        field += ch;
      }
    }
    if (field !== "" || cur.length > 0) {
      cur.push(field);
      if (cur.some(function (cell) { return cell !== ""; })) rows.push(cur);
    }
    return rows;
  }

  function importCsvText(text) {
    const parsed = parseCsv(text);
    if (parsed.length < 2) {
      showBanner("CSV file contains no annotation rows.", "error");
      return;
    }
    const header = parsed[0].map(function (h) { return h.trim(); });
    const idxOf = function (name) { return header.indexOf(name); };
    if (idxOf("case_code") === -1 || idxOf("requested_use") === -1) {
      showBanner("CSV header must include case_code and requested_use.", "error");
      return;
    }
    let importedRows = 0;
    for (let r = 1; r < parsed.length; r++) {
      const row = parsed[r];
      const get = function (col) {
        const pos = idxOf(col);
        return pos >= 0 && pos < row.length ? row[pos].trim() : "";
      };
      const code = get("case_code");
      const use = get("requested_use");
      const caseObj = CASES.find(function (c) { return c.case_code === code; });
      if (!caseObj || !use) continue;
      const dec = ensureCaseState(caseObj);
      if (get("mapping_label")) dec.mapping_label = get("mapping_label");
      if (get("mapping_rationale")) dec.mapping_rationale = get("mapping_rationale");
      if (!dec.uses[use]) dec.uses[use] = { admission_label: "", admission_rationale: "" };
      if (get("admission_label")) dec.uses[use].admission_label = get("admission_label");
      if (get("admission_rationale")) dec.uses[use].admission_rationale = get("admission_rationale");
      if (get("evidence_refs_json")) {
        try {
          const refs = JSON.parse(get("evidence_refs_json"));
          if (Array.isArray(refs)) dec.evidence_refs = refs.map(String);
        } catch (_e) { /* keep existing */ }
      }
      const mins = parseFloat(get("minutes_spent"));
      if (!Number.isNaN(mins) && mins > 0) {
        state.seconds_by_case[code] = Math.max(state.seconds_by_case[code] || 0, Math.round(mins * 60));
      }
      if (get("reviewer_id")) state.reviewer_id = get("reviewer_id");
      if (get("reviewer_qualification")) state.reviewer_qualification = get("reviewer_qualification");
      if (get("annotated_at")) state.annotated_at = get("annotated_at");
      importedRows += 1;
    }
    syncTopInputs();
    saveState();
    renderSidebar();
    renderWorkspace();
    showBanner("Imported " + importedRows + " row(s) from CSV.", "info");
  }

  function syncTopInputs() {
    document.getElementById("reviewer-id").value = state.reviewer_id;
    document.getElementById("reviewer-qualification").value = state.reviewer_qualification;
    document.getElementById("annotated-at").value = state.annotated_at;
  }

  function init() {
    loadSavedState();
    document.getElementById("project-title").textContent = PACKET.project_name || "Blind Review";
    const shaShort = (PACKET.profile_sha256 || "").slice(0, 12);
    document.getElementById("profile-meta").textContent =
      (PACKET.profile_id || "profile") + " v" + (PACKET.profile_version || "0") + (shaShort ? " · " + shaShort : "");
    document.getElementById("rubric-body").innerHTML = renderMarkdown(APP.rubric_markdown || "");
    syncTopInputs();

    document.getElementById("reviewer-id").addEventListener("input", function (e) {
      state.reviewer_id = e.target.value;
      saveState();
    });
    document.getElementById("reviewer-qualification").addEventListener("input", function (e) {
      state.reviewer_qualification = e.target.value;
      saveState();
    });
    document.getElementById("annotated-at").addEventListener("input", function (e) {
      state.annotated_at = e.target.value;
      saveState();
    });

    const drawer = document.getElementById("rubric-drawer");
    document.getElementById("btn-toggle-rubric").addEventListener("click", function () {
      drawer.classList.toggle("open");
    });
    document.getElementById("btn-close-rubric").addEventListener("click", function () {
      drawer.classList.remove("open");
    });

    document.getElementById("btn-export-csv").addEventListener("click", exportCsv);
    const fileInput = document.getElementById("csv-file-input");
    document.getElementById("btn-import-csv").addEventListener("click", function () {
      fileInput.value = "";
      fileInput.click();
    });
    fileInput.addEventListener("change", function () {
      const f = fileInput.files && fileInput.files[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = function (ev) { importCsvText(String(ev.target.result || "")); };
      reader.readAsText(f);
    });

    document.getElementById("case-search").addEventListener("input", function (e) {
      state.search = e.target.value || "";
      renderSidebar();
    });
    document.querySelectorAll("#filter-pills .filter-pill").forEach(function (pill) {
      pill.addEventListener("click", function () {
        document.querySelectorAll("#filter-pills .filter-pill").forEach(function (p) { p.classList.remove("active"); });
        pill.classList.add("active");
        state.filter = pill.getAttribute("data-filter") || "all";
        renderSidebar();
      });
    });

    /* Active per-case timer (ticks every 1s while tab is visible) */
    window.setInterval(function () {
      if (document.visibilityState === "hidden" || !CASES.length) return;
      const cur = CASES[state.active_index];
      if (!cur) return;
      state.seconds_by_case[cur.case_code] = (state.seconds_by_case[cur.case_code] || 0) + 1;
      const pill = document.getElementById("active-timer-pill");
      if (pill) {
        pill.textContent = "Time: " + formatDuration(state.seconds_by_case[cur.case_code]) + " (" + minutesSpent(cur.case_code) + "m)";
      }
      if (state.seconds_by_case[cur.case_code] % 5 === 0) saveState();
    }, 1000);

    /* Keyboard shortcuts (disabled when typing inside inputs/textareas) */
    document.addEventListener("keydown", function (ev) {
      const tag = (ev.target && ev.target.tagName ? ev.target.tagName : "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select" || ev.metaKey || ev.ctrlKey || ev.altKey) return;
      if (ev.key === "j" || ev.key === "n") {
        ev.preventDefault();
        stepCase(1);
      } else if (ev.key === "k" || ev.key === "p") {
        ev.preventDefault();
        stepCase(-1);
      } else if (ev.key === "?" || ev.key === "r") {
        ev.preventDefault();
        drawer.classList.toggle("open");
      } else if ((ev.key === "1" || ev.key === "2" || ev.key === "3") && CASES.length) {
        ev.preventDefault();
        const c = CASES[state.active_index];
        const dec = ensureCaseState(c);
        dec.mapping_label = ev.key === "1" ? "correct" : (ev.key === "2" ? "incorrect" : "uncertain");
        saveState();
        renderSidebar();
        renderWorkspace();
      }
    });

    renderSidebar();
    renderWorkspace();
  }

  init();
})();
</script>
</body>
</html>
"""
