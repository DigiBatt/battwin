"""Battery Twin Envelope (BTE) document model.

A twin envelope is an immutable, serializable JSON document that *composes*
existing open artifacts into one exchangeable representation of a battery
digital twin:

- identity        -> who/what the twin mirrors (serials, passport IDs, BattINFO IRIs)
- specification   -> the cell/pack spec, by reference to a BattINFO record
- models          -> parameter sets (BPX/BattMo/...) with validity windows
- state           -> estimated states (SoC/SoH/...) with provenance
- data            -> links to time-series (BDF datasets, live feeds)
- extensions      -> namespaced vendor/tool-specific facts (non-canonical)
- version         -> immutable version chain (content-hash linked)

The envelope deliberately references other resources by IRI/path instead of
importing their toolchains: BattINFO records, BPX files, and BDF datasets are
linked, never embedded code dependencies. Executing models, hosting twins, and
synchronizing live state are out of scope (see SPEC.md, "Non-goals").
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import date, datetime, timezone
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

from . import _jcs
from ._sources import integer_problem, json_problem
from ._version import __version__

#: The format that new documents declare.
BTE_VERSION = "0.2"

#: The format versions this battwin reads, the same as in the JSON Schemas.
_KNOWN_VERSION = re.compile(r"0\.1\.[0-9]+|0\.2")

_JSONLD_KEYS = ("@context", "@id", "@type")

#: Extension keys MUST be namespaced as ``<prefix>:<name>`` (SPEC.md §3.8).
#: This literal is byte-identical to the JSON Schema ``propertyNames`` pattern
#: so both validation layers agree exactly, and it is written to behave the
#: same under Python ``re.search``/``re.fullmatch`` and ECMA-262 regexes:
#: ``(?![\s\S])`` emulates true end-of-input (unlike ``$``, which Python
#: matches before a trailing newline), and ``\S+`` bans all whitespace in the
#: name. The leading lookahead reserves every prefix bound in the packaged
#: JSON-LD context (bte, schema, battinfo). Both lookaheads are redundant
#: under ``fullmatch`` but keep the two pattern strings identical.
_EXTENSION_KEY = re.compile(r"^(?!(?:bte|schema|battinfo):)[a-z][a-z0-9_-]*:\S+(?![\s\S])")


def _rfc3339_utc(value: datetime) -> str:
    """Canonical datetime form (SPEC.md §4).

    RFC 3339 UTC with a ``Z`` suffix: non-UTC offsets are converted to UTC,
    naive datetimes are interpreted as UTC, and fractional seconds are omitted
    when zero and otherwise carry no trailing zeros (``12:00:00Z``,
    ``12:00:00.5Z``, ``12:00:00.123456Z``).
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    value = value.astimezone(timezone.utc)
    text = value.strftime("%Y-%m-%dT%H:%M:%S")
    if value.microsecond:
        text += "." + f"{value.microsecond:06d}".rstrip("0")
    return text + "Z"


#: Datetime that always serializes to the canonical RFC 3339 UTC 'Z' form.
UTCDateTime = Annotated[datetime, PlainSerializer(_rfc3339_utc, return_type=str, when_used="json")]


def _check_version(declared: str) -> None:
    """Refuse a format whose rules, the hash rule included, this battwin does not know."""
    if not _KNOWN_VERSION.fullmatch(declared):
        raise ValueError(
            f"the document declares bte_version {declared!r}; battwin {__version__} knows 0.1.x and "
            "0.2, a newer battwin may know it"
        )


def _json_only(value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    problem = json_problem(value)
    if problem:
        raise ValueError(problem)
    return value


def _is_0_1(version: str) -> bool:
    """Whether the rules of format 0.1 hold: its hash, ``state_history``, empty lists written."""
    return version.startswith("0.1.")


class _Section(BaseModel):
    """Base for all envelope sections: strict keys, immutable after construction."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Identity(_Section):
    """What physical (or virtual) battery this twin mirrors."""

    label: str = Field(min_length=1, description="Human-readable name of the twinned battery.")
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    serial_number: Optional[str] = None
    battinfo_iri: Optional[str] = Field(
        default=None,
        description="IRI of the cell/cell-instance record in a BattINFO registry, "
        "e.g. https://w3id.org/battinfo/cell/<id>.",
    )
    passport_id: Optional[str] = Field(
        default=None, description="EU Digital Product Passport identifier, if any."
    )


class Specification(_Section):
    """The design-level description of the battery, by reference where possible."""

    battinfo_record: Optional[str] = Field(
        default=None,
        description="IRI or relative path of a BattINFO cell-spec record. Prefer "
        "referencing over duplicating spec fields below.",
    )
    chemistry: Optional[str] = None
    form_factor: Optional[str] = None
    nominal_capacity_ah: Optional[float] = Field(default=None, ge=0)
    nominal_voltage_volt: Optional[float] = Field(default=None, ge=0)


class ValidityWindow(_Section):
    """Operating window within which a model binding is considered valid."""

    temperature_celsius: Optional[tuple[float, float]] = None
    state_of_charge: Optional[tuple[float, float]] = None

    @model_validator(mode="after")
    def _ordered(self) -> "ValidityWindow":
        for name in ("temperature_celsius", "state_of_charge"):
            window = getattr(self, name)
            if window is not None and window[0] > window[1]:
                raise ValueError(f"{name} window must be (low, high), got {window}")
        return self


class ModelBinding(_Section):
    """A parameter set / model attached to the twin.

    Exactly one of `source` (path or IRI) or `inline` (embedded document, e.g.
    a BPX JSON object) must be provided.
    """

    kind: Literal["bpx", "battmo", "pybamm", "custom"]
    name: str = Field(min_length=1)
    source: Optional[str] = None
    inline: Optional[dict[str, Any]] = None
    solver_hint: Optional[str] = Field(
        default=None,
        description="Non-binding hint for implementations, e.g. 'pybamm' or 'battmo'.",
    )
    validity: Optional[ValidityWindow] = None

    @field_validator("inline")
    @classmethod
    def _inline_is_json(cls, value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return _json_only(value)

    @model_validator(mode="after")
    def _source_xor_inline(self) -> "ModelBinding":
        if (self.source is None) == (self.inline is None):
            raise ValueError("provide exactly one of 'source' or 'inline'")
        return self


class StateSnapshot(_Section):
    """An estimated state of the battery at a point in time."""

    as_of: UTCDateTime
    state_of_charge: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    state_of_health: Optional[float] = Field(default=None, ge=0.0, le=1.5)
    cycle_count: Optional[int] = Field(default=None, ge=0)
    internal_resistance_ohm: Optional[float] = Field(default=None, ge=0)
    energy_throughput_kwh: Optional[float] = Field(
        default=None, ge=0, description="Lifetime cumulative energy throughput, in kWh."
    )
    equivalent_full_cycles: Optional[float] = Field(
        default=None, ge=0, description="Lifetime equivalent full cycles (may be fractional)."
    )
    method: Optional[str] = Field(
        default=None, description="How the state was estimated, e.g. 'coulomb_counting'."
    )
    source_data: Optional[str] = Field(
        default=None, description="URI of the dataset the estimate was derived from."
    )


class DataLink(_Section):
    """A link to time-series or other data belonging to the twin."""

    kind: Literal["bdf", "feed", "other"]
    uri: str = Field(
        min_length=1, description="Path, URL, or IRI of the dataset (e.g. a .bdf.csv file)."
    )
    role: Optional[str] = Field(
        default=None, description="e.g. 'cycling', 'field', 'reference', 'characterization'."
    )
    description: Optional[str] = None


class Provenance(_Section):
    created: UTCDateTime
    created_by: Optional[str] = None
    tool: Optional[str] = None
    funding: Optional[str] = None


class VersionInfo(_Section):
    """Immutable version chain: `previous` is the content hash of the prior document."""

    number: int = Field(default=1, ge=1)
    previous: Optional[str] = Field(
        default=None, description="sha256 content hash of the previous envelope version."
    )
    changed: list[str] = Field(default_factory=list)
    timestamp: UTCDateTime


class TwinEnvelope(_Section):
    """The top-level Battery Twin Envelope document.

    ``extensions`` carries namespaced, non-canonical facts (SPEC.md §3.8); it
    participates in :meth:`canonical_json` and :meth:`content_hash` like every
    other field.
    """

    bte_version: str = BTE_VERSION
    id: str = Field(min_length=1, description="Stable identifier of the twin (URN or IRI).")
    identity: Identity
    specification: Optional[Specification] = None
    models: list[ModelBinding] = Field(default_factory=list)
    state: Optional[StateSnapshot] = None
    state_history: list[StateSnapshot] = Field(default_factory=list)
    data: list[DataLink] = Field(default_factory=list)
    provenance: Provenance
    extensions: Optional[dict[str, Any]] = Field(
        default=None,
        description="Vendor/tool-specific facts that are not (yet) canonical. Keys MUST "
        "be namespaced as '<prefix>:<name>' (SPEC.md §3.8); values are arbitrary "
        "non-null JSON.",
    )
    version: VersionInfo

    @field_validator("bte_version")
    @classmethod
    def _version_is_known(cls, value: str) -> str:
        _check_version(value)
        return value

    @field_validator("extensions")
    @classmethod
    def _extensions_are_json(cls, value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return _json_only(value)

    @model_validator(mode="after")
    def _history_only_in_0_1(self) -> "TwinEnvelope":
        if self.state_history and not _is_0_1(self.bte_version):
            raise ValueError(
                f"BTE {self.bte_version} has no state_history: earlier states are in the earlier "
                "versions of the twin"
            )
        return self

    @model_validator(mode="after")
    def _extensions_well_formed(self) -> "TwinEnvelope":
        if self.extensions:
            bad = [key for key in self.extensions if not _EXTENSION_KEY.fullmatch(key)]
            if bad:
                raise ValueError(
                    "extensions keys must be namespaced '<prefix>:<name>' (prefix matching "
                    "[a-z][a-z0-9_-]*, name without whitespace; 'bte', 'schema', and "
                    f"'battinfo' prefixes are reserved); invalid: {sorted(bad)}"
                )
            nulls = sorted(key for key, value in self.extensions.items() if value is None)
            if nulls:
                raise ValueError(
                    "extension values must not be JSON null (express absence by omitting "
                    f"the key); null-valued: {nulls}"
                )
        return self

    # -- serialization ----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """The document as plain JSON, in its normal form (SPEC.md §4).

        Fields without a value and an empty ``extensions`` object are left out. Format 0.2
        also leaves out empty lists, which 0.1 writes.
        """
        doc = self.model_dump(mode="json", exclude_none=True)
        if doc.get("extensions") == {}:
            del doc["extensions"]
        if not _is_0_1(self.bte_version):
            for name in ("models", "state_history", "data"):
                if not doc[name]:
                    del doc[name]
            if not doc["version"]["changed"]:
                del doc["version"]["changed"]
        return doc

    def canonical_json(self) -> str:
        """The text that is hashed: RFC 8785, or for format 0.1 its own rule (SPEC.md §4)."""
        _check_version(self.bte_version)  # model_copy() does not validate
        if not _is_0_1(self.bte_version):
            document = self.to_dict()
            problem = integer_problem(document)
            if problem:
                raise ValueError(problem)
            return _jcs.canonical_json(document)
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False)

    def content_hash(self) -> str:
        return "sha256:" + hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    def to_jsonld(self, context: str | dict[str, Any] | None = None) -> dict[str, Any]:
        """JSON-LD rendering: the plain document plus @context/@id/@type.

        By default the packaged context of the twin's format is inlined so the document stands
        alone; pass a URL string to reference a hosted context instead.
        """
        if context is None:
            from .validate import load_context  # local import to avoid cycle

            context = load_context(self.bte_version)
        doc: dict[str, Any] = {"@context": context, "@id": self.id, "@type": "TwinEnvelope"}
        doc.update(self.to_dict())
        return doc

    # -- versioning --------------------------------------------------------

    def next_version(self, *, timestamp: datetime | None = None, **updates: Any) -> "TwinEnvelope":
        """Return a new envelope version with `updates` applied.

        Envelopes are immutable: this copies the document, applies the given
        top-level section updates (e.g. ``state=...``, ``data=[...]``), bumps
        the version number, and links back to this version by content hash.
        Each updated section REPLACES the previous one wholesale — no merging
        is performed.

        The new version keeps the format of this one. Pass ``bte_version="0.2"`` to
        continue a twin of format 0.1 in 0.2. In 0.1 a replaced ``state`` is appended to
        ``state_history``. Format 0.2 has no such list: earlier states are read from the
        earlier versions, so keep those.
        """
        unknown = set(updates) - set(type(self).model_fields)
        if unknown:
            raise ValueError(f"unknown envelope sections: {sorted(unknown)}")
        declared = updates.pop("bte_version", self.bte_version)
        if declared != self.bte_version and not (
            _is_0_1(self.bte_version) and declared == BTE_VERSION
        ):
            raise ValueError(f"a twin of BTE {self.bte_version} cannot continue in {declared!r}")
        for reserved in ("version", "id"):
            if reserved in updates:
                raise ValueError(f"'{reserved}' cannot be updated via next_version()")

        data = self.model_dump(exclude_none=False)
        data["bte_version"] = declared
        dropped = []
        if not _is_0_1(declared):
            dropped = ["state_history"] if data["state_history"] else []
            data["state_history"] = []
        elif "state" in updates and self.state is not None:
            data["state_history"] = [*data["state_history"], data["state"]]
        for key, value in updates.items():
            data[key] = value

        data["version"] = VersionInfo(
            number=self.version.number + 1,
            previous=self.content_hash(),
            changed=sorted({*updates, *dropped}),
            timestamp=timestamp or datetime.now(timezone.utc),
        )
        return TwinEnvelope.model_validate(data)

    def summary(self) -> str:
        """One-paragraph human summary (used by ``battwin show``)."""
        lines = [
            f"{self.identity.label} (id: {self.id})",
            f"  BTE {self.bte_version} | version {self.version.number}"
            + (f" <- {self.version.previous[:18]}..." if self.version.previous else ""),
        ]
        if self.specification:
            spec_bits = [
                b
                for b in (
                    self.specification.chemistry,
                    self.specification.form_factor,
                    f"{self.specification.nominal_capacity_ah} Ah"
                    if self.specification.nominal_capacity_ah is not None
                    else None,
                )
                if b
            ]
            if spec_bits:
                lines.append("  spec: " + ", ".join(spec_bits))
            if self.specification.battinfo_record:
                lines.append(f"  battinfo record: {self.specification.battinfo_record}")
        if self.models:
            lines.append("  models: " + ", ".join(f"{m.name} [{m.kind}]" for m in self.models))
        if self.state:
            state_bits = []
            if self.state.state_of_charge is not None:
                state_bits.append(f"SoC {self.state.state_of_charge:.0%}")
            if self.state.state_of_health is not None:
                state_bits.append(f"SoH {self.state.state_of_health:.0%}")
            if self.state.cycle_count is not None:
                state_bits.append(f"{self.state.cycle_count} cycles")
            lines.append(
                f"  state ({self.state.as_of.date().isoformat()}): " + ", ".join(state_bits)
            )
        if self.data:
            lines.append(f"  data links: {len(self.data)}")
        return "\n".join(lines)


def _new_id(label: str) -> str:
    """An identifier no other twin has, also not one of the same label made the same day."""
    slug = "".join(c if c.isalnum() else "-" for c in label.lower()).strip("-")
    return f"urn:bte:{slug}:{date.today().isoformat()}:{secrets.token_hex(8)}"


def new_envelope(
    *,
    label: str,
    twin_id: str | None = None,
    chemistry: str | None = None,
    created_by: str | None = None,
    timestamp: datetime | None = None,
) -> TwinEnvelope:
    """Scaffold a minimal valid envelope (used by ``battwin init``)."""
    now = timestamp or datetime.now(timezone.utc)
    return TwinEnvelope(
        id=twin_id or _new_id(label),
        identity=Identity(label=label),
        specification=Specification(chemistry=chemistry) if chemistry else None,
        provenance=Provenance(created=now, created_by=created_by, tool=f"battwin/{__version__}"),
        version=VersionInfo(timestamp=now),
    )
