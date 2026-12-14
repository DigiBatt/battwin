"""Use an installed battwin the way a user would, without a network connection.

    python check_install.py [data] [records]

Run by CI against the built wheel. Names the extras that were installed; the
others must say what to install instead of failing in some other way.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import battwin
from battwin.sim import SimulationResult

CELL = "https://w3id.org/battinfo/cell/aaaa-aaaa-aaaa-aaaa"
SERIES = {
    "test_time_second": [0.0, 10.0],
    "voltage_volt": [4.1, 4.0],
    "current_ampere": [-1.0, -1.0],
}


def check_parquet(folder: Path) -> None:
    import pyarrow
    import pyarrow.parquet

    pyarrow.parquet.write_table(pyarrow.table(SERIES), folder / "data.parquet")
    assert battwin.read_bdf(folder / "data.parquet") == SERIES


def check_records(folder: Path) -> None:
    record = {"battinfo_records": {"cell_instance": {"cell_instance": {"id": CELL}}}}
    twin = battwin.pull(CELL, fetch=lambda iri: record)
    result = SimulationResult(
        columns=SERIES,
        model="Example",
        software="Example 1.0",
        profile={"kind": "experiment", "source": None, "steps": ["Rest for 10 seconds"]},
        initial_soc=1.0,
        ambient_celsius=25.0,
    )
    written = battwin.write_records(twin, result, folder=folder, name="Check", license="cc0-1.0")
    stored = [json.loads(p.read_text("utf-8")) for p in written.folder.rglob("records/*/*.json")]
    assert len(stored) == 2 and len(written.files) == 3


def main(extras: set[str]) -> None:
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        path = battwin.write_bdf(SERIES, folder / "data.bdf.csv")
        assert battwin.read_bdf(path) == SERIES
        for extra, check in (("data", check_parquet), ("records", check_records)):
            if extra in extras:
                check(folder)
                continue
            try:
                (folder / "data.parquet").write_bytes(b"PAR1")
                battwin.read_bdf(folder / "data.parquet") if extra == "data" else check(folder)
            except ImportError as exc:
                assert f"battwin[{extra}]" in str(exc), exc
            else:
                raise AssertionError(f"{extra} works although its extra was not named")
    print(f"battwin {battwin.__version__} works with extras: {sorted(extras) or 'none'}")


if __name__ == "__main__":
    main(set(sys.argv[1:]))
