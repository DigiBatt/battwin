"""Third validation layer: SHACL shapes over the JSON-LD rendering.

The pyshacl-requiring tests are skipped when the ``battwin[shacl]`` extra is
not installed, so the core suite stays green without it.
"""

import builtins
import copy
import importlib.util
import json
from pathlib import Path

import pytest

from battwin import from_dict, load, load_shapes, shacl_problems, validate_dict
from battwin.cli import main

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "cr2032.twin.json"

HAS_PYSHACL = importlib.util.find_spec("pyshacl") is not None
needs_pyshacl = pytest.mark.skipif(not HAS_PYSHACL, reason="requires the battwin[shacl] extra")


def _example_doc() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_shapes_are_packaged() -> None:
    assert "bte:TwinEnvelopeShape" in load_shapes("0.1.1")
    assert "sh:NodeShape" in load_shapes()


@needs_pyshacl
@pytest.mark.parametrize("version", ["0.1", "0.2"])
def test_shapes_parse_as_turtle(version: str) -> None:
    from rdflib import Graph

    graph = Graph()
    graph.parse(data=load_shapes(version), format="turtle")
    assert len(graph) > 0


@needs_pyshacl
def test_example_conforms() -> None:
    assert shacl_problems(_example_doc()) == []


@needs_pyshacl
def test_jsonld_rendering_conforms() -> None:
    assert shacl_problems(load(EXAMPLE).to_jsonld()) == []


@needs_pyshacl
def test_soc_out_of_range_reported() -> None:
    doc = _example_doc()
    doc["state"]["state_of_charge"] = 1.5
    problems = shacl_problems(doc)
    assert any(p.startswith("shacl:") and "stateOfCharge" in p for p in problems)


@needs_pyshacl
def test_negative_throughput_reported() -> None:
    doc = _example_doc()
    doc["state"]["energy_throughput_kwh"] = -2
    problems = shacl_problems(doc)
    assert any(p.startswith("shacl:") and "energyThroughputKilowattHour" in p for p in problems)


@needs_pyshacl
def test_wrong_datetime_type_reported() -> None:
    doc = _example_doc()
    doc["state"]["as_of"] = 20260707  # a number, not a schema:DateTime string
    problems = shacl_problems(doc)
    assert any(p.startswith("shacl:") and "asOf" in p for p in problems)


@needs_pyshacl
def test_non_canonical_datetime_reported() -> None:
    doc = _example_doc()
    doc["state"]["as_of"] = "2026-07-07T12:00:00+02:00"  # offset, not canonical 'Z'
    problems = shacl_problems(doc)
    assert any(p.startswith("shacl:") and "RFC 3339" in p for p in problems)


@needs_pyshacl
def test_missing_identity_name_reported() -> None:
    doc = _example_doc()
    del doc["identity"]["label"]
    problems = shacl_problems(doc)
    assert any(p.startswith("shacl:") and "schema:name" in p for p in problems)


@needs_pyshacl
def test_validate_dict_shacl_keyword() -> None:
    doc = _example_doc()
    doc["state"]["state_of_charge"] = 1.5
    without = validate_dict(doc)
    with_shacl = validate_dict(copy.deepcopy(doc), shacl=True)
    assert not any(p.startswith("shacl:") for p in without)
    assert any(p.startswith("shacl:") for p in with_shacl)


def test_missing_pyshacl_gives_helpful_error(monkeypatch) -> None:
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "pyshacl" or name.startswith("pyshacl."):
            raise ImportError(f"No module named '{name}'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(ImportError, match=r"battwin\[shacl\]"):
        shacl_problems(_example_doc())


@needs_pyshacl
def test_cli_validate_shacl_ok(capsys) -> None:
    assert main(["validate", "--shacl", str(EXAMPLE)]) == 0
    assert "ok" in capsys.readouterr().out


@needs_pyshacl
def test_cli_validate_shacl_reports_problems(tmp_path: Path, capsys) -> None:
    doc = _example_doc()
    doc["state"]["state_of_charge"] = 1.5
    bad = tmp_path / "bad.twin.json"
    bad.write_text(json.dumps(doc), encoding="utf-8")

    assert main(["validate", "--shacl", str(bad)]) == 1
    out = capsys.readouterr().out
    assert "INVALID" in out
    assert "shacl:" in out


def test_cli_shacl_without_extra_is_a_clean_error(monkeypatch, capsys) -> None:
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "pyshacl" or name.startswith("pyshacl."):
            raise ImportError(f"No module named '{name}'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert main(["validate", "--shacl", str(EXAMPLE)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error:")
    assert "battwin[shacl]" in err


# --- FIX 3: SHACL rejects non-canonical trailing-zero datetimes -----------
# Canonical RFC 3339 UTC form (SPEC §4) carries no trailing fractional zero, so
# `.500Z` and `.000Z` are non-canonical while `.5Z`, `.123456Z`, and a plain
# `Z` (no fraction) are canonical.


@needs_pyshacl
@pytest.mark.parametrize("bad", ["2026-07-07T12:00:00.500Z", "2026-07-07T12:00:00.000Z"])
def test_trailing_zero_datetime_reported(bad: str) -> None:
    doc = _example_doc()
    doc["state"]["as_of"] = bad
    problems = validate_dict(doc, shacl=True)
    assert any(p.startswith("shacl:") and "asOf" in p for p in problems)


@needs_pyshacl
@pytest.mark.parametrize(
    "good", ["2026-07-07T12:00:00.5Z", "2026-07-07T12:00:00.123456Z", "2026-07-07T12:00:00Z"]
)
def test_canonical_fractional_datetime_passes(good: str) -> None:
    doc = _example_doc()
    doc["state"]["as_of"] = good
    assert validate_dict(doc, shacl=True) == []


# --- Format 0.2, which has a context and shapes of its own ----------------


def _doc_0_2() -> dict:
    return {
        "bte_version": "0.2",
        "id": "urn:example:twin",
        "identity": {"label": "Example cell"},
        "models": [
            {
                "kind": "bpx",
                "name": "m",
                "source": "https://example.org/bpx",
                "validity": {"state_of_charge": [0.1, 0.9]},
            }
        ],
        "state": {
            "as_of": "2030-01-01T00:00:00.5Z",
            "state_of_charge": 0.5,
            "state_of_health": 1,
            "energy_throughput_kwh": 1.5,
            "equivalent_full_cycles": 6.5,
        },
        "provenance": {"created": "2030-01-01T00:00:00Z"},
        "version": {"number": 1, "timestamp": "2030-01-01T00:00:00Z"},
    }


@needs_pyshacl
def test_a_0_2_document_conforms() -> None:
    assert validate_dict(_doc_0_2(), shacl=True) == []
    assert shacl_problems(from_dict(_doc_0_2()).to_jsonld()) == []


@needs_pyshacl
@pytest.mark.parametrize(
    ("section", "key", "value", "term"),
    [
        ("identity", "label", None, "schema:name"),
        ("state", "state_of_charge", 1.5, "bte:stateOfCharge"),
        ("state", "state_of_health", 1.6, "bte:stateOfHealth"),
        ("state", "energy_throughput_kwh", -2, "bte:energyThroughput"),
        ("state", "equivalent_full_cycles", -1, "bte:equivalentFullCycles"),
        ("state", "as_of", 20300101, "bte:asOf"),
        ("state", "as_of", "2030-01-01T00:00:00", "bte:asOf"),
        ("provenance", "created", "yesterday", "dcterms:created"),
        ("version", "timestamp", "2030-13-01T00:00:00Z", "bte:versionTimestamp"),
    ],
)
def test_a_problem_in_a_0_2_document_is_reported(section, key, value, term) -> None:
    doc = _doc_0_2()
    if value is None:
        del doc[section][key]
    else:
        doc[section][key] = value
    problems = shacl_problems(doc)
    assert problems and all(term in problem for problem in problems)


@needs_pyshacl
@pytest.mark.parametrize("window", [[-0.1, 0.9], [0.1, 1.9]])
def test_both_ends_of_a_0_2_window_are_checked(window) -> None:
    doc = _doc_0_2()
    doc["models"][0]["validity"]["state_of_charge"] = window
    (problem,) = shacl_problems(doc)
    assert "bte:stateOfChargeWindow" in problem
