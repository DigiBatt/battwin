"""battwin and the Battery Data Format: column names, units and files.

A test marked ``xfail`` shows a known disagreement and names the error it fails
with. The change that settles it removes the mark.
"""

from __future__ import annotations

import csv
import gzip
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from battwin import load_dataset, read_bdf, write_bdf

VOCABULARY = json.loads((Path(__file__).parent / "bdf_vocabulary.json").read_text(encoding="utf-8"))
QUANTITIES = VOCABULARY["quantities"]
CURRENT = {name: q for name, q in QUANTITIES.items() if "replaced_by" not in q}

needs_batterydf = pytest.mark.skipif(
    importlib.util.find_spec("bdf") is None, reason="needs batterydf"
)
needs_pybamm = pytest.mark.skipif(
    importlib.util.find_spec("pybamm") is None, reason="needs battwin[sim]"
)

CSV = "Test Time / s,Voltage / V,Current / A{label}\n0,4.1,-1{first}\n10,4.0,-1{second}\n"

#: A column in a unit BDF does not use for it, two values, and what they are in BDF.
UNIT_VARIANTS = [
    ("Charging Capacity / mAh", (500, 1500), "charging_capacity_ah", (0.5, 1.5)),
    ("Power / mW", (500, 1500), "power_watt", (0.5, 1.5)),
    ("Charging Energy / kWh", (0.5, 1.5), "charging_energy_wh", (500, 1500)),
    ("Step Time / min", (0, 2), "step_time_second", (0, 120)),
    ("Step Time / h", (0, 2), "step_time_second", (0, 7200)),
    ("Ambient Temperature / K", (273.15, 298.15), "ambient_temperature_celsius", (0, 25)),
]


def _file(path: Path, label: str, values: tuple[float, float]) -> Path:
    text = CSV.format(label=f",{label}", first=f",{values[0]}", second=f",{values[1]}")
    path.write_text(text, encoding="utf-8")
    return path


def _through_batterydf(path: Path) -> dict[str, list[float]]:
    """The columns batterydf reads from ``path``, under their machine-readable names."""
    import bdf
    from bdf import spec

    frame, _ = bdf.read(path)
    return spec.COLUMN_ONTOLOGY.rename_labels(frame, "machine").to_dict(as_series=False)


@needs_batterydf
def test_the_stored_vocabulary_is_the_one_of_batterydf(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    from update_bdf_vocabulary import vocabulary

    assert vocabulary() == VOCABULARY, "run scripts/update_bdf_vocabulary.py"


def test_every_bdf_label_gets_its_bdf_name(tmp_path):
    path = tmp_path / "all.bdf.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow([quantity["label"] for quantity in CURRENT.values()])
        writer.writerow([1] * len(CURRENT))
    assert set(read_bdf(path)) == set(CURRENT)


@pytest.fixture(scope="module")
def simulated() -> dict[str, list[float]]:
    from battwin import ModelBinding, new_envelope
    from battwin.sim import simulate

    ecm = {
        "Header": {"ECM-PS version": "0.2", "Model": "ECM", "Title": "Synthetic"},
        "Parameterisation": {
            "Cell": {
                "Nominal cell capacity [A.h]": 5.0,
                "Upper voltage cut-off [V]": 4.3,
                "Lower voltage cut-off [V]": 2.5,
                "Number of RC elements": 1,
            },
            "Circuit": {
                "Open-circuit voltage [V]": {"x": [0.0, 1.0], "y": [3.0, 4.2]},
                "R0 [Ohm]": 0.005,
                "R1 [Ohm]": 0.003,
                "C1 [F]": 1500.0,
                "Entropic change [V.K-1]": 0.0,
            },
        },
    }
    twin = new_envelope(label="cell").next_version(
        models=[ModelBinding(kind="custom", name="ecm", inline=ecm)]
    )
    steps = ["Discharge at 1C for 2 minutes", "Rest for 2 minutes"]
    return simulate(twin, steps, initial_soc=0.8, period_s=30).columns


@needs_pybamm
@pytest.mark.xfail(raises=KeyError, reason="the step number is written as step_index")
def test_the_step_of_the_program_is_the_step_id(simulated):
    assert sorted(set(simulated["step_id"])) == [1, 2]


@needs_pybamm
@needs_batterydf
@pytest.mark.xfail(raises=AssertionError, reason="batterydf reads step_index as a row counter")
@pytest.mark.filterwarnings("ignore:Legacy BDF column labels")
def test_batterydf_reads_a_simulation_under_the_same_names(simulated, tmp_path):
    read = _through_batterydf(write_bdf(simulated, tmp_path / "run.bdf.csv"))
    written = {name: values for name, values in simulated.items() if name in QUANTITIES}
    assert set(read) == set(written)
    for name, values in written.items():
        assert read[name] == pytest.approx(values)


@needs_batterydf
@pytest.mark.parametrize(("label", "values", "name", "expected"), UNIT_VARIANTS)
def test_batterydf_converts_the_unit(tmp_path, label, values, name, expected):
    read = _through_batterydf(_file(tmp_path / "x.bdf.csv", label, values))
    assert read[name] == pytest.approx(expected)


@pytest.mark.xfail(raises=KeyError, reason="only time, voltage and current are converted")
@pytest.mark.parametrize(("label", "values", "name", "expected"), UNIT_VARIANTS)
def test_battwin_converts_the_unit(tmp_path, label, values, name, expected):
    read = read_bdf(_file(tmp_path / "x.bdf.csv", label, values))
    assert read[name] == pytest.approx(expected)


@pytest.mark.xfail(raises=AssertionError, reason="a percentage is read as a fraction")
def test_a_state_of_charge_in_percent_is_not_taken_for_a_fraction(tmp_path):
    read = read_bdf(_file(tmp_path / "x.bdf.csv", "State of Charge / %", (100, 99)))
    assert read.get("state_of_charge", [1.0, 0.99]) == pytest.approx([1.0, 0.99])


@pytest.mark.xfail(raises=(csv.Error, ValueError), reason="gzip files are not unpacked")
def test_a_compressed_file_is_read(tmp_path):
    path = tmp_path / "x.bdf.csv.gz"
    path.write_bytes(gzip.compress(CSV.format(label="", first="", second="").encode()))
    assert read_bdf(path)["voltage_volt"] == [4.1, 4.0]


@pytest.mark.xfail(raises=ValueError, reason="a .csv.gz file is not taken for a time series")
def test_a_compressed_file_of_a_dataset_is_found():
    url = "https://files.example.org/rate.bdf.csv.gz"
    record = {"distributions": [{"access_url": url, "role": "processed"}]}
    body = gzip.compress(CSV.format(label="", first="", second="").encode())
    read = load_dataset(
        "https://w3id.org/battinfo/dataset/aaaa-aaaa-aaaa-aaaa",
        fetch=lambda iri: record,
        download=lambda address: body,
    )
    assert read["voltage_volt"] == [4.1, 4.0]


def test_the_neighbouring_packages_are_installed():
    """The interop job sets this, so that a failed installation cannot skip the tests."""
    import os

    if os.environ.get("BATTWIN_INTEROP") != "1":
        pytest.skip("only in the interop job")
    missing = [n for n in ("battinfo", "bdf", "bpx", "pybamm") if not importlib.util.find_spec(n)]
    assert not missing, f"not installed for {sys.version}: {missing}"
