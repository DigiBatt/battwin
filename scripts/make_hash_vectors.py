"""Write ``conformance/hash-vectors.json``: documents with the hash each must have.

A vector is never changed once a release has published it. Add new ones instead.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from battwin import from_dict
from battwin._sources import parse_json

TARGET = Path(__file__).parents[1] / "conformance" / "hash-vectors.json"

HEAD_0_1 = '{"bte_version":"0.1.1","id":"urn:example:twin","identity":{"label":"Example"},'
HEAD_0_2 = '{"bte_version":"0.2","id":"urn:example:twin","identity":{"label":"Example"},'
TAIL = (
    '"provenance":{"created":"2026-01-01T00:00:00Z"},'
    '"version":{"number":1,"timestamp":"2026-01-01T00:00:00Z"}}'
)

#: Extension values whose text differs between the two rules, or between JSON libraries.
CONTENT = {
    "plain": "",
    "numbers": '"extensions":{"lab:n":[1.0,-0.0,0.00001,1e-7,1e16,1e21,0.1,5e-324,100]},',
    "text": '"extensions":{"lab:t":"\\u00c5lesund \\u20ac \\ud83d\\udd0b \\u0007 \\" \\\\ / \\u2028"},',
    # UTF-16 puts the battery sign, a surrogate pair, before U+FB33. Code points do not.
    "key-order": '"extensions":{"lab:\\ufb33":1,"lab:\\ud83d\\udd0b":2,"lab:b":3,"lab:B":4},',
    "whole-numbers": '"specification":{"nominal_capacity_ah":5},',
    "null-in-embedded-document": (
        '"models":[{"kind":"custom","name":"m","inline":{"a":null,"b":[null,true,{}]}}],'
    ),
}

VALID = {
    **{f"0.1/{name}": HEAD_0_1 + content + TAIL for name, content in CONTENT.items()},
    "0.1/not-in-normal-form": HEAD_0_1
    + '"extensions":{},"specification":{"chemistry":null},"data":[],'
    + '"provenance":{"created":"2026-01-01T02:00:00.500+02:00"},'
    + '"version":{"number":1,"timestamp":"2026-01-01T00:00:00"}}',
    **{f"0.2/{name}": HEAD_0_2 + content + TAIL for name, content in CONTENT.items()},
    "0.2/json-ld": '{"@context":"https://w3id.org/battinfo/def/1004/0.2.0/context.jsonld","@type":"TwinEnvelope",'
    + '"@id":"urn:example:twin",'
    + (HEAD_0_2 + TAIL)[1:],
}


def _with(content: str) -> str:
    return HEAD_0_2 + content + TAIL


INVALID = {
    "0.2/no-version": (HEAD_0_2 + TAIL).replace('"bte_version":"0.2",', ""),
    "0.2/patch-number": (HEAD_0_2 + TAIL).replace('"0.2"', '"0.2.0"'),
    "0.2/state-history": _with('"state_history":[{"as_of":"2026-01-01T00:00:00Z"}],'),
    "0.2/empty-list": _with('"data":[],'),
    "0.2/empty-extensions": _with('"extensions":{},'),
    "0.2/null-field": _with('"specification":{"chemistry":null},'),
    "0.2/time-with-offset": _with('"state":{"as_of":"2026-01-01T02:00:00+02:00"},'),
    "0.2/time-without-offset": _with('"state":{"as_of":"2026-01-01T00:00:00"},'),
    "0.2/time-with-trailing-zero": _with('"state":{"as_of":"2026-01-01T00:00:00.50Z"},'),
    "0.2/time-with-seven-digits": _with('"state":{"as_of":"2026-01-01T00:00:00.1234567Z"},'),
    "0.2/number-as-text": _with('"specification":{"nominal_capacity_ah":"5"},'),
    "0.2/integer-too-large": _with('"extensions":{"lab:n":9007199254740993},'),
    "0.2/not-a-number": _with('"extensions":{"lab:n":NaN},'),
    "0.2/repeated-key": _with('"extensions":{"lab:n":1,"lab:n":2},'),
    "0.2/lone-surrogate": _with('"extensions":{"lab:t":"\\ud83d"},'),
    "0.2/other-json-ld-id": '{"@id":"urn:example:other",' + (HEAD_0_2 + TAIL)[1:],
}


def _digest(canonical: str) -> str:
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build() -> dict[str, Any]:
    valid = []
    for name, document in VALID.items():
        canonical = from_dict(parse_json(document)).canonical_json()
        valid.append(
            {
                "name": name,
                "document": document,
                "canonical": canonical,
                "content_hash": _digest(canonical),
            }
        )
    first = VALID["0.1/numbers"]
    hashed = next(v["content_hash"] for v in valid if v["name"] == "0.1/numbers")
    second = HEAD_0_2 + TAIL.replace('"number":1,', f'"number":2,"previous":"{hashed}",')
    return {
        "about": "BTE content hashes, see SPEC.md section 4. 'document' is JSON text. A document "
        "in 'invalid' must be refused. 'chain' lists versions of one twin, each linked to the last.",
        "valid": valid,
        "invalid": [{"name": name, "document": text} for name, text in INVALID.items()],
        "chain": [first, second],
    }


if __name__ == "__main__":
    text = json.dumps(build(), indent=2) + "\n"
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {TARGET}")
