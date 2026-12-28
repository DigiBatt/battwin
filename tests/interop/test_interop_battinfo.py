"""battwin and BattINFO: record addresses, parameter sets and canonical JSON.

A test marked ``xfail`` shows a known disagreement and names the error it fails
with. The change that settles it removes the mark.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import battwin._jcs
from battwin import from_dict, pull
from battwin.battinfo import stated_iri

OLD = "https://w3id.org/battinfo"
NEW = "https://w3id.org/battinfo/id/1001"
CELL = "cell/aaaa-aaaa-aaaa-aaaa"
SPEC = "spec/bbbb-bbbb-bbbb-bbbb"
DATASET = "dataset/cccc-cccc-cccc-cccc"
MATERIAL = "dataset/dddd-dddd-dddd-dddd"

#: Records by their path. Each is served at both addresses and states the new one.
RECORDS = {
    CELL: {
        "title": "Example cell 1",
        "battinfo_records": {
            "cell": {"cell_instance": {"id": f"{NEW}/{CELL}", "cell_spec_id": f"{OLD}/{SPEC}"}}
        },
        "relatedResources": [{"resource_type": "dataset", "canonical_iri": f"{OLD}/{DATASET}"}],
    },
    SPEC: {
        "title": "Example cell",
        "battinfo_records": {"cell_spec": {"cell_spec": {"name": "Example cell"}}},
    },
    DATASET: {
        "title": "Example data",
        "battinfo_records": {"dataset": {"dataset": {"name": "Example data"}}},
    },
    MATERIAL: {
        "title": "Example material",
        "battinfo_records": {
            "parameter_set": {
                "parameter_set": {
                    "scope": "material",
                    "material_kind": "graphite",
                    "claims": [{"parameter": "solid_diffusivity"}],
                }
            }
        },
    },
}


def _served(iri: str) -> dict:
    path = iri.removeprefix(NEW).removeprefix(OLD).strip("/")
    return {"@id": f"{NEW}/{path}", **RECORDS[path]}


def _document(version: str) -> dict:
    document = {
        "bte_version": version,
        "id": "urn:example:twin",
        "identity": {"label": "Example"},
        "models": [],
        "state_history": [],
        "data": [],
        "provenance": {"created": "2026-01-01T00:00:00Z"},
        "extensions": {"lab:limit": 1.0, "lab:place": "Ålesund", "lab:step": 0.00001},
        "version": {"number": 1, "changed": [], "timestamp": "2026-01-01T00:00:00Z"},
    }
    if version == "0.2":  # written without empty lists
        del document["models"], document["state_history"], document["data"]
        del document["version"]["changed"]
    return document


#: The same document as RFC 8785 writes it.
RFC_8785 = (
    '{"bte_version":"0.2","extensions":{"lab:limit":1,"lab:place":"Ålesund","lab:step":0.00001},'
    '"id":"urn:example:twin","identity":{"label":"Example"},'
    '"provenance":{"created":"2026-01-01T00:00:00Z"},'
    '"version":{"number":1,"timestamp":"2026-01-01T00:00:00Z"}}'
)


def test_the_expected_text_is_what_battinfo_writes():
    jcs = pytest.importorskip("battinfo._jcs")
    assert jcs.canonical_json(_document("0.2")) == RFC_8785


def test_a_document_of_format_0_1_keeps_its_hash():
    expected = json.dumps(_document("0.1.1"), sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(expected.encode()).hexdigest()
    assert from_dict(_document("0.1.1")).content_hash() == f"sha256:{digest}"


def test_a_format_version_battwin_does_not_know_is_refused():
    with pytest.raises(ValueError, match="9.0"):
        from_dict(_document("9.0"))
    copied = from_dict(_document("0.1.1")).model_copy(update={"bte_version": "9.0"})
    with pytest.raises(ValueError, match="9.0"):
        copied.content_hash()
    with pytest.raises(ValueError, match="9.0"):
        copied.next_version()


def test_the_hash_rule_is_the_code_of_battinfo():
    jcs = pytest.importorskip("battinfo._jcs")
    ours, theirs = (Path(module.__file__).read_text("utf-8") for module in (battwin._jcs, jcs))
    assert ours == theirs


def test_a_document_of_format_0_2_is_hashed_as_rfc_8785_says():
    digest = hashlib.sha256(RFC_8785.encode()).hexdigest()
    assert from_dict(_document("0.2")).content_hash() == f"sha256:{digest}"


@pytest.mark.parametrize("base", [OLD, NEW])
def test_a_cell_has_one_address(base):
    assert pull(f"{base}/{CELL}", fetch=_served).identity.battinfo_iri == f"{NEW}/{CELL}"


def test_what_a_cell_links_to_has_one_address():
    twin = pull(f"{NEW}/{CELL}", fetch=_served)
    assert twin.specification is not None
    assert twin.specification.battinfo_record == f"{NEW}/{SPEC}"
    assert [link.uri for link in twin.data] == [f"{NEW}/{DATASET}"]


def test_a_dataset_named_by_both_addresses_is_linked_once():
    twin = pull(f"{NEW}/{CELL}", datasets=[f"{NEW}/{DATASET}"], fetch=_served)
    assert [link.uri for link in twin.data] == [f"{NEW}/{DATASET}"]


@pytest.mark.parametrize(
    "stated",
    [
        None,
        "https://example.org/cell/1",
        f"{OLD}/id/1002/{CELL}",
        f"{NEW}/cell/eeee-eeee-eeee-eeee",
        f"{NEW}/{SPEC}",
    ],
)
def test_the_address_of_another_record_is_not_taken_over(stated):
    assert stated_iri({"@id": stated}, f"{OLD}/{CELL}") == f"{OLD}/{CELL}"


@pytest.mark.parametrize("left", [OLD, NEW, f"{OLD}/id/1002"])
@pytest.mark.parametrize("right", [OLD, NEW, f"{OLD}/id/1002"])
def test_two_addresses_are_one_record_when_battinfo_says_so(left, right):
    same_record = pytest.importorskip("battinfo.namespace").same_record
    asked, stated = f"{left}/{CELL}", f"{right}/{CELL}"
    assert (stated_iri({"@id": stated}, asked) == stated) == same_record(asked, stated)


@pytest.mark.xfail(raises=AssertionError, reason="the refusal does not say what the set holds")
def test_a_parameter_set_of_a_material_is_named_as_such():
    with pytest.raises(ValueError) as refusal:
        pull(f"{NEW}/{CELL}", parameters=f"{NEW}/{MATERIAL}", fetch=_served)
    assert "graphite" in str(refusal.value)
