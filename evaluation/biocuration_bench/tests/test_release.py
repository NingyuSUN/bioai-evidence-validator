import json
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from biocuration_bench import load_inputs, load_suite
from biocuration_bench.data import FILES, MANIFEST_SHA256, sha256
from biocuration_bench.models import CASE, TRACKS, PolicyCase

ROOT = Path(__file__).resolve().parents[1]


def test_sealed_inventory_and_composition(suite):
    blob = (suite.directory / "manifest.sha256.json").read_bytes()
    assert sha256(blob) == MANIFEST_SHA256
    assert json.loads(blob)["files"] == {
        name: sha256((suite.directory / name).read_bytes()) for name in FILES
    }
    assert set(suite.gold) == {case.item_id for case in suite.items}
    assert Counter((c.track, suite.gold[c.item_id].defective) for c in suite.items) == {
        (t, status): 15 for t in TRACKS for status in (True, False)
    }
    assert Counter(c.profile for c in suite.items if isinstance(c, PolicyCase)) == {
        "clinvar": 15,
        "clingen": 15,
    }
    assert (
        len(
            {
                c.assertion.subject if isinstance(c, PolicyCase) else c.source.text
                for c in suite.items
            }
        )
        == 90
    )
    for case in suite.items:
        assert CASE.validate_json(case.model_dump_json()) == case


def test_rebuild_exact_bytes(tmp_path, suite):
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/generate_suite.py"), "--output", str(tmp_path)],
        check=True,
    )
    for name in (*FILES, "manifest.sha256.json"):
        assert (tmp_path / name).read_bytes() == (suite.directory / name).read_bytes()


@pytest.mark.parametrize("name", [*FILES, "manifest.sha256.json"])
def test_tamper_rejected(suite, tmp_path, name):
    shutil.copytree(suite.directory, tmp_path, dirs_exist_ok=True)
    with (tmp_path / name).open("ab") as handle:
        handle.write(b" ")
    with pytest.raises(ValueError, match="SHA-256 mismatch|pinned release"):
        load_suite(tmp_path)


def test_agent_view_runs_without_gold_and_rejects_extra_public_files(suite, tmp_path):
    for name in FILES:
        if name != "gold.jsonl":
            (tmp_path / name).parent.mkdir(exist_ok=True)
            shutil.copyfile(suite.directory / name, tmp_path / name)
    shutil.copyfile(suite.directory / "manifest.sha256.json", tmp_path / "manifest.sha256.json")
    assert load_inputs(tmp_path) == suite.items
    shutil.copyfile(suite.directory / "gold.jsonl", tmp_path / "inputs/answers.jsonl")
    with pytest.raises(ValueError, match="inventory"):
        load_inputs(tmp_path)


def test_inputs_exclude_answer_fields(suite):
    def keys(value):
        if isinstance(value, dict):
            for key, item in value.items():
                yield key
                yield from keys(item)
        elif isinstance(value, list):
            for item in value:
                yield from keys(item)

    for case in suite.items:
        assert set(keys(case.model_dump())).isdisjoint(
            {"gold", "defective", "family", "hallucination", "expected_decision"}
        )
    payload = suite.items[0].model_dump()
    payload["source"]["defective"] = True
    with pytest.raises(ValidationError):
        CASE.validate_json(json.dumps(payload))
