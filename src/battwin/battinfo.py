"""Seed a Battery Twin Envelope from a BattINFO registry record.

``envelope_from_battinfo`` dereferences a cell-spec IRI (e.g.
``https://w3id.org/battinfo/spec/<id>``), reads the identity facts out of the
returned record, and scaffolds a valid envelope whose ``specification``
references the record by IRI -- the envelope points at the registry, it does
not copy the record in.

Standard library only, by design: fetching a record is one HTTPS GET
returning JSON, so twinning a cell from its IRI works on a bare
``pip install battwin``. (The heavier ``[data]`` extra is for tabular data,
not for this.)

The record shapes handled here follow the battery-genome registry exports. A
response is either the record itself or a JSON-LD document whose ``@graph``
holds it (:func:`record_node` returns the record in both cases). Identity
facts are looked up in ``metadata`` first, then in the record's own
``cell_spec`` (or older ``product``) block; the literal string ``"unknown"``
is treated as absent, so a sparse record seeds a sparse (but valid) envelope
rather than one full of placeholder values.

A cell-spec IRI describes a product, a cell IRI one physical specimen of it.
Both can seed a twin: a cell IRI is written to ``identity.battinfo_iri`` and
the specification it names to ``specification.battinfo_record``.
"""

from __future__ import annotations

import http.client
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from ._sources import parse_json
from ._version import __version__
from ._web import open_address
from .envelope import (
    Identity,
    Provenance,
    Specification,
    TwinEnvelope,
    VersionInfo,
    _new_id,
)

__all__ = ["envelope_from_battinfo", "fetch_battinfo_record", "record_node"]

_TIMEOUT_S = 30.0
_RETRIES = 4
#: Far more than any record needs; a larger answer is not read to its end.
_MAX_RECORD_BYTES = 50 * 1024 * 1024
_MAX_WAIT_S = 60.0
#: Answers that mean "ask again later" rather than "no".
_BUSY = frozenset({429, 502, 503, 504})
#: What a dropped or timed-out connection raises, and how often it is tried again.
_DROPPED = (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead)
_DROPPED_RETRIES = 2


def open_url(
    url: str,
    *,
    accept: str | None = None,
    timeout_s: float = _TIMEOUT_S,
    retries: int = _RETRIES,
    max_bytes: int | None = None,
    origin: str | None = None,
) -> bytes:
    """GET ``url`` and return the body, waiting and asking again while the host is busy.

    A 429 or 5xx gateway answer is retried up to ``retries`` times, after the
    ``Retry-After`` delay the host names or else 2, 4, 8 ... seconds (never more
    than a minute). A connection that drops or times out is tried twice more.
    Every other error propagates on the first answer. A body of more than
    ``max_bytes`` raises :class:`OverflowError` and is not read to its end.

    ``origin`` is the address the caller named, when ``url`` comes out of a record found
    there. An address on this machine or a private network raises ``ValueError``, also after a
    redirect, unless ``origin`` is on one too.
    """
    headers = {
        # Some hosts on the redirect chain (w3id.org, CDN fronts) reject
        # the default Python-urllib agent outright with a 403.
        "User-Agent": f"battwin/{__version__}",
    }
    if accept:
        headers["Accept"] = accept
    request = urllib.request.Request(url, headers=headers)
    busy = dropped = 0
    while True:
        try:
            with open_address(request, timeout_s, origin or url) as response:
                stated = str(response.headers.get("Content-Length") or "")
                length = int(stated) if stated.isdecimal() else None
                if max_bytes is not None and length is not None and length > max_bytes:
                    raise OverflowError(f"{url} is larger than {max_bytes} bytes")
                body: bytes = response.read() if max_bytes is None else response.read(max_bytes + 1)
                if length is not None and len(body) < length:
                    # A read with a limit returns a cut-off body without an error.
                    raise http.client.IncompleteRead(body, length - len(body))
        except urllib.error.HTTPError as exc:
            if exc.code not in _BUSY or busy == retries:
                raise
            time.sleep(_wait_seconds(exc.headers.get("Retry-After"), busy))
            busy += 1
        except _DROPPED:
            if dropped == _DROPPED_RETRIES:
                raise
            time.sleep(_wait_seconds(None, dropped))
            dropped += 1
        else:
            if max_bytes is not None and len(body) > max_bytes:
                raise OverflowError(f"{url} is larger than {max_bytes} bytes")
            return body


def _wait_seconds(retry_after: str | None, attempt: int) -> float:
    try:
        named = float(retry_after) if retry_after else None
    except ValueError:  # the HTTP-date form: fall back to our own pace
        named = None
    return min(named if named is not None and named >= 0 else 2.0 ** (attempt + 1), _MAX_WAIT_S)


def fetch_battinfo_record(
    iri: str, *, timeout_s: float = _TIMEOUT_S, origin: str | None = None
) -> dict[str, Any]:
    """Dereference ``iri`` (following redirects) and return the JSON record.

    Sends ``Accept: application/json``; w3id.org IRIs 303-redirect to the
    registry, which urllib follows. A busy registry (HTTP 429, 502, 503 or 504) is
    asked again a few times. Raises ``ValueError`` for a non-HTTP IRI or a non-object
    payload, and lets network errors (``urllib.error.URLError``, an ``OSError``
    subclass) propagate for the caller to surface. An answer of more than 50 MB
    raises ``ValueError``. ``origin`` is the address the caller named, when ``iri`` comes
    out of the record found there: a public record may not lead to a private address.
    """
    if not iri.startswith(("https://", "http://")):
        raise ValueError(f"not an HTTP(S) IRI: {iri!r}")
    try:
        payload = open_url(
            iri,
            accept="application/json",
            timeout_s=timeout_s,
            max_bytes=_MAX_RECORD_BYTES,
            origin=origin,
        )
    except OverflowError as exc:
        raise ValueError(f"{iri}: the answer is too large for a record") from exc
    try:
        doc = parse_json(payload)
    except ValueError as exc:
        raise ValueError(f"{iri}: the response is not JSON ({exc})") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"{iri}: expected a JSON object, got {type(doc).__name__}")
    return doc


def envelope_from_battinfo(
    iri: str,
    *,
    label: str | None = None,
    twin_id: str | None = None,
    chemistry: str | None = None,
    created_by: str | None = None,
    timestamp: datetime | None = None,
    fetch: Callable[[str], dict[str, Any]] | None = None,
) -> TwinEnvelope:
    """Scaffold an envelope for the cell described by a BattINFO record.

    ``iri`` names a cell specification or one physical cell. The record is
    dereferenced and its facts (name, manufacturer, model, chemistry, capacity
    and voltage when present) seed ``identity`` and ``specification``.
    ``specification.battinfo_record`` carries the specification's IRI, and for
    a physical cell ``identity.battinfo_iri`` carries the cell's, so consumers
    can re-resolve both. When the record states its own address in another form than
    ``iri``, the stated one is kept. ``label`` and ``chemistry`` override what the record
    says (useful while a record is sparse). ``fetch`` injects a record loader
    for tests (defaults to :func:`fetch_battinfo_record`).
    """
    doc = record_node((fetch or fetch_battinfo_record)(iri), iri)
    iri = stated_iri(doc, iri)
    product = _product_block(doc)
    metadata_raw = doc.get("metadata")
    metadata: dict[str, Any] = metadata_raw if isinstance(metadata_raw, dict) else {}
    specs = _specs_block(doc)
    cell = _cell_block(doc)

    resolved_label = (
        label
        or _known(doc.get("title"))
        or _known(product.get("name"))
        or iri.rstrip("/").rsplit("/", 1)[-1]
    )
    manufacturer = _known(metadata.get("manufacturer")) or _known(
        _dig(product, "manufacturer", "name")
    )
    model = _known(metadata.get("model")) or _known(product.get("model"))
    chemistry = (
        _known(chemistry) or _known(metadata.get("chemistry")) or _known(product.get("chemistry"))
    )
    form_factor = (
        _known(metadata.get("format"))
        or _known(product.get("cell_format"))
        or _known(product.get("cellFormat"))
    )
    spec_iri: str | None = iri
    if cell is not None:
        spec_iri = _spec_iri(cell.get("cell_spec_id") or metadata.get("cell_spec_id"))

    now = timestamp or datetime.now(timezone.utc)
    return TwinEnvelope(
        id=twin_id or _new_id(resolved_label),
        identity=Identity(
            label=resolved_label,
            manufacturer=manufacturer,
            model=model,
            serial_number=_known(cell.get("serial_number")) if cell is not None else None,
            battinfo_iri=iri if cell is not None else None,
        ),
        specification=Specification(
            battinfo_record=spec_iri,
            chemistry=chemistry,
            form_factor=form_factor,
            nominal_capacity_ah=_quantity(
                specs,
                ("nominal_capacity_ah", "nominal_capacity_ampere_hour", "nominal_capacity"),
                {"Ah": 1.0, "mAh": 1e-3},
            ),
            nominal_voltage_volt=_quantity(
                specs,
                ("nominal_voltage_volt", "nominal_voltage"),
                {"V": 1.0, "mV": 1e-3},
            ),
        ),
        provenance=Provenance(created=now, created_by=created_by, tool=f"battwin/{__version__}"),
        version=VersionInfo(timestamp=now),
    )


#: A BattINFO record's address: ``/battinfo/cell/{uid}``, or ``/battinfo/id/{prefix}/cell/{uid}``.
_RECORD_IRI = re.compile(r"https?://w3id\.org/battinfo/(?:id/([0-9]+)/)?([a-z-]+)/([0-9a-z-]+)")
#: The publisher whose records also have an address of the first form.
_FIRST_PUBLISHER = "1001"


def _record_key(iri: str) -> tuple[str, str, str] | None:
    match = _RECORD_IRI.fullmatch(iri)
    return (match[1] or _FIRST_PUBLISHER, match[2], match[3]) if match else None


def stated_iri(node: dict[str, Any], asked: str) -> str:
    """The address that the record found at ``asked`` gives as its own (``@id``).

    It counts only if both name the same record, by the rule of ``battinfo.same_record``.
    Otherwise ``asked`` is kept: a record that points elsewhere, for example to its
    replacement, does not change what a twin refers to.
    """
    stated = node.get("@id")
    if isinstance(stated, str) and _record_key(stated) not in (None, _record_key(asked)):
        return asked
    return stated if isinstance(stated, str) and _record_key(stated) else asked


def record_node(doc: dict[str, Any], iri: str | None = None) -> dict[str, Any]:
    """The registry record inside ``doc``.

    An IRI answers with the record itself, or with a JSON-LD document whose
    ``@graph`` lists the record and, under the same ``@id``, its RDF
    description. The record is the node that carries ``battinfo_records``. The
    registry's REST API keeps that object one level down, in
    ``semantic_payload``.
    """
    payload = doc.get("semantic_payload")
    if isinstance(payload, dict) and "battinfo_records" not in doc:
        return {**doc, "battinfo_records": payload.get("battinfo_records")}
    graph = doc.get("@graph")
    if not isinstance(graph, list):
        return doc
    nodes = [node for node in graph if isinstance(node, dict)]
    for node in nodes:
        if isinstance(node.get("battinfo_records"), dict):
            return node
    for node in nodes:
        if iri is not None and node.get("@id") == iri:
            return node
    return nodes[0] if nodes else doc


def _known(value: Any) -> str | None:
    """A non-empty string that is not the registry's ``"unknown"`` placeholder."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text.lower() == "unknown":
        return None
    return text


def _positive_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value > 0 else None


def _dig(doc: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(doc, dict):
            return None
        doc = doc.get(key)
    return doc


def _quantity(
    specs: dict[str, Any], names: tuple[str, ...], units: dict[str, float]
) -> float | None:
    """The first of ``names`` that ``specs`` states, in the unit mapped to 1.0.

    A value is a bare number (the unit is in the key) or ``{"value", "unit"}``.
    A unit that is not in ``units`` makes the value unusable, never a guess.
    """
    for name in names:
        raw = specs.get(name)
        scale: float | None = 1.0
        if isinstance(raw, dict):
            unit = raw.get("unit")
            scale = units.get(unit) if isinstance(unit, str) else None
            raw = raw.get("value")
        number = _positive_number(raw)
        if number is not None and scale is not None:
            return number * scale
    return None


def _records(doc: dict[str, Any]) -> list[dict[str, Any]]:
    records = doc.get("battinfo_records")
    if not isinstance(records, dict):
        return []
    return [record for record in records.values() if isinstance(record, dict)]


def _cell_block(doc: dict[str, Any]) -> dict[str, Any] | None:
    """The ``cell_instance`` object when ``doc`` describes one physical cell."""
    for record in _records(doc):
        cell = record.get("cell_instance")
        if isinstance(cell, dict):
            return cell
    return None


def _spec_iri(value: Any) -> str | None:
    """A cell's specification IRI, in the ``spec/`` namespace.

    Cells published before specifications had their own namespace name them
    under ``cell/``. The uid is the same, so the IRI is rewritten.
    """
    if not isinstance(value, str) or not value:
        return None
    return value.replace("://w3id.org/battinfo/cell/", "://w3id.org/battinfo/spec/")


def _product_block(doc: dict[str, Any]) -> dict[str, Any]:
    """The first ``cell_spec`` (or older ``product``) object of the record, else ``{}``."""
    for record in _records(doc):
        for key in ("cell_spec", "product"):
            product = record.get(key)
            if isinstance(product, dict):
                return product
    return {}


def _specs_block(doc: dict[str, Any]) -> dict[str, Any]:
    """The record's ``properties`` (or older ``specs``) object, else ``{}``."""
    for record in _records(doc):
        for key in ("properties", "specs"):
            specs = record.get(key)
            if isinstance(specs, dict) and specs:
                return specs
    specs = doc.get("specs")
    return specs if isinstance(specs, dict) else {}
