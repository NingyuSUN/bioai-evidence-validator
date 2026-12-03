"""Source grounding: recompute from pinned source snapshots what a record only asserts.

The engine trusts supplied metadata. A grounder moves that trust boundary toward the source: given
the exact source bytes, it recomputes what the record claims (hashes, identifiers, derived evidence)
and reports disagreements as findings. Grounding is optional, offline and deterministic; without
grounders, validation and its reports are unchanged.

Rule codes (all apply to every requested use):
  BEV014 error   source bytes in the snapshot store do not match the record's frozen hash
  BEV015 review  the source cannot confirm it: bytes unavailable, or an item the grounder cannot recompute
  BEV016 error   a cited identifier does not exist in the source
  BEV017 error   the record disagrees with what the source says
  BEV018 review  the source holds evidence the record leaves out
  BEV019 error   the cited source is retracted
  BEV022 review  a semantic cue suggests the quote is misread (see `semantic`)
  BEV023 error   a cited identifier is obsolete, withdrawn or not its current name (see `identifiers`)
  BEV024 error   a cited identifier is malformed, or of the wrong kind for its place (see `identifiers`)
  BEV025 review  a pinned reference resource contradicts the claim or its evidence (see `crosscheck`)
  BEV026 review  measurements contradict the ontology definition of the claimed term (see `definitions`)
  BEV027 review  a supporting quote does not establish the claim in the opt-in semantic support check

A grounder may also offer `verified_items(record)`: the evidence items it confirmed against their source.
Only those count for evidence types a profile lists under `verified_evidence_types` (BEV020 otherwise).
Quote grounders can also implement `check_with_verified_quotes(record)` to return findings and
the IDs of items whose `extracted_text` was confirmed. Item-level verification alone cannot prove a quote.

Domain grounders (which fields to recompute for a given source format) live with their importers,
outside the engine. Generic grounders: `SourceBytesGrounder` (here), `identifiers` (ontology terms, gene symbols,
variant nomenclature), `tables` (rows of a pinned table), `crosscheck` (a pinned reference resource), `literature`.
"""
from __future__ import annotations

import gzip
import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from .engine import Finding

SEVERITY = {"BEV014": "error", "BEV015": "review", "BEV016": "error", "BEV017": "error", "BEV018": "review",
            "BEV019": "error", "BEV022": "review", "BEV023": "error", "BEV024": "error", "BEV025": "review",
            "BEV026": "review", "BEV027": "review"}


class Grounder(Protocol):
    name: str

    def check(self, record: dict[str, Any]) -> list[Finding]: ...


def finding(record: dict[str, Any], rule_id: str, message: str, field_path: str) -> Finding:
    return Finding(rule_id, SEVERITY[rule_id], message, field_path, list(record["requested_uses"]))


class SnapshotStore:
    """Local source bytes, looked up by frozen SHA-256 and re-hashed when loaded (never trusted by name)."""

    def __init__(self, loaders: dict[str, Callable[[], bytes]] | None = None):
        self._loaders = {key.lower(): loader for key, loader in (loaders or {}).items()}
        self._cache: dict[str, tuple[bytes | None, bool]] = {}

    @classmethod
    def from_directory(cls, directory: Path) -> SnapshotStore:
        """Files named by their SHA-256, optionally with an extension (e.g. `ab12….json`). A `.gz` file is
        decompressed first: its name is the hash of the uncompressed bytes."""
        def unzip(path: Path) -> Callable[[], bytes]:
            return lambda: gzip.decompress(path.read_bytes())

        loaders: dict[str, Callable[[], bytes]] = {}
        for path in sorted(Path(directory).iterdir()):
            key = path.name.split(".", 1)[0].lower()
            if path.is_file() and len(key) == 64:
                loaders[key] = unzip(path) if path.suffix == ".gz" else path.read_bytes
        return cls(loaders)

    def _load(self, sha256: str) -> tuple[bytes | None, bool]:
        key = sha256.lower()
        if key not in self._cache:
            loader = self._loaders.get(key)
            data = loader() if loader else None
            self._cache[key] = (data, data is not None and hashlib.sha256(data).hexdigest() == key)
        return self._cache[key]

    def get(self, sha256: str) -> bytes | None:
        return self._load(sha256)[0]

    def verified(self, sha256: str) -> bool:
        return self._load(sha256)[1]


class SourceBytesGrounder:
    """Recompute every source artifact's hash from the snapshot store instead of trusting `observed_sha256`."""

    name = "source-bytes"

    def __init__(self, store: SnapshotStore):
        self.store = store

    def check(self, record: dict[str, Any]) -> list[Finding]:
        findings = []
        for index, source in enumerate(record["source_artifacts"]):
            path = f"$.source_artifacts[{index}]"
            if self.store.get(source["sha256"]) is None:
                findings.append(finding(record, "BEV015", "Source bytes for this frozen hash are not in the snapshot store.", path))
            elif not self.store.verified(source["sha256"]):
                findings.append(finding(record, "BEV014", "Snapshot bytes do not hash to the record's frozen hash.", path))
        return findings
