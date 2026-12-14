from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

from . import audit as audit_module
from . import reference as reference_module
from . import review as review_module
from .draft import build_record, draft_json_schema, load_draft
from .engine import default_schema_path, generate_json_schema, list_profiles, profile_path, validate_record
from .grounding import SnapshotStore, SourceBytesGrounder
from .identifiers import Assemblies, GeneGrounder, Genes, Ontology, OntologyGrounder, VariantGrounder
from .literature import CATALOG, LiteratureGrounder, ground_record, http_fetch


def _add_validation_flags(target: argparse.ArgumentParser) -> None:
    target.add_argument("--schema", type=Path, default=default_schema_path())
    target.add_argument("--profile", default="general", help="Built-in profile name or YAML file path")
    target.add_argument("--snapshot-dir", type=Path,
                        help="Directory of source snapshots named by SHA-256; recompute source hashes from them, "
                             "and check cited publications if it holds a literature.json from `ground`")
    target.add_argument("--evidence-library", type=Path,
                        help="Independent evidence library; exact original/version/quote and human original-page review")
    target.add_argument("--semantic-support", action="store_true",
                        help="Check whether source-verified quotes support the statement and route uncertainty to review")
    target.add_argument("--accept-independent-reading", action="store_true",
                        help="With --evidence-library: also accept an exact quotation that the text layer and an "
                             "independent OCR reading of the original page agree on; reported as such, not as human review")
    target.add_argument("--ontology", type=Path, action="append", default=[],
                        help="A pinned OBO release; check the ontology terms the record cites (repeatable)")
    target.add_argument("--term-root", action="append", default=[], metavar="KIND=CURIE",
                        help="Terms for this entity type or locator key must descend from CURIE, e.g. "
                             "cell_type=CL:0000000 (repeatable)")
    target.add_argument("--genes", type=Path, help="A pinned HGNC complete set (TSV); check human gene symbols")
    target.add_argument("--assembly-report", type=Path, action="append", default=[],
                        help="A pinned NCBI assembly report; check HGVS variants and genome builds (repeatable)")
    target.add_argument("--reference-standard", type=Path, action="append", default=[],
                        help="Frozen reference_standard.json release (dir or file) or reference_standard.jsonl ledger "
                             "for deterministic back-loop precedent checks (repeatable)")


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="bioevidence")
    commands = result.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="Validate one biological evidence record")
    validate.add_argument("input", type=Path)
    validate.add_argument("--output", type=Path)
    _add_validation_flags(validate)
    ground = commands.add_parser("ground", help="Resolve cited publications and pin their metadata and open-access "
                                                "full text (uses the network)")
    ground.add_argument("input", type=Path)
    ground.add_argument("--snapshot-dir", type=Path, required=True)
    ground.add_argument("--output", type=Path, required=True, help="The record with source hashes pinned")
    ground.add_argument("--email", help="Contact address for the resolvers' User-Agent (polite use)")
    ground.add_argument("--refresh", action="store_true", help="Resolve again even if already in the catalog")
    ground.add_argument("--resolver", choices=["europepmc", "ncbi"], default="europepmc",
                        help="Europe PMC (with Crossref for DOIs) or NCBI E-utilities")
    build = commands.add_parser("build", help="Expand a compact YAML/JSON draft into a full record")
    build.add_argument("draft", type=Path)
    build.add_argument("--output", type=Path)
    draft_schema = commands.add_parser("draft-schema", help="JSON Schema for drafts under one profile")
    draft_schema.add_argument("--profile", default="general", help="Built-in profile name or YAML file path")
    draft_schema.add_argument("--output", type=Path)
    generate = commands.add_parser("generate-schema", help="Generate JSON Schema from LinkML")
    generate.add_argument("--output", type=Path, required=True)
    generate.add_argument("--schema", type=Path, default=default_schema_path())
    commands.add_parser("profiles", help="List built-in profiles and their use contracts")

    review = commands.add_parser("review", help="Independent human review: agreement, adjudication, scoring")
    steps = review.add_subparsers(dest="step", required=True)
    check = steps.add_parser("check", help="Check annotations (and adjudications) against the protocol format")
    check.add_argument("annotations", type=Path)
    check.add_argument("--adjudications", type=Path)
    agree = steps.add_parser("agreement", help="Inter-reviewer agreement per use, before adjudication")
    agree.add_argument("annotations", type=Path)
    agree.add_argument("--output", type=Path)
    sheet = steps.add_parser("adjudication-sheet", help="Blank adjudication rows for every disagreement")
    sheet.add_argument("annotations", type=Path)
    sheet.add_argument("--output", type=Path, required=True)
    sheet.add_argument("--min-reviewers", type=int, default=2)
    scoring = steps.add_parser("score", help="Compare predictions with the resolved reference labels")
    scoring.add_argument("--annotations", type=Path, required=True)
    scoring.add_argument("--adjudications", type=Path, required=True)
    scoring.add_argument("--predictions", type=Path, required=True)
    scoring.add_argument("--split", default="test", choices=sorted(review_module.SPLITS))
    scoring.add_argument("--min-reviewers", type=int, default=2)
    scoring.add_argument("--output", type=Path)
    frozen = steps.add_parser("freeze", help="Write a frozen manifest for a completed reference set")
    frozen.add_argument("--manifest", type=Path, required=True, help="Draft manifest to complete")
    frozen.add_argument("--annotations", type=Path, required=True)
    frozen.add_argument("--adjudications", type=Path, required=True)
    frozen.add_argument("--file", type=Path, action="append", default=[], help="Extra file to hash (repeatable)")
    frozen.add_argument("--dataset-id", required=True)
    frozen.add_argument("--version", required=True)
    frozen.add_argument("--frozen-at", required=True, help="ISO 8601 time of the freeze")
    frozen.add_argument("--min-reviewers", type=int, default=2)
    frozen.add_argument("--output", type=Path, required=True)
    sample = steps.add_parser("audit-sample", help="Seeded random sample of auto-admitted records for an expert audit")
    sample.add_argument("--predictions", type=Path, required=True)
    sample.add_argument("--method", required=True, help="The method whose routes are audited")
    sample.add_argument("--use", required=True, help="The requested use whose admissions are audited")
    size = sample.add_mutually_exclusive_group(required=True)
    size.add_argument("--size", type=int, help="Admitted records to audit")
    size.add_argument("--target", type=float,
                      help="Audit enough admitted records to bound their error rate below this if none is wrong")
    sample.add_argument("--confidence", type=float, default=0.95)
    sample.add_argument("--controls", type=int, default=0,
                        help="Records from the other routes to mix in, so auditors cannot tell the routes apart")
    sample.add_argument("--seed", type=int, required=True)
    sample.add_argument("--profile-id", required=True)
    sample.add_argument("--split", default="test", choices=sorted(review_module.SPLITS))
    sample.add_argument("--output-dir", type=Path, required=True,
                        help="Writes audit_sheet.csv for the auditors and audit_manifest.json, which stays with you")
    audited = steps.add_parser("audit-score", help="Error rate of each route, with an exact upper bound")
    audited.add_argument("--manifest", type=Path, required=True)
    audited.add_argument("--annotations", type=Path, required=True)
    audited.add_argument("--adjudications", type=Path)
    audited.add_argument("--min-reviewers", type=int, default=1)
    audited.add_argument("--confidence", type=float, default=0.95)
    audited.add_argument("--output", type=Path)

    reference = commands.add_parser(
        "reference",
        help="Two-tier reference & gold-standard engine (source_verified ledger + blinded human_gold kit)",
    )
    ref_steps = reference.add_subparsers(dest="ref_step", required=True)

    ref_build = ref_steps.add_parser(
        "build", help="Build a fresh source_verified ledger and review queue from records or drafts"
    )
    ref_build.add_argument("input", type=Path)
    ref_build.add_argument("--output-dir", type=Path, required=True)
    ref_build.add_argument("--group-key", help="Optional field path or alias for group_id")
    ref_build.add_argument("--require-grounding", action=argparse.BooleanOptionalAction, default=None)
    ref_build.add_argument("--recorded-at", help="Optional ISO 8601 timestamp for reproducible manifests")
    ref_build.add_argument("--overwrite", action="store_true")
    _add_validation_flags(ref_build)

    ref_promote = ref_steps.add_parser(
        "promote",
        help="Idempotently promote new source_verified entries and auto-revoke retracted/drifted entries",
    )
    ref_promote.add_argument("input", nargs="?", type=Path, default=None)
    ref_promote.add_argument("--output-dir", type=Path, required=True)
    ref_promote.add_argument("--group-key", help="Optional field path or alias for group_id")
    ref_promote.add_argument("--require-grounding", action=argparse.BooleanOptionalAction, default=None)
    ref_promote.add_argument("--recorded-at", help="Optional ISO 8601 timestamp for reproducible manifests")
    _add_validation_flags(ref_promote)

    ref_init = ref_steps.add_parser(
        "init-gold",
        help="Generate a strictly blinded, group-leakage-free human review packet and maintainer key",
    )
    ref_init.add_argument("input", type=Path)
    ref_init.add_argument("--output-dir", type=Path, required=True)
    ref_init.add_argument("--project-name", default="")
    ref_init.add_argument("--seed", type=int, default=20261001)
    ref_init.add_argument("--review-size", type=int, default=50)
    ref_init.add_argument("--control-ratio", type=float, default=0.25)
    ref_init.add_argument("--calibration-size", type=int, default=10)
    ref_init.add_argument("--group-key", help="Optional field path or alias for group_id")
    ref_init.add_argument("--method", default="validator", help="Method name recorded in predictions.csv")
    ref_init.add_argument("--require-grounding", action=argparse.BooleanOptionalAction, default=None)
    ref_init.add_argument("--overwrite", action="store_true")
    _add_validation_flags(ref_init)

    ref_import = ref_steps.add_parser(
        "import-annotations",
        help="Unblind returned reviewer annotations using maintainer/key.json into canonical annotations.csv",
    )
    ref_import.add_argument("annotations", type=Path)
    ref_import.add_argument("--key", type=Path, required=True)
    ref_import.add_argument("--output", type=Path, required=True)
    ref_import.add_argument("--reviewer-id")
    ref_import.add_argument("--qualification", "--reviewer-qualification", dest="qualification")
    ref_import.add_argument("--annotated-at")

    ref_freeze = ref_steps.add_parser(
        "freeze",
        help="Freeze a SHA-256-sealed two-tier release combining human_gold and active source_verified entries",
    )
    ref_freeze.add_argument("--output-dir", type=Path, required=True)
    ref_freeze.add_argument("--dataset-id", required=True)
    ref_freeze.add_argument("--version", required=True)
    ref_freeze.add_argument("--frozen-at", help="ISO 8601 freeze timestamp (defaults to UTC now)")
    ref_freeze.add_argument("--ledger", type=Path, help="Ledger directory or reference_standard.jsonl")
    ref_freeze.add_argument("--annotations", type=Path, help="Canonical human annotations.csv")
    ref_freeze.add_argument("--adjudications", type=Path, help="Canonical adjudications.csv")
    ref_freeze.add_argument("--draft-manifest", type=Path, help="Optional maintainer/manifest.draft.json")
    ref_freeze.add_argument("--key", type=Path, help="Optional maintainer/key.json")
    ref_freeze.add_argument("--min-reviewers", type=int, default=2)
    ref_freeze.add_argument("--audit-manifest", type=Path, help="Optional audit_manifest.json")
    ref_freeze.add_argument("--audit-annotations", type=Path, help="Optional audit annotations CSV")
    ref_freeze.add_argument("--audit-adjudications", type=Path, help="Optional audit adjudications CSV")
    ref_freeze.add_argument("--audit-min-reviewers", type=int, default=1)
    ref_freeze.add_argument("--audit-confidence", type=float, default=0.95)
    ref_freeze.add_argument("--file", type=Path, action="append", default=[], help="Extra file to hash (repeatable)")
    ref_freeze.add_argument("--overwrite", action="store_true")

    ref_calibrate = ref_steps.add_parser(
        "calibrate",
        help="Calibrate predictions or live records against frozen human_gold and export sealed regression cases",
    )
    ref_calibrate.add_argument(
        "reference",
        nargs="?",
        type=Path,
        default=None,
        help="Frozen reference_standard.json file or release directory containing human_gold entries",
    )
    cal_source = ref_calibrate.add_mutually_exclusive_group(required=True)
    cal_source.add_argument("--predictions", type=Path, help="Predictions CSV to calibrate against human_gold")
    cal_source.add_argument(
        "--records",
        type=Path,
        nargs="+",
        action="extend",
        help="Candidate record/draft file(s) or directory(ies) to live-evaluate against --profile and grounders",
    )
    ref_calibrate.add_argument("--output-dir", type=Path, required=True)
    ref_calibrate.add_argument("--confidence", type=float, default=0.95)
    ref_calibrate.add_argument("--method", help="Method name to select when --predictions holds multiple methods")
    ref_calibrate.add_argument(
        "--split",
        choices=["all", "calibration", "development", "test"],
        default="all",
        help="Evaluate all human_gold units (default) or restrict to one split",
    )
    ref_calibrate.add_argument("--calibrated-at", help="Optional ISO 8601 timestamp for reproducible reports")
    ref_calibrate.add_argument("--overwrite", action="store_true")
    _add_validation_flags(ref_calibrate)
    return result


def _unique_object(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        record[key] = value
    return record


def _invalid_constant(value):
    raise ValueError(f"Non-finite JSON constant is not supported: {value}")


MAX_JSON_DEPTH = 100


def _check_depth(value) -> None:
    """Reject over-nested input explicitly; the parser's own recursion limit varies by platform."""
    stack = [(value, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_JSON_DEPTH:
            raise ValueError(f"JSON nesting exceeds {MAX_JSON_DEPTH} levels")
        children = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
        stack.extend((child, depth + 1) for child in children if isinstance(child, (dict, list)))


def _write_json(path: Path, value: dict) -> None:
    """Replace the report only after the complete UTF-8 payload is written."""
    payload = json.dumps(value, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, delete=False) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _construct_grounders(args) -> tuple[list[Any], Any]:
    if args.accept_independent_reading and not args.evidence_library:
        raise ValueError("--accept-independent-reading requires --evidence-library")
    grounders: list[Any] = []
    library_grounder: Any = None
    if args.snapshot_dir:
        grounders.append(SourceBytesGrounder(SnapshotStore.from_directory(args.snapshot_dir)))
        if (args.snapshot_dir / CATALOG).exists():
            grounders.append(LiteratureGrounder.from_directory(args.snapshot_dir))
    if args.evidence_library:
        from .evidence_library import EvidenceLibraryGrounder
        # Passed only when asked for, so library adapters without the option keep working unchanged.
        route = {"accept_independent_reading": True} if args.accept_independent_reading else {}
        library_grounder = EvidenceLibraryGrounder(args.evidence_library, **route)
        grounders.append(library_grounder)
    if args.ontology:
        roots: dict[str, list[str]] = {}
        for rule in args.term_root:
            kind, _, curie = rule.partition("=")
            if not kind or not curie:
                raise ValueError(f"--term-root must be KIND=CURIE, not {rule!r}")
            roots.setdefault(kind, []).append(curie)
        grounders.append(OntologyGrounder([Ontology.from_obo(path.read_bytes()) for path in args.ontology], roots,
                                          locator_keys=list(roots)))
    if args.genes:
        grounders.append(GeneGrounder(Genes.from_hgnc(args.genes.read_bytes(), args.genes.name)))
    if args.assembly_report:
        grounders.append(VariantGrounder(Assemblies.from_reports(path.read_bytes() for path in args.assembly_report)))
    for ref_path in getattr(args, "reference_standard", None) or []:
        grounders.append(reference_module.ReferenceStandardGrounder(ref_path))
    return grounders, library_grounder


def _protect_output_dir(output_dir: Path, protected: list[Path], evidence_library: Path | None = None) -> None:
    resolved_out = output_dir.resolve()
    protected_resolved = {p.resolve() for p in protected}
    if resolved_out in protected_resolved:
        raise ValueError("Output directory must not overwrite an input, schema, or profile")
    for p_res in protected_resolved:
        if resolved_out.is_relative_to(p_res) and p_res.is_dir():
            raise ValueError("Output directory must not lie inside an input directory")
    if evidence_library and resolved_out.is_relative_to(evidence_library.resolve()):
        raise ValueError("Output must be outside the read-only evidence library")


def _reference(args) -> int:
    rf = reference_module
    step = args.ref_step
    if step == "import-annotations":
        result = rf.import_blinded_annotations(
            args.annotations,
            key_path=args.key,
            output_path=args.output,
            reviewer_id=args.reviewer_id,
            reviewer_qualification=args.qualification,
            annotated_at=args.annotated_at,
        )
        print(
            f"Imported {result['imported_rows']} annotation row(s) ({result['skipped_blank_rows']} blank skipped) "
            f"into {result['output_path']} ({result['total_rows']} total)"
        )
        return 0

    if step == "freeze":
        frozen = rf.freeze_reference_standard(
            output_dir=args.output_dir,
            dataset_id=args.dataset_id,
            version=args.version,
            frozen_at=args.frozen_at,
            ledger_path=args.ledger,
            annotations_path=args.annotations,
            adjudications_path=args.adjudications,
            draft_manifest_path=args.draft_manifest,
            key_path=args.key,
            min_reviewers=args.min_reviewers,
            audit_manifest_path=args.audit_manifest,
            audit_annotations_path=args.audit_annotations,
            audit_adjudications_path=args.audit_adjudications,
            audit_min_reviewers=args.audit_min_reviewers,
            audit_confidence=args.audit_confidence,
            extra_files=args.file,
            overwrite=args.overwrite,
        )
        tc = frozen["tier_counts"]
        print(
            f"Frozen {frozen['dataset_id']} v{frozen['version']}: "
            f"human_gold={tc['human_gold']}, source_verified={tc['source_verified']} "
            f"({frozen['reference_type']})"
        )
        return 0

    if step == "calibrate":
        target_ref = args.reference
        if target_ref is None:
            if args.predictions is not None and len(args.reference_standard) == 1:
                target_ref = args.reference_standard[0]
            else:
                raise ValueError(
                    "Supply the frozen reference_standard.json path or release directory to calibrate against"
                )
        selected_profile = profile_path(args.profile)
        cal_protected: list[Path] = [target_ref, args.schema, selected_profile, default_schema_path()]
        if args.predictions is not None:
            cal_protected.append(args.predictions)
        if args.records:
            cal_protected.extend(args.records)
        cal_protected.extend(args.reference_standard or [])
        _protect_output_dir(args.output_dir, cal_protected, args.evidence_library)
        cal_grounders, _ = _construct_grounders(args) if args.records else ([], None)
        report = rf.calibrate_reference_standard(
            target_ref,
            output_dir=args.output_dir,
            predictions_path=args.predictions,
            records=args.records,
            profile=args.profile,
            schema_path=args.schema,
            grounders=cal_grounders,
            semantic_support=args.semantic_support,
            method=args.method,
            split=args.split,
            confidence=args.confidence,
            calibrated_at=args.calibrated_at,
            overwrite=args.overwrite,
        )
        ov = report["overall"]
        print(
            f"Calibrated against {ov['n_gold']} human_gold unit(s) in {args.output_dir}: "
            f"tp={ov['tp']}, fp={ov['fp']}, tn={ov['tn']}, fn={ov['fn']}, "
            f"regression_cases={report['regression_cases_count']}"
        )
        return 0

    selected_profile = profile_path(args.profile)
    protected = [args.schema, selected_profile, default_schema_path()]
    if args.input is not None:
        protected.append(args.input)
    for ref_p in args.reference_standard or []:
        if step != "promote" or (ref_p.is_dir() and (ref_p / "reference_standard.json").exists()) or ref_p.suffix.lower() == ".json":
            protected.append(ref_p)
    _protect_output_dir(args.output_dir, protected, args.evidence_library)
    grounders, _ = _construct_grounders(args)

    if step == "build":
        manifest = rf.build_reference_standard(
            args.input,
            output_dir=args.output_dir,
            profile=args.profile,
            schema_path=args.schema,
            grounders=grounders,
            semantic_support=args.semantic_support,
            require_grounding=args.require_grounding,
            group_key=args.group_key,
            recorded_at=args.recorded_at,
            overwrite=args.overwrite,
        )
        c = manifest["counts"]
        print(
            f"Built source_verified ledger in {args.output_dir}: "
            f"active={c['active']}, revoked={c['revoked']}, review_queue={c['review_queue']}"
        )
        return 0

    if step == "promote":
        manifest = rf.promote_reference_standard(
            args.input,
            output_dir=args.output_dir,
            profile=args.profile,
            schema_path=args.schema,
            grounders=grounders,
            semantic_support=args.semantic_support,
            require_grounding=args.require_grounding,
            group_key=args.group_key,
            recorded_at=args.recorded_at,
        )
        c = manifest["counts"]
        print(
            f"Promoted source_verified ledger in {args.output_dir}: "
            f"active={c['active']}, revoked={c['revoked']}, review_queue={c['review_queue']}"
        )
        return 0

    summary = rf.init_gold_packet(
        args.input,
        output_dir=args.output_dir,
        profile=args.profile,
        schema_path=args.schema,
        grounders=grounders,
        semantic_support=args.semantic_support,
        require_grounding=args.require_grounding,
        project_name=args.project_name,
        seed=args.seed,
        review_size=args.review_size,
        control_ratio=args.control_ratio,
        calibration_size=args.calibration_size,
        group_key=args.group_key,
        method_name=args.method,
        overwrite=args.overwrite,
    )
    c = summary["counts"]
    print(
        f"Initialized blinded gold packet in {args.output_dir}: "
        f"{c['cases']} cases ({c['quarantined']} quarantined, {c['source_verified']} controls; "
        f"{c['development']} calibration, {c['test']} test)"
    )
    return 0


def _run(args) -> int:
    if args.command == "generate-schema":
        if args.output.resolve() in {args.schema.resolve(), default_schema_path().resolve()}:
            raise ValueError("Output must not overwrite the schema")
        _write_json(args.output, generate_json_schema(args.schema))
        return 0

    if args.command == "profiles":
        print(json.dumps(list_profiles(), indent=2))
        return 0

    if args.command == "review":
        return _review(args)

    if args.command == "reference":
        return _reference(args)

    if args.command in {"build", "draft-schema"}:
        if args.command == "build":
            if args.output and args.output.resolve() == args.draft.resolve():
                raise ValueError("Output must not overwrite the draft")
            draft = load_draft(args.draft)
            _check_depth(draft)
            result = build_record(draft, base_dir=args.draft.parent)
        else:
            result = draft_json_schema(args.profile)
        if args.output:
            _write_json(args.output, result)
        else:
            print(json.dumps(result, indent=2))
        return 0

    if args.command == "ground":
        if args.output.resolve() == args.input.resolve():
            raise ValueError("Output must not overwrite the input record")
        record = json.loads(args.input.read_text(encoding="utf-8-sig"),
                            object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
        _check_depth(record)
        grounded, catalog = ground_record(record, args.snapshot_dir, http_fetch(args.email), refresh=args.refresh,
                                          resolver=args.resolver)
        _write_json(args.output, grounded)
        print(f"{len(catalog['works'])} publication(s) in {args.snapshot_dir / CATALOG}")
        return 0

    selected_profile = profile_path(args.profile)
    protected = [args.input, args.schema, selected_profile, default_schema_path(), *(args.reference_standard or [])]
    if args.accept_independent_reading and not args.evidence_library:
        raise ValueError("--accept-independent-reading requires --evidence-library")
    if args.output and args.output.resolve() in {p.resolve() for p in protected}:
        raise ValueError("Output must not overwrite an input, schema, or profile")
    if args.evidence_library and args.output and args.output.resolve().is_relative_to(args.evidence_library.resolve()):
        raise ValueError("Validation output must be outside the read-only evidence library")
    record = json.loads(args.input.read_text(encoding="utf-8-sig"),
                        object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
    _check_depth(record)
    grounders, library_grounder = _construct_grounders(args)
    report = validate_record(record, schema_path=args.schema, profile=args.profile, grounders=grounders,
                             semantic_support=args.semantic_support)
    if library_grounder is not None:
        report["evidence_library"] = {"contract_version": 1, "checks": library_grounder.last_checks,
                                      "independent_reading_accepted": bool(args.accept_independent_reading),
                                      "scientifically_verified": False}
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        _write_json(args.output, report)
    else:
        print(rendered, end="")
    if report["overall_status"] == "rejected":
        return 1
    if report["overall_status"] == "review_required":
        return 2
    return 0


def _audit_sample(args) -> int:
    rv, au = review_module, audit_module
    size = args.size if args.size is not None else au.sample_size(args.target, args.confidence)
    sheet_path, manifest_path = args.output_dir / "audit_sheet.csv", args.output_dir / "audit_manifest.json"
    if sheet_path.exists() or manifest_path.exists():
        raise ValueError(f"{args.output_dir} already holds an audit; refusing to overwrite it")
    sheet, manifest = au.audit_sample(rv.load_predictions(args.predictions), method=args.method, use=args.use,
                                      size=size, seed=args.seed, profile_id=args.profile_id, controls=args.controls,
                                      split=args.split, confidence=args.confidence,
                                      predictions_sha256=rv.sha256_file(args.predictions))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    rv.write_csv(sheet_path, sheet, rv.ANNOTATION_COLUMNS + rv.OPTIONAL_ANNOTATION_COLUMNS)
    _write_json(manifest_path, manifest)
    picked = manifest["sample"]
    print(f"{len(sheet)} records to audit ({picked['admitted']} auto-admitted, {picked['controls']} controls) in "
          f"{sheet_path}. If none of the auto-admitted is wrong, their error rate is below "
          f"{100 * manifest['if_no_errors_admitted_error_below']:.2f}% at {100 * args.confidence:g}% "
          f"confidence. Keep {manifest_path.name} from the auditors.")
    return 0


def _review(args) -> int:
    rv = review_module
    if args.step == "audit-sample":
        return _audit_sample(args)
    annotations = rv.load_annotations(args.annotations)
    if args.step == "check":
        adjudications = rv.load_adjudications(args.adjudications, annotations) if args.adjudications else []
        units = {(a["case_id"], a["requested_use"]) for a in annotations}
        print(f"OK: {len(annotations)} annotations, {len(units)} case-use units, "
              f"{len({a['reviewer_id'] for a in annotations})} reviewers, {len(adjudications)} adjudications")
        return 0
    if args.step == "agreement":
        report = rv.agreement(annotations)
        if args.output:
            _write_json(args.output, report)
        print(rv.render_agreement(report), end="")
        return 0
    if args.step == "adjudication-sheet":
        if args.output.exists():
            raise ValueError(f"{args.output} exists; refusing to overwrite adjudication work")
        rows, incomplete = rv.adjudication_sheet(annotations, min_reviewers=args.min_reviewers)
        rv.write_csv(args.output, rows, rv.ADJUDICATION_COLUMNS)
        print(f"{len(rows)} disagreement(s) to adjudicate; {len(incomplete)} unit(s) with too few reviews")
        return 0
    adjudications = rv.load_adjudications(args.adjudications, annotations) if args.adjudications else []
    final = rv.resolve(annotations, adjudications, min_reviewers=args.min_reviewers)
    if args.step == "audit-score":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        report = audit_module.audit_score(manifest, final, annotations, confidence=args.confidence)
        if args.output:
            _write_json(args.output, report)
        print(audit_module.render_audit(report), end="")
        return 0
    if args.step == "score":
        report = rv.score(final, rv.load_predictions(args.predictions), split=args.split)
        if args.output:
            _write_json(args.output, report)
        print(rv.render_score(report), end="")
        return 0
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    files = [args.annotations, args.adjudications, *args.file]
    if args.output.resolve() in {f.resolve() for f in [args.manifest, *files]}:
        raise ValueError("Output must not overwrite an input")
    frozen = rv.freeze(manifest, final, annotations, files, dataset_id=args.dataset_id,
                       version=args.version, frozen_at=args.frozen_at)
    _write_json(args.output, frozen)
    print(f"Frozen {frozen['reviewed_case_use_count']} case-use labels from "
          f"{frozen['independent_human_reviewer_count']} reviewers ({frozen['reference_type']})")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return _run(args)
    except (OSError, UnicodeError, ValueError, RecursionError, yaml.YAMLError) as exc:
        print(json.dumps({"error": "input_or_execution_error", "message": str(exc)}), file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
