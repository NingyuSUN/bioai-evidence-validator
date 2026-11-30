# ClinGen-style gene–disease validity

Maintainer — bioai-evidence-validator project.

This profile records an existing validity classification on a gene–disease pair in
an explicit species and inheritance scope. The gene is the subject, the disease is
the object, and the classification is the predicate. The labels and the distinction
between genetic, experimental and conflicting evidence come from
[ClinGen Gene–Disease Validity](https://www.clinicalgenome.org/curation-activities/gene-disease-validity/)
and the [classification definitions](https://www.clinicalgenome.org/docs/gene-disease-validity-classification-information/).

| Predicate | Classification | Meaning in the source assessment |
|---|---|---|
| `definitive` | Definitive | Convincing evidence, independently replicated and sustained over time |
| `strong` | Strong | Substantial genetic evidence with independent support |
| `moderate` | Moderate | Convincing genetic evidence with more limited support or replication |
| `limited` | Limited | A plausible relationship with sparse supporting evidence |
| `disputed` | Disputed | Conflicting evidence calls the asserted relationship into question |
| `refuted` | Refuted | Evidence against the relationship is sufficient to overturn the assertion |
| `no_known_disease_relationship` | No Known Disease Relationship | No causal human variant report found for the scoped pair in the documented search |

## Intended uses

| Use | What admission requires |
|---|---|
| `research_summary` | A located `classification_record` reporting the assigned classification at the statement's scope |
| `curated_catalog` | The classification record, a located `evidence_assessment` giving its basis, and explicit human acceptance for this use and statement |

For either use, each required type needs supporting, scope-matched evidence. The
extraction method gate applies per type. Pure LLM extraction, pure string matching,
or a mixture of only those two methods sends the affected use to review.

The `evidence_assessment` can summarize genetic or experimental findings and their
limitations, weigh conflicting evidence, or document the sources and cutoff of a
search. Here the statement being supported is the **assignment of the class**. A
report explaining why an association was refuted can support a `refuted`
classification. A source that challenges the classification itself belongs on a
`contradicts` line and triggers review. A documented search supports a time-bound
`no_known_disease_relationship` assignment.

These are local admission contracts for recording curation. ClinGen scoring,
replication thresholds, inheritance verification and reviewer authentication are
outside the profile's checks. Admission to the catalog records a reviewed
classification, including weak and negative classifications. Clinical panel
eligibility and patient-level decisions require their own evidence and review.

## Run the synthetic examples

The [cases](cases/) use fictional names, findings and review decisions bound to a
[synthetic register](cases/synthetic_curations.txt). Each class has an admitted case.
The held cases cover missing catalog approval and an LLM-only classification record.
Run the example from the repository root.

```bash
bioevidence build community/profiles/gene-disease-validity/cases/definitive.yaml --output record.json
bioevidence validate record.json --profile community/profiles/gene-disease-validity/profile.yaml
```
