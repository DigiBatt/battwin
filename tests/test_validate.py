"""Two-layer validation: JSON Schema (public contract) + model rules."""

import json
from pathlib import Path

import pytest

from battwin import (
    TwinEnvelope,
    load,
    load_context,
    load_schema,
    new_envelope,
    validate_dict,
    validate_file,
)

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "cr2032.twin.json"


def _example_doc() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_example_is_valid() -> None:
    assert validate_file(EXAMPLE) == []


def test_schema_and_context_are_packaged() -> None:
    schema = load_schema()
    assert schema["title"] == "Battery Twin Envelope"
    assert load_context()["bte"] == "https://w3id.org/battinfo/def/1004/"
    # Documents of format 0.1 keep the terms they were written with.
    assert load_context("0.1.1")["bte"] == "https://w3id.org/battinfo/twin#"
    with pytest.raises(ValueError, match="no context"):
        load_context("0.3")


def test_missing_identity_reported() -> None:
    doc = _example_doc()
    del doc["identity"]
    problems = validate_dict(doc)
    assert any("identity" in p for p in problems)


def test_bad_kind_reported() -> None:
    doc = _example_doc()
    doc["data"][0]["kind"] = "spreadsheet"
    problems = validate_dict(doc)
    assert any("data/0" in p and "kind" in p for p in problems)


def test_soc_out_of_range_reported() -> None:
    doc = _example_doc()
    doc["state"]["state_of_charge"] = 1.4
    problems = validate_dict(doc)
    assert any("state_of_charge" in p for p in problems)


def test_extra_top_level_field_reported() -> None:
    doc = _example_doc()
    doc["surprise"] = 1
    problems = validate_dict(doc)
    assert problems, "additionalProperties must be rejected"


def test_model_binding_with_both_source_and_inline_reported() -> None:
    doc = _example_doc()
    doc["models"][0]["source"] = "also-a-path.json"
    problems = validate_dict(doc)
    assert problems


def test_jsonld_document_validates() -> None:
    env = load(EXAMPLE)
    assert validate_dict(env.to_jsonld()) == []


def test_unparseable_file_reported(tmp_path: Path) -> None:
    bad = tmp_path / "bad.twin.json"
    bad.write_text("{not json", encoding="utf-8")
    problems = validate_file(bad)
    assert problems and problems[0].startswith("json:")


# --- FIX 1: schema-layer format assertions (date-time / uri) --------------
# The packaged schema marks datetime fields `format: date-time` and
# `identity.battinfo_iri` `format: uri`. Those are asserted by validate_dict's
# schema layer (a strict non-Python consumer catches them too), not only SHACL.


def test_malformed_created_reported_by_schema_layer() -> None:
    doc = _example_doc()
    doc["provenance"]["created"] = "not-a-datetime"
    problems = validate_dict(doc)
    assert any(p.startswith("schema:") and "created" in p and "date-time" in p for p in problems)


def test_malformed_as_of_reported_by_schema_layer() -> None:
    doc = _example_doc()
    doc["state"]["as_of"] = "2026-13-99T99:99:99Z"  # not a real calendar datetime
    problems = validate_dict(doc)
    assert any(p.startswith("schema:") and "as_of" in p and "date-time" in p for p in problems)


def test_malformed_battinfo_iri_reported_by_schema_layer() -> None:
    # battinfo_iri is the only `format: uri` field and pydantic leaves it a bare
    # string, so a schema-layer hit proves format is asserted, not just annotated.
    doc = _example_doc()
    doc["identity"]["battinfo_iri"] = "not a uri"
    problems = validate_dict(doc)
    assert any(p.startswith("schema:") and "battinfo_iri" in p and "uri" in p for p in problems)
    assert not any(p.startswith("model:") and "battinfo_iri" in p for p in problems)


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999"])
@pytest.mark.parametrize(
    "section",
    [
        '"state": {"as_of": "2026-01-01T00:00:00Z", "cycle_count": 1, "energy_throughput_kwh": %s}',
        '"extensions": {"x:y": [1, {"z": %s}]}',
        '"models": [{"kind": "bpx", "name": "m", "inline": {"a": [%s]}}]',
    ],
)
def test_a_number_json_does_not_have_is_refused(tmp_path, number, section):
    text = json.dumps(new_envelope(label="x").to_dict())[:-1] + ", " + section % number + "}"
    path = tmp_path / "x.twin.json"
    path.write_text(text)
    assert validate_file(path)
    with pytest.raises(ValueError):
        load(path)
    with pytest.raises(ValueError):
        TwinEnvelope.model_validate(json.loads(text))


@pytest.mark.parametrize("levels", [201, 1000000])
def test_deep_nesting_is_refused(tmp_path, levels):
    path = tmp_path / "x.twin.json"
    path.write_text('{"extensions": {"x:y": ' + "[" * levels + "]" * levels + "}}")
    assert "nested" in validate_file(path)[0]
    with pytest.raises(ValueError, match="nested"):
        load(path)


def test_a_very_large_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("battwin._sources._MAX_JSON_BYTES", 10)
    path = tmp_path / "x.twin.json"
    path.write_text(json.dumps(new_envelope(label="x").to_dict()))
    assert "larger" in validate_file(path)[0]
