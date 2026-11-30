# Semantic support for verified quotations

Use `--semantic-support` to check whether each supporting quotation aligns with
the claim. The check runs offline with the built-in evaluator and raises the
review finding **BEV027** for a mismatch, uncertainty, or unavailable quotation.
It uses the existing validation profile and source verification gates.

```bash
bioevidence validate record.json --profile literature-claim \
  --snapshot-dir data/snapshots --semantic-support

bioevidence validate record.json --profile literature-claim \
  --evidence-library data/evidport-library --semantic-support

python -m bioevidence_validator.evidence_mcp --server-config data/server.json \
  --evidence-library data/evidport-library --record record.json --semantic-support
```

Use a profile that permits the record's predicate and entity types. The engine
renders the claim from the subject label, predicate (underscores become spaces),
and object label. It also passes the statement's explicit scope. Under the
`general` profile, for example, the subject `Compound A`, predicate
`increased`, object `survival (OR = 1.50)`, and scope `taxon:9606` form a
claim that can be compared with “In humans, Compound A increased survival
(odds ratio 1.5).” Keep the named entities, outcome, comparator, and any claimed
numbers in the statement. The checker uses the supplied literal labels and
scope.

## Verification and report

Every distinct item on a `supports` line receives one check in evidence-item
order. Pinned literature snapshots and the read-only EvidPort adapter supply
quote-specific verification. With EvidPort the ordinary original-page review
requirements apply, including opt-in independent reading when selected. The MCP
consumer also checks the tool response against the local library. Source and
transport problems affecting a quote prevent semantic evaluation. A record
without a quote-specific verifier produces `quote_not_verified` for nonblank
supporting quotes, while absent or blank text produces `missing_quote`.

Opt-in JSON includes `semantic_support` with `contract_version: 1` and
`status` (`completed` or `invalid_record`). Each entry in `checks` contains
`evidence_item_id`, `quote_verified`, `label`, `reason`, and `evaluator`.
The following report entry describes a direction reversal.

```json
{
  "contract_version": 1,
  "status": "completed",
  "checks": [
    {
      "evidence_item_id": "syn:item-1",
      "quote_verified": true,
      "label": "contradicted",
      "reason": "opposite_direction",
      "evaluator": "deterministic"
    }
  ]
}
```

| Label | Meaning |
|---|---|
| `supported` | The recognized assertion and all claimed qualifiers align |
| `partially_supported` | The quote is hedged, gives incomplete scope or quantitative detail, or contains conflicting signals |
| `contradicted` | The aligned assertion reverses direction or negation, states a null effect against a directional claim, or gives incompatible numbers |
| `unsupported` | The quote differs in scope, entities, comparator, relation, or measure units |
| `unassessable` | Quote verification is unavailable or the wording is outside the deterministic grammar |

`partially_supported` corresponds to ambiguous or hedged cases in semantic
audits, and `unsupported` covers unsupported shifts. A deterministic
`supported` entry adds no finding. Each other result adds BEV027 for all
requested uses. A conflicting quote still sends the record to review when another
quote aligns. Structural, source, and use-specific failures retain their
severity. Review-required results exit with code 2, and rejected results exit
with code 1. Results generated without the opt-in retain the existing JSON shape.

## Deterministic coverage and limits

The grammar recognizes short, ordered assertions with common forms of increase,
decrease, association, causation, and negation. It compares named taxa (for example
humans, mice, rats, dogs, or zebrafish), simple leading or trailing scope phrases,
and explicit `condition:` and `cohort:` tokens. It recognizes decimal and
scientific-notation odds ratios, hazard ratios, risk ratios and p-values, including
inequalities. For an explicit effect size following “by,” it distinguishes
percent, percentage points, and fold change. Quantities use exact decimal
comparison, so a rounded number is treated as a different value. A p-value
comparison uses the claim's stated bound.

Multiple endpoints, ambiguous negation, complex syntax, confidence intervals,
unit conversion, ontology aliases, and study interpretation require further
review. A machine result is advisory. Synthetic tests exercise the grammar and
integration, while the rate of semantic errors on real literature still requires
a blinded expert audit. [Issue #31](https://github.com/NingyuSUN/bioai-evidence-validator/issues/31).

## Python evaluator hook

Call `assess_support(claim, quote, scope=...)` when the caller has already
verified the quotation. To use the engine's quote verification and report, pass
`semantic_support=True` to `RecordValidator` or `validate_record`. An application
can also inject an implementation of `SemanticEvaluator`:

```python
from bioevidence_validator.engine import RecordValidator
from bioevidence_validator.literature import LiteratureGrounder
from bioevidence_validator.semantic_support import SemanticJudgment, SemanticSupportChecker


class LocalJudge:
    name = "local-judge@1"

    def evaluate(self, claim: str, quote: str, *, scope: tuple[str, ...]) -> SemanticJudgment:
        # Call the selected evaluator here and map its output to a label and a stable reason code.
        return SemanticJudgment("unassessable", "no_prediction")


validator = RecordValidator(
    profile="literature-claim",
    grounders=[LiteratureGrounder.from_directory(snapshots)],
    semantic_support=SemanticSupportChecker(LocalJudge()),
)
report = validator.validate(record)
```

The hook runs only for a verified quote with an inconclusive deterministic
assertion. It receives the claim, quote, and scope. Its result carries the
evaluator name and the original deterministic judgment. It needs a label from
the table above and a lowercase reason code, such as `no_prediction`. A malformed
result or evaluator exception yields `evaluator_failed`. BEV027 keeps an
external-only judgment in review, including a judgment that reports support.
The same hook is available when calling `validate_via_mcp` in Python. Integrations
control any external transmission of quote text, model selection, and timeouts.
