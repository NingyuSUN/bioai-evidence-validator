# ACMG rules and evidence contract

This research implementation evaluates germline single-nucleotide variants and small indels for one transcript and one disease at a time. The input schema checks field types, coordinate syntax, different reference/alternate alleles, score ranges, threshold order and source pins. Reference sequence, HGVS equivalence, penetrance, inheritance and transcript relevance require curation. ClinVar assertions appear in the audit as contextual information. [Richards et al., 2015](https://doi.org/10.1038/gim.2015.30)

## Population observations

Use the maximum observed AF across eligible ancestry groups in the stated gnomAD release. Each group needs at least 2,000 observed alleles by default. Curators can raise the minimum or mark a group ineligible for quality or founder effects. The engine uses observed AF and does not calculate filtering allele frequencies.

| Code | Required observation | Weight |
|---|---|---|
| BA1 | Maximum AF strictly exceeds the disease BA1 threshold, default 0.05 | Stand-alone |
| BS1 | Maximum AF strictly exceeds an explicit disease threshold and BA1 did not fire | Strong benign |
| PM2 | Adequate callable population coverage and maximum eligible AF at or below the rarity threshold, default zero | Supporting pathogenic |

The three frequency criteria are mutually exclusive. Empty ancestry data or an absent connector record contributes zero evidence. An explicit zero AF with adequate allele number can support PM2. A curated `frequency_exception` suppresses BA1 and BS1. BS1 needs a curator-supplied threshold appropriate to prevalence, penetrance, inheritance and allelic heterogeneity. [Ghosh et al., BA1 refinement](https://pubmed.ncbi.nlm.nih.gov/30311383/) · [ClinGen PM2 recommendation](https://clinicalgenome.org/site/assets/files/5182/pm2_-_svi_recommendation_-_approved_sept2020.pdf)

## Null, computational and regional evidence

**PVS1** requires an established loss-of-function disease mechanism, a relevant exon and exclusion of plausible rescue. For an internal premature stop from a stop-gain, frameshift or out-of-frame canonical splice change, a stop more than 50 nucleotides upstream of the final junction predicts NMD and yields Very Strong. The last exon and the final 50 nucleotides before the junction follow the NMD-escape branch. Its strength is Strong for critical-region loss or more than 10% of the protein removed, and Moderate for a known smaller positive loss. An in-frame canonical splice outcome uses the same region/size branch. Unknown splice outcome or insufficient annotation contributes zero. For start loss with functional alternative initiation excluded, pathogenic variation upstream of the next candidate start yields Moderate. Its assessed absence yields Supporting. This tree covers selected small-variant branches. [Abou Tayoun et al., 2018](https://pmc.ncbi.nlm.nih.gov/articles/PMC6185798/)

**PP3 / BP4** use one preselected missense tool for the disease, default REVEL. The engine never selects whichever predictor gives the largest score. For synonymous, intronic and noncanonical splice-region variants, use the maximum SpliceAI delta score on a separate track. Canonical splice changes are assessed through PVS1. The table gives inclusive cutoffs, applied from highest to lowest magnitude. Scores between the benign and pathogenic ranges contribute zero.

| Predictor | PP3 minimum by tier | BP4 maximum by tier |
|---|---|---|
| REVEL | Strong 0.932, Moderate 0.773, Supporting 0.644 | Very Strong 0.003, Strong 0.016, Moderate 0.183, Supporting 0.290 |
| AlphaMissense | Strong 0.990, Moderate 0.906, Supporting 0.792 | Moderate 0.099, Supporting 0.169 |
| SpliceAI | Supporting 0.20 | Supporting 0.10 |

The project uses the named ACMG strengths and caps splice evidence at Supporting. Pejaver et al. calibrated REVEL in 2022. AlphaMissense uses the later calibration and SpliceAI uses the SVI Splicing Subgroup recommendations. [Pejaver et al.](https://pubmed.ncbi.nlm.nih.gov/36413997/) · [AlphaMissense calibration](https://pubmed.ncbi.nlm.nih.gov/39345488/) · [Walker et al.](https://pubmed.ncbi.nlm.nih.gov/37352859/)

**PM1** requires a curated missense hotspot or critical domain depleted of benign variation. Provide the region and basis in `curated_hotspot_or_domain`. The combined PM1 and PP3 contribution is capped at Strong. A Strong PP3 suppresses PM1. **PM4** covers stop loss and nonrepeat in-frame indels. **BP3** covers in-frame indels in repetitive regions without a known function. An unknown repeat context provides neither indel criterion. [Richards et al.](https://doi.org/10.1038/gim.2015.30) · [Pejaver et al.](https://pubmed.ncbi.nlm.nih.gov/36413997/)

## Literature admission

1. Record the claim ID, proposed criterion and weight, citation ID, access time, pinned SHA-256, extraction method, predicate, outcome, semantic scope and verbatim quotation in the case. Keep the pinned source catalog under separate curator control. The catalog binds the passage to a source URI, version, locator, assembly, allele, transcript, condition and study design. A curator can supply `reported_subject` for a printed allele label.
2. Hash the exact UTF-8 passage. The bytes, catalog hash and claim pin must agree. EvidPort’s boundary-aware `quote_sentence_hashes` must return the SHA-256 of the complete whitespace-collapsed sentence. Use EvidPort sentence boundaries and `compute_quote_hazards` on the exact half-open, whitespace-collapsed quote span. The original quote must match one complete sentence verbatim. Partial sentences, ambiguous locations, rendering defects, and missing PDF typography metadata cannot pass. Native text has no PDF style runs. Raw character offsets and the collapsed span appear in the audit.
3. Submit a schema-valid BEV record with a supporting evidence line. The passage grounder supplies the item ID to BEV only after source, position and hazard checks succeed. The engine calls `RecordValidator(..., semantic_support=True)`, the Python equivalent of `bioevidence validate --semantic-support`. The packaged research profile requires a source-verified study result. All extraction methods face the same checks. BEV must admit the use and return a verified, supported judgment for the specific item.
4. Match the proposition to an eligible study result using the rules below. Cap its strength at the submitted weight. Every failed claim appears in `unverified_claims` with zero contribution. A semantically supported sentence about an inadequately validated assay has a local study reason and an empty BEV-code list. BEV findings are preserved as returned.

| BEV code | Meaning in this adapter |
|---|---|
| BEV014 | Snapshot bytes or catalog pin disagree with the frozen citation |
| BEV015 | Source passage unavailable |
| BEV017 | The quote cannot be located unambiguously as a verbatim sentence or has an EvidPort hazard |
| BEV020 | Required evidence type lacks verified support |
| BEV027 | A verified quote fails semantic support, or its absence makes the claim unassessable |

The installed BEV profile registry supplies general, literature-claim and dataset-label contracts. This project ships its own study-result profile. It does not claim ClinGen endorsement. The reported source passage, BEV input record, profile/schema hashes and semantic report let a reviewer reproduce the decision. Real articles can describe results across sentences, in figures or with complex qualifications. Such evidence can require human review even when the underlying study is sound. A digest establishes byte identity. Source selection, publication authenticity, retraction checks and study annotations require independent curation. [BEV admission profile](../src/acmg_triage/data/triage-profile.yaml) · [EvidPort](https://github.com/NingyuSUN/evidport) · [BioEvidence Validator](https://github.com/NingyuSUN/bioai-evidence-validator)

## Study-specific rules

| Code | Eligible study | Weight |
|---|---|---|
| PS3 / BS3 | Validated disease-relevant functional assay with curated endpoint, direction and OddsPath. PS3 requires an abnormal result in the disease-relevant direction. BS3 requires normal function. | PS3 above 2.1 / 4.3 / 18.7 for Supporting / Moderate / Strong. BS3 below 0.48 / 0.23 / 0.053 for the same tiers. |
| PS4 | Matched case-control study, OR >5 with lower 95% confidence bound >1. The proposition includes the measured OR. | Strong |
| PS4, probands | Independent affected probands meeting a specified disease-specific count and specific phenotype. | Supporting |
| PP1 | Reviewed dominant pedigree with at least three informative meioses. This project uses a conservative Supporting-only segregation rule. | Supporting |
| PS2 / PM6 | Negative tests in both parents, negative family history, relevant phenotype and documented parentage status. | Confirmed parentage earns 2, 1 or 0.5 **de novo observation points** for a highly specific, consistent or highly heterogeneous presentation. Assumed parentage halves these values. Thresholds of 2, 1 and 0.5 yield Strong, Moderate and Supporting. |

The curated catalog records study facts such as assay calibration, parental testing and the confidence interval. The semantic check concerns the quoted proposition. Assessing assay quality and pedigree structure still requires evaluating the original study. The engine counts one strongest independent observation per code, and one for PS2/PM6 together. It does not pool multiple families into higher de novo strengths. Assign the same `independence_group` to related assays, families or cohorts. Opposing observations from a shared group are excluded. Separate PS3 and BS3 sources can yield signed point contributions and a conflict flag. [Brnich et al., functional evidence](https://doi.org/10.1186/s13073-019-0690-2) · [ClinGen de novo guidance](https://clinicalgenome.org/site/assets/files/3461/svi_proposal_for_de_novo_criteria_v1_1.pdf) · [ClinGen interpretation guidance](https://www.clinicalgenome.org/tools/clingen-variant-classification-guidance)

## Combining rules and posterior

The Richards classifier applies Table 5 to the counted strengths. Conflicting directions yield VUS. Without conflict, BA1 or two benign Strong criteria yield Benign. One benign Strong plus one Supporting, or two Supporting, yield Likely Benign. For newer benign strengths absent from Table 5, Moderate counts as one Supporting and Very Strong counts as one Strong. All published pathogenic combinations are tested. Thus an isolated PVS1 Very Strong is VUS by the original combinations and Likely Pathogenic by points. [Richards et al., Table 5](https://doi.org/10.1038/gim.2015.30)

Bayesian weights are signed 1, 2, 4 and 8 for Supporting, Moderate, Strong and Very Strong. The project represents BA1 as −8 in the additive calculation and applies its stand-alone rule in the Richards calculation. With total points `s`, posterior odds are `(0.10 / 0.90) × 2.08^s`. Posterior probability is `odds / (1 + odds)`. The model assumes independent, appropriately weighted observations.

| Pathogenic | Likely Pathogenic | VUS | Likely Benign | Benign |
|---:|---:|---:|---:|---:|
| ≥10 | 6 to 9 | 0 to 5 | −5 to −1 | ≤−6 |

These cutoffs implement the requested project policy. The published Tavtigian table includes −6 in Likely Benign and starts Benign at −7. The companion JSON records the policy, prior, multiplier, signed breakdown and both classifications. [Tavtigian et al., 2020](https://pmc.ncbi.nlm.nih.gov/articles/PMC8011844/)
