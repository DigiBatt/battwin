"""battwin — Battery Twin Envelope (BTE) specification and reference SDK.

A battery digital twin, expressed as an immutable, exchangeable document that
composes open artifacts by reference: BattINFO records (identity/spec), BPX
and other parameter sets (models), and BDF datasets or live feeds (data),
with estimated state and a content-hash version chain.

See SPEC.md for the specification and README.md for usage.
"""

from .battinfo import envelope_from_battinfo, fetch_battinfo_record
from .envelope import (
    BTE_VERSION,
    DataLink,
    Identity,
    ModelBinding,
    Provenance,
    Specification,
    StateSnapshot,
    TwinEnvelope,
    ValidityWindow,
    VersionInfo,
    new_envelope,
)
from .genome import (
    fetch_dataset,
    load_dataset,
    load_parameters,
    pull,
    read_bdf,
    write_bdf,
    write_records,
)
from .io import from_dict, load, save
from .validate import (
    load_context,
    load_schema,
    load_shapes,
    shacl_problems,
    validate_dict,
    validate_file,
)

try:
    from importlib.metadata import version as _pkg_version

    __version__ = _pkg_version("battwin")
except Exception:  # pragma: no cover
    __version__ = "0.4.1"

__all__ = [
    "BTE_VERSION",
    "TwinEnvelope",
    "Identity",
    "Specification",
    "ModelBinding",
    "ValidityWindow",
    "StateSnapshot",
    "DataLink",
    "Provenance",
    "VersionInfo",
    "new_envelope",
    "envelope_from_battinfo",
    "fetch_battinfo_record",
    "pull",
    "fetch_dataset",
    "load_dataset",
    "load_parameters",
    "read_bdf",
    "write_bdf",
    "write_records",
    "load",
    "save",
    "from_dict",
    "validate_dict",
    "validate_file",
    "shacl_problems",
    "load_schema",
    "load_context",
    "load_shapes",
    "__version__",
]
