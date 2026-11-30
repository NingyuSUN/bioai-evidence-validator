"""Release binding, strict JSONL parsing and isolation of evaluator annotations."""

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from .models import CASE, TRACKS, AgentSubmission, Case, Gold

RELEASE = "1.0.0"
MANIFEST_SHA256 = "8b1fe17ea38c7244b0b7dffbcbb0c9ae063316f81298d6a190cf320199ef2bd3"
INPUTS = tuple(f"inputs/{track}.jsonl" for track in TRACKS)
FILES = (*INPUTS, "gold.jsonl", "profiles/clinvar.yaml", "profiles/clingen.yaml")
T = TypeVar("T")


def tasks_dir() -> Path:
    bundled = Path(__file__).resolve().parent / "assets"
    return bundled if bundled.is_dir() else Path(__file__).resolve().parents[2] / "tasks"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def public_id(payload: dict[str, Any]) -> str:
    return "bc-" + sha256(canonical(payload))[:16]


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"duplicate JSON key {name!r}")
        result[name] = value
    return result


def jsonl(data: bytes, parser: Callable[[bytes], T], name: str) -> Iterator[T]:
    for line, raw in enumerate(data.splitlines(), 1):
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


def _hashes(root: Path) -> dict[str, str]:
    manifest = (root / "manifest.sha256.json").read_bytes()
    if sha256(manifest) != MANIFEST_SHA256:
        raise ValueError("manifest differs from the pinned release")
    hashes: dict[str, str] = json.loads(manifest)["files"]
    if set(hashes) != set(FILES):
        raise ValueError("manifest inventory mismatch")
    return hashes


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
    for name in ("profiles/clinvar.yaml", "profiles/clingen.yaml"):
        _checked(root, name, hashes)
    cases = []
    for track, name in zip(TRACKS, INPUTS, strict=True):
        rows = list(jsonl(_checked(root, name, hashes), CASE.validate_json, name))
        if len(rows) != 30 or any(row.track != track for row in rows):
            raise ValueError(f"invalid track membership in {name}")
        cases.extend(rows)
    for case in cases:
        if public_id(case.model_dump(exclude={"item_id"})) != case.item_id:
            raise ValueError(f"item fingerprint mismatch for {case.item_id}")
    if len({case.item_id for case in cases}) != len(cases):
        raise ValueError("duplicate public case")
    return tuple(cases)


def load_inputs(directory: Path | None = None) -> tuple[Case, ...]:
    """Verify an agent-only distribution containing inputs, policies and manifest."""
    root = directory or tasks_dir()
    return _inputs(root, _hashes(root))


def load_suite(directory: Path | None = None) -> Suite:
    root = directory or tasks_dir()
    hashes = _hashes(root)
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
    if any(counts[track, defect] != 15 for track in TRACKS for defect in (True, False)):
        raise ValueError("release class balance mismatch")
    return Suite(cases, gold, root)


def read_submission(path: Path) -> list[AgentSubmission]:
    return list(jsonl(path.read_bytes(), AgentSubmission.model_validate_json, str(path)))
