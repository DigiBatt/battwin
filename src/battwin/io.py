"""Load and save Battery Twin Envelope documents."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ._sources import integer_problem, read_json
from .envelope import _JSONLD_KEYS, TwinEnvelope


def from_dict(doc: dict[str, Any]) -> TwinEnvelope:
    """Build an envelope from a parsed JSON document.

    Accepts both plain-JSON and JSON-LD renderings: ``@context`` and ``@type``
    are dropped, and ``@id`` is used as ``id`` when the plain key is absent.

    A document of format 0.2 is accepted only in the normal form it is hashed in (SPEC.md
    §4), so that its hash can be computed from the file without battwin.
    """
    if not str(doc.get("bte_version")).startswith("0.1."):
        return _from_normal_form(doc)
    data = {k: v for k, v in doc.items() if k not in _JSONLD_KEYS}
    if "id" not in data and "@id" in doc:
        data["id"] = doc["@id"]
    return TwinEnvelope.model_validate(data)


def _from_normal_form(doc: dict[str, Any]) -> TwinEnvelope:
    plain = {k: v for k, v in doc.items() if k not in _JSONLD_KEYS}
    if "@id" in doc and doc["@id"] != plain.get("id"):
        raise ValueError("'@id' differs from 'id'; only 'id' is part of the content hash")
    envelope = TwinEnvelope.model_validate(plain)
    normal = envelope.to_dict()
    problem = integer_problem(plain) or _difference(plain, normal)
    if problem:
        raise ValueError(problem)
    envelope.canonical_json()  # refuses text that is not Unicode
    return envelope


def _difference(given: Any, normal: Any, where: str = "") -> str | None:
    """The first place where ``given`` is not written as in ``normal``, or ``None``."""
    if isinstance(given, dict) and isinstance(normal, dict):
        for key in [*given, *(key for key in normal if key not in given)]:
            path = f"{where}/{key}" if where else str(key)
            if key not in given:
                return f"{path} is missing"
            if key not in normal:
                return f"{path} is empty or null; leave it out"
            problem = _difference(given[key], normal[key], path)
            if problem:
                return problem
        return None
    if isinstance(given, list) and isinstance(normal, list) and len(given) == len(normal):
        for index, (one, other) in enumerate(zip(given, normal)):
            problem = _difference(one, other, f"{where}/{index}")
            if problem:
                return problem
        return None
    # 1 and 1.0 are one number in JSON; true and "1" are something else.
    numbers = [isinstance(v, (int, float)) and not isinstance(v, bool) for v in (given, normal)]
    same = given == normal and (all(numbers) or type(given) is type(normal))
    return None if same else f"{where} is written {given!r}, its normal form is {normal!r}"


def load(path: str | Path) -> TwinEnvelope:
    """Load an envelope from a ``.twin.json`` / ``.json`` / ``.jsonld`` file."""
    doc = read_json(path)
    if not isinstance(doc, dict):
        raise ValueError(f"{path}: expected a JSON object at the top level")
    return from_dict(doc)


def save(
    envelope: TwinEnvelope,
    path: str | Path,
    *,
    jsonld: bool = False,
    indent: int = 2,
) -> Path:
    """Write an envelope to disk; returns the path written.

    With ``jsonld=True`` the document carries ``@context``/``@id``/``@type``
    (self-contained JSON-LD); otherwise plain JSON is written.
    """
    target = Path(path)
    doc = envelope.to_jsonld() if jsonld else envelope.to_dict()
    target.write_text(
        json.dumps(doc, indent=indent, allow_nan=False) + "\n", encoding="utf-8", newline="\n"
    )
    return target
