"""Release binding, SHA-256 verification, and strict blind text-only LLM projection."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from .models import CASE, PROFILES, TRACKS, AgentSubmission, Case, Gold

RELEASE = "2.0.0"
ITEMS_PER_TRACK = 100
DEFECTS_PER_TRACK = 50
# Pinned once the 300-item real-paper suite is sealed.
MANIFEST_SHA256 = "22d789400097bb7b20e4fdb7c441cbd8f4a5566d2270ee485d896bd581f3aba2"

INPUTS = tuple(f"inputs/{track}.jsonl" for track in TRACKS)
PROFILE_FILES = tuple(f"profiles/{name}.yaml" for name in PROFILES)
FILES = (*INPUTS, "gold.jsonl", *PROFILE_FILES)

FORBIDDEN_BLIND_TOKENS: tuple[str, ...] = (
    '"pdf_layer_audit"',
    '"independent_reading"',
    '"europepmc_retracted"',
    '"superscripts"',
    '"symbol_font_spans"',
    '"control_char_spans"',
    '"table_cell_verify"',
    '"defective"',
    '"hallucination"',
    '"subfamily"',
    '"anchor_pmcid"',
    "gold.jsonl",
)

T = TypeVar("T")


def tasks_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "tasks"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def public_id(payload: dict[str, Any]) -> str:
    return "bcv2-" + sha256(canonical(payload))[:16]


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"duplicate JSON key {name!r}")
        result[name] = value
    return result


def jsonl(data: bytes, parser: Callable[[bytes], T], name: str) -> Iterator[T]:
    for line, raw in enumerate(data.splitlines(), 1):
        if not raw.strip():
            continue
        try:
            json.loads(raw, object_pairs_hook=_unique)
            yield parser(raw)
        except ValueError as error:
            raise ValueError(f"{name}:{line}: {error}") from error


@dataclass(frozen=True)
class Suite:
    items: tuple[Case, ...]
    gold: dict[str, Gold]
    directory: Path
    manifest_sha256: str


def _hashes(root: Path, *, verify_pinned: bool = True) -> tuple[str, dict[str, str]]:
    manifest_bytes = (root / "manifest.sha256.json").read_bytes()
    actual_sha = sha256(manifest_bytes)
    if verify_pinned and MANIFEST_SHA256 != "0" * 64 and actual_sha != MANIFEST_SHA256:
        raise ValueError(f"manifest differs from pinned release ({actual_sha} != {MANIFEST_SHA256})")
    parsed = json.loads(manifest_bytes)
    hashes: dict[str, str] = parsed["files"]
    if set(hashes) != set(FILES):
        raise ValueError("manifest inventory mismatch")
    return actual_sha, hashes


def _checked(root: Path, name: str, hashes: dict[str, str]) -> bytes:
    data = (root / name).read_bytes()
    if sha256(data) != hashes[name]:
        raise ValueError(f"SHA-256 mismatch for {name}")
    return data


def _inputs(root: Path, hashes: dict[str, str]) -> tuple[Case, ...]:
    inventory = {
        p.relative_to(root).as_posix()
        for folder in ("inputs", "profiles")
        for p in (root / folder).rglob("*")
        if p.is_file()
    }
    if inventory != set(FILES) - {"gold.jsonl"}:
        raise ValueError("unexpected public input or profile inventory")
    for name in PROFILE_FILES:
        _checked(root, name, hashes)
    cases: list[Case] = []
    for track, name in zip(TRACKS, INPUTS, strict=True):
        rows = list(jsonl(_checked(root, name, hashes), CASE.validate_json, name))
        if len(rows) != ITEMS_PER_TRACK or any(row.track != track for row in rows):
            raise ValueError(f"invalid track membership or count in {name}: got {len(rows)}")
        cases.extend(rows)
    for case in cases:
        if public_id(case.model_dump(mode="json", exclude={"item_id"})) != case.item_id:
            raise ValueError(f"item fingerprint mismatch for {case.item_id}")
    if len({case.item_id for case in cases}) != len(cases):
        raise ValueError("duplicate public case")
    return tuple(cases)


def load_inputs(directory: Path | None = None, *, verify_pinned: bool = True) -> tuple[Case, ...]:
    """Load public inputs from an agent bundle containing inputs, profiles, and manifest."""
    root = directory or tasks_dir()
    _, hashes = _hashes(root, verify_pinned=verify_pinned)
    return _inputs(root, hashes)


def load_suite(directory: Path | None = None, *, verify_pinned: bool = True) -> Suite:
    root = directory or tasks_dir()
    manifest_sha, hashes = _hashes(root, verify_pinned=verify_pinned)
    cases = _inputs(root, hashes)
    ids = {case.item_id for case in cases}
    labels = list(
        jsonl(_checked(root, "gold.jsonl", hashes), Gold.model_validate_json, "gold.jsonl")
    )
    gold = {row.item_id: row for row in labels}
    if len(labels) != len(gold) or ids != gold.keys():
        raise ValueError("duplicate or unpaired case identifiers")
    if any(row.hallucination and not row.defective for row in labels):
        raise ValueError("hallucination label on a clean control")
    counts = Counter((case.track, gold[case.item_id].defective) for case in cases)
    if any(counts[track, defect] != DEFECTS_PER_TRACK for track in TRACKS for defect in (True, False)):
        raise ValueError(f"release class balance mismatch: {dict(counts)}")
    return Suite(cases, gold, root, manifest_sha)


def stage_public_bundle(tasks_root: Path, destination: Path) -> Path:
    """Stage ONLY public inputs, profiles, and manifest — NEVER gold.jsonl."""
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for rel in FILES:
        if rel == "gold.jsonl":
            continue
        target = destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tasks_root / rel, target)
    shutil.copyfile(tasks_root / "manifest.sha256.json", destination / "manifest.sha256.json")
    if (destination / "gold.jsonl").exists():
        raise AssertionError("gold.jsonl leaked into staged public bundle")
    return destination


def to_blind_llm_payload(case: Case) -> dict[str, Any]:
    """Project a public case to the realistic text-only LLM view (no PDF-layer or gold oracles)."""
    payload = case.model_dump(mode="json")
    payload.pop("pdf_layer_audit", None)
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    for forbidden in FORBIDDEN_BLIND_TOKENS:
        if forbidden in serialized:
            raise ValueError(f"forbidden oracle/gold token {forbidden} in blind LLM payload")
    return payload


def read_submission(path: Path) -> list[AgentSubmission]:
    return list(jsonl(path.read_bytes(), AgentSubmission.model_validate_json, str(path)))
