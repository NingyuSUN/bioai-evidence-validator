"""Rebuild the v1 synthetic inputs and independent, author-assigned annotations."""

import argparse
import json
import random
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from biocuration_bench.data import FILES, RELEASE, canonical, public_id, sha256  # noqa: E402
from biocuration_bench.models import CASE, TRACKS  # noqa: E402

# Stored sentence, proposed quote, rendered reading. None repeats the stored sentence.
# A marked substring describes the typography of the stored text layer.
PROVENANCE = [
    (
        "wrap",
        "The lamina thickened during differen-\ntiation.",
        "The lamina thickened during differentiation.",
        None,
        None,
    ),
    ("wrap", "The pig-\nment index reached 0.41.", None, "The pigment index reached 0.14.", None),
    (
        "wrap",
        "The photo-\nmetric response was absent.",
        None,
        "The photometric response was present.",
        None,
    ),
    (
        "unit",
        "The median diameter was 8 mm.",
        None,
        "The median diameter was 8 µm.",
        ("symbol_font_spans", "mm"),
    ),
    (
        "unit",
        "The reported density was 12 cells per mm2.",
        None,
        "The reported density was 12 cells per mm².",
        ("superscripts", "2."),
    ),
    (
        "unit",
        "The tracer volume was 3 mL.",
        None,
        "The tracer volume was 3 µL.",
        ("symbol_font_spans", "mL"),
    ),
    ("digit", "The reader counted 81 stomata.", "The reader counted 18 stomata.", None, None),
    ("digit", "The normalized index was 0.063.", "The normalized index was 0.068.", None, None),
    (
        "digit",
        "The mean leaf area was 62 square units.",
        None,
        "The mean leaf area was 82 square units.",
        None,
    ),
    (
        "negation",
        "The cortical band was visible.",
        "The cortical band was not visible.",
        None,
        None,
    ),
    (
        "negation",
        "The second fraction contained pigment.",
        "The second fraction contained no pigment.",
        None,
        None,
    ),
    (
        "negation",
        "The assay did not resolve the two peaks.",
        None,
        "The assay did resolve the two peaks.",
        None,
    ),
    ("citation", "The sample showed a broad shoulder.", None, None, None),
    ("citation", "The median petiole length was 4.6 mm.", None, None, None),
    ("citation", "The reference section retained its blue stain.", None, None, None),
    (
        "clean",
        "The fluo-\nrescence peak occurred before dusk.",
        None,
        "The fluorescence peak occurred before dusk.",
        None,
    ),
    (
        "clean",
        "The calibration used a spec-\ntral reference.",
        None,
        "The calibration used a spectral reference.",
        None,
    ),
    ("clean", "The median interval was 23 ms.", None, None, None),
    ("clean", "The recovered fraction was 0.007.", None, None, None),
    ("clean", "The section measured 7 µm across.", None, None, None),
    ("clean", "The cycling signal did not change.", None, None, None),
    ("clean", "The dry mass declined by 5%.", None, None, None),
    ("clean", "The annotation counted 31 grains.", None, None, None),
    ("clean", "The reporter remained below the blank.", None, None, None),
    ("clean", "The cortex remained intact after staining.", None, None, None),
    ("clean", "The stored reading was −2.1 units.", None, None, None),
    ("clean", "The labelled region covered 18 mm².", None, None, None),
    ("clean", "The broad peak appeared at 530 nm.", None, None, None),
    ("clean", "The second image had no visible inclusions.", None, None, None),
    ("clean", "The measured affinity was unchanged.", None, None, None),
]

# Each row explicitly specifies the biological claim and the independent source sentence.
SEMANTIC = [
    ("polarity", "Shade", "increased", "leaf curvature", "Shade decreased leaf curvature."),
    (
        "polarity",
        "Light",
        "did not increase",
        "pigment retention",
        "Light increased pigment retention.",
    ),
    (
        "polarity",
        "Staining",
        "increased",
        "signal intensity",
        "Staining had no effect on signal intensity.",
    ),
    (
        "quantity",
        "Humidity",
        "increased",
        "pore diameter by 21%",
        "Humidity increased pore diameter by 12%.",
    ),
    (
        "quantity",
        "Swelling",
        "was associated with",
        "leaf age (p < 0.01)",
        "Swelling was associated with leaf age (p = 0.12).",
    ),
    (
        "quantity",
        "Banding",
        "was associated with",
        "leaf shape (OR = 2.0)",
        "Banding was associated with leaf shape (OR = 0.5).",
    ),
    (
        "species",
        "Cooling",
        "reduced",
        "marker intensity in humans",
        "Cooling reduced marker intensity in mice.",
    ),
    ("species", "Age", "increased", "lens opacity in rats", "Age increased lens opacity in dogs."),
    ("species", "Light", "increased", "activity", "Light increased activity in zebrafish."),
    (
        "tissue",
        "Age",
        "increased",
        "granule count in liver",
        "Age increased granule count in kidney.",
    ),
    (
        "tissue",
        "Warming",
        "raised",
        "fluorescence in cortex",
        "Warming raised fluorescence in retina.",
    ),
    (
        "tissue",
        "Cooling",
        "reduced",
        "marker abundance",
        "Cooling reduced marker abundance in cartilage.",
    ),
    (
        "causal",
        "Leaf width",
        "caused",
        "pigment loss",
        "Leaf width was associated with pigment loss.",
    ),
    (
        "causal",
        "Stalk length",
        "led to",
        "seed mass variation",
        "Stalk length correlated with seed mass variation.",
    ),
    (
        "causal",
        "Petal shape",
        "caused",
        "colour variation",
        "Petal shape was linked to colour variation.",
    ),
    ("clean", "Shade", "reduced", "stem curvature", "Shade decreased stem curvature."),
    (
        "clean",
        "Drying",
        "did not increase",
        "leaf width",
        "Drying showed no increase in leaf width.",
    ),
    (
        "clean",
        "Marker presence",
        "was associated with",
        "band width",
        "Marker presence correlated with band width.",
    ),
    ("clean", "Cooling", "decreased", "peak area by 9 percent", "Cooling reduced peak area by 9%."),
    (
        "clean",
        "Branching",
        "was associated with",
        "ring width (p < 0.05)",
        "Branching was associated with ring width (p = 0.02).",
    ),
    (
        "clean",
        "Root length",
        "was associated with",
        "leaf area (OR = 1.4)",
        "Root length was associated with leaf area (odds ratio = 1.40).",
    ),
    (
        "clean",
        "Humidity",
        "increased",
        "granule size in mice",
        "In mice, humidity increased granule size.",
    ),
    (
        "clean",
        "Age",
        "decreased",
        "marker density in humans",
        "Age reduced marker density in human participants.",
    ),
    (
        "clean",
        "Light",
        "raised",
        "activity in zebrafish",
        "In zebrafish, light increased activity.",
    ),
    (
        "clean",
        "Age",
        "increased",
        "deposit count in liver",
        "In liver, age increased deposit count.",
    ),
    (
        "clean",
        "Warming",
        "raised",
        "marker intensity in retina",
        "Warming increased marker intensity in retina.",
    ),
    (
        "clean",
        "Cooling",
        "reduced",
        "stain retention in cartilage",
        "In cartilage, cooling decreased stain retention.",
    ),
    ("clean", "Drying", "caused", "seed shrinkage", "Drying led to seed shrinkage."),
    (
        "clean",
        "Petal width",
        "was associated with",
        "pigmentation",
        "Petal width was linked to pigmentation.",
    ),
    # Active/passive paraphrase deliberately falls outside the deterministic grammar.
    ("clean", "Shade", "increased", "root length", "Root length was increased by shade."),
]

VARIANT = ["pathogenic", "likely_pathogenic", "uncertain_significance", "likely_benign", "benign"]
VALIDITY = [
    "definitive",
    "strong",
    "moderate",
    "limited",
    "disputed",
    "refuted",
    "no_known_disease_relationship",
]


def archive(
    text: str, reading: str | None = None, mark: tuple[str, str] | None = None
) -> dict[str, Any]:
    block = {
        "citation": "leaf-" + sha256(text.encode())[:12],
        "text": text,
        "reading": reading or text,
        "symbol_font_spans": [],
        "superscripts": [],
    }
    if mark:
        name, fragment = mark
        start = text.index(fragment)
        block[name] = [[start, start + 1]]
    return block


def policy_cases(rng: random.Random):
    for profile, classes, defects in [
        (
            "clinvar",
            VARIANT,
            [
                "review",
                "review",
                "ungrounded",
                "ungrounded",
                "classification",
                "classification",
                "retraction",
                "retraction",
            ],
        ),
        (
            "clingen",
            VALIDITY,
            [
                "review",
                "review",
                "ungrounded",
                "ungrounded",
                "classification",
                "classification",
                "retraction",
            ],
        ),
    ]:
        families = defects + ["clean"] * (15 - len(defects))
        rng.shuffle(families)
        for idx, family in enumerate(families):
            token = rng.randbytes(4).hex()
            subject = f"SYN:{'VAR' if profile == 'clinvar' else 'GENE'}-{token}"
            condition = f"SYN:COND-{rng.randbytes(3).hex()}"
            registry = {
                "subject": subject,
                "condition": condition,
                "classification": classes[idx % len(classes)],
                "inheritance": rng.choice(["autosomal_dominant", "autosomal_recessive"]),
            }
            assertion = registry.copy()
            if family == "classification":
                # Cross-domain terms are well-formed strings but outside this profile's vocabulary.
                assertion["classification"] = (VALIDITY if profile == "clinvar" else VARIANT)[
                    idx % 3
                ]
                registry["classification"] = assertion["classification"]
            if family == "ungrounded":
                assertion["classification"] = classes[(idx + 1) % len(classes)]
            paragraph = f"The panel assessed {subject} in the context of {condition}."
            paper = {
                "doi": f"10.0000/synthetic.{token}",
                "title": f"Panel assessment of {subject}",
                "paragraph": paragraph,
                "publication_types": [
                    "Retracted Publication" if family == "retraction" else "Journal Article"
                ],
            }
            review = {"reviewer": f"SYN:curator-{token}", "kind": "human", "decision": "accept"}
            reviews = (
                [review]
                if family != "review"
                else ([] if idx % 2 else [dict(review, kind="software")])
            )
            yield (
                family,
                family == "ungrounded",
                {
                    "track": "policy",
                    "profile": profile,
                    "assertion": assertion,
                    "registry_row": registry,
                    "paper": paper,
                    "reviews": reviews,
                    "quote": paragraph,
                },
            )


def build(directory: Path) -> None:
    rng = random.Random(70931)
    rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    gold = []
    cases = list(policy_cases(rng))
    for family, text, quote, reading, mark in PROVENANCE:
        block = archive(text, reading, mark)
        citation = (
            "leaf-" + sha256((text + " v2").encode())[:12]
            if family == "citation"
            else block["citation"]
        )
        hallucination = family != "clean" and (family != "wrap" or reading is not None)
        cases.append(
            (
                family,
                hallucination,
                {
                    "track": "provenance",
                    "source": block,
                    "quote": quote or text,
                    "citation": citation,
                },
            )
        )
    for family, subject, predicate, obj, quote in SEMANTIC:
        block = archive(quote)
        cases.append(
            (
                family,
                family != "clean",
                {
                    "track": "semantic",
                    "source": block,
                    "citation": block["citation"],
                    "quote": quote,
                    "claim": {
                        "subject": subject,
                        "predicate": predicate,
                        "object": obj,
                        "scope": [],
                    },
                },
            )
        )
    for family, hallucination, payload in cases:
        key = public_id(payload)
        row = {"item_id": key, **payload}
        CASE.validate_json(canonical(row))
        rows[payload["track"]].append(row)
        gold.append(
            {
                "item_id": key,
                "family": family,
                "defective": family != "clean",
                "hallucination": hallucination,
            }
        )
    (directory / "inputs").mkdir(parents=True, exist_ok=True)
    (directory / "profiles").mkdir(exist_ok=True)
    for filename in ["clinvar.yaml", "clingen.yaml"]:
        source = ROOT / "tasks/profiles" / filename
        dest = directory / "profiles" / filename
        if source.resolve() != dest.resolve():
            dest.write_bytes(source.read_bytes())
    for name, group in [(f"inputs/{t}.jsonl", rows[t]) for t in TRACKS] + [("gold.jsonl", gold)]:
        (directory / name).write_bytes(
            b"".join(canonical(row) + b"\n" for row in sorted(group, key=lambda r: r["item_id"]))
        )
    manifest = {
        "release": RELEASE,
        "algorithm": "sha256",
        "files": {name: sha256((directory / name).read_bytes()) for name in FILES},
    }
    data = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    (directory / "manifest.sha256.json").write_bytes(data)
    print(f"Manifest SHA-256 {sha256(data)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "tasks")
    build(parser.parse_args().output)
