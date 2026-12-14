"""Project-agnostic two-tier reference & gold-standard engine.

Tier 2 (`source_verified`):
    Auto-ingests candidate records or compact drafts, runs `RecordValidator` with
    configured grounders, and promotes ONLY admitted, source-verified `(record, use)`
    pairs into `reference_standard.jsonl` (`tier = "source_verified"`, never `"human_gold"`).
    Routes non-admitted, conflicted, or review-required pairs into `review_queue.jsonl`,
    deduplicates idempotently on `(record_sha256, profile_sha256, requested_use)`, and
    flips `status` from `"active"` to `"revoked"` when a cited source is retracted
    (`BEV019`) or drifts in hash (`BEV002`, `BEV014`).

Tier 1 (`human_gold`):
    Generates strictly blinded, group-leakage-free human review packets (`packet.json`,
    `RUBRIC.md`, `review_app.html`, `blinded_annotations.blank.csv`) paired with private
    maintainer keys (`key.json`, `predictions.csv`, `manifest.draft.json`), unblinds
    returned reviewer sheets into canonical `annotations.csv`, and freezes resolved
    human gold alongside active `source_verified` entries (with optional Clopper-Pearson
    audited error bounds) into an immutable SHA-256-sealed release.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import math
import os
import random
import re
import tempfile
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from . import __version__
from . import audit as audit_module
from . import review as review_module
from .config import UniqueKeyLoader, nonblank
from .draft import build_record
from .engine import Finding, RecordValidator, _usable_quotes, load_profile, profile_path, sha256_bytes
from .grounding import finding as grounder_finding
from .literature import identifier as publication_identifier
from .literature import normalize as normalize_quote_text

if TYPE_CHECKING:
    from .semantic_support import SemanticSupportChecker

EVIDPORT_CITATION_RE = re.compile(r"^evidence:cv_[0-9a-f]{64}#[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$")
REVOCATION_RULE_IDS = frozenset({"BEV002", "BEV014", "BEV016", "BEV017", "BEV019", "BEV023"})

BLINDED_ANNOTATION_COLUMNS = [
    "case_code",
    "requested_use",
    "mapping_label",
    "mapping_rationale",
    "admission_label",
    "admission_rationale",
    "evidence_refs_json",
    "minutes_spent",
]
BLINDED_OPTIONAL_COLUMNS = [
    "reviewer_id",
    "reviewer_qualification",
    "annotated_at",
    "later_information_seen",
]
BLINDED_EXPORT_COLUMNS = [
    *BLINDED_ANNOTATION_COLUMNS,
    "reviewer_id",
    "reviewer_qualification",
    "annotated_at",
]

FORBIDDEN_PACKET_KEYS = frozenset({
    "overall_status",
    "admission_status",
    "predicted_status",
    "findings",
    "findings_summary",
    "reason_codes",
    "use_decisions",
    "rule_id",
    "tier",
    "stratum",
    "role",
    "extraction_method",
    "created_by",
    "adjudications",
    "observed_sha256",
    "statement_status",
    "validator",
    "validator_version",
    "semantic_support",
    "semantic_support_status",
    "grounding",
    "ground_truth",
    "expected_status",
    "validation_report",
    "case_id",
    "record_id",
    "group_id",
})

ALLOWED_PACKET_TOP_KEYS = frozenset({
    "contract_version",
    "project_name",
    "profile_id",
    "profile_version",
    "profile_sha256",
    "requested_uses",
    "cases",
})
ALLOWED_PACKET_CASE_KEYS = frozenset({
    "case_code",
    "split",
    "record_sha256",
    "requested_uses",
    "statement",
    "sources",
    "evidence",
})

MAX_JSON_DEPTH = 100


def _now_iso(override: str | None = None) -> str:
    if override is not None:
        review_module._iso(override, "timestamp")
        return override
    return dt.datetime.now(dt.UTC).isoformat()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    record: dict[str, Any] = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        record[key] = value
    return record


def _invalid_constant(value: str) -> Any:
    raise ValueError(f"Non-finite JSON constant is not supported: {value}")


def _check_depth(value: Any) -> None:
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_JSON_DEPTH:
            raise ValueError(f"JSON nesting exceeds {MAX_JSON_DEPTH} levels")
        children: Any = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
        stack.extend((child, depth + 1) for child in children if isinstance(child, (dict, list)))


def _parse_json_text(text: str, where: str) -> Any:
    try:
        parsed = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{where}: invalid JSON: {exc}") from exc
    _check_depth(parsed)
    return parsed


def _write_text_atomic(path: Path, payload: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    payload = json.dumps(value, indent=2, allow_nan=False, ensure_ascii=False) + "\n"
    _write_text_atomic(path, payload)


def _write_jsonl_atomic(path: Path, rows: Sequence[dict[str, Any]]) -> None:
    lines = "".join(json.dumps(row, sort_keys=True, allow_nan=False, ensure_ascii=False) + "\n" for row in rows)
    _write_text_atomic(path, lines)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    text = Path(path).read_text(encoding="utf-8-sig")
    for line_no, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        item = _parse_json_text(stripped, f"{path}:{line_no}")
        if not isinstance(item, dict):
            raise ValueError(f"{path}:{line_no}: JSONL entry must be an object")
        rows.append(item)
    return rows


def canonical_record_sha256(record: dict[str, Any]) -> str:
    """Compute canonical SHA-256 over sorted, compact, finite JSON bytes."""
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return sha256_bytes(canonical)


def _is_compact_draft(mapping: dict[str, Any]) -> bool:
    return (
        "source_artifacts" not in mapping
        and "profile_id" not in mapping
        and ("sources" in mapping or "uses" in mapping or "profile" in mapping)
    )


def _normalize_candidate(item: Any, *, base_dir: Path, where: str) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError(f"{where}: candidate record must be a mapping")
    _check_depth(item)
    if _is_compact_draft(item):
        return build_record(item, base_dir=base_dir)
    return item


def _load_yaml_records(path: Path) -> list[dict[str, Any]]:
    raw_bytes = path.read_bytes()
    try:
        loaded = yaml.load(raw_bytes, Loader=UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: invalid YAML: {exc}") from exc
    if isinstance(loaded, list):
        return [_normalize_candidate(item, base_dir=path.parent, where=f"{path}[{idx}]")
                for idx, item in enumerate(loaded)]
    if not isinstance(loaded, dict):
        raise ValueError(f"{path}: YAML input must be a mapping or list of mappings")
    if "records" in loaded and isinstance(loaded["records"], list) and "statement" not in loaded:
        return [_normalize_candidate(item, base_dir=path.parent, where=f"{path}.records[{idx}]")
                for idx, item in enumerate(loaded["records"])]
    return [_normalize_candidate(loaded, base_dir=path.parent, where=str(path))]


def _load_file_records(path: Path) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == ".jsonl":
        return [_normalize_candidate(row, base_dir=path.parent, where=f"{path}:{idx + 1}")
                for idx, row in enumerate(_read_jsonl(path))]
    if suffix in {".yaml", ".yml"}:
        return _load_yaml_records(path)
    parsed = _parse_json_text(path.read_text(encoding="utf-8-sig"), str(path))
    if isinstance(parsed, list):
        return [_normalize_candidate(item, base_dir=path.parent, where=f"{path}[{idx}]")
                for idx, item in enumerate(parsed)]
    if isinstance(parsed, dict):
        if "records" in parsed and isinstance(parsed["records"], list) and "statement" not in parsed:
            return [_normalize_candidate(item, base_dir=path.parent, where=f"{path}.records[{idx}]")
                    for idx, item in enumerate(parsed["records"])]
        return [_normalize_candidate(parsed, base_dir=path.parent, where=str(path))]
    raise ValueError(f"{path}: JSON input must be a record object or a list of records")


def load_candidate_records(
    source: Path | str | Sequence[dict[str, Any]],
    *,
    base_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Load canonical records or compact drafts from a file, directory, or in-memory sequence."""
    if isinstance(source, (str, Path)):
        path = Path(source)
        if not path.exists():
            raise ValueError(f"Input path does not exist: {path}")
        if path.is_dir():
            files = sorted(
                p for p in path.rglob("*")
                if p.is_file()
                and not p.name.startswith(".")
                and p.suffix.lower() in {".json", ".jsonl", ".yaml", ".yml"}
            )
            if not files:
                raise ValueError(f"No .json, .jsonl, or .yaml record files found in directory: {path}")
            records: list[dict[str, Any]] = []
            for file_path in files:
                records.extend(_load_file_records(file_path))
            return records
        return _load_file_records(path)

    effective_base = Path(base_dir) if base_dir is not None else Path(".")
    return [
        _normalize_candidate(item, base_dir=effective_base, where=f"records[{idx}]")
        for idx, item in enumerate(source)
    ]


def derive_group_id(record: dict[str, Any], *, group_key: str | None = None) -> str:
    """Derive a deterministic concept/entity split-group identifier for a record."""
    if group_key is not None:
        key = group_key.strip()
        if not key:
            raise ValueError("group_key must not be blank")
        aliases = {
            "subject": "statement.subject.id",
            "subject_label": "statement.subject.label",
            "object": "statement.object.id",
            "predicate": "statement.predicate",
            "record_id": "record_id",
        }
        if key == "source_uri":
            sources = record.get("source_artifacts")
            if isinstance(sources, list) and sources and isinstance(sources[0], dict):
                uri = str(sources[0].get("uri") or sources[0].get("id") or "").strip()
                if uri:
                    return publication_identifier(uri) or uri
            raise ValueError("Record has no source URI or source ID for group_key='source_uri'")
        target = aliases.get(key, key)
        current: Any = record
        for part in target.split("."):
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                raise ValueError(f"Record is missing group_key path {group_key!r}")
        if not nonblank(current):
            raise ValueError(f"Record group_key {group_key!r} resolved to blank or non-string value")
        return str(current).strip()

    statement = record.get("statement")
    if isinstance(statement, dict):
        subject = statement.get("subject")
        if isinstance(subject, dict) and nonblank(subject.get("id")):
            return str(subject["id"]).strip()
    sources = record.get("source_artifacts")
    if isinstance(sources, list):
        for src in sources:
            if isinstance(src, dict) and nonblank(src.get("uri")):
                raw_uri = str(src["uri"]).strip()
                return publication_identifier(raw_uri) or raw_uri
    if nonblank(record.get("record_id")):
        return str(record["record_id"]).strip()
    return "group:" + canonical_record_sha256(record)[:16]


def _case_id_for_record(record: dict[str, Any], record_sha256: str) -> str:
    if nonblank(record.get("record_id")):
        return str(record["record_id"]).strip()
    return f"record:{record_sha256[:16]}"


def _renderer_hooks() -> tuple[
    Callable[..., str],
    Callable[..., str],
]:
    try:
        from .reference_ui import render_project_rubric, render_review_app
        return render_project_rubric, render_review_app
    except ImportError:
        return _fallback_render_rubric, _fallback_render_review_app


def _fallback_render_rubric(profile: dict[str, Any], *, project_name: str = "") -> str:
    title = project_name.strip() or str(profile.get("id", "project"))
    lines = [
        f"# Blinded Human Review Rubric — {title}",
        "",
        f"- Profile: `{profile.get('id', '')}` (`{profile.get('version', '')}`)",
        f"- Description: {profile.get('description', '')}",
        "",
        "## Annotation Questions",
        "- `mapping_label`: `correct`, `incorrect`, `uncertain`",
        "- `admission_label`: `admitted`, `review_required`, `rejected`",
        "",
        "## Declared Uses",
    ]
    for use_name, cfg in sorted((profile.get("uses") or {}).items()):
        req = ", ".join(cfg.get("required_evidence_types") or [])
        lines.append(f"- `{use_name}`: required evidence = [{req}]")
    return "\n".join(lines) + "\n"


def _fallback_render_review_app(
    packet: dict[str, Any], *, profile: dict[str, Any], rubric_markdown: str
) -> str:
    safe_packet = (
        json.dumps(packet, sort_keys=True)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>Blind Review — {html.escape(str(packet.get('project_name') or profile.get('id') or 'Review'))}</title>"
        "</head><body>"
        f"<pre id=\"rubric\">{html.escape(rubric_markdown)}</pre>"
        f"<script id=\"packet-data\" type=\"application/json\">{safe_packet}</script>"
        "</body></html>\n"
    )


def _evaluate_grounding_details(
    record: dict[str, Any],
    validator: RecordValidator,
    report: dict[str, Any],
) -> tuple[list[dict[str, str]], bool]:
    """Return `(verified_quotes, grounder_succeeded)` for a validated record."""
    findings_raw = report.get("findings") or []
    structural_error = any(f["rule_id"] in {"SCHEMA", "RECORD_INTEGRITY"} for f in findings_raw)
    if structural_error:
        return [], False

    finding_objs = [
        Finding(
            rule_id=f["rule_id"],
            severity=f["severity"],
            message=f["message"],
            field_path=f["field_path"],
            blocking_uses=list(f.get("blocking_uses") or []),
        )
        for f in findings_raw
    ]

    quote_ids: set[str] = set()
    any_positive_grounder = False
    for grounder in validator.grounders:
        if getattr(grounder, "is_precedent_only", False):
            continue

        if getattr(grounder, "name", "") == "evidence-library" and hasattr(grounder, "last_checks"):
            lib_verified = {c["evidence_item_id"] for c in grounder.last_checks if c.get("verified")}
            quote_ids.update(lib_verified)
            if lib_verified:
                any_positive_grounder = True
            continue

        quote_fn = getattr(grounder, "check_with_verified_quotes", None)
        if quote_fn is not None:
            g_findings, quoted = quote_fn(record)
            usable = _usable_quotes(record, set(quoted), finding_objs)
            quote_ids.update(usable)
            if usable and not any(f.severity in {"error", "review"} for f in g_findings):
                any_positive_grounder = True
            continue

        items_fn = getattr(grounder, "verified_items", None)
        if items_fn is not None:
            v_items = set(items_fn(record))
            if v_items:
                any_positive_grounder = True
            continue

        store = getattr(grounder, "store", None)
        if store is not None and hasattr(store, "verified"):
            sources = record.get("source_artifacts") or []
            if sources and all(store.verified(s["sha256"]) for s in sources if isinstance(s, dict) and s.get("sha256")):
                any_positive_grounder = True
            continue

        # Identifier / crosscheck / custom grounder: positive check when it ran with zero blocking findings.
        g_check = grounder.check(record)
        if not g_check:
            any_positive_grounder = True

    usable_quote_ids = _usable_quotes(record, quote_ids, finding_objs)
    verified_quotes: list[dict[str, str]] = []
    for item in record.get("evidence_items") or []:
        if isinstance(item, dict) and item.get("id") in usable_quote_ids:
            verified_quotes.append({
                "evidence_item_id": str(item["id"]),
                "locator": str(item.get("locator") or ""),
                "extracted_text": str(item.get("extracted_text") or ""),
            })
    if verified_quotes:
        any_positive_grounder = True

    return verified_quotes, any_positive_grounder


def _extract_provenance(
    record: dict[str, Any],
    validator: RecordValidator,
    report: dict[str, Any],
    verified_quotes: list[dict[str, str]],
) -> dict[str, Any]:
    evidport_citations = sorted({
        str(item["locator"]).strip()
        for item in (record.get("evidence_items") or [])
        if isinstance(item, dict)
        and nonblank(item.get("locator"))
        and EVIDPORT_CITATION_RE.match(str(item["locator"]).strip())
    })
    publication_uris = sorted({
        pub_id
        for src in (record.get("source_artifacts") or [])
        if isinstance(src, dict) and nonblank(src.get("uri"))
        if (pub_id := publication_identifier(str(src["uri"]).strip())) is not None
    })
    source_hashes = sorted({
        str(src["sha256"]).lower()
        for src in (record.get("source_artifacts") or [])
        if isinstance(src, dict) and nonblank(src.get("sha256"))
    })
    sem_status = (
        str(report["semantic_support"]["status"])
        if isinstance(report.get("semantic_support"), dict)
        else "not_enabled"
    )
    return {
        "evidport_citations": evidport_citations,
        "publication_uris": publication_uris,
        "verified_quotes": verified_quotes,
        "source_hashes": source_hashes,
        "grounders": [g.name for g in validator.grounders],
        "semantic_support_status": sem_status,
    }


def _relevant_findings_for_use(report: dict[str, Any], use: str | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for finding in report.get("findings") or []:
        if (
            use is None
            or finding["rule_id"] in {"SCHEMA", "RECORD_INTEGRITY"}
            or use in (finding.get("blocking_uses") or [])
        ):
            out.append(finding)
    return out


def _findings_summary_text(findings: Sequence[dict[str, Any]]) -> str:
    if not findings:
        return ""
    return "; ".join(f"{f['rule_id']} ({f['severity']}): {f['message']}" for f in findings)


def _statement_summary(record: dict[str, Any]) -> dict[str, Any]:
    stmt = record.get("statement")
    if not isinstance(stmt, dict):
        return {}
    return {
        "subject": dict(stmt["subject"]) if isinstance(stmt.get("subject"), dict) else {},
        "predicate": stmt.get("predicate", ""),
        "object": dict(stmt["object"]) if isinstance(stmt.get("object"), dict) else {},
        "scope": list(stmt.get("scope") or []) if isinstance(stmt.get("scope"), list) else [],
    }


def _collect_revocation_signals(
    record: dict[str, Any],
    report: dict[str, Any],
) -> tuple[dict[str, str], dict[str, str], dict[tuple[str, str], str]]:
    """Extract retracted URIs, drifted source hashes, and revoked `(record_id, use)` reasons from a validation run."""
    retracted_uris: dict[str, str] = {}
    drifted_hashes: dict[str, str] = {}
    revoked_units: dict[tuple[str, str], str] = {}

    raw_sources = record.get("source_artifacts")
    raw_items = record.get("evidence_items")
    sources: list[Any] = raw_sources if isinstance(raw_sources, list) else []
    items: list[Any] = raw_items if isinstance(raw_items, list) else []
    source_by_id = {s.get("id"): s for s in sources if isinstance(s, dict) and s.get("id")}
    rec_id = str(record.get("record_id") or "").strip()

    for finding in report.get("findings") or []:
        rule = finding["rule_id"]
        if rule not in {"BEV002", "BEV014", "BEV019"}:
            continue
        reason = f"{rule}: {finding['message']}"
        field_path = str(finding.get("field_path") or "")

        target_sources: list[dict[str, Any]] = []
        src_match = re.match(r"^\$\.source_artifacts\[(\d+)\]", field_path)
        ev_match = re.match(r"^\$\.evidence_items\[(\d+)\]", field_path)
        if src_match:
            idx = int(src_match.group(1))
            if 0 <= idx < len(sources) and isinstance(sources[idx], dict):
                target_sources.append(sources[idx])
        elif ev_match:
            idx = int(ev_match.group(1))
            if 0 <= idx < len(items) and isinstance(items[idx], dict):
                src = source_by_id.get(items[idx].get("source_artifact_id"))
                if isinstance(src, dict):
                    target_sources.append(src)
        if not target_sources:
            target_sources = [s for s in sources if isinstance(s, dict)]

        for src in target_sources:
            if rule == "BEV019" and nonblank(src.get("uri")):
                pub = publication_identifier(str(src["uri"]).strip()) or str(src["uri"]).strip()
                retracted_uris.setdefault(pub, reason)
            if rule in {"BEV002", "BEV014"} and nonblank(src.get("sha256")):
                drifted_hashes.setdefault(str(src["sha256"]).lower(), reason)

        if rec_id:
            for use in finding.get("blocking_uses") or []:
                revoked_units.setdefault((rec_id, str(use)), reason)

    return retracted_uris, drifted_hashes, revoked_units


def _write_ledger_outputs(
    output_dir: Path,
    ledger_entries: list[dict[str, Any]],
    queue_entries: list[dict[str, Any]],
    *,
    validator: RecordValidator,
    require_grounding: bool,
    updated_at: str,
) -> dict[str, Any]:
    ledger_path = output_dir / "reference_standard.jsonl"
    queue_path = output_dir / "review_queue.jsonl"
    manifest_path = output_dir / "ledger_manifest.json"

    _write_jsonl_atomic(ledger_path, ledger_entries)
    _write_jsonl_atomic(queue_path, queue_entries)

    active_count = sum(1 for e in ledger_entries if e["status"] == "active")
    revoked_count = sum(1 for e in ledger_entries if e["status"] == "revoked")

    uses_seen = sorted(
        set(validator._profile["uses"].keys())
        | {str(e["requested_use"]) for e in ledger_entries if e.get("requested_use")}
        | {str(q["requested_use"]) for q in queue_entries if q.get("requested_use")}
    )
    by_use: dict[str, dict[str, int]] = {}
    for use in uses_seen:
        by_use[use] = {
            "active": sum(1 for e in ledger_entries if e["requested_use"] == use and e["status"] == "active"),
            "revoked": sum(1 for e in ledger_entries if e["requested_use"] == use and e["status"] == "revoked"),
            "review_queue": sum(1 for q in queue_entries if q.get("requested_use") == use),
        }

    manifest_body = {
        "contract_version": 1,
        "validator_version": __version__,
        "profile_id": validator._profile["id"],
        "profile_version": validator._profile["version"],
        "profile_sha256": validator.profile_sha256,
        "schema_version": validator.schema_version,
        "schema_sha256": validator.schema_sha256,
        "grounders": [g.name for g in validator.grounders],
        "require_grounding": require_grounding,
        "updated_at": updated_at,
        "counts": {
            "active": active_count,
            "revoked": revoked_count,
            "review_queue": len(queue_entries),
            "by_tier": {
                "source_verified": {"active": active_count, "revoked": revoked_count},
                "human_gold": {"active": 0, "revoked": 0},
            },
            "by_use": by_use,
        },
        "files": {
            "reference_standard.jsonl": review_module.sha256_file(ledger_path),
            "review_queue.jsonl": review_module.sha256_file(queue_path),
        },
    }
    seal = hashlib.sha256(
        json.dumps(manifest_body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    manifest = {**manifest_body, "manifest_sha256": seal}
    _write_json_atomic(manifest_path, manifest)
    return manifest


def _run_ledger_pass(
    records: list[dict[str, Any]],
    *,
    existing_ledger: list[dict[str, Any]],
    existing_queue: list[dict[str, Any]],
    output_dir: Path,
    validator: RecordValidator,
    require_grounding: bool,
    group_key: str | None,
    recorded_at: str,
) -> dict[str, Any]:
    ledger_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for entry in existing_ledger:
        if entry.get("tier") != "source_verified":
            raise ValueError(
                f"Ledger entry {entry.get('entry_id')!r} has tier={entry.get('tier')!r}; "
                "reference_standard.jsonl only stores tier='source_verified'"
            )
        key = (str(entry["record_sha256"]), str(entry["profile_sha256"]), str(entry["requested_use"]))
        ledger_by_key[key] = dict(entry)

    queue_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for q_entry in existing_queue:
        q_key = (
            str(q_entry["record_sha256"]),
            str(q_entry["profile_sha256"]),
            str(q_entry.get("requested_use") or "<invalid>"),
        )
        queue_by_key[q_key] = dict(q_entry)

    # 1. Sweep existing active entries against the current validator and grounders.
    for key, entry in list(ledger_by_key.items()):
        if entry.get("status") != "active" or entry.get("profile_sha256") != validator.profile_sha256:
            continue
        stored_record = entry.get("record")
        if not isinstance(stored_record, dict):
            continue
        sweep_report = validator.validate(stored_record)
        use = str(entry["requested_use"])
        rel_findings = _relevant_findings_for_use(sweep_report, use)
        revocation_findings = [f for f in rel_findings if f["rule_id"] in REVOCATION_RULE_IDS]
        if revocation_findings:
            codes = sorted({f["rule_id"] for f in revocation_findings})
            reason = _findings_summary_text(revocation_findings)
            entry["status"] = "revoked"
            entry["revoked_at"] = recorded_at
            entry["revocation_codes"] = codes
            entry["revocation_reason"] = reason
            queue_by_key[key] = {
                "case_id": entry["case_id"],
                "record_id": entry["record_id"],
                "record_sha256": entry["record_sha256"],
                "profile_id": entry["profile_id"],
                "profile_sha256": entry["profile_sha256"],
                "requested_use": use,
                "group_id": entry["group_id"],
                "admission_status": "rejected" if any(f["severity"] == "error" for f in rel_findings) else "review_required",
                "reason_codes": sorted({f["rule_id"] for f in rel_findings}),
                "findings_summary": _findings_summary_text(rel_findings),
                "findings": rel_findings,
                "queued_at": recorded_at,
            }

    # 2. Evaluate incoming candidate records and collect cross-record revocation signals (BEV002/014/019).
    incoming_retracted_uris: dict[str, str] = {}
    incoming_drifted_hashes: dict[str, str] = {}
    incoming_revoked_units: dict[tuple[str, str], str] = {}

    for record in records:
        rec_sha = canonical_record_sha256(record)
        case_id = _case_id_for_record(record, rec_sha)
        group_id = derive_group_id(record, group_key=group_key)
        report = validator.validate(record)
        verified_quotes, grounder_ok = _evaluate_grounding_details(record, validator, report)
        provenance = _extract_provenance(record, validator, report, verified_quotes)

        ret_u, drift_h, rev_units = _collect_revocation_signals(record, report)
        for k_u, v_u in ret_u.items():
            incoming_retracted_uris.setdefault(k_u, v_u)
        for k_h, v_h in drift_h.items():
            incoming_drifted_hashes.setdefault(k_h, v_h)
        for k_ru, v_ru in rev_units.items():
            incoming_revoked_units.setdefault(k_ru, v_ru)

        decisions = report.get("use_decisions") or []
        if not decisions:
            rel = _relevant_findings_for_use(report, None)
            q_key = (rec_sha, validator.profile_sha256, "<invalid>")
            queue_by_key[q_key] = {
                "case_id": case_id,
                "record_id": str(record.get("record_id") or case_id),
                "record_sha256": rec_sha,
                "profile_id": validator._profile["id"],
                "profile_sha256": validator.profile_sha256,
                "requested_use": None,
                "group_id": group_id,
                "admission_status": "rejected",
                "reason_codes": sorted({f["rule_id"] for f in rel}) or ["SCHEMA"],
                "findings_summary": _findings_summary_text(rel) or "Record has no valid requested_uses.",
                "findings": rel,
                "queued_at": recorded_at,
            }
            continue

        for dec in decisions:
            use = str(dec["use"])
            unit_key = (rec_sha, validator.profile_sha256, use)
            rel_findings = _relevant_findings_for_use(report, use)
            blocking = [f for f in rel_findings if f["severity"] in {"error", "review"}]
            admitted = dec["admission_status"] == "admitted" and not blocking
            grounded = (not require_grounding) or (bool(validator.grounders) and grounder_ok)

            if admitted and grounded:
                queue_by_key.pop(unit_key, None)
                if unit_key not in ledger_by_key:
                    ledger_by_key[unit_key] = {
                        "entry_id": f"sv:{rec_sha[:12]}:{validator.profile_sha256[:12]}:{use}",
                        "tier": "source_verified",
                        "status": "active",
                        "case_id": case_id,
                        "record_id": str(record.get("record_id") or case_id),
                        "record_sha256": rec_sha,
                        "profile_id": validator._profile["id"],
                        "profile_version": validator._profile["version"],
                        "profile_sha256": validator.profile_sha256,
                        "requested_use": use,
                        "group_id": group_id,
                        "statement": _statement_summary(record),
                        **provenance,
                        "recorded_at": recorded_at,
                        "record": record,
                    }
            else:
                reason_codes = list(dec["reason_codes"])
                summary_text = _findings_summary_text(rel_findings)
                status_out = str(dec["admission_status"])
                if admitted and not grounded:
                    status_out = "review_required"
                    if "UNGROUNDED" not in reason_codes:
                        reason_codes = sorted({*reason_codes, "UNGROUNDED"})
                    ungrounded_msg = (
                        "UNGROUNDED (review): Source grounding is required for auto-promotion, "
                        "but no configured grounder verified this record."
                    )
                    summary_text = f"{summary_text}; {ungrounded_msg}" if summary_text else ungrounded_msg

                queue_by_key[unit_key] = {
                    "case_id": case_id,
                    "record_id": str(record.get("record_id") or case_id),
                    "record_sha256": rec_sha,
                    "profile_id": validator._profile["id"],
                    "profile_sha256": validator.profile_sha256,
                    "requested_use": use,
                    "group_id": group_id,
                    "admission_status": status_out,
                    "reason_codes": reason_codes,
                    "findings_summary": summary_text,
                    "findings": rel_findings,
                    "queued_at": recorded_at,
                }

    # 3. Apply incoming cross-record revocation signals (e.g. BEV002 observed_sha256 drift or BEV019 retraction)
    #    to any active ledger entries citing the affected source or record_id.
    if incoming_retracted_uris or incoming_drifted_hashes or incoming_revoked_units:
        for key, entry in ledger_by_key.items():
            if entry.get("status") != "active" or entry.get("profile_sha256") != validator.profile_sha256:
                continue
            reasons: list[str] = []
            codes_found: set[str] = set()
            for uri in entry.get("publication_uris") or []:
                if uri in incoming_retracted_uris:
                    reasons.append(incoming_retracted_uris[uri])
                    codes_found.add(incoming_retracted_uris[uri].split(":", 1)[0])
            for sha in entry.get("source_hashes") or []:
                if sha in incoming_drifted_hashes:
                    reasons.append(incoming_drifted_hashes[sha])
                    codes_found.add(incoming_drifted_hashes[sha].split(":", 1)[0])
            rec_use = (str(entry.get("record_id") or ""), str(entry["requested_use"]))
            if rec_use in incoming_revoked_units:
                r_msg = incoming_revoked_units[rec_use]
                if r_msg not in reasons:
                    reasons.append(r_msg)
                codes_found.add(r_msg.split(":", 1)[0])
            if reasons:
                entry["status"] = "revoked"
                entry["revoked_at"] = recorded_at
                entry["revocation_codes"] = sorted(codes_found)
                entry["revocation_reason"] = "; ".join(reasons)
                queue_by_key.setdefault(key, {
                    "case_id": entry["case_id"],
                    "record_id": entry["record_id"],
                    "record_sha256": entry["record_sha256"],
                    "profile_id": entry["profile_id"],
                    "profile_sha256": entry["profile_sha256"],
                    "requested_use": entry["requested_use"],
                    "group_id": entry["group_id"],
                    "admission_status": "rejected",
                    "reason_codes": sorted(codes_found),
                    "findings_summary": "; ".join(reasons),
                    "findings": [],
                    "queued_at": recorded_at,
                })

    sorted_ledger = sorted(
        ledger_by_key.values(),
        key=lambda e: (str(e["case_id"]), str(e["requested_use"]), str(e["record_sha256"])),
    )
    sorted_queue = sorted(
        queue_by_key.values(),
        key=lambda q: (str(q["case_id"]), str(q.get("requested_use") or ""), str(q["record_sha256"])),
    )
    return _write_ledger_outputs(
        output_dir,
        sorted_ledger,
        sorted_queue,
        validator=validator,
        require_grounding=require_grounding,
        updated_at=recorded_at,
    )


def _requires_source_grounding(validator: RecordValidator, require_grounding: bool | None) -> bool:
    if require_grounding is not None:
        return bool(require_grounding)
    return any(not getattr(g, "is_precedent_only", False) for g in validator.grounders)


def _record_quote_fingerprints(record: dict[str, Any]) -> list[dict[str, str]]:
    sources = record.get("source_artifacts")
    items = record.get("evidence_items")
    src_by_id: dict[str, dict[str, Any]] = {}
    if isinstance(sources, list):
        for s in sources:
            if isinstance(s, dict) and nonblank(s.get("id")):
                src_by_id[str(s["id"])] = s
    out: list[dict[str, str]] = []
    if isinstance(items, list):
        for ev in items:
            if not isinstance(ev, dict):
                continue
            src = src_by_id.get(str(ev.get("source_artifact_id") or ""), {})
            raw_uri = str(src.get("uri") or "").strip()
            pub_uri = (publication_identifier(raw_uri) or raw_uri) if raw_uri else ""
            sha = str(src.get("sha256") or "").strip().lower()
            loc = str(ev.get("locator") or "").strip()
            txt = str(ev.get("extracted_text") or "")
            if txt.strip() or loc:
                out.append({
                    "source_uri": pub_uri,
                    "source_sha256": sha,
                    "locator": loc,
                    "extracted_text": txt,
                })
    return out


def _record_source_metadata(record: dict[str, Any]) -> dict[str, Any]:
    evidport_citations = sorted({
        str(item["locator"]).strip()
        for item in (record.get("evidence_items") or [])
        if isinstance(item, dict)
        and nonblank(item.get("locator"))
        and EVIDPORT_CITATION_RE.match(str(item["locator"]).strip())
    })
    publication_uris = sorted({
        publication_identifier(str(src["uri"]).strip()) or str(src["uri"]).strip()
        for src in (record.get("source_artifacts") or [])
        if isinstance(src, dict) and nonblank(src.get("uri"))
    })
    source_hashes = sorted({
        str(src["sha256"]).strip().lower()
        for src in (record.get("source_artifacts") or [])
        if isinstance(src, dict) and nonblank(src.get("sha256"))
    })
    return {
        "statement": _statement_summary(record),
        "publication_uris": publication_uris,
        "source_hashes": source_hashes,
        "evidport_citations": evidport_citations,
        "evidence_quotes": _record_quote_fingerprints(record),
    }


def build_reference_standard(
    records_or_path: Path | str | Sequence[dict[str, Any]],
    *,
    output_dir: Path | str,
    profile: str | Path = "general",
    schema_path: Path | None = None,
    grounders: Sequence[Any] = (),
    semantic_support: bool | SemanticSupportChecker = False,
    require_grounding: bool | None = None,
    group_key: str | None = None,
    recorded_at: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Build a fresh Tier-2 `source_verified` ledger and `review_queue.jsonl` in `output_dir`."""
    out = Path(output_dir)
    if (out / "reference_standard.jsonl").exists() and not overwrite:
        raise ValueError(
            f"{out / 'reference_standard.jsonl'} already exists; use promote_reference_standard "
            "for incremental updates or pass overwrite=True"
        )
    records = load_candidate_records(records_or_path)
    if not records:
        raise ValueError("No candidate records supplied")
    validator = RecordValidator(
        profile=profile, schema_path=schema_path, grounders=grounders, semantic_support=semantic_support
    )
    need_grounding = _requires_source_grounding(validator, require_grounding)
    return _run_ledger_pass(
        records,
        existing_ledger=[],
        existing_queue=[],
        output_dir=out,
        validator=validator,
        require_grounding=need_grounding,
        group_key=group_key,
        recorded_at=_now_iso(recorded_at),
    )


def promote_reference_standard(
    records_or_path: Path | str | Sequence[dict[str, Any]] | None = None,
    *,
    output_dir: Path | str,
    profile: str | Path = "general",
    schema_path: Path | None = None,
    grounders: Sequence[Any] = (),
    semantic_support: bool | SemanticSupportChecker = False,
    require_grounding: bool | None = None,
    group_key: str | None = None,
    recorded_at: str | None = None,
) -> dict[str, Any]:
    """Idempotently promote new `source_verified` entries and sweep existing entries for revocations."""
    out = Path(output_dir)
    ledger_path = out / "reference_standard.jsonl"
    queue_path = out / "review_queue.jsonl"
    existing_ledger = _read_jsonl(ledger_path) if ledger_path.exists() else []
    existing_queue = _read_jsonl(queue_path) if queue_path.exists() else []
    records = load_candidate_records(records_or_path) if records_or_path is not None else []
    if not records and not existing_ledger:
        raise ValueError("Nothing to promote or sweep: supply candidate records or an existing ledger")
    validator = RecordValidator(
        profile=profile, schema_path=schema_path, grounders=grounders, semantic_support=semantic_support
    )
    need_grounding = _requires_source_grounding(validator, require_grounding)
    return _run_ledger_pass(
        records,
        existing_ledger=existing_ledger,
        existing_queue=existing_queue,
        output_dir=out,
        validator=validator,
        require_grounding=need_grounding,
        group_key=group_key,
        recorded_at=_now_iso(recorded_at),
    )


def assert_packet_blinded(packet: dict[str, Any]) -> None:
    """Assert that a reviewer packet dictionary leaks zero validator verdicts, rule codes, or internal keys."""
    if not isinstance(packet, dict):
        raise ValueError("Packet must be a dictionary")
    unknown_top = set(packet) - ALLOWED_PACKET_TOP_KEYS
    if unknown_top:
        raise ValueError(f"Unblinded or unknown top-level packet keys: {sorted(unknown_top)}")
    cases = packet.get("cases")
    if not isinstance(cases, list):
        raise ValueError("packet['cases'] must be a list")
    for idx, case in enumerate(cases):
        if not isinstance(case, dict):
            raise ValueError(f"packet['cases'][{idx}] must be a dictionary")
        unknown_case = set(case) - ALLOWED_PACKET_CASE_KEYS
        if unknown_case:
            raise ValueError(f"Unblinded or unknown case keys at index {idx}: {sorted(unknown_case)}")
        if case.get("split") not in {"calibration", "test"}:
            raise ValueError(f"Invalid blinded packet split {case.get('split')!r}; expected 'calibration' or 'test'")

    stack: list[tuple[Any, str]] = [(packet, "$")]
    while stack:
        node, path = stack.pop()
        if isinstance(node, dict):
            leaked = set(node) & FORBIDDEN_PACKET_KEYS
            if leaked:
                raise ValueError(f"Blinding violation at {path}: forbidden key(s) {sorted(leaked)}")
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    stack.append((v, f"{path}.{k}"))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                if isinstance(v, (dict, list)):
                    stack.append((v, f"{path}[{i}]"))


def _blind_case_dict(record: dict[str, Any], *, case_code: str, split: str, record_sha256: str) -> dict[str, Any]:
    stmt = record["statement"]
    subject = stmt["subject"]
    obj = stmt["object"]

    item_direction: dict[str, str] = {}
    for line in stmt.get("evidence_lines") or []:
        if isinstance(line, dict):
            direction = str(line.get("direction") or "supports")
            for item_id in line.get("evidence_item_ids") or []:
                item_direction.setdefault(str(item_id), direction)

    src_id_map: dict[str, str] = {}
    sources: list[dict[str, str]] = []
    for s_idx, src in enumerate(record["source_artifacts"], start=1):
        blind_src_id = f"{case_code}:src-{s_idx}"
        src_id_map[str(src["id"])] = blind_src_id
        sources.append({
            "id": blind_src_id,
            "title": str(src["title"]),
            "source_type": str(src["source_type"]),
            "uri": str(src.get("uri") or ""),
            "version": str(src["version"]),
            "sha256": str(src["sha256"]),
        })

    evidence: list[dict[str, Any]] = []
    for e_idx, ev in enumerate(record["evidence_items"], start=1):
        blind_ev_id = f"{case_code}:ev-{e_idx}"
        orig_src_id = str(ev["source_artifact_id"])
        evidence.append({
            "id": blind_ev_id,
            "source_artifact_id": src_id_map.get(orig_src_id, f"{case_code}:src-1"),
            "locator": str(ev["locator"]),
            "extracted_text": str(ev.get("extracted_text") or ""),
            "evidence_type": str(ev["evidence_type"]),
            "direction": item_direction.get(str(ev["id"]), "supports"),
            "scope": [str(s) for s in ev["scope"]],
        })
    return {
        "case_code": case_code,
        "split": "calibration" if split == "development" else "test",
        "record_sha256": record_sha256,
        "requested_uses": [str(u) for u in record["requested_uses"]],
        "statement": {
            "subject": {
                "id": str(subject["id"]),
                "label": str(subject["label"]),
                "entity_type": str(subject["entity_type"]),
            },
            "predicate": str(stmt["predicate"]),
            "object": {
                "id": str(obj["id"]),
                "label": str(obj["label"]),
                "entity_type": str(obj["entity_type"]),
            },
            "scope": [str(s) for s in stmt["scope"]],
        },
        "sources": sources,
        "evidence": evidence,
    }


def _select_groups_for_packet(
    quarantined_groups: list[tuple[str, list[dict[str, Any]]]],
    verified_groups: list[tuple[str, list[dict[str, Any]]]],
    *,
    review_size: int,
    control_ratio: float,
    calibration_size: int,
    rng: random.Random,
) -> list[tuple[str, str, list[dict[str, Any]]]]:
    """Sample groups stratified by `(quarantined, source_verified)` and assign whole groups to splits."""
    q_pool = list(quarantined_groups)
    v_pool = list(verified_groups)
    rng.shuffle(q_pool)
    rng.shuffle(v_pool)

    total_available = sum(len(items) for _, items in q_pool) + sum(len(items) for _, items in v_pool)
    target_total = min(review_size, total_available)
    target_controls = round(target_total * control_ratio)
    if control_ratio > 0 and v_pool and q_pool and target_total >= 2 and target_controls == 0:
        target_controls = 1
    target_quarantined = max(0, target_total - target_controls)

    chosen: list[tuple[str, list[dict[str, Any]]]] = []
    chosen_ids: set[str] = set()
    picked_cases = 0

    def take_from(pool: list[tuple[str, list[dict[str, Any]]]], quota: int) -> None:
        nonlocal picked_cases
        added = 0
        for gid, items in pool:
            if gid in chosen_ids or added >= quota or picked_cases >= target_total:
                continue
            room = min(quota - added, target_total - picked_cases)
            sliced = items[:room]
            if sliced:
                chosen.append((gid, sliced))
                chosen_ids.add(gid)
                added += len(sliced)
                picked_cases += len(sliced)

    take_from(q_pool, target_quarantined)
    take_from(v_pool, target_controls)
    if picked_cases < target_total:
        take_from(q_pool, target_total - picked_cases)
    if picked_cases < target_total:
        take_from(v_pool, target_total - picked_cases)

    if calibration_size <= 0:
        return [(gid, "test", items) for gid, items in chosen]
    if calibration_size >= picked_cases:
        return [(gid, "development", items) for gid, items in chosen]
    if len(chosen) == 1:
        raise ValueError(
            "All sampled records belong to a single group_id; cannot split across calibration "
            "and test without group leakage (pass calibration_size=0 or supply multiple groups)"
        )

    order = list(range(len(chosen)))
    rng.shuffle(order)
    dev_indices: set[int] = set()
    dev_cases = 0
    for idx in order:
        group_len = len(chosen[idx][1])
        # Keep at least one group in test whenever calibration_size < picked_cases.
        if len(dev_indices) + 1 >= len(chosen):
            continue
        if dev_cases + group_len <= calibration_size:
            dev_indices.add(idx)
            dev_cases += group_len

    if not dev_indices:
        smallest_idx = min(order, key=lambda i: (len(chosen[i][1]), i))
        dev_indices.add(smallest_idx)

    return [
        (gid, "development" if i in dev_indices else "test", items)
        for i, (gid, items) in enumerate(chosen)
    ]


def init_gold_packet(
    records_or_path: Path | str | Sequence[dict[str, Any]],
    *,
    output_dir: Path | str,
    profile: str | Path = "general",
    schema_path: Path | None = None,
    grounders: Sequence[Any] = (),
    semantic_support: bool | SemanticSupportChecker = False,
    require_grounding: bool | None = None,
    project_name: str = "",
    seed: int = 20261001,
    review_size: int = 50,
    control_ratio: float = 0.25,
    calibration_size: int = 10,
    group_key: str | None = None,
    method_name: str = "validator",
    overwrite: bool = False,
) -> dict[str, Any]:
    """Generate a blinded, group-leakage-free gold-standard review kit and private maintainer files."""
    if review_size <= 0:
        raise ValueError("review_size must be positive")
    if not math.isfinite(control_ratio) or not 0.0 <= control_ratio <= 1.0:
        raise ValueError("control_ratio must be between 0.0 and 1.0")
    if calibration_size < 0:
        raise ValueError("calibration_size must be non-negative")
    if not nonblank(method_name):
        raise ValueError("method_name must be a nonblank string")

    out = Path(output_dir)
    reviewer_dir = out / "reviewer_packet"
    maintainer_dir = out / "maintainer"
    if (reviewer_dir.exists() or maintainer_dir.exists()) and not overwrite:
        raise ValueError(f"{out} already holds a gold-standard packet; refusing to overwrite")

    raw_records = load_candidate_records(records_or_path)
    if not raw_records:
        raise ValueError("No candidate records supplied")

    validator = RecordValidator(
        profile=profile, schema_path=schema_path, grounders=grounders, semantic_support=semantic_support
    )
    need_grounding = _requires_source_grounding(validator, require_grounding)
    profile_dict = load_profile(profile_path(profile).read_bytes())

    by_sha: dict[str, dict[str, Any]] = {}
    seen_case_ids: dict[str, str] = {}
    evaluated: list[dict[str, Any]] = []

    for record in raw_records:
        rec_sha = canonical_record_sha256(record)
        if rec_sha in by_sha:
            continue
        by_sha[rec_sha] = record
        case_id = _case_id_for_record(record, rec_sha)
        if case_id in seen_case_ids and seen_case_ids[case_id] != rec_sha:
            raise ValueError(f"Conflicting candidate records share record_id {case_id!r}")
        seen_case_ids[case_id] = rec_sha

        report = validator.validate(record)
        structural_bad = any(f["rule_id"] in {"SCHEMA", "RECORD_INTEGRITY"} for f in report["findings"])
        if structural_bad:
            msgs = _findings_summary_text(report["findings"])
            raise ValueError(f"Candidate record {case_id!r} failed structural validation: {msgs}")

        _, grounder_ok = _evaluate_grounding_details(record, validator, report)
        grounded = (not need_grounding) or (bool(validator.grounders) and grounder_ok)

        decisions = {str(d["use"]): str(d["admission_status"]) for d in report["use_decisions"]}
        reasons = {str(d["use"]): list(d["reason_codes"]) for d in report["use_decisions"]}
        all_admitted = bool(decisions) and all(v == "admitted" for v in decisions.values()) and grounded
        stratum = "source_verified" if all_admitted else "quarantined"
        group_id = derive_group_id(record, group_key=group_key)

        evaluated.append({
            "record": record,
            "record_sha256": rec_sha,
            "case_id": case_id,
            "group_id": group_id,
            "stratum": stratum,
            "decisions": decisions,
            "reasons": reasons,
        })

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in sorted(evaluated, key=lambda e: (e["group_id"], e["record_sha256"], e["case_id"])):
        grouped[item["group_id"]].append(item)

    quarantined_groups: list[tuple[str, list[dict[str, Any]]]] = []
    verified_groups: list[tuple[str, list[dict[str, Any]]]] = []
    for gid, items in sorted(grouped.items()):
        if any(it["stratum"] == "quarantined" for it in items):
            quarantined_groups.append((gid, items))
        else:
            verified_groups.append((gid, items))

    rng = random.Random(seed)
    assigned_groups = _select_groups_for_packet(
        quarantined_groups,
        verified_groups,
        review_size=review_size,
        control_ratio=control_ratio,
        calibration_size=calibration_size,
        rng=rng,
    )

    selected_items: list[dict[str, Any]] = []
    for gid, split_name, items in assigned_groups:
        for it in items:
            selected_items.append({**it, "group_id": gid, "split": split_name})

    dev_groups = {it["group_id"] for it in selected_items if it["split"] == "development"}
    test_groups = {it["group_id"] for it in selected_items if it["split"] == "test"}
    if dev_groups & test_groups:
        raise RuntimeError(f"Group leakage detected across splits: {sorted(dev_groups & test_groups)}")

    rng.shuffle(selected_items)
    pad = max(3, len(str(len(selected_items))))
    effective_project = project_name.strip() or str(profile_dict["id"])

    packet_cases: list[dict[str, Any]] = []
    key_cases: dict[str, dict[str, Any]] = {}
    prediction_rows: list[dict[str, str]] = []
    blank_rows: list[dict[str, str]] = []
    all_uses_ordered: list[str] = []
    source_snapshots: dict[str, dict[str, str]] = {}

    for index, entry in enumerate(selected_items, start=1):
        code = f"CASE-{index:0{pad}d}"
        rec = entry["record"]
        for u in rec["requested_uses"]:
            if u not in all_uses_ordered:
                all_uses_ordered.append(str(u))
        for src in rec["source_artifacts"]:
            source_snapshots.setdefault(
                str(src["sha256"]),
                {
                    "title": str(src["title"]),
                    "source_type": str(src["source_type"]),
                    "version": str(src["version"]),
                    "sha256": str(src["sha256"]),
                },
            )

        blind_case = _blind_case_dict(
            rec, case_code=code, split=entry["split"], record_sha256=entry["record_sha256"]
        )
        packet_cases.append(blind_case)

        key_cases[code] = {
            "case_code": code,
            "case_id": entry["case_id"],
            "record_sha256": entry["record_sha256"],
            "group_id": entry["group_id"],
            "stratum": entry["stratum"],
            "split": entry["split"],
            "packet_split": blind_case["split"],
            "requested_uses": [str(u) for u in rec["requested_uses"]],
            "validator_decisions": entry["decisions"],
            "reason_codes": entry["reasons"],
            **_record_source_metadata(rec),
        }

        for use in rec["requested_uses"]:
            use_str = str(use)
            blank_rows.append({
                "case_code": code,
                "requested_use": use_str,
                "mapping_label": "",
                "mapping_rationale": "",
                "admission_label": "",
                "admission_rationale": "",
                "evidence_refs_json": "[]",
                "minutes_spent": "",
                "reviewer_id": "",
                "reviewer_qualification": "",
                "annotated_at": "",
            })
            prediction_rows.append({
                "case_id": entry["case_id"],
                "requested_use": use_str,
                "record_sha256": entry["record_sha256"],
                "profile_sha256": validator.profile_sha256,
                "method": method_name.strip(),
                "predicted_status": entry["decisions"][use_str],
                "subset": entry["stratum"],
            })

    packet: dict[str, Any] = {
        "contract_version": 1,
        "project_name": effective_project,
        "profile_id": str(profile_dict["id"]),
        "profile_version": str(profile_dict["version"]),
        "profile_sha256": validator.profile_sha256,
        "requested_uses": all_uses_ordered,
        "cases": packet_cases,
    }
    assert_packet_blinded(packet)

    render_rubric_fn, render_app_fn = _renderer_hooks()
    rubric_md = render_rubric_fn(profile_dict, project_name=effective_project)
    app_html = render_app_fn(packet, profile=profile_dict, rubric_markdown=rubric_md)

    counts = {
        "cases": len(packet_cases),
        "case_use_units": len(blank_rows),
        "quarantined": sum(1 for c in key_cases.values() if c["stratum"] == "quarantined"),
        "source_verified": sum(1 for c in key_cases.values() if c["stratum"] == "source_verified"),
        "development": sum(1 for c in key_cases.values() if c["split"] == "development"),
        "test": sum(1 for c in key_cases.values() if c["split"] == "test"),
        "groups": len({c["group_id"] for c in key_cases.values()}),
    }
    key_payload: dict[str, Any] = {
        "contract_version": 1,
        "keep_private": "Maintainer unblinding key; never share with reviewers.",
        "project_name": effective_project,
        "profile_id": str(profile_dict["id"]),
        "profile_version": str(profile_dict["version"]),
        "profile_sha256": validator.profile_sha256,
        "seed": seed,
        "review_size": review_size,
        "control_ratio": control_ratio,
        "calibration_size": calibration_size,
        "counts": counts,
        "cases": key_cases,
    }
    draft_manifest: dict[str, Any] = {
        "dataset_id": None,
        "version": None,
        "status": "draft",
        "reference_type": None,
        "project_name": effective_project,
        "protocol_path": "docs/GOLD_STANDARD.md",
        "protocol_version": "reference-kit-1",
        "reviewed_case_use_count": 0,
        "independent_human_reviewer_count": 0,
        "source_snapshots": [source_snapshots[k] for k in sorted(source_snapshots)],
        "profiles": [{
            "id": str(profile_dict["id"]),
            "version": str(profile_dict["version"]),
            "sha256": validator.profile_sha256,
        }],
        "split_groups": sorted({c["group_id"] for c in key_cases.values()}),
        "exclusions": [],
        "files": {},
        "frozen_at": None,
        "gold_standard_metrics_available": False,
    }

    reviewer_dir.mkdir(parents=True, exist_ok=True)
    maintainer_dir.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(reviewer_dir / "packet.json", packet)
    _write_text_atomic(reviewer_dir / "RUBRIC.md", rubric_md)
    _write_text_atomic(reviewer_dir / "review_app.html", app_html)
    review_module.write_csv(reviewer_dir / "blinded_annotations.blank.csv", blank_rows, BLINDED_EXPORT_COLUMNS)
    _write_json_atomic(maintainer_dir / "key.json", key_payload)
    review_module.write_csv(
        maintainer_dir / "predictions.csv",
        prediction_rows,
        review_module.PREDICTION_COLUMNS + ["subset"],
    )
    _write_json_atomic(maintainer_dir / "manifest.draft.json", draft_manifest)

    return {
        "output_dir": str(out),
        "project_name": effective_project,
        "profile_id": str(profile_dict["id"]),
        "profile_sha256": validator.profile_sha256,
        "counts": counts,
    }


def import_blinded_annotations(
    blinded_csv: Path | str,
    *,
    key_path: Path | str | dict[str, Any],
    output_path: Path | str,
    reviewer_id: str | None = None,
    reviewer_qualification: str | None = None,
    annotated_at: str | None = None,
) -> dict[str, Any]:
    """Unblind a reviewer's `blinded_annotations.csv` and atomically append to canonical `annotations.csv`."""
    csv_path = Path(blinded_csv)
    out_path = Path(output_path)
    if out_path.resolve() == csv_path.resolve():
        raise ValueError("Output annotations.csv must not overwrite the blinded input CSV")
    if isinstance(key_path, (str, Path)):
        k_path = Path(key_path)
        if out_path.resolve() == k_path.resolve():
            raise ValueError("Output annotations.csv must not overwrite maintainer/key.json")
        key_data = _parse_json_text(k_path.read_text(encoding="utf-8-sig"), str(k_path))
    else:
        key_data = key_path

    if not isinstance(key_data, dict) or not isinstance(key_data.get("cases"), dict):
        raise ValueError("Invalid maintainer key: expected a mapping containing 'cases'")

    raw_rows = review_module._read_csv(csv_path, BLINDED_ANNOTATION_COLUMNS, BLINDED_OPTIONAL_COLUMNS)
    cases_map: dict[str, dict[str, Any]] = key_data["cases"]
    profile_id = str(key_data["profile_id"])
    profile_sha256 = str(key_data["profile_sha256"])

    errors: list[str] = []
    new_rows: list[dict[str, str]] = []
    skipped_blank = 0
    seen_in_file: set[tuple[str, str, str]] = set()

    for line_no, row in enumerate(raw_rows, start=2):
        where = f"{csv_path}:{line_no}"
        code = (row.get("case_code") or "").strip()
        use = (row.get("requested_use") or "").strip()

        if code not in cases_map:
            errors.append(f"{where}: unknown case_code {code!r}")
            continue
        case_entry = cases_map[code]
        if use not in (case_entry.get("requested_uses") or []):
            errors.append(f"{where}: requested_use {use!r} is not part of {code}")
            continue

        map_label = (row.get("mapping_label") or "").strip()
        map_rat = (row.get("mapping_rationale") or "").strip()
        adm_label = (row.get("admission_label") or "").strip()
        adm_rat = (row.get("admission_rationale") or "").strip()
        ev_refs = (row.get("evidence_refs_json") or "").strip()
        mins_raw = (row.get("minutes_spent") or "").strip()

        has_nonempty_refs = bool(ev_refs and ev_refs != "[]")
        any_answer_field = bool(map_label or adm_label or map_rat or adm_rat or has_nonempty_refs)
        if not any_answer_field:
            skipped_blank += 1
            continue

        if not map_label or not adm_label:
            errors.append(
                f"{where} ({code}, {use}): half-filled row; both mapping_label and admission_label are required"
            )
            continue

        if map_label not in review_module.MAPPING_LABELS:
            errors.append(f"{where}: mapping_label must be one of {review_module.MAPPING_LABELS}, got {map_label!r}")
            continue
        if adm_label not in review_module.ADMISSION_LABELS:
            errors.append(
                f"{where}: admission_label must be one of {review_module.ADMISSION_LABELS}, got {adm_label!r}"
            )
            continue

        eff_reviewer = (reviewer_id if reviewer_id is not None else (row.get("reviewer_id") or "")).strip()
        eff_qual = (
            reviewer_qualification
            if reviewer_qualification is not None
            else (row.get("reviewer_qualification") or "")
        ).strip()
        eff_time = (annotated_at if annotated_at is not None else (row.get("annotated_at") or "")).strip()

        missing_meta = [
            name
            for name, val in [
                ("reviewer_id", eff_reviewer),
                ("reviewer_qualification", eff_qual),
                ("annotated_at", eff_time),
            ]
            if not val
        ]
        if missing_meta:
            errors.append(f"{where}: missing required reviewer metadata {missing_meta}")
            continue

        dup_key = (code, use, eff_reviewer)
        if dup_key in seen_in_file:
            errors.append(f"{where}: duplicate row for ({code!r}, {use!r}, {eff_reviewer!r}) in blinded CSV")
            continue
        seen_in_file.add(dup_key)

        eff_refs = ev_refs or "[]"
        try:
            review_module._iso(eff_time, where)
            review_module._json_list(eff_refs, where)
        except ValueError as exc:
            errors.append(str(exc))
            continue

        if mins_raw:
            try:
                mins_val = float(mins_raw)
                if not math.isfinite(mins_val) or mins_val < 0:
                    raise ValueError
            except ValueError:
                errors.append(f"{where}: minutes_spent must be a finite non-negative number, got {mins_raw!r}")
                continue

        later_seen = (row.get("later_information_seen") or "").strip()
        case_id = str(case_entry["case_id"])
        new_rows.append({
            "annotation_id": f"{eff_reviewer}:{case_id}:{use}",
            "case_id": case_id,
            "record_sha256": str(case_entry["record_sha256"]),
            "profile_id": profile_id,
            "profile_sha256": profile_sha256,
            "requested_use": use,
            "group_id": str(case_entry["group_id"]),
            "split": str(case_entry["split"]),
            "reviewer_id": eff_reviewer,
            "reviewer_qualification": eff_qual,
            "annotated_at": eff_time,
            "mapping_label": map_label,
            "mapping_rationale": map_rat,
            "admission_label": adm_label,
            "admission_rationale": adm_rat,
            "evidence_refs_json": eff_refs,
            "later_information_seen": later_seen,
            "minutes_spent": mins_raw,
        })

    if errors:
        raise ValueError("Invalid blinded annotations:\n" + "\n".join(errors[:20]))
    if not new_rows:
        raise ValueError(f"{csv_path}: no completed annotation rows found")

    existing = review_module.load_annotations(out_path) if out_path.exists() else []
    columns = review_module.ANNOTATION_COLUMNS + review_module.OPTIONAL_ANNOTATION_COLUMNS
    combined = [{c: r.get(c, "") for c in columns} for r in existing] + new_rows

    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=out_path.parent, suffix=".tmp.csv", delete=False
        ) as handle:
            temp_path = Path(handle.name)
        review_module.write_csv(temp_path, combined, columns)
        validated = review_module.load_annotations(temp_path)
        os.replace(temp_path, out_path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    return {
        "imported_rows": len(new_rows),
        "skipped_blank_rows": skipped_blank,
        "total_rows": len(validated),
        "output_path": str(out_path),
    }


def _resolve_ledger_jsonl_path(ledger_path: Path) -> Path:
    if ledger_path.is_dir():
        candidate = ledger_path / "reference_standard.jsonl"
        if not candidate.is_file():
            raise ValueError(f"Directory {ledger_path} does not contain reference_standard.jsonl")
        return candidate
    if not ledger_path.is_file():
        raise ValueError(f"Ledger file does not exist: {ledger_path}")
    return ledger_path


def freeze_reference_standard(
    *,
    output_dir: Path | str,
    dataset_id: str,
    version: str,
    frozen_at: str | None = None,
    ledger_path: Path | str | None = None,
    annotations_path: Path | str | None = None,
    adjudications_path: Path | str | None = None,
    draft_manifest_path: Path | str | None = None,
    key_path: Path | str | None = None,
    min_reviewers: int = 2,
    audit_manifest_path: Path | str | None = None,
    audit_annotations_path: Path | str | None = None,
    audit_adjudications_path: Path | str | None = None,
    audit_min_reviewers: int = 1,
    audit_confidence: float = 0.95,
    extra_files: Sequence[Path | str] = (),
    overwrite: bool = False,
) -> dict[str, Any]:
    """Freeze a unified, SHA-256-sealed two-tier release (`human_gold` + `source_verified`)."""
    if not nonblank(dataset_id) or not nonblank(version):
        raise ValueError("dataset_id and version must be nonblank strings")
    if ledger_path is None and annotations_path is None:
        raise ValueError("Supply at least one of ledger_path (source_verified) or annotations_path (human_gold)")
    if (audit_manifest_path is None) != (audit_annotations_path is None):
        raise ValueError("Supply both audit_manifest_path and audit_annotations_path together")

    effective_frozen_at = _now_iso(frozen_at)
    out = Path(output_dir)
    ref_json_path = out / "reference_standard.json"
    manifest_json_path = out / "manifest.json"
    if (ref_json_path.exists() or manifest_json_path.exists()) and not overwrite:
        raise ValueError(f"{out} already holds a frozen reference standard; refusing to overwrite")

    hashed_inputs: list[Path] = []
    profiles_seen: dict[tuple[str, str], dict[str, str]] = {}

    # 1. Resolve Tier 1: human_gold (strictly from independent human annotations + adjudications).
    human_gold_entries: list[dict[str, Any]] = []
    agreement_report: dict[str, Any] | None = None
    reviewer_ids: set[str] = set()
    resolution_counts: dict[str, int] = {}
    reference_type: str | None = None

    key_by_case_id: dict[str, dict[str, Any]] = {}
    packet_meta_by_sha: dict[str, dict[str, Any]] = {}
    if key_path is not None:
        kp = Path(key_path)
        hashed_inputs.append(kp)
        key_obj = _parse_json_text(kp.read_text(encoding="utf-8-sig"), str(kp))
        for c_info in (key_obj.get("cases") or {}).values():
            if isinstance(c_info, dict) and c_info.get("case_id"):
                key_by_case_id[str(c_info["case_id"])] = c_info
        sibling_packet = kp.parent.parent / "reviewer_packet" / "packet.json"
        if sibling_packet.is_file():
            pkt_obj = _parse_json_text(sibling_packet.read_text(encoding="utf-8-sig"), str(sibling_packet))
            for pkt_case in (pkt_obj.get("cases") or []) if isinstance(pkt_obj, dict) else []:
                if not isinstance(pkt_case, dict) or not nonblank(pkt_case.get("record_sha256")):
                    continue
                pkt_sources = {
                    str(s["id"]): s
                    for s in (pkt_case.get("sources") or [])
                    if isinstance(s, dict) and nonblank(s.get("id"))
                }
                pkt_quotes: list[dict[str, str]] = []
                for ev in pkt_case.get("evidence") or []:
                    if not isinstance(ev, dict):
                        continue
                    src = pkt_sources.get(str(ev.get("source_artifact_id") or ""), {})
                    raw_u = str(src.get("uri") or "").strip()
                    pub_u = (publication_identifier(raw_u) or raw_u) if raw_u else ""
                    sha_u = str(src.get("sha256") or "").strip().lower()
                    loc_u = str(ev.get("locator") or "").strip()
                    txt_u = str(ev.get("extracted_text") or "")
                    if txt_u.strip() or loc_u:
                        pkt_quotes.append({
                            "source_uri": pub_u,
                            "source_sha256": sha_u,
                            "locator": loc_u,
                            "extracted_text": txt_u,
                        })
                packet_meta_by_sha[str(pkt_case["record_sha256"])] = {
                    "statement": pkt_case.get("statement") if isinstance(pkt_case.get("statement"), dict) else {},
                    "publication_uris": sorted({
                        publication_identifier(str(s["uri"]).strip()) or str(s["uri"]).strip()
                        for s in pkt_sources.values()
                        if nonblank(s.get("uri"))
                    }),
                    "source_hashes": sorted({
                        str(s["sha256"]).strip().lower()
                        for s in pkt_sources.values()
                        if nonblank(s.get("sha256"))
                    }),
                    "evidport_citations": sorted({
                        q["locator"]
                        for q in pkt_quotes
                        if EVIDPORT_CITATION_RE.match(q["locator"])
                    }),
                    "evidence_quotes": pkt_quotes,
                }

    raw_ledger: list[dict[str, Any]] = []
    ledger_meta_by_sha: dict[str, dict[str, Any]] = {}
    if ledger_path is not None:
        jsonl_p = _resolve_ledger_jsonl_path(Path(ledger_path))
        hashed_inputs.append(jsonl_p)
        raw_ledger = _read_jsonl(jsonl_p)
        for item in raw_ledger:
            r_sha = str(item.get("record_sha256") or "")
            if not r_sha or r_sha in ledger_meta_by_sha:
                continue
            if isinstance(item.get("record"), dict):
                ledger_meta_by_sha[r_sha] = _record_source_metadata(item["record"])
            else:
                v_quotes = [
                    {
                        "source_uri": (item.get("publication_uris") or [""])[0],
                        "source_sha256": (item.get("source_hashes") or [""])[0],
                        "locator": str(vq.get("locator") or ""),
                        "extracted_text": str(vq.get("extracted_text") or ""),
                    }
                    for vq in (item.get("verified_quotes") or [])
                    if isinstance(vq, dict)
                ]
                ledger_meta_by_sha[r_sha] = {
                    "statement": item.get("statement") if isinstance(item.get("statement"), dict) else {},
                    "publication_uris": list(item.get("publication_uris") or []),
                    "source_hashes": list(item.get("source_hashes") or []),
                    "evidport_citations": list(item.get("evidport_citations") or []),
                    "evidence_quotes": v_quotes,
                }

    if annotations_path is not None:
        ann_p = Path(annotations_path)
        hashed_inputs.append(ann_p)
        annotations = review_module.load_annotations(ann_p)
        adjudications: list[dict[str, str]] = []
        if adjudications_path is not None:
            adj_p = Path(adjudications_path)
            hashed_inputs.append(adj_p)
            adjudications = review_module.load_adjudications(adj_p, annotations)
        final_labels = review_module.resolve(annotations, adjudications, min_reviewers=min_reviewers)
        agreement_report = review_module.agreement(annotations)
        reviewer_ids = {row["reviewer_id"] for row in annotations}
        single_rev = bool(final_labels) and all(v["reviews"] == "1" for v in final_labels.values())
        reference_type = "single-reviewer reference set" if single_rev else "independently reviewed reference set"
        resolution_counts = dict(sorted(Counter(v["resolution"] for v in final_labels.values()).items()))

        anns_by_unit: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
        for ann_row in annotations:
            anns_by_unit[(ann_row["case_id"], ann_row["requested_use"])].append(ann_row)
        adj_by_unit = {(a["case_id"], a["requested_use"]): a for a in adjudications}

        ann_profile_by_unit = {(a["case_id"], a["requested_use"]): a["profile_id"] for a in annotations}
        for (case_id, use), resolved in sorted(final_labels.items()):
            prof_id = ann_profile_by_unit.get((case_id, use), "")
            prof_sha = resolved["profile_sha256"]
            rec_sha = resolved["record_sha256"]
            profiles_seen.setdefault((prof_id, prof_sha), {"id": prof_id, "sha256": prof_sha})

            adj_row = adj_by_unit.get((case_id, use))
            if adj_row is not None:
                map_rat = (adj_row.get("mapping_rationale") or "").strip()
                adm_rat = (adj_row.get("admission_rationale") or "").strip()
            else:
                unit_rows = anns_by_unit.get((case_id, use), [])
                map_rat = "; ".join(dict.fromkeys(
                    (r.get("mapping_rationale") or "").strip()
                    for r in unit_rows
                    if (r.get("mapping_rationale") or "").strip()
                ))
                adm_rat = "; ".join(dict.fromkeys(
                    (r.get("admission_rationale") or "").strip()
                    for r in unit_rows
                    if (r.get("admission_rationale") or "").strip()
                ))
            combined_rat = "; ".join(p for p in dict.fromkeys([adm_rat, map_rat]) if p)

            gold_entry: dict[str, Any] = {
                "entry_id": f"hg:{rec_sha[:12]}:{prof_sha[:12]}:{use}",
                "tier": "human_gold",
                "status": "frozen",
                "case_id": case_id,
                "record_sha256": rec_sha,
                "profile_id": prof_id,
                "profile_sha256": prof_sha,
                "requested_use": use,
                "group_id": resolved["group_id"],
                "split": resolved["split"],
                "admission_label": resolved["admission_label"],
                "mapping_label": resolved["mapping_label"],
                "admission_rationale": adm_rat,
                "mapping_rationale": map_rat,
                "rationale": combined_rat,
                "resolution": resolved["resolution"],
                "reviewer_count": int(resolved["reviews"]),
                "reference_type": reference_type,
            }
            c_meta = key_by_case_id.get(case_id) or {}
            if "stratum" in c_meta:
                gold_entry["stratum"] = c_meta.get("stratum")
            fallback_meta = packet_meta_by_sha.get(rec_sha) or ledger_meta_by_sha.get(rec_sha) or {}
            for meta_key in (
                "statement",
                "publication_uris",
                "source_hashes",
                "evidport_citations",
                "evidence_quotes",
            ):
                val = c_meta.get(meta_key) if c_meta.get(meta_key) else fallback_meta.get(meta_key)
                if val:
                    gold_entry[meta_key] = val
            human_gold_entries.append(gold_entry)

    # Map human_gold verdicts by `(record_sha256, profile_sha256, requested_use)` so any auto-admitted
    # record overturned by human review cannot remain active in `source_verified`.
    gold_verdicts = {
        (e["record_sha256"], e["profile_sha256"], e["requested_use"]): e
        for e in human_gold_entries
    }

    # 2. Load Tier 2: active `source_verified` ledger entries (never accepting unreviewed `human_gold`),
    #    and seal revoked entries into `revoked_entries` for downstream revocation memory.
    source_verified_entries: list[dict[str, Any]] = []
    revoked_entries: list[dict[str, Any]] = []
    revoked_ledger_count = 0
    overturned_by_gold_count = 0

    if ledger_path is not None:
        for item in raw_ledger:
            if item.get("tier") != "source_verified":
                raise ValueError(
                    f"Refusing to freeze unreviewed ledger entry {item.get('entry_id')!r} with "
                    f"tier={item.get('tier')!r}; human_gold requires resolved human annotations"
                )
            if item.get("status") == "revoked":
                revoked_ledger_count += 1
                exported_rev = {k: v for k, v in item.items() if k != "record"}
                exported_rev["tier"] = "source_verified"
                revoked_entries.append(exported_rev)
                continue
            if item.get("status") != "active":
                raise ValueError(f"Unknown ledger entry status: {item.get('status')!r}")

            u_key = (str(item["record_sha256"]), str(item["profile_sha256"]), str(item["requested_use"]))
            gold_match = gold_verdicts.get(u_key)
            if gold_match is not None and (
                gold_match["admission_label"] != "admitted" or gold_match["mapping_label"] == "incorrect"
            ):
                overturned_by_gold_count += 1
                continue

            prof_id = str(item["profile_id"])
            prof_sha = str(item["profile_sha256"])
            profiles_seen.setdefault(
                (prof_id, prof_sha),
                {"id": prof_id, "version": str(item.get("profile_version") or ""), "sha256": prof_sha},
            )
            exported = {k: v for k, v in item.items() if k != "record"}
            exported["tier"] = "source_verified"
            exported["human_gold_corroborated"] = gold_match is not None
            source_verified_entries.append(exported)

    # 3. Optional Clopper-Pearson audit error bound over `source_verified` admissions.
    audit_report: dict[str, Any] | None = None
    if audit_manifest_path is not None and audit_annotations_path is not None:
        am_p = Path(audit_manifest_path)
        aa_p = Path(audit_annotations_path)
        hashed_inputs.extend([am_p, aa_p])
        audit_manifest = _parse_json_text(am_p.read_text(encoding="utf-8-sig"), str(am_p))
        audit_anns = review_module.load_annotations(aa_p)
        audit_adjs: list[dict[str, str]] = []
        if audit_adjudications_path is not None:
            aadj_p = Path(audit_adjudications_path)
            hashed_inputs.append(aadj_p)
            audit_adjs = review_module.load_adjudications(aadj_p, audit_anns)
        audit_final = review_module.resolve(audit_anns, audit_adjs, min_reviewers=audit_min_reviewers)
        audit_report = audit_module.audit_score(
            audit_manifest, audit_final, audit_anns, confidence=audit_confidence
        )

    base_manifest: dict[str, Any] = {}
    if draft_manifest_path is not None:
        dm_p = Path(draft_manifest_path)
        hashed_inputs.append(dm_p)
        base_manifest = _parse_json_text(dm_p.read_text(encoding="utf-8-sig"), str(dm_p))

    for extra in extra_files:
        hashed_inputs.append(Path(extra))

    # Protect every input file from overwrite before writing.
    protected = {p.resolve() for p in hashed_inputs}
    if ref_json_path.resolve() in protected or manifest_json_path.resolve() in protected:
        raise ValueError("Frozen output files must not overwrite any input file")

    tier_counts = {
        "human_gold": len(human_gold_entries),
        "source_verified": len(source_verified_entries),
    }
    reference_payload: dict[str, Any] = {
        "contract_version": 1,
        "dataset_id": dataset_id,
        "version": version,
        "status": "frozen",
        "frozen_at": effective_frozen_at,
        "validator_version": __version__,
        "tier_counts": tier_counts,
        "revoked_source_verified_excluded": revoked_ledger_count,
        "overturned_by_human_gold_excluded": overturned_by_gold_count,
        "tiers": {
            "human_gold": human_gold_entries,
            "source_verified": source_verified_entries,
        },
        "revoked_entries": revoked_entries,
        "agreement": agreement_report,
        "source_verified_audit": audit_report,
    }
    _write_json_atomic(ref_json_path, reference_payload)
    ref_sha256 = review_module.sha256_file(ref_json_path)

    files_hashes: dict[str, str] = {"reference_standard.json": ref_sha256}
    for inp in hashed_inputs:
        key_name = inp.name
        if key_name in files_hashes and files_hashes[key_name] != review_module.sha256_file(inp):
            key_name = f"{inp.parent.name}/{inp.name}"
        files_hashes[key_name] = review_module.sha256_file(inp)

    if human_gold_entries and source_verified_entries:
        overall_ref_type = f"two-tier ({reference_type} + source_verified ledger)"
    elif human_gold_entries:
        overall_ref_type = str(reference_type)
    else:
        overall_ref_type = "source_verified reference ledger (no human_gold labels)"

    split_groups = sorted(
        {e["group_id"] for e in human_gold_entries}
        | {e["group_id"] for e in source_verified_entries}
    )

    manifest_body: dict[str, Any] = {
        **base_manifest,
        "contract_version": 1,
        "dataset_id": dataset_id,
        "version": version,
        "status": "frozen",
        "frozen_at": effective_frozen_at,
        "validator_version": __version__,
        "reference_type": overall_ref_type,
        "tier_counts": tier_counts,
        "reviewed_case_use_count": len(human_gold_entries),
        "source_verified_active_count": len(source_verified_entries),
        "source_verified_revoked_excluded": revoked_ledger_count,
        "source_verified_overturned_excluded": overturned_by_gold_count,
        "independent_human_reviewer_count": len(reviewer_ids),
        "resolution_counts": resolution_counts,
        "agreement": agreement_report,
        "source_verified_audit": (
            {
                "method": audit_report["method"],
                "requested_use": audit_report["requested_use"],
                "confidence": audit_report["confidence"],
                "admitted_error_upper_bound": audit_report["admitted_error_upper_bound"],
                "routes": audit_report["routes"],
            }
            if audit_report is not None
            else None
        ),
        "profiles": base_manifest.get("profiles") or [profiles_seen[k] for k in sorted(profiles_seen)],
        "split_groups": split_groups,
        "gold_standard_metrics_available": bool(human_gold_entries),
        "reference_standard_sha256": ref_sha256,
        "files": dict(sorted(files_hashes.items())),
    }
    seal = hashlib.sha256(
        json.dumps(manifest_body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    manifest_payload = {**manifest_body, "manifest_sha256": seal}
    _write_json_atomic(manifest_json_path, manifest_payload)

    return manifest_payload


# ---------------------------------------------------------------------------
# Gold-Standard Back-Loop: ReferenceStandardGrounder & Closed-Loop Calibration
# ---------------------------------------------------------------------------

OPPOSING_PREDICATE_PAIRS: tuple[tuple[str, str], ...] = (
    # Sensitivity / resistance & clinical outcome
    ("predicts_sensitivity_in", "predicts_resistance_in"),
    ("confers_sensitivity_to", "confers_resistance_to"),
    ("sensitive_to", "resistant_to"),
    ("sensitivity", "resistance"),
    ("supports_sensitivity", "does_not_support_sensitivity"),
    ("better_outcome_in", "poor_outcome_in"),
    ("favorable_prognosis_in", "unfavorable_prognosis_in"),
    # Pathogenicity
    ("pathogenic", "benign"),
    ("pathogenic", "likely_benign"),
    ("likely_pathogenic", "benign"),
    ("likely_pathogenic", "likely_benign"),
    ("pathogenic_for", "benign_for"),
    ("likely_pathogenic_for", "likely_benign_for"),
    # Direction of effect / regulation
    ("increases", "decreases"),
    ("increases_expression_of", "decreases_expression_of"),
    ("increases_activity_of", "decreases_activity_of"),
    ("increases_abundance_of", "decreases_abundance_of"),
    ("upregulates", "downregulates"),
    ("activates", "inhibits"),
    ("positively_regulates", "negatively_regulates"),
    ("agonizes", "antagonizes"),
    ("promotes", "suppresses"),
    ("induces", "represses"),
    # Evidentiary / causal / association / gene-disease validity
    ("supports", "refutes"),
    ("supports_significance", "does_not_support_significance"),
    ("associated_with", "not_associated_with"),
    ("associated_with", "no_known_disease_relationship"),
    ("positively_associated_with", "negatively_associated_with"),
    ("causes", "does_not_cause"),
    ("causes", "prevents"),
    ("causes", "protects_against"),
    ("contributes_to", "does_not_contribute_to"),
    ("contributes_to", "protects_against"),
    ("predisposes_to", "protects_against"),
    ("interacts_with", "does_not_interact_with"),
    ("physically_interacts_with", "does_not_interact_with"),
    ("marker_of", "not_marker_of"),
    ("definitive", "refuted"),
    ("definitive", "disputed"),
    ("definitive", "no_known_disease_relationship"),
    ("strong", "refuted"),
    ("strong", "disputed"),
    ("strong", "no_known_disease_relationship"),
    ("moderate", "refuted"),
    ("moderate", "no_known_disease_relationship"),
)


def _build_opposites_map(
    extra: dict[str, str | Sequence[str] | set[str] | frozenset[str]] | None = None,
) -> dict[str, frozenset[str]]:
    table: dict[str, set[str]] = defaultdict(set)
    for left, right in OPPOSING_PREDICATE_PAIRS:
        a = left.strip().lower()
        b = right.strip().lower()
        if a and b and a != b:
            table[a].add(b)
            table[b].add(a)
    for raw_k, raw_v in (extra or {}).items():
        k = str(raw_k).strip().lower()
        targets = [raw_v] if isinstance(raw_v, str) else list(raw_v)
        for item in targets:
            v = str(item).strip().lower()
            if k and v and k != v:
                table[k].add(v)
                table[v].add(k)
    return {k: frozenset(vs) for k, vs in table.items()}


def _are_opposing_predicates(
    pred_a: str,
    pred_b: str,
    opposites_map: dict[str, frozenset[str]],
) -> bool:
    a = pred_a.strip().lower()
    b = pred_b.strip().lower()
    if not a or not b or a == b:
        return False
    if b in opposites_map.get(a, frozenset()):
        return True
    if a == f"not_{b}" or b == f"not_{a}":
        return True
    return a == f"does_not_{b}" or b == f"does_not_{a}"


def _normalize_scope_token(token: str) -> str:
    cleaned = token.strip().lower()
    if cleaned.startswith("ncbitaxon:"):
        return "taxon:" + cleaned.removeprefix("ncbitaxon:")
    return cleaned


def _scopes_compatible(scope_a: Sequence[str], scope_b: Sequence[str]) -> bool:
    norm_a = {_normalize_scope_token(str(s)) for s in scope_a if nonblank(s)}
    norm_b = {_normalize_scope_token(str(s)) for s in scope_b if nonblank(s)}
    if not norm_a or not norm_b:
        return True
    return norm_a <= norm_b or norm_b <= norm_a


def _entry_rationale(entry: dict[str, Any]) -> str:
    for field in ("rationale", "admission_rationale", "mapping_rationale"):
        val = entry.get(field)
        if nonblank(val):
            return str(val).strip()
    return ""


def _entry_statement(entry: dict[str, Any]) -> tuple[str, str, str, list[str]]:
    stmt = entry.get("statement")
    if not isinstance(stmt, dict) and isinstance(entry.get("record"), dict):
        stmt = entry["record"].get("statement")
    if not isinstance(stmt, dict):
        return "", "", "", []
    subj = stmt.get("subject")
    obj = stmt.get("object")
    subj_id = str(subj["id"]).strip() if isinstance(subj, dict) and nonblank(subj.get("id")) else ""
    pred = str(stmt.get("predicate") or "").strip()
    obj_id = str(obj["id"]).strip() if isinstance(obj, dict) and nonblank(obj.get("id")) else ""
    raw_scope = stmt.get("scope")
    scope = [str(s) for s in raw_scope if nonblank(s)] if isinstance(raw_scope, list) else []
    return subj_id, pred, obj_id, scope


def _source_keys_for_quote(
    *,
    source_uri: str,
    source_sha256: str,
    locator: str,
    fallback_uris: Sequence[str] = (),
    fallback_hashes: Sequence[str] = (),
) -> set[str]:
    keys: set[str] = set()
    if source_uri:
        pub = publication_identifier(source_uri) or source_uri.strip().lower()
        keys.add(f"uri:{pub}")
    if source_sha256 and len(source_sha256.strip()) == 64:
        keys.add(f"sha256:{source_sha256.strip().lower()}")
    loc = locator.strip()
    if loc.lower().startswith("evidence:cv_"):
        doc_part = loc.split("#", 1)[0].lower()
        cv_hex = doc_part.removeprefix("evidence:cv_")
        if len(cv_hex) == 64:
            keys.add(f"sha256:{cv_hex}")
        keys.add(f"evidport:{doc_part}")
    if not keys:
        for u in fallback_uris:
            if nonblank(u):
                pub = publication_identifier(str(u).strip()) or str(u).strip().lower()
                keys.add(f"uri:{pub}")
        for h in fallback_hashes:
            if nonblank(h) and len(str(h).strip()) == 64:
                keys.add(f"sha256:{str(h).strip().lower()}")
    return keys


def _entry_quote_pairs(entry: dict[str, Any]) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    fallback_uris = [str(u) for u in (entry.get("publication_uris") or []) if nonblank(u)]
    fallback_hashes = [str(h) for h in (entry.get("source_hashes") or []) if nonblank(h)]

    quote_rows: list[dict[str, Any]] = []
    if isinstance(entry.get("evidence_quotes"), list):
        quote_rows.extend(q for q in entry["evidence_quotes"] if isinstance(q, dict))
    elif isinstance(entry.get("verified_quotes"), list):
        quote_rows.extend(q for q in entry["verified_quotes"] if isinstance(q, dict))
    elif isinstance(entry.get("record"), dict):
        quote_rows.extend(_record_quote_fingerprints(entry["record"]))

    for q in quote_rows:
        norm_txt = normalize_quote_text(str(q.get("extracted_text") or ""))
        if not norm_txt:
            continue
        s_keys = _source_keys_for_quote(
            source_uri=str(q.get("source_uri") or ""),
            source_sha256=str(q.get("source_sha256") or ""),
            locator=str(q.get("locator") or ""),
            fallback_uris=fallback_uris,
            fallback_hashes=fallback_hashes,
        )
        for sk in s_keys:
            pairs.add((sk, norm_txt))
    return pairs


def _verify_manifest_seal(manifest_obj: dict[str, Any], manifest_path: Path) -> None:
    if not nonblank(manifest_obj.get("manifest_sha256")):
        raise ValueError(
            f"Tampered or unsealed manifest at {manifest_path}: missing required manifest_sha256 seal"
        )
    body = {k: v for k, v in manifest_obj.items() if k != "manifest_sha256"}
    expected_seal = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    observed_seal = str(manifest_obj["manifest_sha256"]).strip().lower()
    if expected_seal != observed_seal:
        raise ValueError(
            f"Tampered manifest at {manifest_path}: manifest_sha256 seal mismatch "
            f"(expected {expected_seal}, recorded {observed_seal})"
        )


def _verify_sibling_manifest(file_path: Path, *, allow_unsealed: bool = False) -> None:
    manifest_path = file_path.parent / "manifest.json"
    ledger_manifest_path = file_path.parent / "ledger_manifest.json"

    if manifest_path.is_file():
        manifest_obj = _parse_json_text(manifest_path.read_text(encoding="utf-8-sig"), str(manifest_path))
        if not isinstance(manifest_obj, dict):
            raise ValueError(f"{manifest_path}: manifest.json must be a JSON object")
        _verify_manifest_seal(manifest_obj, manifest_path)

        actual_sha = review_module.sha256_file(file_path)
        expected_hashes: list[str] = []
        files_map = manifest_obj.get("files")
        if isinstance(files_map, dict) and file_path.name in files_map:
            expected_hashes.append(str(files_map[file_path.name]).strip().lower())
        if file_path.name == "reference_standard.json" and nonblank(manifest_obj.get("reference_standard_sha256")):
            expected_hashes.append(str(manifest_obj["reference_standard_sha256"]).strip().lower())
        elif not expected_hashes and file_path.suffix.lower() == ".json" and nonblank(
            manifest_obj.get("reference_standard_sha256")
        ):
            expected_hashes.append(str(manifest_obj["reference_standard_sha256"]).strip().lower())

        if not expected_hashes:
            raise ValueError(
                f"Sibling manifest.json at {manifest_path} does not record a SHA-256 hash for {file_path.name}"
            )
        for exp in expected_hashes:
            if exp != actual_sha:
                raise ValueError(
                    f"Reference standard SHA-256 mismatch for {file_path} against {manifest_path}: "
                    f"expected {exp}, computed {actual_sha} (tampering detected)"
                )
        return

    if file_path.suffix.lower() == ".jsonl" and ledger_manifest_path.is_file():
        l_obj = _parse_json_text(ledger_manifest_path.read_text(encoding="utf-8-sig"), str(ledger_manifest_path))
        if not isinstance(l_obj, dict):
            raise ValueError(f"{ledger_manifest_path}: ledger_manifest.json must be a JSON object")
        _verify_manifest_seal(l_obj, ledger_manifest_path)
        files_map = l_obj.get("files")
        if not isinstance(files_map, dict) or file_path.name not in files_map or not nonblank(
            files_map.get(file_path.name)
        ):
            raise ValueError(
                f"Sibling ledger_manifest.json at {ledger_manifest_path} does not record a SHA-256 hash "
                f"for {file_path.name}"
            )
        actual_sha = review_module.sha256_file(file_path)
        exp = str(files_map[file_path.name]).strip().lower()
        if exp != actual_sha:
            raise ValueError(
                f"Ledger SHA-256 mismatch for {file_path} against {ledger_manifest_path}: "
                f"expected {exp}, computed {actual_sha} (tampering detected)"
            )
        return

    if not allow_unsealed:
        expected_manifest = "ledger_manifest.json" if file_path.suffix.lower() == ".jsonl" else "manifest.json"
        raise ValueError(
            f"Missing required sealed {expected_manifest} alongside {file_path} "
            "(refusing to load unsealed reference standard; pass allow_unsealed=True only for unsealed fixtures)"
        )


def _load_reference_standard_bundle(
    source: Path | str | dict[str, Any] | Sequence[dict[str, Any]],
    *,
    allow_unsealed: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Load and tamper-check a frozen release or living JSONL ledger.

    Returns `(meta, human_gold_entries, active_source_verified_entries, revoked_entries)`.
    """
    meta: dict[str, Any] = {"dataset_id": None, "version": None, "source_path": None}
    raw_human_gold: list[Any] = []
    raw_source_verified: list[Any] = []
    raw_revoked: list[Any] = []
    generic_entries: list[Any] = []

    if isinstance(source, (str, Path)):
        p = Path(source)
        if not p.exists():
            raise ValueError(f"Reference standard path does not exist: {p}")
        if p.is_dir():
            if (p / "reference_standard.json").is_file():
                file_path = p / "reference_standard.json"
            elif (p / "reference_standard.jsonl").is_file():
                file_path = p / "reference_standard.jsonl"
            else:
                raise ValueError(
                    f"Directory {p} does not contain reference_standard.json or reference_standard.jsonl"
                )
        else:
            file_path = p

        _verify_sibling_manifest(file_path, allow_unsealed=allow_unsealed)
        meta["source_path"] = str(file_path)

        if file_path.suffix.lower() == ".jsonl":
            generic_entries = list(_read_jsonl(file_path))
        else:
            parsed = _parse_json_text(file_path.read_text(encoding="utf-8-sig"), str(file_path))
            if isinstance(parsed, list):
                generic_entries = parsed
            elif isinstance(parsed, dict):
                meta["dataset_id"] = parsed.get("dataset_id")
                meta["version"] = parsed.get("version")
                if isinstance(parsed.get("tiers"), dict):
                    tiers = parsed["tiers"]
                    if not isinstance(tiers.get("human_gold", []), list) or not isinstance(
                        tiers.get("source_verified", []), list
                    ):
                        raise ValueError(f"{file_path}: tiers.human_gold and tiers.source_verified must be lists")
                    raw_human_gold = list(tiers.get("human_gold") or [])
                    raw_source_verified = list(tiers.get("source_verified") or [])
                    if isinstance(parsed.get("revoked_entries"), list):
                        raw_revoked = list(parsed["revoked_entries"])
                elif isinstance(parsed.get("entries"), list):
                    generic_entries = list(parsed["entries"])
                else:
                    raise ValueError(f"{file_path}: expected a reference standard object with 'tiers' or 'entries'")
            else:
                raise ValueError(f"{file_path}: reference standard JSON must be an object or list")
    elif isinstance(source, dict):
        meta["dataset_id"] = source.get("dataset_id")
        meta["version"] = source.get("version")
        if isinstance(source.get("tiers"), dict):
            tiers = source["tiers"]
            raw_human_gold = list(tiers.get("human_gold") or [])
            raw_source_verified = list(tiers.get("source_verified") or [])
            if isinstance(source.get("revoked_entries"), list):
                raw_revoked = list(source["revoked_entries"])
        elif isinstance(source.get("entries"), list):
            generic_entries = list(source["entries"])
        else:
            raise ValueError("Reference standard mapping must contain 'tiers' or 'entries'")
    else:
        generic_entries = list(source)

    human_gold: list[dict[str, Any]] = []
    source_verified: list[dict[str, Any]] = []
    revoked: list[dict[str, Any]] = []
    seen_revoked_ids: set[str] = set()

    def _add_revoked(item: dict[str, Any]) -> None:
        eid = str(item.get("entry_id") or id(item))
        if eid not in seen_revoked_ids:
            seen_revoked_ids.add(eid)
            revoked.append(item)

    for entry in raw_revoked:
        if not isinstance(entry, dict):
            raise ValueError("Revoked reference entry must be a JSON object")
        _add_revoked(entry)

    for entry in raw_human_gold:
        if not isinstance(entry, dict):
            raise ValueError("human_gold entry must be a JSON object")
        if entry.get("status") == "revoked":
            _add_revoked(entry)
        else:
            human_gold.append(entry)

    for entry in raw_source_verified:
        if not isinstance(entry, dict):
            raise ValueError("source_verified entry must be a JSON object")
        if entry.get("status") == "revoked":
            _add_revoked(entry)
        elif entry.get("status") in {None, "active", "frozen"}:
            source_verified.append(entry)
        else:
            raise ValueError(f"Unknown source_verified entry status: {entry.get('status')!r}")

    for entry in generic_entries:
        if not isinstance(entry, dict):
            raise ValueError("Reference ledger entry must be a JSON object")
        tier = entry.get("tier")
        status = entry.get("status")
        if status == "revoked":
            _add_revoked(entry)
        elif tier == "human_gold":
            human_gold.append(entry)
        elif tier == "source_verified" and status in {None, "active", "frozen"}:
            source_verified.append(entry)
        else:
            raise ValueError(
                f"Invalid reference entry {entry.get('entry_id')!r}: tier={tier!r}, status={status!r}"
            )

    return meta, human_gold, source_verified, revoked


class ReferenceStandardGrounder:
    """Deterministic back-loop grounder over a frozen two-tier release or living JSONL ledger.

    Enforces negative/contradictory precedent without EVER bypassing or weakening Layer 1-4
    byte, identifier, semantic, or profile policy checks:
      1. Human-Gold Rejection / Overturn Memory (`BEV025`, severity `review`).
      2. Gold / Reference Polarity Contradiction (`BEV025`, severity `review`).
      3. Revoked Reference Source Memory (`BEV019` for retraction, `BEV025` for hash drift / overturn).
    """

    is_precedent_only = True

    def __init__(
        self,
        source: Path | str | dict[str, Any] | Sequence[dict[str, Any]],
        *,
        label: str | None = None,
        opposites: dict[str, str | Sequence[str] | set[str] | frozenset[str]] | None = None,
        allow_unsealed: bool = False,
    ) -> None:
        meta, human_gold, source_verified, revoked = _load_reference_standard_bundle(
            source, allow_unsealed=allow_unsealed
        )
        self.dataset_id: str | None = str(meta["dataset_id"]) if nonblank(meta.get("dataset_id")) else None
        self.version: str | None = str(meta["version"]) if nonblank(meta.get("version")) else None
        self.source_path: str | None = meta.get("source_path")
        self.name = f"reference-standard:{label.strip()}" if label and label.strip() else "reference-standard"
        self._opposites = _build_opposites_map(opposites)

        self.human_gold_entries = human_gold
        self.source_verified_entries = source_verified
        self.revoked_entries = revoked

        # Index negative vs positive human_gold entries
        self._negative_gold: list[dict[str, Any]] = []
        self._positive_gold: list[dict[str, Any]] = []
        self._positive_pairs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)

        for entry in self.human_gold_entries:
            adm = str(entry.get("admission_label") or "")
            mp = str(entry.get("mapping_label") or "")
            if adm == "rejected" or mp == "incorrect":
                self._negative_gold.append(entry)
            elif adm == "admitted" and mp == "correct":
                self._positive_gold.append(entry)
                s_id, pred, o_id, _ = _entry_statement(entry)
                if s_id and pred and o_id:
                    self._positive_pairs[(s_id, o_id)].append(entry)

        for entry in self.source_verified_entries:
            s_id, pred, o_id, _ = _entry_statement(entry)
            if s_id and pred and o_id:
                self._positive_pairs[(s_id, o_id)].append(entry)

        # Index revoked entries by canonical publication URI, EvidPort locator/doc, and SHA-256
        self._revoked_by_key: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for entry in self.revoked_entries:
            uris = set(entry.get("publication_uris") or [])
            hashes = {str(h).strip().lower() for h in (entry.get("source_hashes") or []) if nonblank(h)}
            evidports = {str(c).strip() for c in (entry.get("evidport_citations") or []) if nonblank(c)}
            rec_obj = entry.get("record")
            if isinstance(rec_obj, dict):
                rec_meta = _record_source_metadata(rec_obj)
                uris.update(rec_meta["publication_uris"])
                hashes.update(rec_meta["source_hashes"])
                evidports.update(rec_meta["evidport_citations"])

            for raw_u in sorted(uris):
                if nonblank(raw_u):
                    canonical_u = publication_identifier(str(raw_u).strip()) or str(raw_u).strip().lower()
                    self._revoked_by_key[("uri", canonical_u)].append(entry)
            for h in sorted(hashes):
                if len(h) == 64:
                    self._revoked_by_key[("sha256", h)].append(entry)
            for cit in sorted(evidports):
                self._revoked_by_key[("evidport", cit)].append(entry)
                doc_prefix = cit.split("#", 1)[0].lower()
                self._revoked_by_key[("evidport_doc", doc_prefix)].append(entry)
                cv_hex = doc_prefix.removeprefix("evidence:cv_")
                if len(cv_hex) == 64:
                    self._revoked_by_key[("sha256", cv_hex)].append(entry)

    @classmethod
    def from_path(
        cls,
        path: Path | str,
        *,
        label: str | None = None,
        opposites: dict[str, str | Sequence[str] | set[str] | frozenset[str]] | None = None,
        allow_unsealed: bool = False,
    ) -> ReferenceStandardGrounder:
        return cls(path, label=label, opposites=opposites, allow_unsealed=allow_unsealed)

    @staticmethod
    def _revocation_rule_and_message(entry: dict[str, Any], cited_label: str) -> tuple[str, str]:
        codes = {str(c).strip().upper() for c in (entry.get("revocation_codes") or []) if nonblank(c)}
        reason = str(entry.get("revocation_reason") or "").strip()
        is_retraction = ("BEV019" in codes) or ("bev019" in reason.lower()) or ("retract" in reason.lower())
        rule_id = "BEV019" if is_retraction else "BEV025"
        eid = str(entry.get("entry_id") or entry.get("case_id") or "revoked-entry")
        detail = f" ({reason})" if reason else ""
        if rule_id == "BEV019":
            msg = f"Cited source {cited_label} is revoked as retracted in reference standard entry {eid}{detail}."
        else:
            msg = f"Cited source {cited_label} is revoked in reference standard entry {eid}{detail}."
        return rule_id, msg

    def check(self, record: dict[str, Any]) -> list[Finding]:
        requested_uses = [str(u) for u in (record.get("requested_uses") or []) if nonblank(u)]
        findings: list[Finding] = []

        # 1. Revoked Reference Source Memory (`BEV019` retraction / `BEV025` hash drift or overturn)
        sources = record.get("source_artifacts")
        source_list = sources if isinstance(sources, list) else []
        src_by_id: dict[str, dict[str, Any]] = {}
        reported_revoked_on_src: set[tuple[str, str]] = set()

        for s_idx, src in enumerate(source_list):
            if not isinstance(src, dict):
                continue
            src_id = str(src.get("id") or f"src-{s_idx}")
            src_by_id[src_id] = src
            candidate_hits: list[tuple[str, dict[str, Any]]] = []
            if nonblank(src.get("uri")):
                raw_u = str(src["uri"]).strip()
                can_u = publication_identifier(raw_u) or raw_u.lower()
                for rev_entry in self._revoked_by_key.get(("uri", can_u), ()):
                    candidate_hits.append((can_u, rev_entry))
            if nonblank(src.get("sha256")):
                sha_l = str(src["sha256"]).strip().lower()
                for rev_entry in self._revoked_by_key.get(("sha256", sha_l), ()):
                    candidate_hits.append((f"sha256:{sha_l[:12]}", rev_entry))

            seen_eids: set[str] = set()
            for cited_label, rev_entry in candidate_hits:
                eid = str(rev_entry.get("entry_id") or id(rev_entry))
                if eid in seen_eids:
                    continue
                seen_eids.add(eid)
                reported_revoked_on_src.add((src_id, eid))
                rule_id, msg = self._revocation_rule_and_message(rev_entry, cited_label)
                findings.append(grounder_finding(record, rule_id, msg, f"$.source_artifacts[{s_idx}]"))

        items = record.get("evidence_items")
        item_list = items if isinstance(items, list) else []
        for e_idx, item in enumerate(item_list):
            if not isinstance(item, dict):
                continue
            loc = str(item.get("locator") or "").strip()
            if not loc:
                continue
            src_id = str(item.get("source_artifact_id") or "")
            loc_hits: list[tuple[str, dict[str, Any]]] = []
            if loc.lower().startswith("evidence:cv_"):
                for rev_entry in self._revoked_by_key.get(("evidport", loc), ()):
                    loc_hits.append((loc, rev_entry))
                doc_prefix = loc.split("#", 1)[0].lower()
                for rev_entry in self._revoked_by_key.get(("evidport_doc", doc_prefix), ()):
                    loc_hits.append((doc_prefix, rev_entry))
                cv_hex = doc_prefix.removeprefix("evidence:cv_")
                if len(cv_hex) == 64:
                    for rev_entry in self._revoked_by_key.get(("sha256", cv_hex), ()):
                        loc_hits.append((doc_prefix, rev_entry))
            elif pub_loc := publication_identifier(loc):
                for rev_entry in self._revoked_by_key.get(("uri", pub_loc), ()):
                    loc_hits.append((pub_loc, rev_entry))

            seen_loc_eids: set[str] = set()
            for cited_label, rev_entry in loc_hits:
                eid = str(rev_entry.get("entry_id") or id(rev_entry))
                if eid in seen_loc_eids or (src_id, eid) in reported_revoked_on_src:
                    continue
                seen_loc_eids.add(eid)
                rule_id, msg = self._revocation_rule_and_message(rev_entry, cited_label)
                findings.append(grounder_finding(record, rule_id, msg, f"$.evidence_items[{e_idx}].locator"))

        # 2. Human-Gold Rejection / Overturn Memory (`BEV025`, severity `review`)
        rec_sha = canonical_record_sha256(record)
        subj_id, pred, obj_id, rec_scope = _entry_statement({"record": record})

        incoming_quotes: list[tuple[str, str, int]] = []
        for e_idx, item in enumerate(item_list):
            if not isinstance(item, dict):
                continue
            norm_txt = normalize_quote_text(str(item.get("extracted_text") or ""))
            if not norm_txt:
                continue
            src = src_by_id.get(str(item.get("source_artifact_id") or ""), {})
            s_keys = _source_keys_for_quote(
                source_uri=str(src.get("uri") or ""),
                source_sha256=str(src.get("sha256") or ""),
                locator=str(item.get("locator") or ""),
            )
            for sk in sorted(s_keys):
                incoming_quotes.append((sk, norm_txt, e_idx))

        admitted_uses_for_claim: set[str] = set()
        admitted_uses_by_quote: dict[tuple[str, str], set[str]] = defaultdict(set)
        for pos_entry in self._positive_gold:
            p_use = str(pos_entry.get("requested_use") or "")
            if not p_use:
                continue
            p_subj, p_pred, p_obj, p_scope = _entry_statement(pos_entry)
            if pos_entry.get("record_sha256") == rec_sha or (
                subj_id and (p_subj, p_pred, p_obj) == (subj_id, pred, obj_id)
                and _scopes_compatible(rec_scope, p_scope)
            ):
                admitted_uses_for_claim.add(p_use)
            for qp in _entry_quote_pairs(pos_entry):
                admitted_uses_by_quote[qp].add(p_use)

        for neg_entry in self._negative_gold:
            match_kind: str | None = None
            field_path = "$.statement"
            matched_qp: tuple[str, str] | None = None

            if nonblank(neg_entry.get("record_sha256")) and str(neg_entry["record_sha256"]) == rec_sha:
                match_kind = "exact record_sha256"
            else:
                g_subj, g_pred, g_obj, g_scope = _entry_statement(neg_entry)
                if (
                    subj_id
                    and pred
                    and obj_id
                    and (g_subj, g_pred, g_obj) == (subj_id, pred, obj_id)
                    and _scopes_compatible(rec_scope, g_scope)
                ):
                    match_kind = f"claim ({subj_id}, {pred}, {obj_id})"
                elif incoming_quotes:
                    neg_qps = _entry_quote_pairs(neg_entry)
                    if neg_qps:
                        for sk, norm_txt, item_idx in incoming_quotes:
                            if (sk, norm_txt) in neg_qps:
                                match_kind = f"source quote ({sk})"
                                field_path = f"$.evidence_items[{item_idx}].extracted_text"
                                matched_qp = (sk, norm_txt)
                                break

            if match_kind is None:
                continue

            adm_label = str(neg_entry.get("admission_label") or "")
            map_label = str(neg_entry.get("mapping_label") or "")
            g_use = str(neg_entry.get("requested_use") or "")

            if map_label == "incorrect":
                blocking_uses = list(requested_uses)
            else:
                protected_admitted = set(admitted_uses_for_claim)
                if matched_qp is not None:
                    protected_admitted |= admitted_uses_by_quote.get(matched_qp, set())
                blocking_uses = [
                    u for u in requested_uses
                    if (g_use and u == g_use) or (u not in protected_admitted)
                ]

            if not blocking_uses:
                continue

            eid = str(neg_entry.get("entry_id") or neg_entry.get("case_id") or "human_gold")
            verdict = f"admission_label={adm_label}, mapping_label={map_label}"
            rat = _entry_rationale(neg_entry)
            rat_text = f" Rationale: {rat}" if rat else ""
            msg = (
                f"Human-gold precedent {eid} rejected or overturned matching {match_kind} "
                f"({verdict}).{rat_text}"
            )
            findings.append(Finding("BEV025", "review", msg, field_path, blocking_uses))

        # 3. Gold / Reference Polarity Contradiction (`BEV025`, severity `review`)
        if subj_id and pred and obj_id:
            seen_conflicts: set[tuple[str, str]] = set()
            for ref_entry in self._positive_pairs.get((subj_id, obj_id), ()):
                _, ref_pred, _, ref_scope = _entry_statement(ref_entry)
                if not _scopes_compatible(rec_scope, ref_scope):
                    continue
                if not _are_opposing_predicates(pred, ref_pred, self._opposites):
                    continue
                case_or_eid = str(ref_entry.get("case_id") or ref_entry.get("entry_id") or "")
                dedup_key = (case_or_eid, ref_pred)
                if dedup_key in seen_conflicts:
                    continue
                seen_conflicts.add(dedup_key)
                eid = str(ref_entry.get("entry_id") or case_or_eid or "reference")
                tier = str(ref_entry.get("tier") or "reference")
                msg = (
                    f"Reference standard entry {eid} ({tier}) records {subj_id} {ref_pred} {obj_id}, "
                    f"contradicting opposing predicate {pred!r}."
                )
                findings.append(grounder_finding(record, "BEV025", msg, "$.statement.predicate"))

        return findings


def _compute_binary_calibration_metrics(
    outcomes: Sequence[tuple[bool, bool]],
    *,
    confidence: float,
) -> dict[str, Any]:
    tp = sum(1 for gold_pos, pred_pos in outcomes if gold_pos and pred_pos)
    fp = sum(1 for gold_pos, pred_pos in outcomes if (not gold_pos) and pred_pos)
    tn = sum(1 for gold_pos, pred_pos in outcomes if (not gold_pos) and (not pred_pos))
    fn = sum(1 for gold_pos, pred_pos in outcomes if gold_pos and (not pred_pos))
    n_gold = len(outcomes)

    precision = round(tp / (tp + fp), 6) if (tp + fp) > 0 else None
    recall = round(tp / (tp + fn), 6) if (tp + fn) > 0 else None
    specificity = round(tn / (tn + fp), 6) if (tn + fp) > 0 else None
    youden_j = (
        round((tp / (tp + fn)) + (tn / (tn + fp)) - 1.0, 6)
        if (tp + fn) > 0 and (tn + fp) > 0
        else None
    )
    false_admit_rate = round(fp / (fp + tn), 6) if (fp + tn) > 0 else None
    admitted_error_rate = round(fp / (tp + fp), 6) if (tp + fp) > 0 else None

    admitted_cp = audit_module.clopper_pearson_upper(fp, tp + fp, confidence) if (tp + fp) > 0 else None
    false_admit_cp = audit_module.clopper_pearson_upper(fp, fp + tn, confidence) if (fp + tn) > 0 else None
    overall_fp_cp = audit_module.clopper_pearson_upper(fp, n_gold, confidence) if n_gold > 0 else None
    primary_cp = admitted_cp if admitted_cp is not None else (false_admit_cp if false_admit_cp is not None else overall_fp_cp)

    return {
        "n_gold": n_gold,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "specificity": specificity,
        "youden_j": youden_j,
        "false_admit_rate": false_admit_rate,
        "admitted_error_rate": admitted_error_rate,
        "clopper_pearson_upper": primary_cp,
        "admitted_error_clopper_pearson_upper": admitted_cp,
        "false_admit_clopper_pearson_upper": false_admit_cp,
    }


def _build_calibration_recommendations(
    *,
    fp_details: Sequence[dict[str, Any]],
    fn_details: Sequence[dict[str, Any]],
    profile_dict: dict[str, Any] | None,
    grounder_names: Sequence[str],
    semantic_support_enabled: bool,
    on_fn_codes: dict[str, int],
) -> list[dict[str, Any]]:
    recommendations: list[dict[str, Any]] = []
    has_ref_grounder = any(name.startswith("reference-standard") for name in grounder_names)
    has_source_grounder = any(
        name in {"source-bytes", "literature", "evidence-library"} for name in grounder_names
    )

    if fp_details:
        fp_uses = sorted({str(d["requested_use"]) for d in fp_details})
        fp_cases = sorted({str(d["case_id"]) for d in fp_details})

        if not has_ref_grounder:
            recommendations.append({
                "id": "enable_reference_standard_backloop",
                "priority": "high",
                "category": "grounder",
                "target": "--reference-standard",
                "affected_uses": fp_uses,
                "affected_cases": fp_cases,
                "rationale": (
                    f"{len(fp_details)} human_gold rejected/overturned unit(s) were auto-admitted without "
                    "precedent back-loop grounding."
                ),
                "action": (
                    "Pass `--reference-standard <frozen_release_dir>` to `bioevidence validate` and "
                    "`bioevidence reference promote` so overturned human_gold claims and quotes emit BEV025."
                ),
            })

        # Profile policy checks on false admits
        if profile_dict is not None:
            uses_cfg = profile_dict.get("uses") or {}
            llm_permissive_uses: list[str] = []
            string_permissive_uses: list[str] = []
            unverified_type_gaps: dict[str, list[str]] = {}

            for u in fp_uses:
                u_cfg = uses_cfg.get(u)
                if not isinstance(u_cfg, dict):
                    continue
                if u_cfg.get("allow_llm_only"):
                    llm_permissive_uses.append(u)
                if u_cfg.get("allow_string_match_only"):
                    string_permissive_uses.append(u)
                req_types = list(u_cfg.get("required_evidence_types") or [])
                ver_types = set(u_cfg.get("verified_evidence_types") or [])
                missing_ver = [t for t in req_types if t not in ver_types]
                if missing_ver or not req_types:
                    unverified_type_gaps[u] = missing_ver or ["<declare required_evidence_types>"]

            if llm_permissive_uses:
                recommendations.append({
                    "id": "harden_allow_llm_only_false",
                    "priority": "high",
                    "category": "profile_policy",
                    "target": "allow_llm_only: false",
                    "affected_uses": sorted(llm_permissive_uses),
                    "affected_cases": sorted({
                        str(d["case_id"]) for d in fp_details if d["requested_use"] in llm_permissive_uses
                    }),
                    "rationale": (
                        f"Use(s) {sorted(llm_permissive_uses)} allow uncorroborated LLM-only evidence "
                        "(`allow_llm_only: true`), permitting false admissions."
                    ),
                    "action": "Set `allow_llm_only: false` in the profile use contract so LLM-only extractions trigger BEV008.",
                })

            if string_permissive_uses:
                recommendations.append({
                    "id": "harden_allow_string_match_only_false",
                    "priority": "medium",
                    "category": "profile_policy",
                    "target": "allow_string_match_only: false",
                    "affected_uses": sorted(string_permissive_uses),
                    "affected_cases": sorted({
                        str(d["case_id"]) for d in fp_details if d["requested_use"] in string_permissive_uses
                    }),
                    "rationale": (
                        f"Use(s) {sorted(string_permissive_uses)} allow string-match-only evidence "
                        "(`allow_string_match_only: true`)."
                    ),
                    "action": "Set `allow_string_match_only: false` in the profile use contract to trigger BEV009.",
                })

            if unverified_type_gaps or not has_source_grounder:
                recommendations.append({
                    "id": "require_verified_evidence_types",
                    "priority": "high",
                    "category": "profile_policy",
                    "target": "verified_evidence_types",
                    "affected_uses": sorted(unverified_type_gaps) or fp_uses,
                    "affected_cases": fp_cases,
                    "rationale": (
                        "False-admitted units rely on evidence types not enforced under `verified_evidence_types` "
                        "or evaluated without source-byte/quote grounders."
                    ),
                    "action": (
                        "List required evidence types under `verified_evidence_types` in the profile and run with "
                        "`--snapshot-dir` or `--evidence-library` so unverified quotes/rows fail closed with BEV020."
                    ),
                })

        if not semantic_support_enabled:
            recommendations.append({
                "id": "enable_semantic_support_check",
                "priority": "medium",
                "category": "grounder",
                "target": "--semantic-support",
                "affected_uses": fp_uses,
                "affected_cases": fp_cases,
                "rationale": (
                    "Byte-verified quotes can still express negated, hedged, or wrong-entity findings when "
                    "`--semantic-support` is disabled."
                ),
                "action": (
                    "Enable `--semantic-support` so hedged, negated, or scope-mismatched supporting quotes "
                    "emit BEV027 review findings."
                ),
            })

    if fn_details:
        fn_uses = sorted({str(d["requested_use"]) for d in fn_details})
        fn_cases = sorted({str(d["case_id"]) for d in fn_details})
        if any(code in on_fn_codes for code in ("BEV015", "BEV020")):
            recommendations.append({
                "id": "pin_missing_source_snapshots",
                "priority": "medium",
                "category": "grounding_coverage",
                "target": "--snapshot-dir",
                "affected_uses": fn_uses,
                "affected_cases": fn_cases,
                "rationale": (
                    "Human-admitted records were held back by BEV015/BEV020 because pinned source snapshots "
                    "or grounder quote verifications were unavailable."
                ),
                "action": "Run `bioevidence ground` or pin missing source snapshots in `--snapshot-dir`.",
            })
        if "BEV010" in on_fn_codes:
            recommendations.append({
                "id": "attach_human_acceptance_adjudications",
                "priority": "low",
                "category": "workflow",
                "target": "require_human_acceptance",
                "affected_uses": fn_uses,
                "affected_cases": fn_cases,
                "rationale": "Human-gold admitted units hit BEV010 because `require_human_acceptance: true` is active.",
                "action": "Attach explicit human `accept` adjudications for human-gated uses after review sign-off.",
            })

    return recommendations


def _render_calibration_markdown(report: dict[str, Any]) -> str:
    def _fmt_num(val: float | None) -> str:
        return "–" if val is None else f"{val:.4f}"

    def _fmt_pct(val: float | None) -> str:
        return "–" if val is None else f"{100.0 * val:.2f}%"

    conf_pct = f"{100.0 * report['confidence']:g}%"
    ds_title = f"`{report['dataset_id']}`" if report.get("dataset_id") else "`reference_standard`"
    if report.get("dataset_version"):
        ds_title += f" (`v{report['dataset_version']}`)"

    lines = [
        f"# Gold-Standard Calibration Report — {ds_title}",
        "",
        f"- **Evaluation mode**: `{report['evaluation_mode']}` (`method={report['method']}`, `split={report['split']}`)",
        f"- **Confidence level**: {conf_pct} (exact one-sided Clopper-Pearson upper error bound)",
        f"- **Calibrated at**: `{report['calibrated_at']}`",
        f"- **Sealed regression cases**: `{report['regression_cases_count']}` (`regression_cases.jsonl`)",
        "",
        "## Admission Calibration Metrics vs. `human_gold`",
        "",
        f"| Scope | n_gold | TP | FP (false admits) | TN | FN (false rejects) | Precision | Recall | Specificity | Youden's J | False-admit rate | Clopper-Pearson upper ({conf_pct}) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    rows_to_render = [("Overall", report["overall"])] + [
        (f"`{u}`", m) for u, m in sorted(report["by_use"].items())
    ]
    for label, m in rows_to_render:
        lines.append(
            f"| {label} | {m['n_gold']} | {m['tp']} | {m['fp']} | {m['tn']} | {m['fn']} | "
            f"{_fmt_num(m['precision'])} | {_fmt_num(m['recall'])} | {_fmt_num(m['specificity'])} | "
            f"{_fmt_num(m['youden_j'])} | {_fmt_pct(m['false_admit_rate'])} | {_fmt_pct(m['clopper_pearson_upper'])} |"
        )

    lines.extend(["", "## Rule-Code Hit Breakdown", ""])
    for bucket_key, title in [
        ("on_fp", "False Admits (`FP`)"),
        ("on_fn", "False Rejects / Blocks (`FN`)"),
        ("on_tn", "True Blocks / Quarantines (`TN`)"),
    ]:
        bucket = report["rule_code_breakdown"].get(bucket_key) or {}
        summary = ", ".join(f"`{k}` ({v})" for k, v in bucket.items()) if bucket else "none"
        lines.append(f"- **{title}**: {summary}")

    lines.extend(["", "## Actionable Hardening & Calibration Recommendations", ""])
    recs = report.get("recommendations") or []
    if not recs:
        lines.append("No false-admit or false-reject hardening gaps detected at current settings.")
    else:
        for rec in recs:
            uses_txt = ", ".join(f"`{u}`" for u in rec["affected_uses"])
            lines.append(
                f"- **[{rec['priority'].upper()}] `{rec['target']}`** ({rec['category']}; uses: {uses_txt}): "
                f"{rec['rationale']} *Action*: {rec['action']}"
            )

    return "\n".join(lines) + "\n"


def calibrate_reference_standard(
    reference_standard_path: Path | str | dict[str, Any],
    *,
    output_dir: Path | str,
    predictions_path: Path | str | None = None,
    records: Path | str | Sequence[Path | str | dict[str, Any]] | None = None,
    profile: str | Path = "general",
    schema_path: Path | None = None,
    grounders: Sequence[Any] = (),
    semantic_support: bool | SemanticSupportChecker = False,
    method: str | None = None,
    split: str | None = None,
    confidence: float = 0.95,
    calibrated_at: str | None = None,
    allow_unsealed: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Calibrate predictions or live candidate records against frozen `human_gold`.

    Writes `calibration_report.json`, `calibration_report.md`, and `regression_cases.jsonl`
    into `output_dir` and returns the calibration report dictionary.
    """
    if (predictions_path is None) == (records is None):
        raise ValueError("Supply exactly one of predictions_path or records for calibration")
    if not (0.0 < confidence < 1.0):
        raise ValueError("confidence must be strictly between 0 and 1")

    eff_split = (split or "all").strip()
    if eff_split not in {"all", "calibration", "development", "test"}:
        raise ValueError(f"Invalid split {eff_split!r}; expected 'all', 'calibration', 'development', or 'test'")

    out = Path(output_dir)
    report_json_path = out / "calibration_report.json"
    report_md_path = out / "calibration_report.md"
    regression_jsonl_path = out / "regression_cases.jsonl"
    if (
        report_json_path.exists() or report_md_path.exists() or regression_jsonl_path.exists()
    ) and not overwrite:
        raise ValueError(f"{out} already holds calibration artifacts; pass overwrite=True to replace")

    meta, all_gold, all_sv, all_revoked = _load_reference_standard_bundle(
        reference_standard_path, allow_unsealed=allow_unsealed
    )
    if not all_gold:
        raise ValueError("Reference standard contains no human_gold entries to calibrate against")
    backloop_probe = ReferenceStandardGrounder({
        "tiers": {"human_gold": all_gold, "source_verified": all_sv},
        "revoked_entries": all_revoked,
    })

    if eff_split == "all":
        selected_gold = list(all_gold)
    elif eff_split in {"calibration", "development"}:
        selected_gold = [e for e in all_gold if str(e.get("split") or "") in {"calibration", "development"}]
    else:
        selected_gold = [e for e in all_gold if str(e.get("split") or "") == "test"]

    if not selected_gold:
        raise ValueError(f"Reference standard contains no human_gold entries in split {eff_split!r}")

    effective_time = _now_iso(calibrated_at)
    eval_mode = "predictions" if predictions_path is not None else "records"
    profile_dict: dict[str, Any] | None = None
    grounder_names: list[str] = [getattr(g, "name", type(g).__name__) for g in grounders]
    sem_enabled = bool(semantic_support)

    # Map `(case_id, requested_use)` -> `(predicted_status, reason_codes, record_dict_or_None)`
    evaluated_units: dict[tuple[str, str], tuple[str, list[str], dict[str, Any] | None]] = {}
    effective_method = method.strip() if method and method.strip() else "validator"

    if predictions_path is not None:
        pred_p = Path(predictions_path)
        pred_rows = review_module.load_predictions(pred_p)
        methods_present = sorted({r["method"] for r in pred_rows})
        if method and method.strip():
            effective_method = method.strip()
            pred_rows = [r for r in pred_rows if r["method"] == effective_method]
            if not pred_rows:
                raise ValueError(f"No rows for method {effective_method!r} in {pred_p}")
        elif len(methods_present) == 1:
            effective_method = methods_present[0]
        else:
            raise ValueError(
                f"Multiple methods {methods_present} found in {pred_p}; specify method explicitly"
            )

        # Recover reason_codes if sibling maintainer/key.json is present
        reasons_from_key: dict[tuple[str, str], list[str]] = {}
        sibling_key = pred_p.parent / "key.json"
        if sibling_key.is_file():
            k_data = _parse_json_text(sibling_key.read_text(encoding="utf-8-sig"), str(sibling_key))
            if isinstance(k_data, dict) and isinstance(k_data.get("cases"), dict):
                for c_info in k_data["cases"].values():
                    if isinstance(c_info, dict) and nonblank(c_info.get("case_id")):
                        cid = str(c_info["case_id"])
                        r_map = c_info.get("reason_codes") or {}
                        if isinstance(r_map, dict):
                            for u_k, codes in r_map.items():
                                if isinstance(codes, list):
                                    reasons_from_key[(cid, str(u_k))] = [str(c) for c in codes]

        try:
            profile_dict = load_profile(profile_path(profile).read_bytes())
        except ValueError:
            profile_dict = None

        gold_by_unit = {(str(e["case_id"]), str(e["requested_use"])): e for e in selected_gold}
        for row in pred_rows:
            unit = (row["case_id"], row["requested_use"])
            g_entry = gold_by_unit.get(unit)
            if g_entry is None:
                continue
            if (
                nonblank(g_entry.get("record_sha256"))
                and row["record_sha256"] != g_entry["record_sha256"]
            ) or (
                nonblank(g_entry.get("profile_sha256"))
                and row["profile_sha256"] != g_entry["profile_sha256"]
            ):
                raise ValueError(
                    f"{unit}: prediction record_sha256 or profile_sha256 does not match frozen human_gold"
                )
            evaluated_units[unit] = (
                row["predicted_status"],
                reasons_from_key.get(unit, []),
                None,
            )
    else:
        assert records is not None
        loaded_records: list[dict[str, Any]] = []
        if isinstance(records, (str, Path)):
            loaded_records.extend(load_candidate_records(records))
        else:
            dict_batch: list[dict[str, Any]] = []
            for elem in records:
                if isinstance(elem, (str, Path)):
                    if dict_batch:
                        loaded_records.extend(load_candidate_records(dict_batch))
                        dict_batch = []
                    loaded_records.extend(load_candidate_records(elem))
                elif isinstance(elem, dict):
                    dict_batch.append(elem)
                else:
                    raise ValueError(f"Unsupported records element type: {type(elem).__name__}")
            if dict_batch:
                loaded_records.extend(load_candidate_records(dict_batch))

        if not loaded_records:
            raise ValueError("No candidate records found for calibration")

        validator = RecordValidator(
            profile=profile, schema_path=schema_path, grounders=grounders, semantic_support=semantic_support
        )
        profile_dict = validator._profile
        grounder_names = [g.name for g in validator.grounders]
        sem_enabled = validator.semantic_support is not None

        rec_by_sha: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
        rec_by_case_id: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
        for rec in loaded_records:
            r_sha = canonical_record_sha256(rec)
            if r_sha not in rec_by_sha:
                rep = validator.validate(rec)
                rec_by_sha[r_sha] = (rec, rep)
            else:
                rep = rec_by_sha[r_sha][1]
            cid = _case_id_for_record(rec, r_sha)
            rec_by_case_id[cid] = (rec, rep)

        for g_entry in selected_gold:
            cid = str(g_entry["case_id"])
            use = str(g_entry["requested_use"])
            g_sha = str(g_entry.get("record_sha256") or "")
            matched = rec_by_sha.get(g_sha) or rec_by_case_id.get(cid)
            if matched is None:
                continue
            rec_obj, rep_obj = matched
            dec_map = {str(d["use"]): d for d in (rep_obj.get("use_decisions") or [])}
            if use not in dec_map:
                rel = _relevant_findings_for_use(rep_obj, use)
                codes = sorted({str(f["rule_id"]) for f in rel}) or ["RECORD_INTEGRITY"]
                evaluated_units[(cid, use)] = (str(rep_obj["overall_status"]), codes, rec_obj)
            else:
                dec = dec_map[use]
                evaluated_units[(cid, use)] = (
                    str(dec["admission_status"]),
                    [str(c) for c in dec["reason_codes"]],
                    rec_obj,
                )

    missing_units = [
        (str(e["case_id"]), str(e["requested_use"]))
        for e in selected_gold
        if (str(e["case_id"]), str(e["requested_use"])) not in evaluated_units
    ]
    if missing_units:
        raise ValueError(
            f"Missing predictions or records for {len(missing_units)} human_gold unit(s), e.g. {missing_units[0]}"
        )

    overall_outcomes: list[tuple[bool, bool]] = []
    outcomes_by_use: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
    on_fp_counter: Counter[str] = Counter()
    on_fn_counter: Counter[str] = Counter()
    on_tn_counter: Counter[str] = Counter()

    fp_details: list[dict[str, Any]] = []
    fn_details: list[dict[str, Any]] = []
    regression_cases: list[dict[str, Any]] = []

    sorted_gold = sorted(
        selected_gold,
        key=lambda e: (str(e["case_id"]), str(e["requested_use"]), str(e.get("record_sha256") or "")),
    )

    for g_entry in sorted_gold:
        cid = str(g_entry["case_id"])
        use = str(g_entry["requested_use"])
        adm_label = str(g_entry["admission_label"])
        map_label = str(g_entry["mapping_label"])
        gold_pos = adm_label == "admitted" and map_label != "incorrect"

        pred_status, reason_codes, unit_record = evaluated_units[(cid, use)]
        pred_pos = pred_status == "admitted"

        overall_outcomes.append((gold_pos, pred_pos))
        outcomes_by_use[use].append((gold_pos, pred_pos))

        is_fp = (not gold_pos) and pred_pos
        is_fn = gold_pos and (not pred_pos)
        is_tn = (not gold_pos) and (not pred_pos)

        if is_fp:
            if reason_codes:
                on_fp_counter.update(reason_codes)
            else:
                on_fp_counter["NO_BLOCKING_RULE"] += 1
            methods = sorted({
                str(ev.get("extraction_method"))
                for ev in ((unit_record or {}).get("evidence_items") or [])
                if isinstance(ev, dict) and nonblank(ev.get("extraction_method"))
            })
            fp_details.append({
                "entry_id": g_entry.get("entry_id"),
                "case_id": cid,
                "requested_use": use,
                "record_sha256": g_entry.get("record_sha256"),
                "gold_admission_label": adm_label,
                "gold_mapping_label": map_label,
                "predicted_status": pred_status,
                "reason_codes": reason_codes,
                "extraction_methods": methods,
                "rationale": _entry_rationale(g_entry),
            })
        elif is_fn:
            if reason_codes:
                on_fn_counter.update(reason_codes)
            else:
                on_fn_counter["UNSPECIFIED_BLOCK"] += 1
            fn_details.append({
                "entry_id": g_entry.get("entry_id"),
                "case_id": cid,
                "requested_use": use,
                "record_sha256": g_entry.get("record_sha256"),
                "gold_admission_label": adm_label,
                "gold_mapping_label": map_label,
                "predicted_status": pred_status,
                "reason_codes": reason_codes,
            })
        elif is_tn:
            on_tn_counter.update(reason_codes)

        is_overturned = (
            g_entry.get("stratum") == "source_verified" and not gold_pos
        ) or adm_label == "rejected" or map_label == "incorrect"
        if is_fp or is_overturned:
            eid = str(g_entry.get("entry_id") or f"hg:{cid}:{use}")
            probe_rec = unit_record if unit_record is not None else (
                g_entry["record"] if isinstance(g_entry.get("record"), dict) else None
            )
            expected_rules: set[str] = set()
            if probe_rec is not None:
                expected_rules.update(
                    f.rule_id for f in backloop_probe.check(probe_rec) if use in f.blocking_uses
                )
            else:
                if "BEV019" in reason_codes:
                    expected_rules.add("BEV019")
                for u_val in g_entry.get("publication_uris") or []:
                    can_u = publication_identifier(str(u_val).strip()) or str(u_val).strip().lower()
                    for rev_e in backloop_probe._revoked_by_key.get(("uri", can_u), ()):
                        r_code, _ = backloop_probe._revocation_rule_and_message(rev_e, can_u)
                        expected_rules.add(r_code)
                for h_val in g_entry.get("source_hashes") or []:
                    h_norm = str(h_val).strip().lower()
                    for rev_e in backloop_probe._revoked_by_key.get(("sha256", h_norm), ()):
                        r_code, _ = backloop_probe._revocation_rule_and_message(rev_e, h_norm)
                        expected_rules.add(r_code)
                if adm_label == "rejected" or map_label == "incorrect":
                    expected_rules.add("BEV025")
            if not expected_rules:
                expected_rules.add("BEV025")

            reg_row: dict[str, Any] = {
                "regression_id": f"reg:{eid}",
                "entry_id": eid,
                "case_id": cid,
                "requested_use": use,
                "record_sha256": g_entry.get("record_sha256"),
                "profile_id": g_entry.get("profile_id"),
                "profile_sha256": g_entry.get("profile_sha256"),
                "gold_admission_label": adm_label,
                "gold_mapping_label": map_label,
                "gold_rationale": _entry_rationale(g_entry),
                "calibrated_predicted_status": pred_status,
                "is_false_admit": is_fp,
                "is_overturned_or_rejected": is_overturned,
                "expected_max_admission_status": "not_admitted",
                "expected_backloop_rule_ids": sorted(expected_rules),
                "statement": g_entry.get("statement") or (_statement_summary(unit_record) if unit_record else {}),
            }
            if probe_rec is not None:
                reg_row["record"] = probe_rec
            regression_cases.append(reg_row)

    def _sorted_counts(counter: Counter[str]) -> dict[str, int]:
        return dict(sorted(counter.items(), key=lambda kv: (-kv[1], kv[0])))

    on_fn_sorted = _sorted_counts(on_fn_counter)
    recommendations = _build_calibration_recommendations(
        fp_details=fp_details,
        fn_details=fn_details,
        profile_dict=profile_dict,
        grounder_names=grounder_names,
        semantic_support_enabled=sem_enabled,
        on_fn_codes=on_fn_sorted,
    )

    report: dict[str, Any] = {
        "contract_version": 1,
        "validator_version": __version__,
        "dataset_id": meta.get("dataset_id"),
        "dataset_version": meta.get("version"),
        "evaluation_mode": eval_mode,
        "method": effective_method,
        "split": eff_split,
        "confidence": confidence,
        "calibrated_at": effective_time,
        "grounders": grounder_names,
        "semantic_support_enabled": sem_enabled,
        "overall": _compute_binary_calibration_metrics(overall_outcomes, confidence=confidence),
        "by_use": {
            u: _compute_binary_calibration_metrics(outcomes_by_use[u], confidence=confidence)
            for u in sorted(outcomes_by_use)
        },
        "rule_code_breakdown": {
            "on_fp": _sorted_counts(on_fp_counter),
            "on_fn": on_fn_sorted,
            "on_tn": _sorted_counts(on_tn_counter),
        },
        "false_admits": fp_details,
        "false_rejects": fn_details,
        "recommendations": recommendations,
        "regression_cases_count": len(regression_cases),
    }

    out.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(report_json_path, report)
    _write_text_atomic(report_md_path, _render_calibration_markdown(report))
    _write_jsonl_atomic(regression_jsonl_path, regression_cases)
    return report
