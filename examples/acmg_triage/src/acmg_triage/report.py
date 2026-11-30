"""Reviewable evidence cards and stable UTF-8 exports."""

import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import NamedTemporaryFile

from .engine import Evaluation
from .evidence import ClaimAudit
from .models import Model

DISCLAIMER = (
    "Research and educational use only. Unsuitable for clinical diagnosis or patient management."
)


def _block(text: str) -> str:
    return "\n".join("> " + line for line in text.split("\n"))


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _audit(audit: ClaimAudit) -> list[str]:
    c, p = audit.claim, audit.passage
    checks = audit.bev["semantic_support"]["checks"]
    lines = [
        f"### {c.id} · {c.criterion}",
        "",
        f"**Proposition** {audit.bev_record['statement']['subject']['label']} {c.predicate} {c.outcome} ({c.scope}). Proposed weight {c.proposed_strength}.",
        "",
        "**Submitted quotation**",
        "",
        _block(c.quote) if c.quote else "(Missing quotation)",
        "",
    ]
    if p:
        lines.extend(
            [
                f"**Source** {p.title} · {p.uri} · version {p.version} · {p.locator}.",
                f"Retrieved {p.retrieved_at.isoformat()}. Source ID `{p.id}`. Frozen UTF-8 SHA-256 `{p.sha256}`.",
                "",
                "**Source passage**",
                "",
                _block(p.text),
                "",
                f"**Study** {p.subject}, {p.assembly}, {p.transcript}, {p.condition}. "
                f"Independence group `{p.independence_group}`. {p.study.model_dump_json()}",
                "",
            ]
        )
    else:
        lines.extend([f"**Source** {c.source_id} is absent from the catalog.", ""])
    q = audit.quote_check
    lines.extend(
        [
            f"Extraction method `{c.method}`. Citation captured {c.source_accessed_at.isoformat()}. "
            f"Submitted SHA-256 `{c.source_sha256}`.",
            f"EvidPort {q.evidport_version}. UTF-8 text character offsets {q.raw_span}. "
            f"Anchored sentence hashes {q.anchor_sentence_hashes}. "
            f"Quote hazards: {', '.join(q.hazards) or 'none'}.",
            f"BEV {audit.bev['validator_version']}, profile `{audit.bev['profile_id']}` "
            f"v{audit.bev['profile_version']}. Admission: {audit.bev['overall_status']}.",
        ]
    )
    lines.extend(f"Semantic support: {check['label']} ({check['reason']})." for check in checks)
    lines.extend(["", *[f"- {reason}" for reason in audit.reasons], ""])
    return lines


def evidence_card(result: Evaluation) -> str:
    case, score = result.case, result.score
    v = case.variant
    lines = [
        f"# Evidence card · {case.id}",
        "",
        DISCLAIMER,
        "",
        f"**{v.gene}** · {v.assembly} `{v.locus}` · {v.transcript} `{v.hgvs_c}` {v.hgvs_p or ''}",
        "",
        f"{case.disease.name} ({case.disease.inheritance}), {v.consequence}.",
        "",
        f"**Richards combining rules** {score.richards.value}  ",
        f"**Bayesian point class** {score.bayesian.value} ({score.points:+d} points)  ",
        f"**Model posterior** {score.posterior:.6f}, prior {score.prior:g}, odds multiplier {score.odds_multiplier_per_point:g} per point.",
        "",
        "Project point policy assigns Benign at −6. Tavtigian 2020 uses −7.",
        "",
        "## Counted criteria",
        "",
    ]
    if result.criteria:
        lines.extend(["| Criterion | Points | Basis | Claim |", "|---|---:|---|---|"])
        lines.extend(
            f"| {c.label} | {c.points:+d} | {_cell(c.reason)} | {_cell(', '.join(c.claim_ids)) or '—'} |"
            for c in result.criteria
        )
    else:
        lines.append("No criteria met.")
    if result.notes:
        lines.extend(["", *[f"- {note}" for note in result.notes]])
    for title, audits in [
        ("Quarantined literature claims", result.unverified_claims),
        ("Verified literature claims", result.verified_claims),
    ]:
        lines.extend(["", f"## {title} ({len(audits)})", ""])
        if not audits:
            lines.append("None.")
        for audit in audits:
            lines.extend(_audit(audit))
    lines.extend(
        [
            "",
            "## Case inputs",
            "",
            "Submitted disease policy, sequence annotations, population data "
            "and ClinVar assertions used for this evaluation.",
            "",
            "```json",
            json.dumps(
                case.model_dump(mode="json", exclude={"literature"}), indent=2, ensure_ascii=False
            ),
            "```",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def _write_files(files: dict[Path, str]) -> None:
    # Prepare every export before replacing an earlier report. Each rename is atomic.
    with ExitStack() as cleanup:
        staged = []
        for target, content in files.items():
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=target.parent, delete=False
            ) as stream:
                temporary = Path(stream.name)
                cleanup.callback(temporary.unlink, missing_ok=True)
                stream.write(content)
            staged.append((temporary, target))
        for temporary, target in staged:
            temporary.replace(target)


def write_evaluation(result: Evaluation, output: Path, markdown: Path) -> None:
    _write_files({output: result.model_dump_json(indent=2) + "\n", markdown: evidence_card(result)})


def write_json(path: Path, model: Model) -> None:
    _write_files({path: model.model_dump_json(indent=2) + "\n"})
