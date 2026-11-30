"""Conservative semantic comparison of claims and source-verified quotations."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any, Literal, Protocol

from .engine import Finding
from .grounding import finding

SupportLabel = Literal["supported", "partially_supported", "contradicted", "unsupported", "unassessable"]
_LABELS = {"supported", "partially_supported", "contradicted", "unsupported", "unassessable"}
_EVALUATOR_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}")


@dataclass(frozen=True)
class SemanticJudgment:
    """An advisory label and a stable reason code."""

    label: SupportLabel
    reason: str


class SemanticEvaluator(Protocol):
    """A caller-selected evaluator for verified quotes outside the deterministic grammar."""

    name: str

    def evaluate(self, claim: str, quote: str, *, scope: tuple[str, ...]) -> SemanticJudgment: ...


_RELATION_FORMS = {
    "increase": r"increas(?:e[ds]?|ing)|rais(?:e[ds]?|ing)|higher",
    "decrease": r"decreas(?:e[ds]?|ing)|reduc(?:e[ds]?|ing)|lower(?:ed|s|ing)?",
    "association": r"associat(?:ed|es?) with|correlat(?:ed|es?) with|link(?:ed|s)? to",
    "cause": r"caus(?:e[ds]?|ing)|lead(?:s|ing)? to|led to",
    "null": r"(?:had|has) no effect on|(?:did|does) not affect",
}
_RELATION = re.compile(
    r"\b(?:(?:did|does|do|was|were|is|are) )?"
    r"(?P<modifier>(?:(?:not|never|significantly|statistically significantly|fail(?:ed|s)? to) )*)"
    r"(?P<verb>" + "|".join(f"(?P<{name}>{forms})" for name, forms in _RELATION_FORMS.items()) + r")\b",
    re.IGNORECASE,
)
_HEDGE = re.compile(r"\b(?:may|might|could|suggest\w*|possibly|perhaps|potential(?:ly)?|"
                    r"appears? to|hypothes\w*|preliminary|expected to)\b", re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:no|not|never|without|fail(?:ed|s)? to|lack(?:s|ed)? of|"
                       r"absence of|non[- ]?significant)\b|n['’]t\b", re.IGNORECASE)
# Require single assertions before comparing operators or values. Decimal points are allowed.
_COMPOSITE = re.compile(r"[!?;\n]|\.(?!\d)|\b(?:but|whereas|however|not only)\b", re.IGNORECASE)
_PREFIX = re.compile(r"^(?:in|under) ([^,]+), (.+)$", re.IGNORECASE)
_SUFFIX = re.compile(r"^(.+) (?:in|under) (.+)$", re.IGNORECASE)
_NO_ASSOCIATION = re.compile(r"no association (?:was )?(?:observed|found) between (.+?) and (.+)", re.I)
_NO_INCREASE = re.compile(r"(.+?) (?:showed|had|saw) no (significant )?(increase|decrease) in (.+)", re.I)
_TAXA = {
    "9606": re.compile(r"(?:humans?|human (?:patients|participants|subjects)|homo sapiens|patients)", re.I),
    "10090": re.compile(r"(?:mice|mouse(?: model)?|murine|mus musculus)", re.I),
    "10116": re.compile(r"(?:rats?|rattus norvegicus)", re.I),
    "7955": re.compile(r"(?:zebrafish|danio rerio)", re.I),
    "9615": re.compile(r"(?:dogs?|canine|canis lupus familiaris)", re.I),
    "in_vitro": re.compile(r"(?:in vitro|vitro|(?:human )?cell lines?)", re.I),
}
_TAXON_TOKEN = re.compile(r"(?:taxon|ncbitaxon):(\d+)", re.IGNORECASE)
_NUMBER = r"[+−-]?(?:\d{1,32}(?:\.\d{1,32})?|\.\d{1,32})(?:[eE][+−-]?\d{1,3})?"
_OPERATOR = r"<=|>=|≤|≥|=|<|>"
_STATS = {
    "or": r"odds ratio|OR",
    "hr": r"hazard ratio|HR",
    "rr": r"risk ratio|relative risk|RR",
    "p": r"p(?:[ -]value)?",
}
_STAT_NAME = "|".join(_STATS.values())
_STAT = re.compile(rf"(?P<name>{_STAT_NAME})\s*(?P<op>{_OPERATOR})?\s*(?P<value>{_NUMBER})", re.I)
_STAT_START = rf"\b(?:{_STAT_NAME})\s*(?:{_OPERATOR}|[+−.\d-])"
_STAT_SUFFIX = re.compile(rf"(?:\s*,?\s*\((?P<group>[^()]*)\)|[, ]+(?P<bare>{_STAT_START}.*))$", re.I)
_STAT_HINT = re.compile(_STAT_START, re.I)
_EFFECT = re.compile(rf"\s+by\s+(?P<value>{_NUMBER})\s*(?P<unit>%|percent|percentage points?|fold|[- ]fold)$", re.I)
_EFFECT_HINT = re.compile(r"\bby\s+[+−.\d-]", re.I)


@dataclass(frozen=True)
class _Measure:
    kind: str
    operator: str
    value: Decimal

    def bounds(self) -> tuple[tuple[Decimal, bool], tuple[Decimal, bool]]:
        """Order equal endpoints with open bounds inside closed bounds."""
        low = ((Decimal("-Infinity"), False) if self.operator.startswith("<") else
               (self.value, self.operator == ">"))
        high = ((Decimal("Infinity"), False) if self.operator.startswith(">") else
                (self.value, self.operator != "<"))
        return low, high


@dataclass(frozen=True)
class _Assertion:
    frame: tuple[str, ...]
    relation: str | None
    negated: bool
    qualified: bool
    hedged: bool
    taxa: frozenset[str]
    conditions: frozenset[str]
    measures: dict[str, _Measure]


def _measure(match: re.Match[str], kind: str, operator: str = "=") -> _Measure:
    return _Measure(kind, {"≤": "<=", "≥": ">="}.get(operator, operator),
                    Decimal(match["value"].replace("−", "-")))


def _measurements(text: str) -> tuple[str, dict[str, _Measure]] | None:
    measures: dict[str, _Measure] = {}
    if suffix := _STAT_SUFFIX.search(text):
        group = suffix["group"] or suffix["bare"] or ""
        if _STAT_HINT.search(group):
            for part in re.split(r"[,;]", group):
                match = _STAT.fullmatch(part.strip())
                if match is None:
                    return None
                kind = next(key for key, forms in _STATS.items() if re.fullmatch(forms, match["name"], re.I))
                metric = _measure(match, kind, match["op"] or "=")
                if kind in measures or metric.value < 0 or (kind == "p" and metric.value > 1):
                    return None
                measures[kind] = metric
            text = text[:suffix.start()].strip()
    if match := _EFFECT.search(text):
        unit = match["unit"].lower()
        kind = "percent" if unit in {"%", "percent"} else "points" if unit.startswith("percentage") else "fold"
        measures["effect"] = _measure(match, kind)
        text = text[:match.start()]
    if _STAT_HINT.search(text) or _EFFECT_HINT.search(text):
        return None
    return text, measures


def _assertion(text: str) -> _Assertion | None:
    if "\n" in text.strip():
        return None
    text = " ".join(text.strip().removesuffix(".").split())
    contexts = []
    if prefix := _PREFIX.match(text):
        contexts.append(prefix[1])
        text = prefix[2]
    if match := _NO_ASSOCIATION.fullmatch(text):
        if re.search(r"\band\b", match[2], re.I):
            return None
        text = f"{match[1]} was not associated with {match[2]}"
    elif match := _NO_INCREASE.fullmatch(text):
        qualifier = "significantly " if match[2] else ""
        text = f"{match[1]} did not {qualifier}{match[3]} {match[4]}"

    # Accept a metric immediately before or after a trailing scope phrase.
    parsed = _measurements(text)
    if suffix := _SUFFIX.fullmatch(parsed[0] if parsed is not None else text):
        contexts.append(suffix[2])
        parsed = (suffix[1], parsed[1]) if parsed is not None else _measurements(suffix[1])
    if parsed is None:
        return None

    taxa: set[str] = set()
    conditions: set[str] = set()
    for context in contexts:
        if _COMPOSITE.search(context) or _STAT_HINT.search(context) or _EFFECT_HINT.search(context):
            return None
        parts = re.split(r"\s+(?:and|or)\s+", context, flags=re.I)
        named_taxa = [next((key for key, pattern in _TAXA.items() if pattern.fullmatch(part)), None)
                      for part in parts]
        if None in named_taxa:
            conditions.add(context.casefold())
        else:
            taxa.update(taxon for taxon in named_taxa if taxon is not None)

    text, measures = parsed
    if not text or _COMPOSITE.search(text):
        return None
    text = text[:1].lower() + text[1:]
    hedged = bool(_HEDGE.search(text))
    hits = list(_RELATION.finditer(text))
    if not hits and not _NEGATION.search(text):
        return _Assertion((text,), None, False, False, hedged, frozenset(taxa), frozenset(conditions), measures)
    if len(hits) != 1:
        return None
    hit = hits[0]
    left, right = text[:hit.start()].strip(), text[hit.end():].strip()
    if not left or not right or _NEGATION.search(left) or _NEGATION.search(right):
        return None
    # Keep all words on both sides, including the comparator and the outcome.
    # A modal immediately before the relation is tracked as a hedge.
    left = re.sub(r" (?:may|might|could)$", "", left, flags=re.I)
    modifier = hit["modifier"].lower()
    negations = _NEGATION.findall(modifier)
    if len(negations) > 1:
        return None
    relation = next(name for name in _RELATION_FORMS if hit[name] is not None)
    return _Assertion((left, right), relation, bool(negations), "significantly" in modifier, hedged,
                      frozenset(taxa), frozenset(conditions), measures)


def _scope(claim: _Assertion, quote: _Assertion, tokens: Sequence[str]) -> SemanticJudgment | None:
    taxa = set(claim.taxa)
    conditions = set(claim.conditions)
    for token in tokens:
        if match := _TAXON_TOKEN.fullmatch(token):
            taxa.add(match[1])
        else:
            key, _, value = token.strip().casefold().partition(":")
            conditions.add(value.strip() if key in {"condition", "cohort"} else token.strip().casefold())
    if taxa and quote.taxa and taxa.isdisjoint(quote.taxa):
        return SemanticJudgment("unsupported", "species_mismatch")
    if conditions and quote.conditions and conditions.isdisjoint(quote.conditions):
        return SemanticJudgment("unsupported", "condition_mismatch")
    if taxa != quote.taxa or conditions != quote.conditions:
        return SemanticJudgment("partially_supported", "scope_not_stated")
    return None


def _quantity(claim: _Measure, quote: _Measure) -> SemanticJudgment | None:
    if claim.kind != quote.kind:
        return SemanticJudgment("unsupported", "unit_mismatch")
    if (claim.kind in {"or", "hr", "rr"} and claim.operator == quote.operator == "="
            and (claim.value < 1 < quote.value or quote.value < 1 < claim.value)):
        return SemanticJudgment("contradicted", "ratio_direction")
    c_low, c_high = claim.bounds()
    q_low, q_high = quote.bounds()
    low, high = max(c_low, q_low), min(c_high, q_high)
    if low[0] > high[0] or (low[0] == high[0] and (low[1] or not high[1])):
        return SemanticJudgment("contradicted", "numeric_mismatch")
    if q_low < c_low or q_high > c_high:
        return SemanticJudgment("partially_supported", "numeric_precision")
    return None


def assess_support(claim: str, quote: str, *, scope: Sequence[str] = ()) -> SemanticJudgment:
    """Compare one claim to an already verified quote. Direct callers supply the verification."""
    if not claim.strip():
        return SemanticJudgment("unassessable", "missing_claim")
    if not quote.strip():
        return SemanticJudgment("unassessable", "missing_quote")
    expected, actual = _assertion(claim), _assertion(quote)
    if expected is None or actual is None:
        return SemanticJudgment("unassessable", "ambiguous_assertion")
    if expected.frame != actual.frame:
        # An unrecognised paraphrase cannot be distinguished from unrelated prose.
        if expected.relation is None or actual.relation is None:
            return SemanticJudgment("unassessable", "ambiguous_assertion")
        return SemanticJudgment("unsupported", "assertion_mismatch")
    if result := _scope(expected, actual, scope):
        return result
    if actual.hedged or expected.hedged:
        return SemanticJudgment("partially_supported", "hedged_quote")
    if actual.qualified != expected.qualified:
        return SemanticJudgment("partially_supported", "qualified_effect")
    if expected.relation == actual.relation:
        if expected.negated != actual.negated:
            return SemanticJudgment("contradicted", "negation_reversal")
    elif {expected.relation, actual.relation} <= {"increase", "decrease", "null"}:
        if expected.negated or actual.negated:
            return SemanticJudgment("partially_supported", "different_negated_direction")
        reason = "null_effect" if "null" in (expected.relation, actual.relation) else "opposite_direction"
        return SemanticJudgment("contradicted", reason)
    elif expected.relation == "cause" and actual.relation == "association":
        return SemanticJudgment("unsupported", "causal_overclaim")
    else:
        return SemanticJudgment("unsupported", "relation_mismatch")
    partial = None
    for name, metric in expected.measures.items():
        if name not in actual.measures:
            partial = SemanticJudgment("partially_supported", "metric_not_stated")
        elif result := _quantity(metric, actual.measures[name]):
            if result.label != "partially_supported":
                return result
            partial = partial or result
    if actual.relation in {"increase", "decrease"} and not actual.negated:
        for kind in ("or", "hr", "rr"):
            ratio = actual.measures.get(kind)
            if ratio and ratio.operator == "=":
                direction = "increase" if ratio.value > 1 else "decrease" if ratio.value < 1 else "null"
                if direction != actual.relation:
                    return SemanticJudgment("partially_supported", "inconsistent_ratio")
    return partial or SemanticJudgment("supported", "aligned_assertion")


class SemanticSupportChecker:
    """Build per-item advisory checks. Callers supply only quote-specific verification."""

    def __init__(self, evaluator: SemanticEvaluator | None = None):
        if evaluator is not None and (not isinstance(evaluator.name, str) or not evaluator.name.strip()):
            raise ValueError("Semantic evaluator needs a nonblank name")
        self.evaluator = evaluator

    def _judge(self, claim: str, quote: str, scope: tuple[str, ...]) -> dict[str, Any]:
        deterministic = assess_support(claim, quote, scope=scope)
        if self.evaluator is None or deterministic.reason != "ambiguous_assertion":
            return {**asdict(deterministic), "evaluator": "deterministic"}
        try:
            result = self.evaluator.evaluate(claim, quote, scope=scope)
            if (not isinstance(result, SemanticJudgment) or result.label not in _LABELS
                    or not _EVALUATOR_REASON.fullmatch(result.reason)):
                raise ValueError("Invalid evaluator result")
        except Exception:
            result = SemanticJudgment("unassessable", "evaluator_failed")
        return {**asdict(result), "evaluator": self.evaluator.name, "deterministic": asdict(deterministic)}

    def check(self, record: dict[str, Any], verified_quotes: set[str]) -> tuple[list[dict[str, Any]], list[Finding]]:
        statement = record["statement"]
        claim = " ".join((statement["subject"]["label"], statement["predicate"].replace("_", " "),
                          statement["object"]["label"]))
        scope = tuple(statement["scope"])
        supporting = {item_id for line in statement["evidence_lines"] if line["direction"] == "supports"
                      for item_id in line["evidence_item_ids"]}
        checks, findings = [], []
        for index, item in enumerate(record["evidence_items"]):
            item_id = item["id"]
            if item_id not in supporting:
                continue
            quote = item.get("extracted_text") or ""
            verified = bool(quote.strip()) and item_id in verified_quotes
            if verified:
                assessment = self._judge(claim, quote, scope)
            else:
                assessment = {"label": "unassessable", "reason": "quote_not_verified" if quote.strip() else "missing_quote",
                              "evaluator": "deterministic"}
            checks.append({"evidence_item_id": item_id, "quote_verified": verified, **assessment})
            path = f"$.evidence_items[{index}].extracted_text"
            if assessment["label"] != "supported":
                message = f"Semantic support is {assessment['label']} ({assessment['reason']})."
                findings.append(finding(record, "BEV027", message, path))
            elif "deterministic" in assessment:
                findings.append(finding(record, "BEV027",
                    "The external evaluator reports support for a deterministically inconclusive quote.", path))
        return checks, findings
