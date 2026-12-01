"""CLI entrypoint for the Biomedical LLM Hallucination Atlas."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from .audit import audit_all_claims, combine_final_audit, run_deterministic_claim_audit
from .explorer import write_web_atlas
from .figures import write_atlas_svgs
from .harvest import harvest_100_papers
from .llm_extract import run_all_300_extractions
from .models import AuditedClaim, PaperCorpusFile
from .scoring import write_results_artifacts

REPO_ROOT = Path(__file__).resolve().parents[2]


def load_corpus(data_dir: Path) -> PaperCorpusFile:
    return PaperCorpusFile.model_validate_json(
        (data_dir / "papers_100.json").read_text(encoding="utf-8")
    )


def load_audited_claims(jsonl_path: Path) -> list[AuditedClaim]:
    rows: list[AuditedClaim] = []
    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(AuditedClaim.model_validate_json(line))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="hallucination-atlas",
        description="Biomedical LLM Hallucination Atlas CLI",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_harv = sub.add_parser("harvest", help="Harvest and SHA-256-seal 100 Open Access PMC papers.")
    p_harv.add_argument("--data-dir", type=Path, default=REPO_ROOT / "data")
    p_harv.add_argument(
        "--scratch-dir",
        type=Path,
        default=Path(tempfile.gettempdir()) / "hallucination_atlas_runs",
    )
    p_harv.add_argument("--per-domain", type=int, default=20)

    p_run = sub.add_parser(
        "run-benchmark",
        help="Run 3-vendor wild extraction, EvidPort+BEV027 audit, cross-vendor adjudication, SVGs, and Web Atlas.",
    )
    p_run.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    p_run.add_argument(
        "--scratch-dir",
        type=Path,
        default=Path(tempfile.gettempdir()) / "hallucination_atlas_runs",
    )
    p_run.add_argument("--workers", type=int, default=6)
    p_run.add_argument("--timeout", type=int, default=150)

    p_build = sub.add_parser(
        "build-atlas",
        help="Deterministically rebuild summary JSON, 960px BCG-Green SVGs, and docs/index.html offline.",
    )
    p_build.add_argument("--repo-root", type=Path, default=REPO_ROOT)

    args = parser.parse_args(argv)

    if args.cmd == "harvest":
        corpus = harvest_100_papers(
            args.data_dir.resolve(),
            args.scratch_dir.resolve(),
            per_domain=args.per_domain,
        )
        print(f"Harvested and sealed {corpus.paper_count} Open Access PMC papers.")
        return 0

    if args.cmd == "run-benchmark":
        root = args.repo_root.resolve()
        scratch = args.scratch_dir.resolve()
        corpus = load_corpus(root / "data")
        claims = run_all_300_extractions(
            corpus.papers,
            scratch,
            workers_per_vendor=args.workers,
            timeout=args.timeout,
        )
        print(f"Extracted {len(claims)} claims across {len(corpus.papers)} papers × 3 vendors.", flush=True)
        audited = audit_all_claims(
            corpus.papers,
            claims,
            scratch,
            workers_per_vendor=args.workers,
            timeout=args.timeout,
        )
        summary = write_results_artifacts(
            corpus,
            root / "data" / "manifest.sha256.json",
            audited,
            root / "results",
        )
        write_atlas_svgs(root / "results" / "hallucination_atlas_summary.json", root / "docs" / "assets")
        write_web_atlas(corpus, summary, audited, root / "docs" / "index.html")
        print("Completed full benchmark, SVGs, and Web Atlas build.", flush=True)
        return 0

    if args.cmd == "build-atlas":
        root = args.repo_root.resolve()
        corpus = load_corpus(root / "data")
        paper_by_id = {p.paper_id: p for p in corpus.papers}
        existing_audited = load_audited_claims(root / "results" / "audited_claims.jsonl")
        # Deterministically re-run EvidPort + BEV027 offline and re-combine with pinned cross-vendor reviews
        rebuilt: list[AuditedClaim] = []
        for row in existing_audited:
            det = run_deterministic_claim_audit(paper_by_id[row.claim.paper_id], row.claim)
            rebuilt.append(combine_final_audit(row.claim, det, row.cross_vendor_adjudication))
        summary = write_results_artifacts(
            corpus,
            root / "data" / "manifest.sha256.json",
            rebuilt,
            root / "results",
        )
        write_atlas_svgs(root / "results" / "hallucination_atlas_summary.json", root / "docs" / "assets")
        write_web_atlas(corpus, summary, rebuilt, root / "docs" / "index.html")
        print(
            json.dumps(
                {
                    "total_claims": summary["overall"]["total_claims"],
                    "macro_defect_rate": summary["macro_3vendor_mean"]["hallucination_or_defect_rate"],
                    "macro_admitted_rate": summary["macro_3vendor_mean"]["admitted_rate"],
                }
            )
        )
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
