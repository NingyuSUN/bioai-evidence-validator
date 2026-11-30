"""Package resources and strict YAML/JSON input."""

from pathlib import Path
from typing import Any

from bioevidence_validator.config import load_mapping

from .studies import Catalog

DATA = Path(__file__).parent / "data"


def read_mapping(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = load_mapping(path.read_bytes(), str(path))
    return result


def load_catalog(path: Path | None = None) -> Catalog:
    return Catalog.model_validate(read_mapping(path or DATA / "passages.yaml"))
