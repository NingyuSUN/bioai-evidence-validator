"""Conservative sequence-variant criteria; see docs/ACMG_RULES.md for scope."""

from collections.abc import Iterator

from .models import Case, Criterion, Disease, Strength, Variant


def population(v: Variant, d: Disease) -> Criterion | None:
    observed = {
        name: row.af
        for name, row in v.gnomad.items()
        if row.eligible and row.allele_number >= d.min_allele_number
    }
    if not observed:
        return None
    group = max(sorted(observed), key=observed.__getitem__)
    af = observed[group]
    reason = f"{v.gnomad_release} maximum eligible AF {af:g} in {group}."
    if not v.frequency_exception:
        if af > d.ba1_threshold:
            return Criterion(code="BA1", strength="stand_alone", reason=reason)
        if d.bs1_threshold is not None and af > d.bs1_threshold:
            return Criterion(code="BS1", strength="strong", reason=reason)
    if v.adequate_population_coverage and af <= d.pm2_threshold:
        return Criterion(code="PM2", strength="supporting", reason=reason)
    return None


def null_variant(v: Variant, d: Disease) -> Criterion | None:
    n = v.null
    if not (d.lof_mechanism and n.relevant_exon and n.rescue_excluded):
        return None
    strength: Strength
    if v.consequence == "start_lost":
        if n.upstream_pathogenic_before_next_start is None:
            return None
        strength = "moderate" if n.upstream_pathogenic_before_next_start else "supporting"
        reason = (
            "Start loss with alternative functional initiation excluded. Upstream pathogenic "
            f"variants before the next in-frame start: {n.upstream_pathogenic_before_next_start}."
        )
    elif v.consequence in {"frameshift", "stop_gained", "canonical_splice"}:
        if v.consequence == "canonical_splice" and n.splice_frame == "unknown":
            return None
        in_frame = v.consequence == "canonical_splice" and n.splice_frame == "in_frame"
        if not in_frame and n.last_exon is not True:
            if n.last_exon is None or n.nt_before_final_junction is None:
                return None
            if n.nt_before_final_junction > 50:
                return Criterion(
                    code="PVS1",
                    strength="very_strong",
                    reason="Predicted NMD in a relevant exon with established LoF mechanism.",
                )
        if n.critical_region_removed or (
            n.fraction_removed is not None and n.fraction_removed > 0.1
        ):
            strength = "strong"
        elif n.fraction_removed is not None and n.fraction_removed > 0:
            strength = "moderate"
        else:
            return None
        reason = (
            "In-frame exon loss or NMD escape. "
            f"Critical region removed: {n.critical_region_removed}. Fraction lost: {n.fraction_removed}."
        )
    else:
        return None
    return Criterion(code="PVS1", strength=strength, reason=reason)


def computational(v: Variant, d: Disease) -> Criterion | None:
    tool: str
    pathogenic: tuple[tuple[float, Strength], ...]
    benign: tuple[tuple[float, Strength], ...]
    if v.consequence == "missense":
        tool = d.missense_predictor
        if tool == "revel":
            score = v.scores.revel
            pathogenic = ((0.932, "strong"), (0.773, "moderate"), (0.644, "supporting"))
            benign = (
                (0.003, "very_strong"),
                (0.016, "strong"),
                (0.183, "moderate"),
                (0.290, "supporting"),
            )
        else:
            score = v.scores.alphamissense
            pathogenic = ((0.990, "strong"), (0.906, "moderate"), (0.792, "supporting"))
            benign = ((0.099, "moderate"), (0.169, "supporting"))
    elif v.consequence in {"synonymous", "intronic", "splice_region"}:
        tool, score = "spliceai", v.scores.spliceai
        pathogenic, benign = ((0.2, "supporting"),), ((0.1, "supporting"),)
    else:
        return None
    if score is not None:
        reason = f"{tool} = {score:g} on the selected {v.consequence} prediction track."
        for threshold, strength in pathogenic:
            if score >= threshold:
                return Criterion(code="PP3", strength=strength, reason=reason)
        for threshold, benign_strength in benign:
            if score <= threshold:
                return Criterion(code="BP4", strength=benign_strength, reason=reason)
    return None


def sequence_criteria(case: Case) -> Iterator[Criterion]:
    v, d = case.variant, case.disease
    for criterion in (population(v, d), null_variant(v, d)):
        if criterion:
            yield criterion
    comp = computational(v, d)
    if comp:
        yield comp
    if (
        v.consequence == "missense"
        and v.curated_hotspot_or_domain
        and not (comp and comp.code == "PP3" and comp.points >= 4)
    ):
        yield Criterion(code="PM1", strength="moderate", reason=v.curated_hotspot_or_domain)
    if v.consequence == "stop_lost" or (
        v.consequence == "inframe_indel" and v.repeat_context == "nonrepeat"
    ):
        yield Criterion(
            code="PM4",
            strength="moderate",
            reason="Protein length change by stop loss or nonrepeat indel.",
        )
    if v.consequence == "inframe_indel" and v.repeat_context == "repeat_without_function":
        yield Criterion(
            code="BP3",
            strength="supporting",
            reason="In-frame indel in a repeat without known function.",
        )
