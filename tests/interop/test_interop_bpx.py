"""battwin, BPX and PyBaMM: which parameter sets run, and what is refused.

A test marked ``xfail`` shows a known disagreement and names the error it fails
with. The change that settles it removes the mark.
"""

from __future__ import annotations

import copy
import importlib.metadata
import importlib.util
from typing import Any

import pytest

from battwin import ModelBinding, new_envelope
from battwin.sim import simulate

if importlib.util.find_spec("pybamm") is None or importlib.util.find_spec("bpx") is None:
    pytest.skip("needs battwin[sim]", allow_module_level=True)

BPX_VERSION = tuple(int(part) for part in importlib.metadata.version("bpx").split(".")[:2])
needs_bpx_1_2 = pytest.mark.skipif(BPX_VERSION < (1, 2), reason="needs BPX 1.2")

STEPS = ["Discharge at 1C for 1 minute"]

PARTICLE = {
    "Particle radius [m]": 5e-6,
    "Diffusivity [m2.s-1]": 4e-15,
    "OCP [V]": {"x": [0.2, 0.5, 0.9, 1.0], "y": [4.3, 3.9, 3.5, 2.8]},
    "Entropic change coefficient [V.K-1]": 0.0,
    "Surface area per unit volume [m-1]": 380000.0,
    "Reaction rate constant [mol.m-2.s-1]": 1e-5,
    "Minimum stoichiometry": 0.27,
    "Maximum stoichiometry": 0.85,
    "Maximum concentration [mol.m-3]": 63000.0,
}
POROUS = {
    "Thickness [m]": 7.5e-5,
    "Conductivity [S.m-1]": 0.2,
    "Porosity": 0.33,
    "Transport efficiency": 0.19,
}


def _set(model: str = "DFN") -> dict[str, Any]:
    """A synthetic BPX 1.1 parameter set."""
    document = {
        "Header": {"BPX": "1.1.0", "Title": "Synthetic cell", "Model": model},
        "Parameterisation": {
            "Cell": {
                "Electrode area [m2]": 0.1,
                "Number of electrode pairs connected in parallel to make a cell": 1,
                "Nominal cell capacity [A.h]": 5.0,
                "Lower voltage cut-off [V]": 2.5,
                "Upper voltage cut-off [V]": 4.3,
                "Reference temperature [K]": 298.15,
                "External surface area [m2]": 0.005,
                "Volume [m3]": 2.4e-5,
            },
            "Electrolyte": {
                "Cation transference number": 0.3,
                "Conductivity [S.m-1]": 1.0,
                "Diffusivity [m2.s-1]": 3e-10,
            },
            "Negative electrode": {
                **POROUS,
                **PARTICLE,
                "Conductivity [S.m-1]": 100.0,
                "Diffusivity [m2.s-1]": 3e-14,
                "OCP [V]": {"x": [0.0, 0.1, 0.5, 1.0], "y": [1.0, 0.2, 0.12, 0.05]},
                "Minimum stoichiometry": 0.03,
                "Maximum stoichiometry": 0.9,
                "Maximum concentration [mol.m-3]": 33000.0,
            },
            "Positive electrode": {**POROUS, **PARTICLE},
            "Separator": {
                "Thickness [m]": 1.2e-5,
                "Porosity": 0.47,
                "Transport efficiency": 0.32,
            },
        },
        "State": {
            "Initial conditions": {
                "Initial electrolyte concentration [mol.m-3]": 1000.0,
                "Initial state-of-charge": 1.0,
                "Initial temperature [K]": 298.15,
            },
            "Thermal environment": {"Ambient temperature [K]": 298.15},
        },
    }
    return copy.deepcopy(document)


def _as_1_2(document: dict[str, Any], resistance: float = 0.0) -> dict[str, Any]:
    document["Header"]["BPX"] = "1.2.0"
    document["Parameterisation"]["Cell"]["Series resistance [Ohm]"] = resistance
    document["Parameterisation"]["Electrolyte"]["Thermodynamic factor"] = 1.0
    return document


def _voltage(document: dict[str, Any]) -> float:
    twin = new_envelope(label="cell").next_version(
        models=[ModelBinding(kind="bpx", name="set", inline=document)]
    )
    return simulate(twin, STEPS, initial_soc=0.8).columns["voltage_volt"][-1]


def _blend(*materials: dict[str, Any]) -> dict[str, Any]:
    document = _set()
    document["Parameterisation"]["Positive electrode"] = {
        **POROUS,
        "Particle": {f"Material {n}": dict(part) for n, part in enumerate(materials, 1)},
    }
    return document if BPX_VERSION < (1, 2) else _as_1_2(document)


HALF = {**PARTICLE, "Surface area per unit volume [m-1]": 190000.0}


def test_a_blend_of_one_material_with_itself_is_that_material():
    whole = _set() if BPX_VERSION < (1, 2) else _as_1_2(_set())
    assert _voltage(_blend(HALF, HALF)) == pytest.approx(_voltage(whole), abs=2e-3)
    assert _voltage(_blend(PARTICLE)) == pytest.approx(_voltage(whole), abs=2e-3)


def test_a_blend_runs_as_in_pybamm_itself():
    import pybamm

    other = {**HALF, "Diffusivity [m2.s-1]": 1e-14, "Particle radius [m]": 3e-6}
    document = _blend(HALF, other)
    values = pybamm.ParameterValues.create_from_bpx_obj(copy.deepcopy(document))
    direct = pybamm.Simulation(
        pybamm.lithium_ion.DFN({"particle phases": ("1", "2")}),
        parameter_values=values,
        experiment=pybamm.Experiment(STEPS, period="10 seconds"),
    ).solve(initial_soc=0.8)
    expected = direct["Voltage [V]"].entries[-1]
    assert _voltage(document) == pytest.approx(expected, abs=2e-3)


def test_a_blend_needs_no_entropic_change():
    bare = {name: value for name, value in HALF.items() if "Entropic" not in name}
    assert _voltage(_blend(bare, bare)) == pytest.approx(_voltage(_blend(HALF, HALF)), abs=1e-6)


def test_a_blend_of_three_materials_is_refused():
    with pytest.raises(ValueError, match="blends 3 materials"):
        _voltage(_blend(HALF, HALF, HALF))


@pytest.mark.xfail(raises=AttributeError, reason="PyBaMM looks for an electrolyte in every set")
def test_a_single_particle_set_runs_or_is_refused():
    document = _set("SPM")
    parameters = document["Parameterisation"]
    del parameters["Electrolyte"], parameters["Separator"]
    for electrode in ("Negative electrode", "Positive electrode"):
        for name in ("Conductivity [S.m-1]", "Porosity", "Transport efficiency"):
            del parameters[electrode][name]
    del document["State"]["Initial conditions"]["Initial electrolyte concentration [mol.m-3]"]
    if BPX_VERSION >= (1, 2):
        parameters["Cell"]["Series resistance [Ohm]"] = 0.0
    try:
        assert 2.5 < _voltage(document) < 4.3
    except ValueError as exc:
        assert "SPM" in str(exc)


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("4.0 - unknown_name(x)", "unknown_name"),
        ("4.0 - xx", "xx"),
        ("4.0 - x.real", "[.]"),
        ("4.0 - x[0]", "\\["),
        ("4.0 - 'x'", "'"),
        ("4.0 - 2e", "e"),
        ("4.0\n- x", "n"),
    ],
)
@pytest.mark.parametrize("section", ["Positive electrode", "User-defined"])
def test_a_function_string_is_checked_before_bpx_reads_it(monkeypatch, text, named, section):
    import pybamm

    def read(*args, **kwargs):
        raise RuntimeError("the document reached the parser")

    monkeypatch.setattr(pybamm.ParameterValues, "create_from_bpx_obj", read)
    document = _set()
    document["Parameterisation"].setdefault(section, {})["OCP [V]"] = text
    with pytest.raises(ValueError, match=f"{section} / OCP .*{named}.* is not allowed"):
        _voltage(document)


def test_a_function_string_of_bpx_runs():
    document = _set()
    positive = document["Parameterisation"]["Positive electrode"]
    positive["OCP [V]"] = "4.5 - 1.2*x + 1e-3 * exp(-2.E1 * x) - .01*tanh(5*(x - 0.5))/ cosh(x)**2"
    document["Parameterisation"]["User-defined"] = {"description": "Any text, even f(y)."}
    if BPX_VERSION >= (1, 2):
        document = _as_1_2(document)
    assert 2.5 < _voltage(document) < 4.3


@needs_bpx_1_2
@pytest.mark.xfail(raises=ValueError, reason="BPX 1.2 does not convert a file of 1.1")
def test_a_set_of_bpx_1_1_runs_with_bpx_1_2():
    assert 2.5 < _voltage(_set()) < 4.3


@needs_bpx_1_2
@pytest.mark.xfail(raises=AssertionError, reason="PyBaMM ignores the series resistance")
def test_a_series_resistance_takes_effect_or_is_refused():
    plain = _voltage(_as_1_2(_set()))
    try:
        with_it = _voltage(_as_1_2(_set(), resistance=0.01))
    except ValueError as exc:
        assert "Series resistance" in str(exc)
    else:
        assert plain - with_it == pytest.approx(0.05, abs=1e-3)  # 5 A through 10 mOhm
