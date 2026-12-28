"""Tests for the database access interface (:mod:`battwin.genome`).

The records mirror the shapes a registry serves: a record on its own, and a
JSON-LD document whose ``@graph`` holds the record. No test performs network
I/O -- the record loader and the file download are injected.
"""

from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import json
import sys
import urllib.error
from dataclasses import replace
from email.message import Message
from pathlib import Path

import pytest

import battwin.battinfo as battinfo_module
import battwin.genome as genome_module
from battwin import (
    ModelBinding,
    __version__,
    cli,
    fetch_dataset,
    load_dataset,
    load_parameters,
    new_envelope,
    pull,
    read_bdf,
    validate_dict,
    write_bdf,
    write_records,
)
from battwin.genome import data_files
from battwin.sim import SimulationResult

BASE = "https://w3id.org/battinfo"
CELL = f"{BASE}/cell/aaaa-aaaa-aaaa-aaaa"
SPEC = f"{BASE}/spec/bbbb-bbbb-bbbb-bbbb"
MEASURED = f"{BASE}/dataset/cccc-cccc-cccc-cccc"
PHOTO = f"{BASE}/dataset/dddd-dddd-dddd-dddd"
SIMULATED = f"{BASE}/dataset/eeee-eeee-eeee-eeee"
PARAMETERS = f"{BASE}/dataset/ffff-ffff-ffff-ffff"
FILES = "https://files.example.org"

CSV = b"Test Time / s,Voltage / V,Current / A,Step\n0,4.1,-1,rest\n10,4.0,-1,rest\n"
BPX = {"Header": {"BPX": "1.1.0", "Model": "DFN"}, "Parameterisation": {}}
BPX_FILE = json.dumps({"@context": {}, "Metadata": {"license": "x"}, **BPX}).encode()


def _dataset(title: str, source_type: str, *files: dict) -> dict:
    return {
        "title": title,
        "battinfo_records": {
            "dataset": {"dataset": {"name": title}, "provenance": {"source_type": source_type}}
        },
        "distributions": list(files),
    }


RECORDS: dict[str, dict] = {
    CELL: {
        "@id": CELL,
        "title": "Example cell 1",
        "metadata": {"manufacturer": "Example Maker", "model": "EX-5", "chemistry": "Li-ion"},
        "battinfo_records": {
            "cell": {
                "cell_instance": {
                    "id": CELL,
                    "serial_number": "EX-5-0001",
                    # The namespace specifications had before they got their own.
                    "cell_spec_id": f"{BASE}/cell/bbbb-bbbb-bbbb-bbbb",
                }
            }
        },
        "relatedResources": [
            {"relationship": "hasDataset", "resource_type": "dataset", "canonical_iri": MEASURED},
            {"relationship": "hasDataset", "resource_type": "dataset", "canonical_iri": PHOTO},
            {"relationship": "isInstanceOf", "resource_type": "cell_spec", "canonical_iri": SPEC},
        ],
    },
    SPEC: {
        "@context": {},
        "@graph": [
            {"@id": SPEC, "@type": "BatteryCellSpecification"},
            {
                "@id": SPEC,
                "title": "Example Maker EX-5",
                "metadata": {"manufacturer": "Example Maker", "format": "cylindrical"},
                "battinfo_records": {
                    "cell_spec": {
                        "cell_spec": {"name": "Example Maker EX-5", "model": "EX-5"},
                        "properties": {
                            "nominal_capacity": {"value": 5000, "unit": "mAh"},
                            "nominal_voltage": {"value": 3.6, "unit": "V"},
                        },
                    }
                },
            },
        ],
    },
    MEASURED: _dataset(
        "Rate test",
        "measurement",
        {"title": "raw", "access_url": f"{FILES}/raw.csv", "checksum_sha256": "0" * 64},
        {"title": "plot", "access_url": f"{FILES}/plot.json", "role": "plot_data"},
        {"title": "bdf", "access_url": f"{FILES}/rate.bdf.csv", "role": "bdf"},
    ),
    PHOTO: _dataset("Photo", "lab", {"title": "photo", "access_url": f"{FILES}/cell.jpg"}),
    SIMULATED: _dataset(
        "Virtual discharge",
        "simulation",
        {
            "title": "data",
            "access_url": f"{FILES}/api/virtual.csv/content",
            "role": "processed",
            "checksum_sha256": hashlib.sha256(CSV).hexdigest(),
        },
    ),
    PARAMETERS: {
        "title": "Example parameter set",
        "battinfo_records": {"parameter_set": {"parameter_set": {}}},
        "distributions": [
            {"access_url": f"{FILES}/old.json", "role": "source", "conforms_to": "BPX 0.5"},
            {"access_url": f"{FILES}/new.json", "role": "runnable", "conforms_to": "BPX 1.1.0"},
        ],
    },
}


def _fetch(iri: str) -> dict:
    return json.loads(json.dumps(RECORDS[iri]))


def _download(url: str) -> bytes:
    return {f"{FILES}/new.json": BPX_FILE}.get(url, CSV)


# -- pull --------------------------------------------------------------------


def test_pull_from_a_cell_links_identity_specification_and_datasets():
    twin = pull(CELL, fetch=_fetch)
    assert twin.identity.battinfo_iri == CELL
    assert twin.identity.serial_number == "EX-5-0001"
    assert twin.specification is not None
    assert twin.specification.battinfo_record == SPEC
    # Stated by the specification record only.
    assert twin.specification.nominal_capacity_ah == 5.0
    assert twin.specification.form_factor == "cylindrical"
    assert [(d.uri, d.kind, d.role) for d in twin.data] == [
        (MEASURED, "bdf", "measurement"),
        (PHOTO, "other", "lab"),
    ]
    assert validate_dict(twin.to_dict()) == []


def test_pull_from_a_specification_reads_the_record_inside_the_graph():
    twin = pull(SPEC, fetch=_fetch)
    assert twin.identity.label == "Example Maker EX-5"
    assert twin.identity.battinfo_iri is None
    assert twin.specification is not None
    assert twin.specification.battinfo_record == SPEC
    assert twin.specification.nominal_capacity_ah == 5.0
    assert twin.specification.nominal_voltage_volt == 3.6
    assert twin.data == []


def test_pull_adds_named_datasets_and_parameters_once():
    twin = pull(CELL, datasets=[SIMULATED, MEASURED], parameters=PARAMETERS, fetch=_fetch)
    assert [d.uri for d in twin.data] == [MEASURED, PHOTO, SIMULATED]
    assert twin.data[-1].role == "simulation"
    assert [(m.kind, m.name, m.source) for m in twin.models] == [
        ("bpx", "Example parameter set", PARAMETERS)
    ]


def test_pull_can_leave_the_datasets_out():
    assert pull(CELL, datasets=False, fetch=_fetch).data == []


def test_pull_refuses_an_answer_without_a_record():
    with pytest.raises(ValueError, match="holds no BattINFO record"):
        pull(CELL, fetch=lambda iri: {"detail": "Resource not found."})


def test_pull_refuses_a_dataset_as_parameters():
    with pytest.raises(ValueError, match="no BPX file"):
        pull(CELL, parameters=MEASURED, fetch=_fetch)


def test_pull_reads_the_rest_api_shape():
    record = _fetch(CELL)
    rest = {
        "title": record["title"],
        "metadata": record["metadata"],
        "semantic_payload": {"battinfo_records": record["battinfo_records"]},
        "related_resources": record["relatedResources"][:1],
    }
    twin = pull(CELL, fetch=lambda iri: rest if iri == CELL else _fetch(iri))
    assert twin.identity.battinfo_iri == CELL
    assert [d.uri for d in twin.data] == [MEASURED]


def test_cli_pull(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "battwin.genome.fetch_battinfo_record", lambda iri, origin=None: _fetch(iri)
    )
    out = tmp_path / "cell.twin.json"
    assert cli.main(["pull", CELL, "--parameters", PARAMETERS, "-o", str(out)]) == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["identity"]["battinfo_iri"] == CELL
    assert doc["models"][0]["source"] == PARAMETERS


# -- files -------------------------------------------------------------------


def test_load_dataset_takes_the_bdf_file_and_renames_its_columns():
    columns = load_dataset(MEASURED, fetch=_fetch, download=_download)
    # The text column is left out, the numeric ones get their BDF names.
    assert columns == {
        "test_time_second": [0.0, 10.0],
        "voltage_volt": [4.1, 4.0],
        "current_ampere": [-1.0, -1.0],
    }


def test_load_dataset_finds_the_file_behind_a_content_url():
    assert load_dataset(SIMULATED, fetch=_fetch, download=_download)["voltage_volt"] == [4.1, 4.0]


def test_a_file_that_does_not_match_its_record_is_refused(tmp_path):
    with pytest.raises(ValueError, match="SHA-256"):
        fetch_dataset(SIMULATED, tmp_path, fetch=_fetch, download=lambda url: CSV + b"20,3.9,-1,\n")
    assert list(tmp_path.iterdir()) == []


def test_fetch_dataset_names_the_file_after_its_url(tmp_path):
    path = fetch_dataset(SIMULATED, tmp_path / "data", fetch=_fetch, download=_download)
    assert path.name == "virtual.csv"
    assert path.read_bytes() == CSV


def test_load_dataset_without_a_time_series():
    with pytest.raises(ValueError, match="no BDF time series"):
        load_dataset(PHOTO, fetch=_fetch, download=_download)


def _with_file(file: str, **details) -> dict:
    """A dataset record whose only file is ``file``."""
    return _dataset("Data", "measurement", {"content_url": f"{FILES}/{file}", **details})


needs_pyarrow = pytest.mark.skipif(
    importlib.util.find_spec("pyarrow") is None, reason="Parquet needs battwin[data] (pyarrow)"
)


def _parquet(columns: dict) -> bytes:
    import pyarrow
    import pyarrow.parquet

    sink = pyarrow.BufferOutputStream()
    pyarrow.parquet.write_table(pyarrow.table(columns), sink)
    return sink.getvalue().to_pybytes()


@needs_pyarrow
@pytest.mark.parametrize(
    "labels",
    [
        ("test_time_second", "voltage_volt", "current_ampere"),
        ("Test Time / s", "Voltage / V", "Current / A"),
    ],
)
def test_load_dataset_reads_parquet_under_either_style_of_names(labels, tmp_path):
    time, voltage, current = labels
    body = _parquet(
        {time: [0, 10], voltage: [4.1, None], current: [-1.0, -1.0], "Step": ["rest", "rest"]}
    )
    record = _with_file("data.bdf.parquet", role="processed")
    columns = load_dataset(MEASURED, fetch=lambda iri: record, download=lambda url: body)
    # Whole numbers become floats, gaps become NaN and text columns are left out, as for CSV.
    assert list(columns) == ["test_time_second", "voltage_volt", "current_ampere"]
    assert columns["test_time_second"] == [0.0, 10.0]
    assert columns["voltage_volt"][0] == 4.1 and columns["voltage_volt"][1] != 4.1
    (tmp_path / "data.parquet").write_bytes(body)
    assert read_bdf(tmp_path / "data.parquet")["current_ampere"] == [-1.0, -1.0]


@needs_pyarrow
def test_a_parquet_file_without_the_required_columns_is_refused():
    record = _with_file("data.bdf.parquet", role="processed")
    body = _parquet({"Frequency / Hz": [1.0]})
    with pytest.raises(ValueError, match="no numeric column for test_time_second"):
        load_dataset(MEASURED, fetch=lambda iri: record, download=lambda url: body)


@needs_pyarrow
def test_large_whole_numbers_in_parquet_do_not_stop_the_file(tmp_path):
    columns = {"test_time_second": [0.0], "voltage_volt": [4.0], "current_ampere": [0.0]}
    (tmp_path / "data.parquet").write_bytes(_parquet({**columns, "serial": [2**53 + 1]}))
    assert read_bdf(tmp_path / "data.parquet")["voltage_volt"] == [4.0]


def test_a_record_that_is_too_large_is_not_read(monkeypatch):
    monkeypatch.setattr(battinfo_module, "_MAX_RECORD_BYTES", 10)
    _answers(monkeypatch, b'{"title": "more than ten bytes"}')
    with pytest.raises(ValueError, match="too large for a record"):
        battinfo_module.fetch_battinfo_record("https://example.org/record")


@needs_pyarrow
def test_a_parquet_file_with_too_many_values_is_refused_before_it_is_read(monkeypatch):
    monkeypatch.setattr(genome_module, "_MAX_LOAD_VALUES", 5)
    record = _with_file("data.bdf.parquet", role="processed")
    body = _parquet(
        {"test_time_second": [0.0, 1.0], "voltage_volt": [4.0, 3.9], "current_ampere": [0.0, 0.0]}
    )
    with pytest.raises(ValueError, match="holds 2 rows, too many .*fetch_dataset"):
        load_dataset(MEASURED, fetch=lambda iri: record, download=lambda url: body)


@pytest.mark.parametrize(
    "header",
    [
        "test_time_millisecond,voltage_millivolt,current_milliampere",
        "Test Time / ms,Voltage / mV,Current / mA",
    ],
)
def test_read_bdf_converts_milli_units(header, tmp_path):
    (tmp_path / "data.csv").write_text(f"{header}\n0,4100,-50\n1500,4099,-50\n")
    columns = read_bdf(tmp_path / "data.csv")
    assert columns == {
        "test_time_second": [0.0, 1.5],
        "voltage_volt": [4.1, 4.099],
        "current_ampere": [-0.05, -0.05],
    }


@pytest.mark.parametrize(
    ("label", "name"),
    [
        ("Power / W", "power_watt"),
        ("Step Time / s", "step_time_second"),
        ("Temperature T1 / degC", "temperature_t1_celsius"),
        ("Surface Temperature T1 / °C", "temperature_t1_celsius"),
        ("Ambient Temperature / degC", "ambient_temperature_celsius"),
        ("Frequency / Hz", "frequency_hertz"),
        ("Phase / deg", "phase_degree"),
        ("Real Impedance / ohm", "real_impedance_ohm"),
        ("Record Index / 1", "record_index"),
        ("Charging Capacity / Ah", "charging_capacity_ah"),
        ("Step Type", "step_type"),
        ("step_time_second", "step_time_second"),
    ],
)
def test_bdf_labels_get_their_machine_readable_names(label, name):
    assert genome_module._bdf_name(label) == name


def test_every_bdf_label_battinfo_knows_gets_the_same_name():
    table = pytest.importorskip("battinfo.registry")._LABEL_TO_MACHINE
    assert {label: genome_module._bdf_name(label) for label in table} == table


def test_a_file_gives_back_every_digit(tmp_path):
    columns = {
        "test_time_second": [0.0, 60.0, 60.00000000000001],
        "voltage_volt": [4.1, 1 / 3, 4.0],
        "current_ampere": [-0.0, -1.0, -1.0],
        "unix_time_second": [1797276157.0, 1797276158.0, 1797276163.25],
    }
    path = write_bdf(columns, tmp_path / "a.bdf.csv")
    assert read_bdf(path) == columns
    assert "-0" not in path.read_text("utf-8").splitlines()[1]


def test_read_bdf_names_the_columns_a_file_lacks(tmp_path):
    (tmp_path / "data.csv").write_text("Test Time / s;Voltage / V;Current / A\n0;4,1;-1\n")
    with pytest.raises(ValueError, match="no numeric column for test_time_second"):
        read_bdf(tmp_path / "data.csv")


def test_read_bdf_refuses_a_file_without_rows(tmp_path):
    (tmp_path / "data.csv").write_text("test_time_second,voltage_volt,current_ampere\n")
    with pytest.raises(ValueError, match="no data rows"):
        read_bdf(tmp_path / "data.csv")


def test_read_bdf_prefers_a_column_already_in_the_bdf_unit(tmp_path):
    (tmp_path / "data.csv").write_text(
        "test_time_second,test_time_millisecond,voltage_volt,current_ampere\n1.25,1249,4.1,0\n"
    )
    columns = read_bdf(tmp_path / "data.csv")
    assert columns["test_time_second"] == [1.25]
    assert columns["test_time_millisecond"] == [1249.0]


def test_parquet_without_its_extra_says_what_to_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    record = _with_file("data.bdf.parquet", role="processed")

    def download(url):
        raise AssertionError("downloaded a file that cannot be read")

    with pytest.raises(ImportError, match=r"battwin\[data\]"):
        load_dataset(MEASURED, fetch=lambda iri: record, download=download)


def test_a_series_inside_a_zip_archive_is_named_as_such():
    record = _with_file("all.zip", role="processed", name="cell-1.bdf.parquet")
    with pytest.raises(ValueError, match="cell-1.bdf.parquet is inside a ZIP archive"):
        load_dataset(MEASURED, fetch=lambda iri: record)


def _refused(code: int, body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(f"{FILES}/x", code, "no", Message(), io.BytesIO(body))


@pytest.mark.parametrize(
    ("code", "body", "message"),
    [
        (
            401,
            b'{"error": "token_required", "available_from": "2030-01-31"}',
            "opens on 2030-01-31",
        ),
        (401, b'{"error": "token_required"}', "not public yet. battwin sends no access tokens"),
        (403, b'{"error": "invalid_token"}', "not public yet"),
        (403, b"<html>blocked</html>", r"the host refused the file \(HTTP 403\)"),
    ],
)
def test_a_refused_file_says_why(monkeypatch, tmp_path, code, body, message):
    record = _with_file("data.bdf.csv", role="processed", access_level="embargoed")
    _answers(monkeypatch, _refused(code, body), _refused(code, body))
    with pytest.raises(PermissionError, match=message):
        load_dataset(MEASURED, fetch=lambda iri: record)
    with pytest.raises(PermissionError, match=message):
        fetch_dataset(MEASURED, tmp_path, fetch=lambda iri: record)


def test_a_file_whose_embargo_has_ended_is_read_whatever_the_record_says(monkeypatch):
    record = _with_file("data.bdf.csv", role="processed", access_level="embargoed")
    _answers(monkeypatch, CSV)
    assert load_dataset(MEASURED, fetch=lambda iri: record)["voltage_volt"] == [4.1, 4.0]


def test_a_file_too_large_to_load_is_left_to_fetch_dataset(monkeypatch, tmp_path):
    record = _with_file("data.bdf.csv", role="processed")
    monkeypatch.setattr("battwin.genome._MAX_LOAD_BYTES", len(CSV) - 1)
    _answers(monkeypatch, CSV, CSV)
    with pytest.raises(ValueError, match=r"fetch_dataset\(\)"):
        load_dataset(MEASURED, fetch=lambda iri: record)
    assert fetch_dataset(MEASURED, tmp_path, fetch=lambda iri: record).read_bytes() == CSV


def test_the_hash_a_parameter_record_states_is_kept_beside_that_of_the_file():
    stated = "ab" * 32
    record = _fetch(PARAMETERS)
    record["battinfo_records"] = {"parameter_set": {"parameter_set": {"parameters_sha256": stated}}}
    document, file_sha256, parameters_sha256 = genome_module._load_parameter_set(
        PARAMETERS, lambda iri: record, _download
    )
    assert (document, parameters_sha256) == (BPX, stated)
    assert file_sha256 == hashlib.sha256(_download(f"{FILES}/new.json")).hexdigest()


def test_load_parameters_prefers_the_runnable_copy_and_drops_file_metadata():
    assert load_parameters(PARAMETERS, fetch=_fetch, download=_download) == BPX


def test_files_listed_in_the_record_body_are_found_and_merged():
    digest = hashlib.sha256(BPX_FILE).hexdigest()
    body = {
        "content_url": f"{FILES}/new.json",
        "encoding_format": "application/json",
        "role": "source",
        "conforms_to": "BPX 1.1.0",
        "checksum": {"algorithm": "sha256", "value": digest},
    }
    record = {
        "battinfo_records": {"parameter_set": {"parameter_set": {"distributions": [body]}}},
        "distributions": [{"title": "beside", "access_url": f"{FILES}/new.json"}],
    }
    for listed in ([], record["distributions"]):
        answer = {**record, "distributions": listed}
        (file,) = data_files(PARAMETERS, fetch=lambda iri: answer)
        assert (file.role, file.sha256, file.conforms_to) == ("source", digest, "BPX 1.1.0")
        assert load_parameters(PARAMETERS, fetch=lambda iri: answer, download=_download) == BPX


def test_bdf_files_round_trip(tmp_path):
    columns = {
        "test_time_second": [0.0, 1.5],
        "voltage_volt": [4.2, 4.1],
        "current_ampere": [0, -2],
    }
    assert read_bdf(write_bdf(columns, tmp_path / "a.bdf.csv")) == columns


def test_write_bdf_needs_the_three_required_columns(tmp_path):
    with pytest.raises(ValueError, match="current_ampere"):
        write_bdf({"test_time_second": [0.0], "voltage_volt": [4.2]}, tmp_path / "a.bdf.csv")


def test_read_bdf_accepts_a_legacy_code_page(tmp_path):
    path = tmp_path / "a.csv"
    path.write_bytes(
        "Test Time / s,Voltage / V,Current / A,Ambient Temperature / °C\n0,4,0,25\n".encode(
            "cp1252"
        )
    )
    assert read_bdf(path)["ambient_temperature_celsius"] == [25.0]


# -- a busy registry ---------------------------------------------------------


class _Answer:
    def __init__(self, body: bytes, length: int | None = None) -> None:
        self.body = body
        self.headers = {} if length is None else {"Content-Length": str(length)}

    def read(self, amount: int = -1) -> bytes:
        return self.body if amount < 0 else self.body[:amount]

    def __enter__(self) -> "_Answer":
        return self

    def __exit__(self, *_: object) -> None:
        return None


def _http_error(code: int, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://example.org", code, "busy", headers, None)


def _answers(monkeypatch, *answers):
    waits: list[float] = []
    queue = list(answers)

    def open_address(request, timeout, origin):
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, _Answer) else _Answer(answer)

    monkeypatch.setattr(battinfo_module, "open_address", open_address)
    monkeypatch.setattr(battinfo_module.time, "sleep", waits.append)
    return waits


def test_a_busy_registry_is_asked_again(monkeypatch):
    waits = _answers(monkeypatch, _http_error(429, "7"), _http_error(503), b'{"title": "x"}')
    assert battinfo_module.fetch_battinfo_record(CELL) == {"title": "x"}
    assert waits == [7.0, 4.0]


def test_a_wait_is_never_longer_than_a_minute(monkeypatch):
    waits = _answers(monkeypatch, _http_error(429, "86400"), b"{}")
    battinfo_module.fetch_battinfo_record(CELL)
    assert waits == [60.0]


@pytest.mark.parametrize(
    "dropped",
    [
        TimeoutError("timed out"),
        ConnectionResetError("reset"),
        urllib.error.URLError("no route"),
        http.client.IncompleteRead(b"{", 9),
    ],
)
def test_a_dropped_connection_is_tried_twice_more(monkeypatch, dropped):
    waits = _answers(monkeypatch, dropped, dropped, b"{}")
    assert battinfo_module.fetch_battinfo_record(CELL) == {}
    assert waits == [2.0, 4.0]
    _answers(monkeypatch, dropped, dropped, dropped)
    with pytest.raises(type(dropped)):
        battinfo_module.fetch_battinfo_record(CELL)


def test_a_body_that_was_cut_off_is_fetched_again(monkeypatch):
    cut = _Answer(CSV[:10], length=len(CSV))
    waits = _answers(monkeypatch, cut, _Answer(CSV, length=len(CSV)))
    assert battinfo_module.open_url(FILES, max_bytes=1000) == CSV
    assert waits == [2.0]


def test_a_body_stated_to_be_too_large_is_not_read(monkeypatch):
    answer = _Answer(b"", length=1001)
    answer.read = None
    _answers(monkeypatch, answer)
    with pytest.raises(OverflowError):
        battinfo_module.open_url(FILES, max_bytes=1000)


def test_other_errors_are_not_retried(monkeypatch):
    waits = _answers(monkeypatch, _http_error(404))
    with pytest.raises(urllib.error.HTTPError):
        battinfo_module.fetch_battinfo_record(CELL)
    assert waits == []


# -- write_records -----------------------------------------------------------

needs_battinfo = pytest.mark.skipif(
    importlib.util.find_spec("battinfo") is None,
    reason="writing records needs battwin[records] (battinfo)",
)
RESULT = SimulationResult(
    columns={
        "test_time_second": [0.0, 10.0],
        "voltage_volt": [4.1, 4.0],
        "current_ampere": [-5.0, -5.0],
    },
    model="Example parameter set (DFN)",
    software="PyBaMM 0.0",
    profile={"kind": "experiment", "source": None, "steps": ["Discharge at 1C until 2.5 V"]},
    initial_soc=1.0,
    ambient_celsius=25.0,
    period_s=10.0,
    parameters=PARAMETERS,
    mesh={"x_n": 20},
    parameters_hash="0" * 64,
    model_type="DFN",
)
OTHER_OUTPUT = replace(RESULT, columns={**RESULT.columns, "voltage_volt": [4.1, 3.9]})


def _cell_twin(cell: str = CELL):
    twin = new_envelope(label="Cell 1", twin_id="urn:uuid:00000000-0000-4000-8000-000000000000")
    identity = twin.identity.model_copy(update={"battinfo_iri": cell})
    return twin.model_copy(update={"identity": identity})


def _write(tmp_path, result=RESULT, twin=None, name="Virtual 1C discharge", **options):
    options = {"kind": "rate_capability", "license": "cc-by-4.0", **options}
    return write_records(twin or _cell_twin(), result, folder=tmp_path, name=name, **options)


def _records(written) -> dict[str, dict]:
    folder = written.folder / ".battinfo" / "records"
    return {p.parent.name: json.loads(p.read_text("utf-8")) for p in folder.rglob("*.json")}


def test_records_need_a_physical_cell(tmp_path):
    pytest.importorskip("battinfo")
    with pytest.raises(ValueError, match="names no physical cell"):
        write_records(
            new_envelope(label="No cell"), RESULT, folder=tmp_path, name="Run", license="cc0-1.0"
        )


def test_battwin_sends_nothing_and_handles_no_key():
    package = Path(battinfo_module.__file__).parent
    source = "".join(path.read_text("utf-8") for path in package.glob("*.py"))
    # The one use of the environment: it sets a switch and reads nothing.
    telemetry = 'os.environ.setdefault("PYBAMM_DISABLE_TELEMETRY", "true")'
    assert source.count(telemetry) == 1
    source = source.replace(telemetry, "")
    for word in (".submit(", ".upload(", "api_key", "API_KEY", "credential", "boto3", "os.environ"):
        assert word not in source, word


@needs_battinfo
def test_a_run_is_written_as_valid_records_and_linked(tmp_path):
    import battinfo

    twin = pull(CELL, parameters=PARAMETERS, fetch=_fetch)
    written = _write(
        tmp_path,
        twin=twin,
        contributors=[{"type": "Person", "name": "Jane Doe"}],
        funding={"type": "Grant", "identifier": "000000000"},
        based_on=[MEASURED],
    )
    records = _records(written)
    test, data = records["test"], records["dataset"]
    assert test["provenance"]["source_type"] == data["provenance"]["source_type"] == "simulation"
    assert test["test"]["cell_id"] == CELL
    assert test["test"]["instrument_name"] == "PyBaMM 0.0"
    assert test["test"]["status"] == "completed"
    assert data["dataset"]["about"] == [CELL, written.test_iri]
    assert data["dataset"]["is_based_on"] == [PARAMETERS, MEASURED]
    for record in (test, data):
        assert record["contributor"] == [{"type": "Person", "name": "Jane Doe"}]
        assert record["funding"]["identifier"] == "000000000"
        assert battinfo.validate_record(record, policy="strict").errors == []

    # The files are the result, the twin as it ran and everything the run was given.
    series, envelope, run = written.files
    assert read_bdf(series) == RESULT.columns
    assert json.loads(envelope.read_text("utf-8")) == twin.to_dict()
    assert json.loads(run.read_text("utf-8")) == {
        "tool": f"battwin/{__version__}",
        "model": "Example parameter set (DFN)",
        "software": "PyBaMM 0.0",
        "parameters": PARAMETERS,
        "parameters_hash": "0" * 64,
        "parameters_sha256": None,
        "parameters_file_sha256": None,
        "mesh": {"x_n": 20},
        "initial_soc": 1.0,
        "ambient_celsius": 25.0,
        "period_s": 10.0,
        "completed": True,
        "profile": RESULT.profile,
    }
    digests = [hashlib.sha256(path.read_bytes()).hexdigest() for path in written.files]
    stated = data["dataset"]["distributions"]
    assert [item["checksum"]["value"] for item in stated] == digests
    assert all(digest[:12] in path.name for digest, path in zip(digests, written.files))

    # The next twin version links the new dataset, once.
    assert written.twin.version.previous == twin.content_hash()
    assert written.twin.data[-1].uri == written.dataset_iri
    assert written.twin.data[-1].role == "simulation"
    again = _write(tmp_path, twin=written.twin)
    assert [link.uri for link in again.twin.data] == [link.uri for link in written.twin.data]


@needs_battinfo
def test_the_identifiers_of_a_known_run_stay_the_same(tmp_path):
    # Published records depend on these. If this fails, unchanged runs would be
    # published again under new identifiers.
    written = _write(tmp_path)
    assert written.test_iri.rsplit("/", 1)[1] == "yj9j-vy4v-8f4b-1t7n"
    assert written.dataset_iri.rsplit("/", 1)[1] == "qysg-vmat-ff01-kwy1"


@needs_battinfo
@pytest.mark.parametrize(
    "change",
    [
        {"initial_soc": 0.5},
        {"ambient_celsius": 10.0},
        {"period_s": 1.0},
        {"model_type": "SPM"},
        {"software": "PyBaMM 0.1"},
        {"parameters": MEASURED},
        {"parameters_hash": "1" * 64},
        {"mesh": {"x_n": 30}},
        {"profile": {**RESULT.profile, "steps": ["Rest for 1 hour"]}},
    ],
)
def test_another_run_gets_records_of_its_own(tmp_path, change):
    first, other = _write(tmp_path), _write(tmp_path, replace(RESULT, **change))
    assert first.test_iri != other.test_iri
    assert first.dataset_iri != other.dataset_iri
    assert first.folder != other.folder


@needs_battinfo
def test_a_repeated_run_keeps_its_records_and_never_reuses_a_file_name(tmp_path):
    first = _write(tmp_path)
    kept = {path: path.read_bytes() for path in first.files}
    second = _write(tmp_path, OTHER_OUTPUT)
    assert (second.test_iri, second.dataset_iri) == (first.test_iri, first.dataset_iri)
    assert second.files[0].name != first.files[0].name
    assert {path: path.read_bytes() for path in first.files} == kept


@needs_battinfo
def test_both_forms_of_a_cell_iri_name_one_run(tmp_path):
    old = _write(tmp_path / "old")
    new = _write(tmp_path / "new", twin=_cell_twin(CELL.replace("/cell/", "/id/1001/cell/")))
    assert old.dataset_iri == new.dataset_iri


@needs_battinfo
def test_the_stored_twin_is_the_one_that_ran(tmp_path):
    started_from = _cell_twin()
    result = replace(RESULT, twin=started_from)
    first = _write(tmp_path, result, twin=started_from)
    again = _write(tmp_path, result, twin=first.twin)
    assert again.files[1] == first.files[1]


@needs_battinfo
def test_a_folder_with_foreign_records_is_refused(tmp_path):
    written = _write(tmp_path)
    foreign = written.folder / ".battinfo" / "records" / "dataset" / "dataset-other.json"
    foreign.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="not part of this run"):
        _write(tmp_path)


@needs_battinfo
@pytest.mark.parametrize(
    ("columns", "message"),
    [
        ({"voltage_volt": []}, "no values for voltage_volt"),
        ({"voltage_volt": [4.1, float("nan")]}, "missing or infinite values in voltage_volt"),
        ({"state_of_charge": [1.0, float("inf")]}, "infinite values in state_of_charge"),
        ({"test_time_second": [10.0, 0.0]}, "run backwards"),
    ],
)
def test_an_unusable_result_is_refused(tmp_path, columns, message):
    with pytest.raises(ValueError, match=message):
        _write(tmp_path, replace(RESULT, columns={**RESULT.columns, **columns}))
    assert list(tmp_path.iterdir()) == []


@needs_battinfo
def test_run_settings_and_records_name_no_path_of_this_machine(tmp_path):
    result = replace(RESULT, parameters=str(tmp_path / "private" / "set.bpx.json"))
    written = _write(tmp_path, result)
    for path in written.folder.rglob("*"):
        if path.is_file():
            assert tmp_path.name not in path.read_text("utf-8"), path
    assert json.loads(written.files[2].read_text("utf-8"))["parameters"] == "set.bpx.json"
    addresses = [d["content_url"] for d in _records(written)["dataset"]["dataset"]["distributions"]]
    assert addresses == [f"file:./{path.name}" for path in written.files]


@needs_battinfo
def test_a_whole_number_and_both_forms_of_an_iri_name_the_same_run(tmp_path):
    first = _write(tmp_path / "a", replace(RESULT, parameters=PARAMETERS))
    other = PARAMETERS.replace("/battinfo/dataset/", "/battinfo/id/1001/dataset/")
    assert other != PARAMETERS
    second = _write(tmp_path / "b", replace(RESULT, parameters=other, initial_soc=1))
    assert first.dataset_iri == second.dataset_iri


@needs_battinfo
@pytest.mark.parametrize(
    "change",
    [
        {"model": "Corrected title (DFN)"},
        {"ambient_celsius": 25},
        {"period_s": 10},
        {"mesh": {"x_n": 20.0}},
        {"parameters": "C:/somewhere/else/renamed.bpx.json"},
        {"parameters_sha256": "1" * 64, "parameters_file_sha256": "2" * 64},
    ],
)
def test_what_does_not_change_a_run_does_not_change_its_identifiers(tmp_path, change):
    start = replace(RESULT, parameters="/a/set.bpx.json") if "parameters" in change else RESULT
    first, second = _write(tmp_path / "a", start), _write(tmp_path / "b", replace(start, **change))
    assert first.dataset_iri == second.dataset_iri


@needs_battinfo
def test_without_a_hash_the_name_of_the_parameter_file_tells_runs_apart(tmp_path):
    start = replace(RESULT, parameters="/a/one.json", parameters_hash=None)
    first, second = (
        _write(tmp_path / "a", start),
        _write(tmp_path / "b", replace(start, parameters="/a/two.json")),
    )
    assert first.dataset_iri != second.dataset_iri


@needs_battinfo
def test_one_recorded_profile_gives_one_run(tmp_path):
    def result(source, rest):
        times = {"test_time_second": [0.0, 10.0, 20.0], "current_ampere": [rest, -1, rest]}
        return replace(RESULT, profile={"kind": "current", "source": source, **times})

    other = MEASURED.replace("/battinfo/dataset/", "/battinfo/id/1001/dataset/")
    assert other != MEASURED
    first = _write(tmp_path / "a", result(MEASURED, 0.0))
    second = _write(tmp_path / "b", result(other, -0.0))
    assert first.dataset_iri == second.dataset_iri


@needs_battinfo
def test_an_accent_written_in_two_ways_names_one_run(tmp_path):
    composed, decomposed = "F\u00fcr Zelle 1", "Fu\u0308r Zelle 1"
    first, second = (
        _write(tmp_path / n, name=name) for n, name in (("a", composed), ("b", decomposed))
    )
    assert first.dataset_iri == second.dataset_iri


@needs_battinfo
def test_files_have_the_same_bytes_on_every_system(tmp_path):
    for path in _write(tmp_path).files:
        assert b"\r" not in path.read_bytes()


@needs_battinfo
def test_both_forms_of_an_iri_are_the_same_cell(tmp_path):
    other = _cell_twin(CELL.replace("/cell/", "/id/1001/cell/"))
    assert _write(tmp_path, replace(RESULT, twin=other), twin=_cell_twin()).dataset_iri


@needs_battinfo
def test_the_result_of_another_cell_is_refused(tmp_path):
    other = _cell_twin(CELL[:-4] + "zzzz")
    with pytest.raises(ValueError, match="twin of another cell"):
        _write(tmp_path, replace(RESULT, twin=other))


@needs_battinfo
def test_a_run_that_stopped_early_is_recorded_as_aborted(tmp_path):
    written = _write(tmp_path, replace(RESULT, completed=False, warnings=["The run stopped."]))
    assert _records(written)["test"]["test"]["status"] == "aborted"


@needs_battinfo
def test_a_name_without_latin_letters_still_names_files(tmp_path):
    written = _write(tmp_path, name="\u8bd5\u9a8c")
    assert written.folder.name.startswith("run-")
    assert all(path.name.startswith("run-") for path in written.files)


@needs_battinfo
def test_battinfo_uploads_this_run_only_and_replaces_nothing(tmp_path, monkeypatch):
    """BattINFO's own upload, with a file store in memory and no network."""
    boto3 = pytest.importorskip("boto3")
    import battinfo

    stored: dict[str, tuple[bytes, str]] = {}
    overwritten: list[str] = []

    class Missing(Exception):
        pass

    class Store:
        class exceptions:
            ClientError = Missing

        def head_object(self, Bucket, Key):
            if Key not in stored:
                raise Missing(Key)
            return {"Metadata": {"sha256": stored[Key][1]}}

        def upload_file(self, path, bucket, key, ExtraArgs=None, Config=None):
            overwritten.extend([key] if key in stored else [])
            stored[key] = (Path(path).read_bytes(), ExtraArgs["Metadata"]["sha256"])

    for name in ("R2_ENDPOINT", "R2_PUBLIC_BASE_URL", "BATTINFO_REGISTRY_URL"):
        monkeypatch.setenv(name, "https://files.invalid")
    for name in ("R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
        monkeypatch.setenv(name, "unused")
    monkeypatch.setattr(boto3, "client", lambda *args, **options: Store())

    (tmp_path / "private.csv").write_text("not part of the run", encoding="utf-8")
    twin = _cell_twin()

    # A folder can be handed to someone else and uploaded from there.
    moved = tmp_path / "elsewhere"
    _write(tmp_path / "handed", twin=twin).folder.rename(moved)
    battinfo.workspace(moved).upload()
    assert len(stored) == 3
    stored.clear()

    first = _write(tmp_path, twin=twin)
    battinfo.workspace(first.folder).upload()
    assert sorted(key.rsplit("/", 1)[1] for key in stored) == sorted(f.name for f in first.files)
    placed = _records(first)["dataset"]

    # Written again unchanged, the record keeps its addresses and its dates.
    assert _records(_write(tmp_path, twin=twin))["dataset"] == placed

    # A new version of the result adds files and leaves the earlier ones alone.
    before = dict(stored)
    battinfo.workspace(_write(tmp_path, OTHER_OUTPUT, twin=twin).folder).upload()
    assert overwritten == []
    assert {key: stored[key] for key in before} == before
    assert len(stored) == len(before) + 1


def test_pull_accepts_one_dataset_and_refuses_what_is_no_cell():
    linked = pull(CELL, datasets=MEASURED, fetch=_fetch).data
    assert MEASURED in [link.uri for link in linked]
    with pytest.raises(ValueError, match="neither a cell nor a cell specification"):
        pull(MEASURED, fetch=_fetch)


def test_model_bindings_of_a_pulled_twin_are_references():
    (model,) = pull(CELL, parameters=PARAMETERS, fetch=_fetch).models
    assert isinstance(model, ModelBinding)
    assert model.inline is None
