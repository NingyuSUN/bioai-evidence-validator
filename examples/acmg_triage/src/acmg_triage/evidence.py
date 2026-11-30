"""Bridge pinned local passages to EvidPort and BEV's quote-grounder protocol."""

from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from typing import Any

from evidport.memory import quote_sentence_hashes
from evidport.quoting import sentences
from evidport.verification import collapsed_positions, compute_quote_hazards
from pydantic import computed_field

from bioevidence_validator.engine import Finding, RecordValidator
from bioevidence_validator.grounding import finding

from .models import Case, Claim, Criterion, Model
from .studies import Catalog, Passage, assess_study

PROFILE = Path(__file__).parent / "data" / "triage-profile.yaml"


class QuoteCheck(Model):
    raw_span: tuple[int, int] | None
    collapsed_span: tuple[int, int] | None
    anchor_sentence_hashes: list[str]
    hazards: list[str]
    exact_sentence: bool
    evidport_version: str


def inspect_quote(source: Passage | None, quote: str) -> QuoteCheck:
    text = source.text if source else ""
    collapsed = " ".join(text.split())
    wanted = " ".join(quote.split())
    anchors = quote_sentence_hashes(text, quote, require_match=False) if wanted else []
    spans = [(a, b) for a, b in sentences(text) if collapsed[a:b] == wanted]
    raw = None
    if quote.strip() and quote == quote.strip() and text.count(quote) == 1 and len(spans) == 1:
        start = text.index(quote)
        end = start + len(quote)
        positions = collapsed_positions(text)
        if (positions[start], positions[end - 1] + 1) == spans[0] and anchors == [
            sha256(wanted.encode()).hexdigest()
        ]:
            raw = (start, end)
    span = spans[0] if raw else None
    block: dict[str, object] = {"text": text}
    if source:
        for field in ("symbol_font_spans", "superscripts"):
            runs = getattr(source, field)
            if runs is not None or source.format == "native_text":
                block[field] = runs or []
    hazards = compute_quote_hazards(block, span=span)
    return QuoteCheck(
        raw_span=raw,
        collapsed_span=span,
        anchor_sentence_hashes=anchors,
        exact_sentence=raw is not None,
        hazards=hazards["codes"],
        evidport_version=version("evidport"),
    )


class PassageGrounder:
    """BEV asks for item IDs only after their pinned quotation is checked."""

    name = "pinned-passage-evidport"

    def __init__(self, catalog: Catalog) -> None:
        self.sources = {p.id: p for p in catalog.passages}

    def check_with_verified_quotes(self, record: dict[str, Any]) -> tuple[list[Finding], set[str]]:
        ref = record["source_artifacts"][0]
        item = record["evidence_items"][0]
        source = self.sources.get(ref["id"])
        quote = inspect_quote(source, item.get("extracted_text", ""))
        path = "$.source_artifacts[0]"
        if source is None:
            problem = finding(record, "BEV015", "Passage absent from supplied catalog.", path)
        elif (
            ref["sha256"] != source.sha256
            or sha256(source.text.encode()).hexdigest() != source.sha256
        ):
            problem = finding(
                record, "BEV014", "Claim pin, catalog pin and UTF-8 source bytes disagree.", path
            )
        elif not quote.exact_sentence or quote.hazards:
            message = "Expected one complete verbatim sentence at the cited location."
            if quote.hazards:
                message = "EvidPort quote hazards: " + ", ".join(quote.hazards)
            problem = finding(record, "BEV017", message, "$.evidence_items[0].extracted_text")
        else:
            return [], {item["id"]}
        return [problem], set()


class ClaimAudit(Model):
    claim: Claim
    passage: Passage | None
    quote_check: QuoteCheck
    bev_record: dict[str, Any]
    bev: dict[str, Any]
    reasons: list[str]
    criterion: Criterion | None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def bev_codes(self) -> list[str]:
        return sorted({f["rule_id"] for f in self.bev["findings"]})


def _record(case: Case, claim: Claim, source: Passage | None) -> dict[str, Any]:
    # Keeping the original source pin here is essential. Replacing it with a newly
    # computed hash would hide changes between extraction and evaluation.
    source_ref = {
        "id": claim.source_id,
        "title": source.title if source else claim.source_id,
        "source_type": "publication",
        "version": source.version if source else "unresolved",
        "retrieved_at": claim.source_accessed_at.isoformat(),
        "sha256": claim.source_sha256,
    }
    if source:
        source_ref["uri"] = source.uri
    return {
        "record_id": claim.id,
        "profile_id": "acmg-literature-triage",
        "requested_uses": ["research_summary"],
        "source_artifacts": [source_ref],
        "statement": {
            "id": "triage:statement",
            "statement_status": "proposed",
            "subject": {
                "id": "triage:allele",
                "label": source.reported_subject
                if source and source.reported_subject
                else case.variant.subject,
                "entity_type": "sequence_variant",
            },
            "predicate": claim.predicate,
            "object": {
                "id": "triage:result",
                "label": claim.outcome,
                "entity_type": "study_outcome",
            },
            "scope": [claim.scope],
            "evidence_lines": [
                {"id": "triage:line", "direction": "supports", "evidence_item_ids": [claim.id]}
            ],
        },
        "evidence_items": [
            {
                "id": claim.id,
                "source_artifact_id": claim.source_id,
                "locator": source.locator if source else "unresolved",
                "evidence_type": "study_result",
                "extraction_method": claim.method,
                "extracted_text": claim.quote,
                "scope": [claim.scope],
            }
        ],
    }


class EvidenceGate:
    def __init__(self, catalog: Catalog) -> None:
        self.grounder = PassageGrounder(catalog)
        self.validator = RecordValidator(
            profile=PROFILE, grounders=[self.grounder], semantic_support=True
        )

    def check(self, case: Case, claim: Claim) -> ClaimAudit:
        source = self.grounder.sources.get(claim.source_id)
        record = _record(case, claim, source)
        report = self.validator.validate(record)
        # Wall-clock validation time is transport metadata. Preserve all decision inputs and hashes.
        report.pop("validated_at", None)
        semantic = report["semantic_support"]
        checks = semantic["checks"]
        reasons = [f"{f['rule_id']} {f['message']}" for f in report["findings"]]
        if (
            report["overall_status"] != "admitted"
            or semantic["status"] != "completed"
            or len(checks) != 1
            or checks[0]["evidence_item_id"] != claim.id
            or not checks[0]["quote_verified"]
            or checks[0]["label"] != "supported"
        ):
            reasons.append("Source-grounded semantic admission required.")
        criterion, ineligible = assess_study(case, claim, source) if source else (None, None)
        if ineligible:
            reasons.append(ineligible)
        return ClaimAudit(
            claim=claim,
            passage=source,
            quote_check=inspect_quote(source, claim.quote),
            bev_record=record,
            bev=report,
            reasons=reasons,
            criterion=criterion if not reasons else None,
        )
