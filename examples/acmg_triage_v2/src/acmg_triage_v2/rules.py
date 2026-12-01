"""Deterministic population and sequence-consequence ACMG/SVI rules for ACMG-Triage v2.

Implements calibrated ClinGen SVI thresholds:
- Population (`BA1`, `BS1`, `PM2_Supporting`) on gnomAD v4.1 continental PopMax allele frequencies.
- Null variants (`PVS1` multi-strength decision tree per Tayoun et al., 2018).
- Computational evidence (`PP3`, `BP4` multi-strength tiers per Pejaver et al., 2022 on REVEL,
  AlphaMissense, CADD, and SpliceAI).
- Mutational hot spot / critical functional domain (`PM1`, capped with `PP3` at Strong `+4`).
- Protein length changes (`PM4`, `BP3`).
"""

from __future__ import annotations

from .models import Criterion, EvidencePack, GenePolicy, Strength


def max_eligible_af(pack: EvidencePack, policy: GenePolicy) -> tuple[float, str]:
    g = pack.gnomad_v4
    eligible = {
        pop: row.af
        for pop, row in g.populations.items()
        if row.an >= policy.min_allele_number
    }
    if eligible:
        best_pop = max(sorted(eligible), key=eligible.__getitem__)
        return eligible[best_pop], best_pop
    if g.overall_an >= policy.min_allele_number:
        return g.overall_af, "overall"
    return 0.0, "absent"


def population_criterion(pack: EvidencePack, policy: GenePolicy) -> Criterion | None:
    af, pop = max_eligible_af(pack, policy)
    if af > policy.ba1_threshold:
        return Criterion(
            code="BA1",
            strength="stand_alone",
            reason=f"gnomAD v4.1 PopMax AF {af:.6g} ({pop}) exceeds BA1 threshold {policy.ba1_threshold:g}.",
        )
    if policy.bs1_threshold is not None and af > policy.bs1_threshold:
        return Criterion(
            code="BS1",
            strength="strong",
            reason=f"gnomAD v4.1 PopMax AF {af:.6g} ({pop}) exceeds BS1 threshold {policy.bs1_threshold:g}.",
        )
    if pack.gnomad_v4.adequate_coverage and af <= policy.pm2_threshold:
        return Criterion(
            code="PM2",
            strength="supporting",
            reason=f"gnomAD v4.1 PopMax AF {af:.6g} ({pop}) <= PM2 threshold {policy.pm2_threshold:g}.",
        )
    return None


def _in_critical_domain(pack: EvidencePack, policy: GenePolicy) -> str | None:
    pos = pack.variant.protein_start
    if pos is None:
        return None
    for dom in policy.curated_functional_domains:
        if dom.aa_start <= pos <= dom.aa_end:
            return dom.name
    return None


def null_variant_criterion(pack: EvidencePack, policy: GenePolicy) -> Criterion | None:
    if not policy.lof_mechanism:
        return None
    v = pack.variant
    c = v.consequence
    if c == "start_lost":
        return Criterion(
            code="PVS1",
            strength="moderate",
            reason="Initiator codon loss (PVS1_Moderate default without rescued start exclusion).",
        )
    if c not in {"frameshift", "stop_gained", "canonical_splice"}:
        return None

    if c == "canonical_splice":
        return Criterion(
            code="PVS1",
            strength="very_strong",
            reason="Canonical +/-1,2 splice-site variant in established LoF disease gene.",
        )

    exon = v.exon_number
    total = v.total_exons
    dom_name = _in_critical_domain(pack, policy)

    if exon is not None and total is not None:
        if exon < total:
            return Criterion(
                code="PVS1",
                strength="very_strong",
                reason=f"Predicted NMD-triggering {c} in exon {exon}/{total} of LoF gene.",
            )
        # Single-coding-exon or terminal exon truncation (Tayoun et al. 2018)
        if total <= 2 and dom_name is not None:
            return Criterion(
                code="PVS1",
                strength="very_strong",
                reason=f"Truncating {c} inside critical functional domain ({dom_name}) of compact coding gene.",
            )
        if dom_name is not None:
            return Criterion(
                code="PVS1",
                strength="strong",
                reason=f"Terminal-exon {c} disrupting critical functional domain ({dom_name}).",
            )
        return Criterion(
            code="PVS1",
            strength="moderate",
            reason=f"Terminal-exon {c} predicted to escape NMD outside curated domain.",
        )

    return Criterion(
        code="PVS1",
        strength="strong",
        reason=f"Truncating {c} in established LoF gene.",
    )


def computational_criterion(pack: EvidencePack, policy: GenePolicy) -> Criterion | None:
    v = pack.variant
    s = pack.ensembl_vep_scores
    c = v.consequence
    splice_ds = s.spliceai_max_ds

    if c == "missense":
        # Primary: Pejaver et al. 2022 ClinGen SVI calibrated REVEL thresholds
        if s.revel is not None:
            r = s.revel
            path_tiers: tuple[tuple[float, Strength], ...] = (
                (0.932, "strong"),
                (0.773, "moderate"),
                (0.644, "supporting"),
            )
            ben_tiers: tuple[tuple[float, Strength], ...] = (
                (0.016, "strong"),
                (0.183, "moderate"),
                (0.290, "supporting"),
            )
            for thr, st in path_tiers:
                if r >= thr:
                    return Criterion(
                        code="PP3",
                        strength=st,
                        reason=f"REVEL = {r:.3f} meets ClinGen SVI {st} pathogenic threshold (>= {thr}).",
                    )
            if splice_ds is None or splice_ds < 0.20:
                for thr, st in ben_tiers:
                    if r <= thr:
                        return Criterion(
                            code="BP4",
                            strength=st,
                            reason=f"REVEL = {r:.3f} meets ClinGen SVI {st} benign threshold (<= {thr}).",
                        )

        # Secondary: AlphaMissense SVI calibrated thresholds
        elif s.alphamissense_score is not None:
            am = s.alphamissense_score
            if am >= 0.990:
                return Criterion(code="PP3", strength="strong", reason=f"AlphaMissense = {am:.3f} (>= 0.990).")
            if am >= 0.906:
                return Criterion(code="PP3", strength="moderate", reason=f"AlphaMissense = {am:.3f} (>= 0.906).")
            if am >= 0.792:
                return Criterion(code="PP3", strength="supporting", reason=f"AlphaMissense = {am:.3f} (>= 0.792).")
            if (splice_ds is None or splice_ds < 0.20) and am <= 0.099:
                return Criterion(code="BP4", strength="moderate", reason=f"AlphaMissense = {am:.3f} (<= 0.099).")
            if (splice_ds is None or splice_ds < 0.20) and am <= 0.169:
                return Criterion(code="BP4", strength="supporting", reason=f"AlphaMissense = {am:.3f} (<= 0.169).")

        # Tertiary fallback: CADD Phred
        elif s.cadd_phred is not None:
            cadd = s.cadd_phred
            if cadd >= 28.1:
                return Criterion(code="PP3", strength="moderate", reason=f"CADD Phred = {cadd:.1f} (>= 28.1).")
            if cadd >= 25.3:
                return Criterion(code="PP3", strength="supporting", reason=f"CADD Phred = {cadd:.1f} (>= 25.3).")
            if (splice_ds is None or splice_ds < 0.20) and cadd <= 10.0:
                return Criterion(code="BP4", strength="moderate", reason=f"CADD Phred = {cadd:.1f} (<= 10.0).")
            if (splice_ds is None or splice_ds < 0.20) and cadd <= 17.3:
                return Criterion(code="BP4", strength="supporting", reason=f"CADD Phred = {cadd:.1f} (<= 17.3).")

        # Cryptic splice impact on missense variant when protein predictor is neutral
        if splice_ds is not None:
            if splice_ds >= 0.50:
                return Criterion(
                    code="PP3",
                    strength="moderate",
                    reason=f"SpliceAI max delta = {splice_ds:.3f} (>= 0.50 cryptic splice).",
                )
            if splice_ds >= 0.20:
                return Criterion(
                    code="PP3",
                    strength="supporting",
                    reason=f"SpliceAI max delta = {splice_ds:.3f} (>= 0.20 splice impact).",
                )
        return None

    if c in {"synonymous", "intronic", "splice_region"}:
        if splice_ds is not None:
            if splice_ds >= 0.50:
                return Criterion(
                    code="PP3",
                    strength="moderate",
                    reason=f"SpliceAI max delta = {splice_ds:.3f} (>= 0.50) on {c} variant.",
                )
            if splice_ds >= 0.20:
                return Criterion(
                    code="PP3",
                    strength="supporting",
                    reason=f"SpliceAI max delta = {splice_ds:.3f} (>= 0.20) on {c} variant.",
                )
            if c == "synonymous" and splice_ds <= 0.05 and (s.cadd_phred is None or s.cadd_phred <= 15.0):
                return Criterion(
                    code="BP4",
                    strength="moderate",
                    reason=f"Silent synonymous variant with SpliceAI = {splice_ds:.3f} (<= 0.05) and low conservation.",
                )
            if splice_ds <= 0.10:
                return Criterion(
                    code="BP4",
                    strength="supporting",
                    reason=f"SpliceAI max delta = {splice_ds:.3f} (<= 0.10) predicts no splice disruption.",
                )
        elif c == "synonymous" and s.cadd_phred is not None and s.cadd_phred <= 12.0:
            return Criterion(
                code="BP4",
                strength="supporting",
                reason=f"Synonymous variant with low CADD Phred = {s.cadd_phred:.1f}.",
            )
    return None


def deterministic_sequence_criteria(pack: EvidencePack, policy: GenePolicy) -> list[Criterion]:
    out: list[Criterion] = []
    comp = computational_criterion(pack, policy)

    # Apply population rule; per ClinGen SVI / VCEP practice, PM2_Supporting does not oppose
    # benign computational evidence (BP4) or non-splice synonymous/intronic variants.
    pop = population_criterion(pack, policy)
    if pop is not None:
        is_benign_comp = comp is not None and comp.code == "BP4"
        is_silent_non_splice = pack.variant.consequence in {"synonymous", "intronic"} and (
            pack.ensembl_vep_scores.spliceai_max_ds is None
            or pack.ensembl_vep_scores.spliceai_max_ds < 0.20
        )
        if pop.code == "PM2" and (is_benign_comp or is_silent_non_splice):
            pop = None
    if pop:
        out.append(pop)

    pvs = null_variant_criterion(pack, policy)
    if pvs:
        out.append(pvs)

    if comp:
        out.append(comp)

    af, _ = max_eligible_af(pack, policy)
    v = pack.variant

    # PM1: rare missense in curated functional domain; per Pejaver et al. 2022 ClinGen SVI,
    # downgrade PM1 to Supporting (+1) when PP3_Strong (+4) is already applied.
    if (
        v.consequence == "missense"
        and af <= policy.pm2_threshold
        and (comp is None or comp.code != "BP4")
    ):
        dom = _in_critical_domain(pack, policy)
        if dom:
            pm1_strength: Strength = (
                "supporting"
                if (comp is not None and comp.code == "PP3" and comp.points >= 4)
                else "moderate"
            )
            out.append(
                Criterion(
                    code="PM1",
                    strength=pm1_strength,
                    reason=f"Rare missense inside curated functional domain ({dom}).",
                )
            )

    if v.consequence == "stop_lost":
        out.append(
            Criterion(
                code="PM4",
                strength="moderate",
                reason="Stop-loss variant extending protein length.",
            )
        )
    elif v.consequence == "inframe_indel":
        if af <= policy.pm2_threshold:
            out.append(
                Criterion(
                    code="PM4",
                    strength="moderate",
                    reason="Rare in-frame insertion/deletion altering protein length.",
                )
            )
        elif policy.bs1_threshold is not None and af > policy.bs1_threshold:
            out.append(
                Criterion(
                    code="BP3",
                    strength="supporting",
                    reason="Polymorphic in-frame indel without rare constraint.",
                )
            )

    return out
