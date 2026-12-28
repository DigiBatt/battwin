"""The published hash vectors, and the rules of format 0.2."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from battwin import (
    DataLink,
    StateSnapshot,
    from_dict,
    load,
    load_schema,
    new_envelope,
    save,
    validate_dict,
    validate_file,
)
from battwin._sources import parse_json
from battwin.cli import main

ROOT = Path(__file__).parents[1]
VECTORS = json.loads((ROOT / "conformance" / "hash-vectors.json").read_text("utf-8"))
AS_OF = "2026-01-01T00:00:00Z"


def _named(kind: str) -> list:
    return [pytest.param(vector, id=vector["name"]) for vector in VECTORS[kind]]


@pytest.mark.parametrize("vector", _named("valid"))
def test_a_document_has_its_published_hash(vector, tmp_path):
    document = parse_json(vector["document"])
    twin = from_dict(document)
    assert twin.canonical_json() == vector["canonical"]
    assert twin.content_hash() == vector["content_hash"]
    path = tmp_path / "x.twin.json"
    for jsonld in (False, True):
        assert load(save(twin, path, jsonld=jsonld)).content_hash() == vector["content_hash"]
    if vector["name"].startswith("0.2/"):
        assert validate_dict(document) == []


@pytest.mark.parametrize("vector", _named("invalid"))
def test_a_document_outside_the_normal_form_is_refused(vector, tmp_path):
    path = tmp_path / "x.twin.json"
    path.write_text(vector["document"], encoding="utf-8")
    with pytest.raises(ValueError):
        load(path).content_hash()
    assert validate_file(path)


def test_a_chain_goes_from_0_1_to_0_2():
    first, second = (from_dict(parse_json(text)) for text in VECTORS["chain"])
    assert (first.bte_version, second.bte_version) == ("0.1.1", "0.2")
    assert second.version.previous == first.content_hash()


def test_the_vectors_are_what_the_script_writes():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import make_hash_vectors
    finally:
        sys.path.pop(0)
    assert make_hash_vectors.build() == VECTORS


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_javascript_computes_the_same_hashes():
    ran = subprocess.run(
        ["node", str(ROOT / "conformance" / "check.mjs")], capture_output=True, text=True
    )
    assert ran.returncode == 0, ran.stderr
    assert "vectors agree" in ran.stdout


# -- versions -----------------------------------------------------------------


def _state(charge: float) -> StateSnapshot:
    return StateSnapshot(as_of=AS_OF, state_of_charge=charge)


def test_a_new_twin_is_0_2_and_keeps_no_history():
    first = new_envelope(label="x").next_version(state=_state(0.9))
    second = first.next_version(state=_state(0.8))
    assert second.bte_version == "0.2"
    assert "state_history" not in second.to_dict()
    assert second.version.changed == ["state"]
    assert validate_dict(second.to_dict()) == []


def _old() -> dict:
    return {**new_envelope(label="x").to_dict(), "bte_version": "0.1.1"}


def test_a_twin_of_0_1_stays_there_until_told_otherwise():
    first = from_dict(_old()).next_version(state=_state(0.9))
    second = first.next_version(state=_state(0.8))
    assert (second.bte_version, len(second.state_history)) == ("0.1.1", 1)
    third = second.next_version(bte_version="0.2", data=[DataLink(kind="bdf", uri="x.bdf.csv")])
    assert (third.bte_version, third.state_history) == ("0.2", [])
    assert third.state == second.state
    assert third.version.previous == second.content_hash()
    assert third.version.changed == ["data", "state_history"]


@pytest.mark.parametrize(("start", "to"), [("0.2", "0.1.1"), ("0.1.1", "0.1.0"), ("0.2", "0.3")])
def test_a_twin_does_not_continue_in_another_format(start, to):
    with pytest.raises(ValueError, match="cannot continue"):
        from_dict({**new_envelope(label="x").to_dict(), "bte_version": start}).next_version(
            bte_version=to
        )


def test_a_large_integer_is_named():
    twin = new_envelope(label="x").next_version(extensions={"lab:n": [2**53 + 1]})
    with pytest.raises(ValueError, match="extensions/lab:n/0 is an integer too large"):
        twin.content_hash()
    whole = new_envelope(label="x").next_version(extensions={"lab:n": [2**53, 1e20, 2.0**60]})
    assert from_dict(json.loads(whole.canonical_json())).content_hash() == whole.content_hash()


def test_each_format_has_its_own_schema(capsys):
    assert load_schema()["$id"] == (
        "https://w3id.org/battinfo/def/1004/0.2.0/twin-envelope.schema.json"
    )
    assert load_schema("0.1.0")["$id"] == "https://w3id.org/battinfo/twin/schema/0.1"
    with pytest.raises(ValueError, match="no schema"):
        load_schema("0.3")
    assert main(["schema", "--bte-version", "0.1"]) == 0
    assert json.loads(capsys.readouterr().out) == load_schema("0.1.1")
