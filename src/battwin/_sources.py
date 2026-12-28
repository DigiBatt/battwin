"""Reading files, and references that a document makes to files, with limits."""

from __future__ import annotations

import json
import math
import os
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ._jcs import es_number

#: A JSON file of more than this is refused. A twin or parameter set is far smaller.
_MAX_JSON_BYTES = 200 * 1024 * 1024
#: How deep objects and lists may be nested. Parameter sets need fewer than ten levels.
_MAX_DEPTH = 200


def json_problem(value: Any) -> str | None:
    """Why ``value`` cannot be a JSON document that every parser reads, or ``None``."""
    left: list[tuple[Any, str, int]] = [(value, "", 0)]
    while left:
        item, where, depth = left.pop()
        if isinstance(item, float) and not math.isfinite(item):
            return f"{where or 'the value'} is {item}, which JSON has no number for"
        if isinstance(item, (Mapping, list, tuple)):
            if depth == _MAX_DEPTH:
                return f"it is nested more than {_MAX_DEPTH} levels deep"
            pairs = item.items() if isinstance(item, Mapping) else enumerate(item)
            left += [
                (part, f"{where}/{key}" if where else str(key), depth + 1) for key, part in pairs
            ]
    return None


def integer_problem(value: Any) -> str | None:
    """Where ``value`` holds an integer that RFC 8785 would write with other digits.

    JSON numbers are doubles there, so 9007199254740993 would be hashed as ...992.
    """
    left: list[tuple[Any, str]] = [(value, "")]
    while left:
        item, where = left.pop()
        if isinstance(item, int) and not isinstance(item, bool) and abs(item) > 2**53:
            try:
                exact = es_number(item) == str(item)
            except ValueError:
                exact = False
            if not exact:
                return f"{where or 'the value'} is an integer too large for a JSON number; write it as text"
        elif isinstance(item, (Mapping, list, tuple)):
            pairs = item.items() if isinstance(item, Mapping) else enumerate(item)
            left += [(part, f"{where}/{key}" if where else str(key)) for key, part in pairs]
    return None


def _members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    members = dict(pairs)
    if len(members) < len(pairs):
        twice, _ = Counter(key for key, _ in pairs).most_common(1)[0]
        raise ValueError(f"an object repeats the key {twice!r}")
    return members


def parse_json(text: str | bytes) -> Any:
    """``json.loads`` that refuses repeated keys, NaN, infinity and very deep nesting.

    Each raises a ``ValueError``. Parsers disagree on which value of a repeated key counts.
    """
    try:
        document = json.loads(text, object_pairs_hook=_members)
    except RecursionError:
        raise ValueError(f"it is nested more than {_MAX_DEPTH} levels deep") from None
    problem = json_problem(document)
    if problem:
        raise ValueError(problem)
    return document


def read_json(path: str | Path) -> Any:
    """The content of a JSON file, read with the limits of this module."""
    return parse_json(read_limited(path).decode("utf-8"))


def read_limited(path: str | Path) -> bytes:
    """The bytes of a file, unless it is too large for a JSON document."""
    path = Path(path)
    if path.stat().st_size > _MAX_JSON_BYTES:
        raise ValueError(f"the file is larger than {_MAX_JSON_BYTES // 1024**2} MB")
    return path.read_bytes()


def file_inside(folder: str | Path, reference: str) -> Path:
    """The path of the file a document refers to, which has to lie inside ``folder``."""
    root = Path(os.path.abspath(folder))
    # First by the text alone, because looking up a network path already contacts its host.
    path = Path(os.path.abspath(root / reference))
    if not path.is_relative_to(root) or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(
            f"the document refers to the file {reference!r}, which is outside {str(folder)!r}; "
            "set base_dir to a folder that contains it if you trust the document"
        )
    return path
