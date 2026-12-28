"""Exchange data between a twin and a linked battery database.

The database is any registry that serves BattINFO records at their IRIs, such
as the Battery Genome. This module is the access interface in both directions:

* :func:`pull` builds a twin from the IRI of a cell: its identity, its
  specification, the datasets measured on it and, when named, a BPX parameter
  set to simulate it with. Everything is linked by IRI, nothing is copied.
* :func:`load_dataset` and :func:`load_parameters` fetch what those links point
  at, checked against the SHA-256 in the record.
* :func:`write_records` describes a simulation as a test record and a dataset
  record about the same cell, together with the twin and the profile that
  produced it, in a folder on this machine.

Reading needs the standard library only and no account, and ``pyarrow``
(``pip install "battwin[data]"``) for Parquet files. Writing records needs
the ``battinfo`` package (``pip install "battwin[records]"``), which builds and
validates them. Nothing here uploads, submits or handles a key: sending a folder
to a registry is a separate step, done with ``battinfo`` by someone who holds a
publisher key.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import math
import re
import urllib.error
import zlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ._sources import parse_json
from ._version import __version__
from .battinfo import (
    _product_block,
    envelope_from_battinfo,
    fetch_battinfo_record,
    open_url,
    record_node,
    stated_iri,
)
from .envelope import DataLink, ModelBinding, StateSnapshot, TwinEnvelope
from .io import save

if TYPE_CHECKING:
    from .sim import SimulationResult

__all__ = [
    "DataFile",
    "data_files",
    "fetch_dataset",
    "load_dataset",
    "load_parameters",
    "pull",
    "read_bdf",
    "WrittenRun",
    "write_bdf",
    "write_records",
]

Fetch = Callable[[str], dict[str, Any]]
Download = Callable[[str], bytes]

#: Roles under which registries list the harmonised time series of a dataset.
_BDF_ROLES = ("processed", "bdf")
#: Roles that never hold a time series.
_OTHER_ROLES = frozenset({"plot_static", "plot_data", "metadata", "report"})

#: The most :func:`load_dataset` reads into memory. A list of Python numbers takes
#: several times the size of its file.
_MAX_LOAD_BYTES = 200 * 1024 * 1024
#: The same limit for Parquet, which can pack a file of that size into a few MB.
_MAX_LOAD_VALUES = 50_000_000

#: The unit of a column label ("Test Time / s") -> how its machine-readable name spells it.
#: Units that are missing here (Ah, Wh, ohm, Pa) are only written in lower case. The case
#: counts where it tells milli from mega.
_UNIT_NAMES = {
    "1": "",
    "s": "second",
    "ms": "millisecond",
    "min": "minute",
    "h": "hour",
    "V": "volt",
    "mV": "millivolt",
    "kV": "kilovolt",
    "A": "ampere",
    "mA": "milliampere",
    "kA": "kiloampere",
    "W": "watt",
    "mW": "milliwatt",
    "kW": "kilowatt",
    "MW": "megawatt",
    "mAh": "milliampere_hour",
    "mWh": "milliwatt_hour",
    "kWh": "kilowatt_hour",
    "MWh": "megawatt_hour",
    "mohm": "milliohm",
    "mOhm": "milliohm",
    "Hz": "hertz",
    "mHz": "millihertz",
    "kHz": "kilohertz",
    "deg": "degree",
    "degC": "celsius",
    "K": "kelvin",
    "kPa": "kilopascal",
    "MPa": "megapascal",
    "bar": "bar",
    "%": "percent",
}
#: The same without regard to case, for units where it does not matter.
_UNIT_NAMES_ANY_CASE = {
    unit.lower(): name
    for unit, name in _UNIT_NAMES.items()
    if not name.startswith(("milli", "mega"))
}

#: Ending of a column in a unit BDF does not use -> the BDF ending, the factor and the offset.
#: BDF has one unit for each kind of quantity, so the ending decides. Longer endings that
#: contain a shorter one come first.
_CONVERSIONS: dict[str, tuple[str, float, float]] = {
    "_milliampere_hour": ("_ah", 1e-3, 0.0),
    "_ampere_hour": ("_ah", 1.0, 0.0),
    "_milliwatt_hour": ("_wh", 1e-3, 0.0),
    "_kilowatt_hour": ("_wh", 1e3, 0.0),
    "_megawatt_hour": ("_wh", 1e6, 0.0),
    "_watt_hour": ("_wh", 1.0, 0.0),
    "_millisecond": ("_second", 1e-3, 0.0),
    "_minute": ("_second", 60.0, 0.0),
    "_hour": ("_second", 3600.0, 0.0),
    "_millivolt": ("_volt", 1e-3, 0.0),
    "_kilovolt": ("_volt", 1e3, 0.0),
    "_milliampere": ("_ampere", 1e-3, 0.0),
    "_kiloampere": ("_ampere", 1e3, 0.0),
    "_milliwatt": ("_watt", 1e-3, 0.0),
    "_kilowatt": ("_watt", 1e3, 0.0),
    "_megawatt": ("_watt", 1e6, 0.0),
    "_milliohm": ("_ohm", 1e-3, 0.0),
    "_millihertz": ("_hertz", 1e-3, 0.0),
    "_kilohertz": ("_hertz", 1e3, 0.0),
    "_kelvin": ("_celsius", 1.0, -273.15),
    "_kilopascal": ("_pa", 1e3, 0.0),
    "_megapascal": ("_pa", 1e6, 0.0),
    "_bar": ("_pa", 1e5, 0.0),
    "_percent": ("", 1e-2, 0.0),
}
_TEMPERATURE = re.compile(r"(?:^|_)temperature(?:_t\d+)?_kelvin$")


@dataclass(frozen=True)
class DataFile:
    """One downloadable file of a record."""

    name: str
    url: str
    role: str | None = None
    media_type: str | None = None
    sha256: str | None = None
    conforms_to: str | None = None


@dataclass(frozen=True)
class WrittenRun:
    """What :func:`write_records` wrote, and the twin version that links to it."""

    twin: TwinEnvelope
    test_iri: str
    dataset_iri: str
    #: The BattINFO workspace that holds the records and files of this run only.
    folder: Path
    files: tuple[Path, ...]


# -- database to twin --------------------------------------------------------


def pull(
    iri: str,
    *,
    parameters: str | Sequence[str] | None = None,
    datasets: bool | str | Sequence[str] = True,
    label: str | None = None,
    twin_id: str | None = None,
    created_by: str | None = None,
    timestamp: datetime | None = None,
    fetch: Fetch | None = None,
) -> TwinEnvelope:
    """Build a twin from the IRI of a cell (or of a cell specification).

    The twin's ``data`` links the datasets the record names. ``role`` says
    whether a dataset was measured or simulated, and ``kind`` is ``"bdf"`` for
    those that carry a BDF time series. Pass ``datasets=False`` to link none,
    or a list of dataset IRIs to link those as well: a record lists the
    datasets known when it was published, so newer ones have to be named.

    ``parameters`` is the IRI of one or more BPX parameter-set records, bound
    as ``models`` by reference.

    An answer that holds no BattINFO record raises ``ValueError``, rather than
    giving a twin with nothing in it.
    """
    parameters_named = [parameters] if isinstance(parameters, str) else list(parameters or ())
    datasets_named: list[str] = []
    if not isinstance(datasets, bool):
        datasets_named = [datasets] if isinstance(datasets, str) else list(datasets)
    named = {*parameters_named, *datasets_named}

    def get(of: str) -> dict[str, Any]:
        if fetch:
            return fetch(of)
        return fetch_battinfo_record(of, origin=of if of in named else iri)

    cache: dict[str, dict[str, Any]] = {}

    def record(of: str) -> dict[str, Any]:
        if of not in cache:
            node = record_node(get(of), of)
            if not isinstance(node.get("battinfo_records"), dict):
                raise ValueError(f"{of}: the answer holds no BattINFO record")
            cache[of] = node
        return cache[of]

    envelope = envelope_from_battinfo(
        iri,
        label=label,
        twin_id=twin_id,
        created_by=created_by,
        timestamp=timestamp,
        fetch=record,
    )
    spec = envelope.specification
    if envelope.identity.battinfo_iri and spec is not None and spec.battinfo_record:
        # A cell record need not repeat what its specification says.
        design = envelope_from_battinfo(spec.battinfo_record, fetch=record)
        design_iri = stated_iri(record(spec.battinfo_record), spec.battinfo_record)
        envelope = envelope.model_copy(
            update={
                "identity": _filled(envelope.identity, design.identity, ("manufacturer", "model")),
                "specification": _filled(
                    spec.model_copy(update={"battinfo_record": design_iri}),
                    design.specification,
                    tuple(type(spec).model_fields),
                ),
            }
        )

    if not envelope.identity.battinfo_iri and not _product_block(record(iri)):
        raise ValueError(f"{iri}: the record describes neither a cell nor a cell specification")

    wanted: list[str] = []
    if datasets is not False:
        wanted += _linked_datasets(record(iri))
        if not isinstance(datasets, bool):
            wanted += datasets_named
    links: dict[str, DataLink] = {}
    for one in wanted:
        address = stated_iri(record(one), one)  # two forms of an address give one link
        links.setdefault(address, _data_link(address, record(one)))

    models = [_model_binding(stated_iri(record(one), one), record(one)) for one in parameters_named]
    return envelope.model_copy(update={"data": list(links.values()), "models": models})


def _filled(section: Any, source: Any, names: tuple[str, ...]) -> Any:
    """``section`` with those of ``names`` it leaves open taken from ``source``."""
    missing = {name: getattr(source, name) for name in names if getattr(section, name) is None}
    return section.model_copy(update=missing)


def _linked_datasets(record: dict[str, Any]) -> list[str]:
    iris = []
    for related in record.get("relatedResources") or record.get("related_resources") or []:
        if isinstance(related, dict) and related.get("resource_type") == "dataset":
            target = related.get("canonical_iri")
            if isinstance(target, str):
                iris.append(target)
    return iris


def _source_type(record: dict[str, Any]) -> str | None:
    for block in (record.get("battinfo_records") or {}).values():
        if isinstance(block, dict) and isinstance(block.get("provenance"), dict):
            value = block["provenance"].get("source_type")
            return value if isinstance(value, str) else None
    return None


def _data_link(iri: str, record: dict[str, Any]) -> DataLink:
    title = record.get("title")
    return DataLink(
        kind="bdf" if _time_series(_files_of(record)) else "other",
        uri=iri,
        role=_source_type(record),
        description=title if isinstance(title, str) and title else None,
    )


def _model_binding(iri: str, record: dict[str, Any]) -> ModelBinding:
    if _parameter_file(_files_of(record)) is None:
        raise ValueError(f"{iri}: the record has no BPX file to bind as a model")
    title = record.get("title")
    return ModelBinding(
        kind="bpx", name=title if isinstance(title, str) and title else iri, source=iri
    )


def data_files(iri: str, *, fetch: Fetch | None = None) -> list[DataFile]:
    """The files attached to the record ``iri``."""
    return _files_of(record_node((fetch or fetch_battinfo_record)(iri), iri))


def _files_of(record: dict[str, Any]) -> list[DataFile]:
    """The files of a record, each once.

    A registry lists them beside the record, inside its body, or in both places
    with different details (a role here, a checksum there), so the two lists are
    merged by URL.
    """
    listed = list(record.get("distributions") or [])
    for block in (record.get("battinfo_records") or {}).values():
        for body in block.values() if isinstance(block, dict) else ():
            if isinstance(body, dict):
                listed += body.get("distributions") or []
    files: dict[str, DataFile] = {}
    for entry in listed:
        if not isinstance(entry, dict):
            continue
        url = entry.get("access_url") or entry.get("content_url")
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        checksum = entry.get("checksum_sha256")
        if checksum is None and isinstance(entry.get("checksum"), dict):
            stated = entry["checksum"]
            checksum = stated.get("value") if stated.get("algorithm") == "sha256" else None
        known = files.get(url)
        files[url] = DataFile(
            name=(known.name if known else None)
            or entry.get("title")
            or entry.get("name")
            or url.rsplit("/", 1)[-1],
            url=url,
            role=(known.role if known else None) or entry.get("role"),
            media_type=(known.media_type if known else None)
            or entry.get("media_type")
            or entry.get("encoding_format"),
            sha256=(known.sha256 if known else None)
            or (checksum if isinstance(checksum, str) else None),
            conforms_to=(known.conforms_to if known else None) or entry.get("conforms_to"),
        )
    return list(files.values())


def _path_of(file: DataFile) -> str:
    """The file's path in lower case; an API download URL ends in ``/content``."""
    path = file.url.split("?")[0].lower()
    return path.removesuffix("/content")


def _series_path_of(file: DataFile) -> str:
    """The same without ``.gz``, since a time series is unpacked when it is read."""
    return _path_of(file).removesuffix(".gz")


def _time_series(files: Iterable[DataFile]) -> DataFile | None:
    """The BDF file of a dataset: by role first, then by name."""
    usable = [f for f in files if f.role not in _OTHER_ROLES]
    for role in _BDF_ROLES:
        for file in usable:
            if file.role == role and _series_path_of(file).endswith((".csv", ".parquet")):
                return file
    for file in usable:
        if _series_path_of(file).endswith((".bdf.csv", ".bdf.parquet", ".bdf")):
            return file
    return None


def _parameter_file(files: Iterable[DataFile]) -> DataFile | None:
    """The BPX file of a parameter set, preferring the copy current parsers load."""
    bpx = [
        f
        for f in files
        if (f.conforms_to or "").upper().startswith("BPX") or _path_of(f).endswith(".bpx.json")
    ]
    for role in ("runnable", "source"):
        for file in bpx:
            if file.role == role:
                return file
    return bpx[0] if bpx else None


def _checked(
    file: DataFile, download: Download | None, origin: str, max_bytes: int | None = None
) -> bytes:
    try:
        if download:
            body = download(file.url)
        else:
            body = open_url(file.url, max_bytes=max_bytes, origin=origin)
    except urllib.error.HTTPError as exc:
        if exc.code not in (401, 403):
            raise
        raise PermissionError(_refusal(file.url, exc)) from exc
    except OverflowError as exc:
        raise ValueError(
            f"{file.url}: the file is larger than {_MAX_LOAD_BYTES // 1024**2} MB, too large to load "
            "at once; save it with fetch_dataset() and read the part you need"
        ) from exc
    if file.sha256 and hashlib.sha256(body).hexdigest() != file.sha256.lower():
        raise ValueError(f"{file.url}: the file does not match the SHA-256 in its record")
    return body


def _refusal(url: str, exc: urllib.error.HTTPError) -> str:
    """Why a host would not give a file, in its own words when it has any."""
    try:
        answer = json.loads(exc.read(1 << 16))
    except (ValueError, OSError):
        answer = None
    if not isinstance(answer, dict) or answer.get("error") not in (
        "token_required",
        "invalid_token",
    ):
        return f"{url}: the host refused the file (HTTP {exc.code})"
    until = answer.get("available_from")
    return (
        f"{url}: the file is not public yet"
        + (f", it opens on {until}" if isinstance(until, str) else "")
        + ". battwin sends no access tokens; if you have one, pass a download function that uses it"
    )


def _series_file(iri: str, fetch: Fetch | None) -> DataFile:
    """The BDF file of dataset ``iri``, or an error that says why there is none to read."""
    files = data_files(iri, fetch=fetch)
    file = _time_series(files)
    if file is not None:
        return file
    for other in files:
        if other.role in _BDF_ROLES and _path_of(other).endswith(".zip"):
            raise ValueError(
                f"{iri}: the time series {other.name} is inside a ZIP archive, which is not opened "
                f"here: {other.url}"
            )
    raise ValueError(f"{iri}: the dataset has no BDF time series")


def fetch_dataset(
    iri: str,
    dest: str | Path,
    *,
    fetch: Fetch | None = None,
    download: Download | None = None,
) -> Path:
    """Save the BDF file of dataset ``iri`` in the folder ``dest`` and return its path."""
    file = _series_file(iri, fetch)
    folder = Path(dest)
    folder.mkdir(parents=True, exist_ok=True)
    path = file.url.split("?")[0].removesuffix("/content")
    target = folder / re.sub(r"[^\w.\-]+", "_", path.rsplit("/", 1)[-1])
    target.write_bytes(_checked(file, download, iri))
    return target


def load_dataset(
    iri: str, *, fetch: Fetch | None = None, download: Download | None = None
) -> dict[str, list[float]]:
    """The time series of dataset ``iri`` as columns under their BDF names.

    Reads CSV files, and Parquet files with ``battwin[data]``, as
    :func:`read_bdf` does. Files above 200 MB or 50 million values are left to
    :func:`fetch_dataset`.
    """
    file = _series_file(iri, fetch)
    if _series_path_of(file).endswith(".parquet"):
        _require_pyarrow()  # before the download rather than after it
    return _parse_bdf(_checked(file, download, iri, _MAX_LOAD_BYTES))


def load_parameters(
    iri: str, *, fetch: Fetch | None = None, download: Download | None = None
) -> dict[str, Any]:
    """The BPX document of parameter set ``iri``, ready for a BPX parser.

    ``Metadata`` and ``@context`` describe the file rather than the cell, and
    BPX parsers up to 1.1 refuse them, so they are left out.
    """
    return _load_parameter_set(iri, fetch, download)[0]


def _load_parameter_set(
    iri: str, fetch: Fetch | None = None, download: Download | None = None
) -> tuple[dict[str, Any], str, str | None]:
    """The document, the SHA-256 of the file it was in, and the ``parameters_sha256`` stated.

    The last is the publisher's hash of the parameters. The file can be a converted copy, in
    which case its content no longer has that hash.
    """
    record = record_node((fetch or fetch_battinfo_record)(iri), iri)
    file = _parameter_file(_files_of(record))
    if file is None:
        raise ValueError(f"{iri}: the record has no BPX file")
    body = _checked(file, download, iri)
    doc = parse_json(body)
    if not isinstance(doc, dict):
        raise ValueError(f"{file.url}: not a BPX document")
    document = {key: value for key, value in doc.items() if key not in ("Metadata", "@context")}
    return document, hashlib.sha256(body).hexdigest(), _stated_fingerprint(record)


def _stated_fingerprint(record: dict[str, Any]) -> str | None:
    for block in (record.get("battinfo_records") or {}).values():
        for body in block.values() if isinstance(block, dict) else ():
            value = body.get("parameters_sha256") if isinstance(body, dict) else None
            if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value):
                return value
    return None


# -- BDF files ---------------------------------------------------------------


def read_bdf(path: str | Path) -> dict[str, list[float]]:
    """Read a BDF file, CSV or Parquet, also gzipped, as columns under their machine-readable BDF names.

    Columns that hold anything but numbers are left out, so instrument text
    (step labels, states) does not get in the way of the numeric ones. Columns
    in other units, such as mAh, kW, hours or kelvin, are converted to the BDF
    unit, and percentages to fractions.
    """
    return _parse_bdf(Path(path).read_bytes())


def _unpacked(body: bytes) -> bytes:
    """``body`` without its gzip compression, up to the size :func:`load_dataset` reads."""
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(body)) as stream:
            content = stream.read(_MAX_LOAD_BYTES + 1)
    except (OSError, EOFError, zlib.error) as exc:
        raise ValueError(f"the gzip file is damaged: {exc}") from exc
    if len(content) > _MAX_LOAD_BYTES:
        raise ValueError(
            f"the gzip file holds more than {_MAX_LOAD_BYTES // 1024**2} MB, too much to load at "
            "once; unpack it and read the part you need"
        )
    return content


def _parse_bdf(body: bytes) -> dict[str, list[float]]:
    if body[:2] == b"\x1f\x8b":
        body = _unpacked(body)
    columns = _parquet_columns(body) if body[:4] == b"PAR1" else _csv_columns(body)
    if columns and not any(columns.values()):
        raise ValueError("the BDF file has no data rows")
    columns = _in_bdf_units(columns)
    missing = [
        n for n in ("test_time_second", "voltage_volt", "current_ampere") if n not in columns
    ]
    if missing:
        quantities = {name.rpartition("_")[0] for name in missing}
        near = [
            name
            for name in columns
            if name.startswith(tuple(f"{quantity}_" for quantity in quantities))
        ]
        raise ValueError(
            f"not a BDF time series: no numeric column for {', '.join(missing)}"
            + (f" (there is {', '.join(near)}, which is not converted)" if near else "")
        )
    return columns


def _in_bdf_units(columns: dict[str, list[float]]) -> dict[str, list[float]]:
    """``columns`` converted to the units of BDF, unless a column in that unit is there too."""
    converted: dict[str, list[float]] = {}
    for name, values in columns.items():
        for ending, (unit, factor, offset) in _CONVERSIONS.items():
            if not name.endswith(ending):
                continue
            if offset and not _TEMPERATURE.search(name):
                break  # a difference of temperatures has no offset
            target = name.removesuffix(ending) + unit
            if target not in columns and target not in converted:
                name, values = target, [_convert(value, factor, offset) for value in values]
            break
        converted[name] = values
    return converted


def _convert(value: float, factor: float, offset: float) -> float:
    # Dividing by 1000 is exact where multiplying by 0.001 is not.
    return value / round(1 / factor) if factor < 1 else value * factor + offset


def _parquet_columns(body: bytes) -> dict[str, list[float]]:
    pa, pc, pq = _require_pyarrow()
    file = pq.ParquetFile(pa.BufferReader(body))
    numeric = [
        item.name
        for item in file.schema_arrow
        if pa.types.is_integer(item.type)
        or pa.types.is_floating(item.type)
        or pa.types.is_decimal(item.type)
    ]
    if len(numeric) * file.metadata.num_rows > _MAX_LOAD_VALUES:
        raise ValueError(
            f"the Parquet file holds {file.metadata.num_rows:,} rows, too many to load at once; "
            "save it with fetch_dataset() and read the columns you need with pyarrow"
        )
    table = file.read(columns=numeric)
    columns: dict[str, list[float]] = {}
    for label in numeric:
        values = pc.fill_null(table[label].cast(pa.float64(), safe=False), float("nan"))
        columns.setdefault(_bdf_name(label), values.to_pylist())
    return columns


def _csv_columns(body: bytes) -> dict[str, list[float]]:
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:  # instrument exports that write "°C" in a legacy code page
        text = body.decode("cp1252", errors="replace")
    rows = csv.reader(io.StringIO(text))
    header = next(rows, None)
    if not header:
        raise ValueError("the BDF file is empty")
    names = [_bdf_name(label) for label in header]
    raw: list[list[str]] = [[] for _ in names]
    for row in rows:
        if not row:
            continue
        for index, column in enumerate(raw):
            column.append(row[index] if index < len(row) else "")
    columns: dict[str, list[float]] = {}
    for name, values in zip(names, raw):
        try:
            numbers = [float(value) if value.strip() else float("nan") for value in values]
        except ValueError:
            continue
        columns.setdefault(name, numbers)
    return columns


def _bdf_name(label: str) -> str:
    """The machine-readable BDF name of a column label; such a name is returned as it is."""
    text = " ".join(label.strip().replace("°C", "degC").replace("°c", "degC").split())
    quantity, slash, unit = text.rpartition(" / ")
    if slash:
        spelled = _UNIT_NAMES.get(unit, _UNIT_NAMES_ANY_CASE.get(unit.lower(), unit))
        text = f"{quantity} {spelled}"
    name = re.sub(r"[^0-9a-z]+", "_", text.lower()).strip("_")
    # An older label of the first temperature channel.
    return "temperature_t1_celsius" if name == "surface_temperature_t1_celsius" else name


def write_bdf(columns: Mapping[str, Sequence[float]], path: str | Path) -> Path:
    """Write ``columns`` (BDF names) as a BDF CSV file."""
    missing = [
        n for n in ("test_time_second", "voltage_volt", "current_ampere") if n not in columns
    ]
    if missing:
        raise ValueError(f"a BDF time series needs {', '.join(missing)}")
    if len({len(values) for values in columns.values()}) != 1:
        raise ValueError("all columns must have the same length")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns)
        # All digits, so that a file gives back exactly what was written. Zero has no sign.
        writer.writerows(
            zip(*([repr(float(v) or 0.0) for v in values] for values in columns.values()))
        )
    return target


# -- twin to records ---------------------------------------------------------


def write_records(
    twin: TwinEnvelope,
    result: SimulationResult,
    *,
    folder: str | Path,
    name: str,
    kind: str = "other",
    description: str | None = None,
    license: str,
    creators: Sequence[Mapping[str, Any]] = (),
    contributors: Sequence[Mapping[str, Any]] = (),
    funding: Mapping[str, Any] | None = None,
    based_on: Sequence[str] = (),
    state: StateSnapshot | None = None,
) -> WrittenRun:
    """Describe a simulation of ``twin`` as records on disk and link them to the twin.

    Four things are recorded, so that the result can be understood and run
    again from the records alone: the time series as BDF, the twin as it was
    when it ran, the run settings with the profile it followed, and a test
    record that names the model and the software where a laboratory test names
    its instrument. Both records state ``source_type: simulation``, and the
    dataset is about the same cell IRI as the measurements, so measured and
    simulated data sit side by side.

    Nothing leaves the machine. Each run gets a folder of its own inside
    ``folder``, which is a complete BattINFO workspace. To send it to a
    registry, hand that folder to ``battinfo``; that needs a publisher key and
    battwin takes no part in it.

    The identifiers are made from what defines the run: the cell, ``kind``,
    ``name``, the model and its parameters, the software, the profile and the
    starting conditions. Another run gets records of its own. The same run
    written again keeps its identifiers, so a registry takes it as a new version
    of the same records, and files are named after their content, so a new
    version never replaces the files of an earlier one.

    ``kind`` is a BattINFO test type, such as ``"rate_capability"`` or
    ``"duty_cycle"``. ``license`` is the licence of the data, such as
    ``"cc-by-4.0"``; the stored twin is published under it too, with any model
    it holds inline. ``creators`` are credited with the data,
    ``contributors`` with the records, and ``funding`` is the grant behind both,
    each in BattINFO's record form. ``based_on`` names further IRIs the result
    derives from, such as a measured profile; the parameter set is added by
    itself.
    """
    battinfo, seed_iri, stable_uid = _require_battinfo()
    cell_iri = twin.identity.battinfo_iri
    if not cell_iri:
        raise ValueError(
            "the twin names no physical cell (identity.battinfo_iri), and a test record needs "
            "one; pull the twin from a cell IRI rather than a specification"
        )
    _check_series(result.columns)
    started_from = result.twin or twin
    if started_from.identity.battinfo_iri and (
        seed_iri(started_from.identity.battinfo_iri) != seed_iri(cell_iri)
    ):
        raise ValueError("the result was simulated with the twin of another cell")

    source = _http(result.parameters)
    run = {
        "tool": f"battwin/{__version__}",
        "model": result.model,
        "software": result.software,
        # A path says something about this machine and nothing to a reader elsewhere.
        "parameters": source or (Path(result.parameters).name if result.parameters else None),
        "parameters_hash": result.parameters_hash,
        "parameters_sha256": result.parameters_sha256,
        "parameters_file_sha256": result.parameters_file_sha256,
        "mesh": result.mesh and {name: int(points) for name, points in result.mesh.items()},
        "initial_soc": float(result.initial_soc),
        "ambient_celsius": float(result.ambient_celsius),
        "period_s": None if result.period_s is None else float(result.period_s),
        "completed": result.completed,
        "profile": result.profile,
    }
    # The "1" counts the revisions of this list of facts. Changing the list without
    # changing the number would give an unchanged run another identifier.
    facts: dict[str, Any] = {**run, "cell": seed_iri(cell_iri), "kind": kind, "name": name}
    del facts["completed"], facts["tool"]
    # Added later. parameters_hash already says which parameters ran.
    del facts["parameters_sha256"], facts["parameters_file_sha256"]
    # The type of the model and the content of its parameters say what ran. The name of the
    # parameter set does not: correcting a title must not make another run of it.
    if result.model_type and result.parameters_hash:
        facts["model"] = result.model_type
    from .sim import plain  # does not import PyBaMM

    profile = plain(dict(result.profile))
    if _http(profile.get("source")):
        profile["source"] = seed_iri(profile["source"])
    facts["profile"] = profile
    facts |= {name: plain(facts[name]) for name in ("initial_soc", "ambient_celsius", "period_s")}
    # Both forms of a record's IRI name the same parameter set.
    if source:
        facts["parameters"] = [seed_iri(source)]
    elif result.parameters_hash:
        facts["parameters"] = []  # the hash says which, wherever the file was
    seed = "battwin-run:1:" + json.dumps(
        facts, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    test_uid, dataset_uid = stable_uid(seed), stable_uid(seed + ":data")

    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60].rstrip("-") or "run"
    root = Path(folder).resolve() / f"{slug}-{dataset_uid[:9]}"
    records = root / ".battinfo" / "records"
    own = {f"test-{test_uid}.json", f"dataset-{dataset_uid}.json"}
    others = sorted(p.name for p in records.rglob("*.json") if p.name not in own)
    if others:
        raise ValueError(
            f"{records} holds records that are not part of this run ({', '.join(others[:3])}); "
            "submitting the folder would send them too. Move them elsewhere."
        )

    def stored(suffix: str, write: Callable[[Path], Any]) -> Path:
        draft = root / "draft.tmp"
        root.mkdir(parents=True, exist_ok=True)
        write(draft)
        digest = hashlib.sha256(draft.read_bytes()).hexdigest()
        return draft.replace(root / f"{slug}-{digest[:12]}{suffix}")

    data_path = stored(".bdf.csv", lambda path: write_bdf(result.columns, path))
    twin_path = stored(".twin.json", lambda path: save(started_from, path))
    run_path = stored(
        ".run.json",
        lambda path: path.write_text(
            json.dumps(run, indent=2) + "\n", encoding="utf-8", newline="\n"
        ),
    )

    def stamp(record: dict[str, Any]) -> None:
        if contributors:
            record.setdefault("contributor", [dict(person) for person in contributors])
        if funding:
            record.setdefault("funding", dict(funding))

    options = {
        "stamp": stamp,
        "source_root": records,
        "mode": "upsert",
        "build_jsonld": False,
        "build_html": False,
        # The cell lives in the registry, which checks the link on submission.
        "resolve_references": False,
    }
    comment = [
        f"Simulated with {result.software}, model {result.model}.",
        f"Initial state of charge {result.initial_soc:g}, ambient {result.ambient_celsius:g} degC.",
        f"Twin {started_from.id}, version {started_from.version.number}, "
        f"{started_from.content_hash()} (hash rule of BTE {started_from.bte_version}).",
        *result.warnings,
    ]
    test = battinfo.save_test(
        battinfo.Test(
            uid=test_uid,
            name=name,
            test_type=kind,
            cell_instance_id=cell_iri,
            description=description,
            status="completed" if result.completed else "aborted",
            instrument=result.software,
            protocol={"name": f"Virtual test, {result.model}"},
            source={"type": "simulation", "name": result.software},
            comment=comment,
        ),
        **options,
    )

    # Files that an earlier upload already placed keep their address.
    placed = _addresses(records / "dataset" / f"dataset-{dataset_uid}.json")
    distributions = [
        _distribution(path, media_type, role, about, placed)
        for path, media_type, role, about in (
            (data_path, "text/csv", "processed", "Simulated time series (BDF)"),
            (twin_path, "application/json", "metadata", "Twin envelope the run started from"),
            (run_path, "application/json", "metadata", "Run settings and the profile followed"),
        )
    ]
    derived = list(dict.fromkeys(filter(None, [source, *based_on])))
    dataset = battinfo.save_dataset(
        battinfo.Dataset(
            uid=dataset_uid,
            name=f"{name} data",
            description=description,
            license=license,
            creators=[dict(creator) for creator in creators],
            access_url=distributions[0]["content_url"],
            cell_instance_id=cell_iri,
            test_id=test["id"],
            is_based_on=derived,
            distributions=distributions,
            source={"type": "simulation", "name": result.software},
            comment=comment,
        ),
        **options,
    )

    link = DataLink(kind="bdf", uri=dataset["id"], role="simulation", description=name)
    # A repeated run has the IRI of the one before, and is linked once.
    known = [item for item in twin.data if item.uri != link.uri]
    updates: dict[str, Any] = {"data": [*known, link]}
    if state is not None:
        updates["state"] = state
    return WrittenRun(
        twin=twin.next_version(timestamp=datetime.now(timezone.utc), **updates),
        test_iri=test["id"],
        dataset_iri=dataset["id"],
        folder=root,
        files=(data_path, twin_path, run_path),
    )


def _check_series(columns: Mapping[str, Sequence[float]]) -> None:
    """Refuse a time series that nobody could use."""
    for name in ("test_time_second", "voltage_volt", "current_ampere"):
        if not len(columns.get(name, ())):
            raise ValueError(f"the result has no values for {name}")
    for name, values in columns.items():
        if not all(math.isfinite(value) for value in values):
            raise ValueError(f"the result has missing or infinite values in {name}")
    times = columns["test_time_second"]
    if any(after < before for before, after in zip(times, times[1:])):
        raise ValueError("the times of the result run backwards")


def _addresses(record: Path) -> dict[str, str]:
    """Where the files of a dataset record are, by SHA-256, for those that are online."""
    if not record.exists():
        return {}
    listed = json.loads(record.read_text(encoding="utf-8"))["dataset"].get("distributions") or []
    return {
        item["checksum"]["value"]: item["content_url"]
        for item in listed
        if item.get("checksum") and str(item.get("content_url")).startswith("https://")
    }


def _http(value: str | None) -> str | None:
    return value if value and value.startswith(("https://", "http://")) else None


def _distribution(
    path: Path, media_type: str, role: str, description: str, placed: Mapping[str, str]
) -> dict[str, Any]:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "name": path.name,
        "description": description,
        # Relative to the workspace, so that the folder can be moved or handed to someone
        # else before the upload, and so that no path of this machine is in the record.
        "content_url": placed.get(digest, f"file:./{path.name}"),
        "encoding_format": media_type,
        "role": role,
        "checksum": {"algorithm": "sha256", "value": digest},
    }


def _require_battinfo() -> tuple[Any, Callable[[str], str], Callable[[str], str]]:
    try:
        import battinfo
        from battinfo.entities import seed_iri, stable_uid
    except ImportError as exc:  # pragma: no cover - exercised only without the extra
        raise ImportError(
            'writing records needs the records extra: pip install "battwin[records]" '
            "(Python 3.11 or newer)"
        ) from exc
    return battinfo, seed_iri, stable_uid


def _require_pyarrow() -> tuple[Any, Any, Any]:
    try:
        import pyarrow
        import pyarrow.compute
        import pyarrow.parquet
    except ImportError as exc:
        raise ImportError(
            'reading a Parquet file needs the data extra: pip install "battwin[data]"'
        ) from exc
    return pyarrow, pyarrow.compute, pyarrow.parquet
