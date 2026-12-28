"""The draft vocabulary in vocabulary/ agrees with the format and loses nothing it maps."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from battwin import TwinEnvelope, load_schema

rdflib = pytest.importorskip("rdflib")

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_vocabulary", ROOT / "vocabulary" / "build.py")
build = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = build
spec.loader.exec_module(build)

FILES = build.files()
BTE = rdflib.Namespace(f"https://w3id.org/battinfo/def/{build.PLACEHOLDER}/")
UNMAPPED = {"specification.chemistry", "specification.form_factor"}

#: A twin that uses every field.
TWIN = {
    "bte_version": "0.2",
    "id": "urn:bte:example:0001",
    "identity": {
        "label": "Example cell",
        "manufacturer": "Example maker",
        "model": "X1",
        "serial_number": "S-1",
        "battinfo_iri": "https://example.org/cell/1",
        "passport_id": "P-1",
    },
    "specification": {
        "battinfo_record": "https://example.org/spec/1",
        "chemistry": "NMC",
        "form_factor": "21700",
        "nominal_capacity_ah": 4.5,
        "nominal_voltage_volt": 3.6,
    },
    "models": [
        {
            "kind": "bpx",
            "name": "by reference",
            "source": "https://example.org/bpx/1",
            "solver_hint": "pybamm",
            "validity": {"temperature_celsius": [25.0, 25.0], "state_of_charge": [0.9, 1.0]},
        },
        {"kind": "custom", "name": "embedded", "inline": {"state": {"kind": None}, "x": [1, 2]}},
    ],
    "state": {
        "as_of": "2030-01-01T00:00:00Z",
        "state_of_charge": 0.5,
        "state_of_health": 0.9,
        "cycle_count": 7,
        "internal_resistance_ohm": 0.02,
        "energy_throughput_kwh": 1.5,
        "equivalent_full_cycles": 6.5,
        "method": "coulomb_counting",
        "source_data": "https://example.org/dataset/1",
    },
    "data": [
        {
            "kind": "bdf",
            "uri": "https://example.org/dataset/2",
            "role": "cycling",
            "description": "Example data",
        }
    ],
    "provenance": {
        "created": "2030-01-01T00:00:00Z",
        "created_by": "Example lab",
        "tool": "example 1.0",
        "funding": "Example grant",
    },
    "extensions": {"lab:shelf": "3"},
    "version": {
        "number": 2,
        "previous": "sha256:" + "0" * 64,
        "changed": ["state", "data"],
        "timestamp": "2030-01-01T00:00:00Z",
    },
}


@pytest.fixture(scope="module")
def vocabulary():
    return rdflib.Graph().parse(data=FILES["vocab.ttl"], format="turtle")


@pytest.fixture(scope="module")
def twin():
    TwinEnvelope.model_validate(TWIN)
    document = {
        "@context": json.loads(FILES["context.jsonld"])["@context"],
        "@id": TWIN["id"],
        "@type": "TwinEnvelope",
        **TWIN,
    }
    return rdflib.Graph().parse(data=json.dumps(document), format="json-ld")


def _keys(schema: dict, node: dict, path: str = "") -> set[str]:
    """The path of every key that the JSON Schema defines."""
    found: set[str] = set()
    for part in [node, *node.get("anyOf", []), *node.get("oneOf", []), *node.get("allOf", [])]:
        if "$ref" in part:
            found |= _keys(schema, schema["$defs"][part["$ref"].rsplit("/", 1)[1]], path)
        if isinstance(part.get("items"), dict):
            found |= _keys(schema, part["items"], path)
        for key, value in part.get("properties", {}).items():
            here = f"{path}.{key}".lstrip(".")
            found |= {here} | _keys(schema, value, here)
    return found


def test_the_files_in_the_repository_are_current() -> None:
    folder = ROOT / "vocabulary" / build.RELEASE
    assert {p.name for p in folder.iterdir()} == set(FILES)
    for name, text in FILES.items():
        assert (folder / name).read_text("utf-8") == text, name


def test_every_key_of_the_format_has_a_decision() -> None:
    schema = load_schema("0.2")
    fields = {f"{f.block}.{f.key}".lstrip(".") for f in build.FIELDS}
    assert len(fields) == len(build.FIELDS)
    # "id" is written as "@id"; "@context", "@id" and "@type" belong to JSON-LD.
    assert {k for k in _keys(schema, schema) if "@" not in k} - {"id"} == fields
    assert {f"{f.block}.{f.key}" for f in build.FIELDS if not f.term} == UNMAPPED


def test_a_term_has_one_meaning_and_a_definition() -> None:
    terms = [f.term for f in build.FIELDS if build.own(f)]
    assert len({t.lower() for t in terms}) == len(terms)
    assert all(f.label and f.definition for f in build.FIELDS if build.own(f))


def test_the_twin_uses_exactly_the_terms_of_the_vocabulary(vocabulary, twin) -> None:
    defined = {s for s in vocabulary.subjects() if str(s).startswith(BTE)}
    used = {term for triple in twin for term in triple if str(term).startswith(BTE)}
    assert used == defined


def test_every_mapped_key_reaches_the_graph(twin) -> None:
    predicates = {str(p) for p in twin.predicates()}
    for field in build.FIELDS:
        if field.term:
            prefix, _, name = field.term.rpartition(":")
            assert (build.PREFIXES[prefix] if prefix else str(BTE)) + name in predicates, field


def test_a_window_keeps_its_order_and_equal_ends(twin) -> None:
    def window(term):
        (head,) = twin.objects(None, term)
        return [value.toPython() for value in twin.items(head)]

    assert window(BTE.temperatureWindow) == [25.0, 25.0]
    assert window(BTE.stateOfChargeWindow) == [0.9, 1.0]
    assert len(list(twin.objects(None, BTE.stateOfCharge))) == 1


def test_battery_and_design_are_told_apart(twin) -> None:
    assert [str(o) for o in twin.objects(None, BTE.batteryRecord)] == ["https://example.org/cell/1"]
    assert [str(o) for o in twin.objects(None, BTE.specificationRecord)] == [
        "https://example.org/spec/1"
    ]


def test_an_embedded_model_stays_one_value(twin) -> None:
    (value,) = twin.objects(None, BTE.embeddedModelDocument)
    assert json.loads(value) == TWIN["models"][1]["inline"]


def test_numbers_have_one_type_in_every_processor() -> None:
    decimals = {
        key
        for part in load_schema("0.2")["$defs"].values()
        for key, value in part.get("properties", {}).items()
        if value.get("type") == "number"
    }
    assert decimals == build.DECIMALS
