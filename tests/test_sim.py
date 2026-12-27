"""Tests for the ``battwin[sim]`` Thevenin adapter.

The suite skips cleanly when pybamm is not installed (the same pattern as
``test_shacl.py``); the synthetic ECM-PS below is a tiny 2-RC document whose
flat parameters make the expected behavior easy to reason about.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys

import pytest

import battwin.sim as sim_module
from battwin import ModelBinding, new_envelope, read_bdf, write_bdf
from battwin.ecm import ecm_ps_problems
from battwin.sim import build_thevenin, run_experiment, simulate, steps_from_bmgen

pybamm_missing = importlib.util.find_spec("pybamm") is None
needs_pybamm = pytest.mark.skipif(pybamm_missing, reason="sim tests need battwin[ecm] (pybamm)")


def _bpx_runs() -> bool:
    try:
        sim_module._require_bpx(sim_module._require_pybamm())
    except ImportError:
        return False
    return True


needs_bpx = pytest.mark.skipif(not _bpx_runs(), reason="needs battwin[sim]")

SOCS = [0.05, 0.2, 0.5, 0.8, 1.0]
TEMPS_K = [283.15, 298.15, 313.15]


def _table2d(value: float) -> dict:
    return {"x": SOCS, "y": TEMPS_K, "z": [[value] * len(SOCS) for _ in TEMPS_K]}


def _ocv_branch(offset: float) -> dict:
    return {"x": SOCS, "y": TEMPS_K, "z": [[3.0 + 1.2 * s + offset for s in SOCS] for _ in TEMPS_K]}


ECM_PS = {
    "Header": {
        "ECM-PS version": "0.2",
        "Model": "ECM",
        "Title": "Synthetic 2-RC test set",
    },
    "Parameterisation": {
        "Cell": {
            "Nominal cell capacity [A.h]": 4.5,
            "Upper voltage cut-off [V]": 4.25,
            "Lower voltage cut-off [V]": 2.5,
            "Number of RC elements": 2,
        },
        "Circuit": {
            "Open-circuit voltage on charge [V]": _ocv_branch(+0.01),
            "Open-circuit voltage on discharge [V]": _ocv_branch(-0.01),
            "Hysteresis decay rate": 30.0,
            "R0 [Ohm]": _table2d(0.005),
            "R1 [Ohm]": _table2d(0.003),
            "C1 [F]": _table2d(1500.0),
            "R2 [Ohm]": 0.001,
            "C2 [F]": {"x": SOCS, "y": [60000.0] * len(SOCS)},
            "Entropic change [V.K-1]": _table2d(0.0001),
        },
    },
}


def test_fixture_is_a_valid_ecm_ps():
    assert ecm_ps_problems(ECM_PS) == []


def test_build_without_pybamm_raises_actionable_import_error(monkeypatch):
    if not pybamm_missing:
        pytest.skip("pybamm installed; the error path needs it absent")
    with pytest.raises(ImportError, match=r"battwin\[sim\]"):
        build_thevenin(ECM_PS)


@needs_pybamm
def test_build_thevenin_reports_hysteresis_warning():
    build = build_thevenin(ECM_PS)
    assert build.options == {"number of rc elements": 2}
    assert any("hysteresis" in w.lower() for w in build.warnings)


@needs_pybamm
def test_expression_string_value_is_rejected():
    doc = {
        **ECM_PS,
        "Parameterisation": {
            **ECM_PS["Parameterisation"],
            "Circuit": {
                **ECM_PS["Parameterisation"]["Circuit"],
                "R0 [Ohm]": "0.005 * exp(-soc)",
            },
        },
    }
    with pytest.raises(ValueError, match="expression strings"):
        build_thevenin(doc)


@needs_pybamm
def test_missing_rc_element_is_reported():
    circuit = {
        k: v
        for k, v in ECM_PS["Parameterisation"]["Circuit"].items()
        if k not in {"R2 [Ohm]", "C2 [F]"}
    }
    doc = {
        **ECM_PS,
        "Parameterisation": {**ECM_PS["Parameterisation"], "Circuit": circuit},
    }
    with pytest.raises(ValueError, match=r"R2 \[Ohm\]"):
        build_thevenin(doc)


@needs_pybamm
def test_discharge_experiment_runs_and_signs_follow_bdf():
    build = build_thevenin(ECM_PS, initial_soc=1.0)
    result = run_experiment(build, ["Discharge at 1C for 10 minutes"], period_s=30.0)
    voltage = result["voltage_volt"]
    assert len(voltage) > 2
    assert voltage[-1] < voltage[0]  # discharging: voltage falls
    # BDF sign convention: discharge current is negative
    assert all(i <= 0 for i in result["current_ampere"][1:])
    soc = result["state_of_charge"]
    assert soc[-1] < soc[0] < 1.001


# -- simulate ----------------------------------------------------------------

PROGRAM = {
    "instructions": [
        {
            "sequence": [
                {"type": "Rest", "value": 300.0, "unit": "Second", "termination": []},
                {
                    "type": "ElectricCurrent",
                    "value": -0.5,
                    "unit": "CRate",
                    "termination": [{"type": "Voltage", "value": 4.2, "unit": "Volt"}],
                },
                {
                    "type": "Voltage",
                    "value": 4.2,
                    "unit": "Volt",
                    "termination": [{"type": "ElectricCurrent", "value": 0.05, "unit": "Ampere"}],
                },
                {
                    "type": "ElectricCurrent",
                    "value": 1.0,
                    "unit": "CRate",
                    "termination": [{"type": "Voltage", "value": 2.5, "unit": "Volt"}],
                },
            ],
            "repeat": 2,
        }
    ]
}


def _twin(*models: ModelBinding):
    return new_envelope(label="Test cell").model_copy(update={"models": list(models)})


ECM_BINDING = ModelBinding(kind="custom", name="ecm", inline=ECM_PS)


def test_a_bmgen_program_becomes_experiment_steps():
    once = [
        "Rest for 300 seconds",
        "Charge at 2.5 A until 4.2 V",
        "Hold at 4.2 V until 0.05 A",
        "Discharge at 5 A until 2.5 V",
    ]
    assert steps_from_bmgen(PROGRAM, nominal_capacity_ah=5.0) == once * 2


@pytest.mark.parametrize(
    "step",
    [
        {"type": "Power", "value": 5.0, "unit": "Watt", "termination": []},
        {"type": "ElectricCurrent", "value": 1.0, "unit": "CRate", "termination": []},
        {"type": "Rest", "value": 5.0, "unit": "Minute", "termination": []},
    ],
)
def test_a_step_that_cannot_be_translated_raises(step):
    with pytest.raises(ValueError, match="cannot translate"):
        steps_from_bmgen({"instructions": [{"sequence": [step]}]}, nominal_capacity_ah=5.0)


@needs_pybamm
def test_simulate_runs_the_bound_ecm_on_steps():
    result = simulate(_twin(ECM_BINDING), ["Discharge at 1C for 10 minutes", "Rest for 5 minutes"])
    assert result.model == "ecm (Thevenin)"
    assert result.profile["steps"][1] == "Rest for 5 minutes"
    assert set(result.columns["step_id"]) == {1.0, 2.0}
    assert result.columns["current_ampere"][1] == pytest.approx(-4.5)
    assert len({len(v) for v in result.columns.values()}) == 1


@needs_pybamm
def test_simulate_follows_a_recorded_current():
    profile = {
        "test_time_second": [100.0, 160.0, 220.0, 280.0],
        "current_ampere": [-2.0, -2.0, 1.0, 1.0],
    }
    result = simulate(
        _twin(ECM_BINDING), profile, initial_soc=0.5, profile_source="https://x.org/p"
    )
    # Returned at the profile's own times, counted from zero, in the same sign convention.
    assert result.columns["test_time_second"] == pytest.approx([0.0, 60.0, 120.0, 180.0])
    assert result.columns["current_ampere"] == pytest.approx(profile["current_ampere"])
    assert result.profile["source"] == "https://x.org/p"
    assert result.warnings == [w for w in result.warnings if "hysteresis" in w]


@needs_pybamm
def test_simulate_says_when_a_profile_was_cut_short():
    profile = {"test_time_second": [0.0, 3600.0, 7200.0], "current_ampere": [-4.5, -4.5, -4.5]}
    result = simulate(_twin(ECM_BINDING), profile, initial_soc=0.5)
    assert result.columns["test_time_second"][-1] < 7200.0
    assert any("The run stopped at" in warning for warning in result.warnings)
    assert result.completed is False


@needs_pybamm
def test_simulate_accepts_its_own_output_as_a_profile(tmp_path):
    # Through a file and back, with the two rows of each step boundary.
    steps = ["Discharge at 1C for 10 minutes", "Rest for 5 minutes"]
    twin = _twin(ECM_BINDING)
    result = simulate(twin, steps)
    assert result.completed is True
    assert result.twin is twin
    written = read_bdf(write_bdf(result.columns, tmp_path / "run.bdf.csv"))
    assert written == result.columns
    repeated = simulate(_twin(ECM_BINDING), written)
    assert repeated.completed is True
    assert repeated.columns["state_of_charge"][-1] == pytest.approx(
        result.columns["state_of_charge"][-1], abs=1e-4
    )
    assert repeated.parameters_hash == result.parameters_hash


@needs_pybamm
@pytest.mark.parametrize("sign", [1, -1])
def test_a_positive_current_charges_the_cell(sign):
    profile = {"test_time_second": [0.0, 600.0], "current_ampere": [sign * 1.0, sign * 1.0]}
    columns = simulate(_twin(ECM_BINDING), profile, initial_soc=0.5).columns
    assert sign * (columns["state_of_charge"][-1] - 0.5) > 0
    assert sign * (columns["voltage_volt"][-1] - columns["voltage_volt"][0]) > 0
    assert columns["current_ampere"][-1] == pytest.approx(sign * 1.0)


@needs_pybamm
def test_a_step_cut_short_by_the_model_is_not_completed():
    result = simulate(_twin(ECM_BINDING), ["Rest for 1 minute", "Discharge at 1C for 2 hours"])
    assert result.completed is False
    assert any("in step 2 of 2" in warning for warning in result.warnings)


@needs_pybamm
@pytest.mark.parametrize("initial_soc", [50, -0.1, float("nan")])
def test_a_state_of_charge_is_a_fraction(initial_soc):
    with pytest.raises(ValueError, match="fraction from 0 to 1"):
        simulate(_twin(ECM_BINDING), ["Rest for 1 minute"], initial_soc=initial_soc)


@needs_pybamm
@pytest.mark.parametrize(
    ("profile", "message"),
    [
        ([], "a profile is a list"),
        ({"test_time_second": [0.0, 1.0]}, "current_ampere"),
        ({"test_time_second": [0.0, 0.0], "current_ampere": [1.0, 1.0]}, "must increase"),
        ({"test_time_second": [0.0, 5.0, 1.0], "current_ampere": [1.0, 1.0, 1.0]}, "run backwards"),
        ({"test_time_second": [0.0, 1.0], "current_ampere": [1.0, float("nan")]}, "missing values"),
    ],
)
def test_simulate_refuses_an_unusable_profile(profile, message):
    with pytest.raises(ValueError, match=message):
        simulate(_twin(ECM_BINDING), profile)


@needs_pybamm
def test_simulate_needs_one_model_or_a_name():
    other = ModelBinding(kind="custom", name="other", inline=ECM_PS)
    with pytest.raises(ValueError, match="binds 0 models"):
        simulate(_twin(), ["Rest for 1 minute"])
    with pytest.raises(ValueError, match="binds 2 models"):
        simulate(_twin(ECM_BINDING, other), ["Rest for 1 minute"])
    result = simulate(_twin(ECM_BINDING, other), ["Rest for 1 minute"], model="other")
    assert result.model.startswith("other")
    with pytest.raises(ValueError, match="no model named"):
        simulate(_twin(ECM_BINDING), ["Rest for 1 minute"], model="missing")


BPX_SET = {
    "Header": {"BPX": "1.1.0", "Title": "Synthetic cell", "Model": "SPMe"},
    "Parameterisation": {
        "Cell": {
            "Electrode area [m2]": 0.1,
            "Number of electrode pairs connected in parallel to make a cell": 1,
            "Nominal cell capacity [A.h]": 5.0,
            "Lower voltage cut-off [V]": 2.5,
            "Upper voltage cut-off [V]": 4.2,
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
            "Particle radius [m]": 5e-6,
            "Thickness [m]": 8e-5,
            "Diffusivity [m2.s-1]": 3e-14,
            "OCP [V]": {"x": [0.0, 0.1, 0.5, 1.0], "y": [1.0, 0.2, 0.12, 0.05]},
            "Conductivity [S.m-1]": 100.0,
            "Surface area per unit volume [m-1]": 400000.0,
            "Porosity": 0.25,
            "Transport efficiency": 0.125,
            "Reaction rate constant [mol.m-2.s-1]": 1e-5,
            "Minimum stoichiometry": 0.03,
            "Maximum stoichiometry": 0.9,
            "Maximum concentration [mol.m-3]": 33000.0,
        },
        "Positive electrode": {
            "Particle radius [m]": 5e-6,
            "Thickness [m]": 7.5e-5,
            "Diffusivity [m2.s-1]": 4e-15,
            "OCP [V]": {"x": [0.2, 0.5, 0.9, 1.0], "y": [4.3, 3.9, 3.5, 2.8]},
            "Conductivity [S.m-1]": 0.2,
            "Surface area per unit volume [m-1]": 380000.0,
            "Porosity": 0.33,
            "Transport efficiency": 0.19,
            "Reaction rate constant [mol.m-2.s-1]": 1e-5,
            "Minimum stoichiometry": 0.27,
            "Maximum stoichiometry": 0.85,
            "Maximum concentration [mol.m-3]": 63000.0,
        },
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


@needs_bpx
def test_simulate_runs_a_bpx_set_as_the_model_its_header_names():
    document = json.loads(json.dumps(BPX_SET))
    binding = ModelBinding(kind="bpx", name="set", inline=document)
    result = simulate(_twin(binding), ["Discharge at 1C for 10 minutes"])
    assert result.model == "set (SPMe)"
    assert result.columns["voltage_volt"][-1] < result.columns["voltage_volt"][0]
    assert result.warnings == []
    assert document == BPX_SET  # the document handed in is not changed


@needs_bpx
def test_a_contact_resistance_in_the_user_defined_section_takes_effect():
    document = json.loads(json.dumps(BPX_SET))
    document["Parameterisation"]["User-defined"] = {"Contact resistance [Ohm]": 0.01}
    steps = ["Discharge at 1C for 1 minute"]
    plain = simulate(_twin(ModelBinding(kind="bpx", name="set", inline=BPX_SET)), steps)
    with_it = simulate(_twin(ModelBinding(kind="bpx", name="set", inline=document)), steps)
    drop = plain.columns["voltage_volt"][-1] - with_it.columns["voltage_volt"][-1]
    assert drop == pytest.approx(0.05, abs=1e-3)  # 5 A through 10 mOhm
    assert any("contact resistance of 10.00 mOhm" in warning for warning in with_it.warnings)


@needs_bpx
def test_a_bpx_set_away_from_its_reference_temperature_warns():
    binding = ModelBinding(kind="bpx", name="set", inline=BPX_SET)
    result = simulate(_twin(binding), ["Rest for 1 minute"], ambient_celsius=10.0)
    assert any("states no entropic change" in warning for warning in result.warnings)


@needs_bpx
@pytest.mark.parametrize(
    ("step", "initial_soc"),
    [("Discharge at 1C for 3 hours", 1.0), ("Charge at 1C for 3 hours", 0.5)],
)
def test_a_run_ends_at_the_voltage_limits_of_the_cell(step, initial_soc):
    cell = BPX_SET["Parameterisation"]["Cell"]
    result = simulate(
        _twin(ModelBinding(kind="bpx", name="bpx", inline=BPX_SET)), [step], initial_soc=initial_soc
    )
    assert result.completed is False
    assert any("left the limits of the cell" in warning for warning in result.warnings)
    voltage = result.columns["voltage_volt"]
    assert min(voltage) >= cell["Lower voltage cut-off [V]"] - 1e-3
    assert max(voltage) <= cell["Upper voltage cut-off [V]"] + 1e-3
    assert len({len(values) for values in result.columns.values()}) == 1


@needs_bpx
def test_a_step_that_cannot_start_is_skipped_and_named():
    steps = ["Charge at 1C until 4.2 V", "Discharge at 1C for 5 minutes", "Rest for 1 minute"]
    result = simulate(
        _twin(ModelBinding(kind="bpx", name="bpx", inline=BPX_SET)), steps, initial_soc=1.0
    )
    assert result.completed is True
    assert any("step 1 of 3" in warning for warning in result.warnings)
    assert sorted(set(result.columns["step_id"])) == [2.0, 3.0]


@needs_bpx
def test_a_run_that_starts_outside_the_limits_is_refused():
    with pytest.raises(ValueError, match="outside the limits of the cell from the start"):
        simulate(
            _twin(ModelBinding(kind="bpx", name="bpx", inline=BPX_SET)),
            ["Charge at 2C for 5 minutes"],
            initial_soc=1.0,
        )


def _bpx(steps, **options):
    return simulate(_twin(ModelBinding(kind="bpx", name="bpx", inline=BPX_SET)), steps, **options)


@needs_bpx
def test_a_run_that_ends_at_the_voltage_its_last_step_asks_for_is_completed():
    result = _bpx(["Discharge at 1C until 3.0 V"])
    assert result.completed is True and result.warnings == []
    assert result.model_type == "SPMe"


@needs_bpx
def test_a_run_whose_solver_fails_in_a_later_step_is_not_completed(monkeypatch):
    import pybamm

    original = pybamm.Simulation.solve

    def solve(self, *args, callbacks=None, **options):
        solution = original(self, *args, callbacks=callbacks, **options)
        if callbacks is not None:  # PyBaMM also solves on its own to find the start
            callbacks.on_experiment_error({"cycle number": (2, 2), "error": "no\nsolution"})
        return solution

    # PyBaMM then returns the steps before, whose ending looks like a normal one.
    monkeypatch.setattr(pybamm.Simulation, "solve", solve)
    result = _bpx(["Discharge at 1C for 5 minutes", "Rest for 1 minute"])
    assert result.completed is False
    assert "in step 2 of 2: the solver failed (no solution)" in result.warnings[-1]


@needs_pybamm
def test_a_step_that_reaches_the_time_limit_of_pybamm_is_not_completed():
    steps = ["Discharge at 0.15 A until 3.1 V"]
    result = simulate(_twin(ECM_BINDING), steps, period_s=3600)
    assert result.completed is False
    assert "did not end within 24 hours" in result.warnings[-1]


def test_a_slow_step_of_a_bmgen_program_gets_enough_time():
    def program(rate):
        step = {
            "type": "ElectricCurrent",
            "value": rate,
            "unit": "CRate",
            "termination": [{"type": "Voltage", "value": 3.1, "unit": "Volt"}],
        }
        return {"instructions": [{"sequence": [step]}]}

    slow = steps_from_bmgen(program(0.05), nominal_capacity_ah=4.0)
    assert slow == ["Discharge at 0.2 A for 200 hours or until 3.1 V"]
    fast = steps_from_bmgen(program(0.2), nominal_capacity_ah=4.0)
    assert fast == ["Discharge at 0.8 A until 3.1 V"]


@needs_bpx
def test_skipped_steps_at_the_end_leave_a_run_completed():
    result = _bpx(["Discharge at 1C until 3.2 V", *["Discharge at 1C until 3.2 V"] * 2])
    assert result.completed is True
    assert result.warnings == [
        "Skipped, because their end condition was already met: step 2, 3 of 3."
    ]


@needs_bpx
def test_a_run_without_a_single_step_is_refused():
    with pytest.raises(ValueError, match="none of the steps gave a result"):
        _bpx(["Charge at 1 A until 4.2 V", "Hold at 4.2 V until 0.05 A"])


@needs_bpx
def test_a_held_voltage_that_drifts_does_not_cut_the_run():
    steps = ["Charge at 3C until 4.2 V", "Hold at 4.2 V until 0.1 A", "Rest for 10 minutes"]
    result = _bpx(steps, initial_soc=0.3)
    assert result.completed is True
    assert result.columns["step_id"][-1] == 3.0
    if max(result.columns["voltage_volt"]) > 4.205:
        assert "let a held voltage drift" in result.warnings[-1]


@needs_bpx
def test_a_run_that_meets_a_limit_at_once_keeps_what_there_is():
    result = _bpx(["Charge at 1C for 30 minutes"], initial_soc=0.8)
    assert result.completed is False
    assert len(result.columns["voltage_volt"]) >= 1
    assert "in step 1 of 1" in result.warnings[-1]


@needs_bpx
def test_a_recorded_profile_on_a_full_cell_says_what_to_check():
    profile = {"test_time_second": [0.0, 60.0], "current_ampere": [5.0, 5.0]}
    with pytest.raises(ValueError, match="check initial_soc"):
        simulate(_twin(ModelBinding(kind="bpx", name="bpx", inline=BPX_SET)), profile)


@pytest.mark.parametrize(
    ("step", "wide"),
    [
        ("Hold at 4.2 V until 0.05 A", [True, True, True]),
        ("hold at 4200 mV for 1 hour", [True, True, True]),
        ("Hold at 4.25V until 0.05 A", [False, False, False]),
        ("Hold at 2.4 V for 1 hour", [False, False, False]),
        ("Charge at 1C until 4.2 V", [False, False, True]),
        ("Charge at 1 A for 2 hours or until 4.2 V", [False, False, True]),
        ("Charge at 1C until 4.4 V", [False, False, False]),
        ("Charge at 1C for 1 hour", [False, False, False]),
    ],
)
def test_where_the_solver_is_at_the_voltage_asked_for_it_gets_more_room(step, wide):
    slack = sim_module._slack(["Rest for 1 minute", step], [1.0, 2.0, 2.0, 2.0], 2.5, 4.2)
    assert slack == [1e-3, *(50e-3 if room else 1e-3 for room in wide)]


def test_the_result_ends_at_the_first_sample_outside_the_limits():
    voltage = [4.0, 4.2005, 4.21, 4.1, 2.0]
    assert sim_module._within_limits(voltage, 2.5, 4.2) == 2
    assert sim_module._within_limits(voltage, 2.5, 4.2, [1e-3, 1e-3, 50e-3, 1e-3, 1e-3]) == 4
    assert sim_module._within_limits([4.0, 4.26], 2.5, 4.2, [1e-3, 50e-3]) == 1
    assert sim_module._within_limits(voltage[:2], 2.5, 4.2) == 2


@needs_bpx
def test_a_hold_that_runs_away_ends_the_run():
    steps = ["Charge at 2.6C until 4.2 V", "Hold at 4.2 V until 0.1 A", "Rest for 10 minutes"]
    result = _bpx(steps, initial_soc=0.15)
    assert max(result.columns["voltage_volt"]) <= 4.25
    # PyBaMM 26.5 gives up here, and 26.12 returns a voltage that climbs far beyond the limit.
    if result.columns["step_id"][-1] < 3:
        assert result.completed is False
        assert re.search("left the limits of the cell|solver failed", result.warnings[-1])


@needs_bpx
def test_a_skipped_step_after_the_end_of_the_result_is_not_named():
    steps = ["Discharge at 1C until 2.2 V", "Discharge at 1C until 2.6 V", "Rest for 1 minute"]
    result = _bpx(steps)
    assert result.completed is False
    assert not any("Skipped" in warning for warning in result.warnings)


@needs_pybamm
def test_the_hash_of_the_parameters_ignores_what_describes_them():
    corrected = json.loads(json.dumps(ECM_PS))
    corrected["Header"] |= {"Title": "A better title", "References": ["A reference"]}
    changed = json.loads(json.dumps(ECM_PS))
    changed["Parameterisation"]["Cell"]["Nominal cell capacity [A.h]"] *= 1.01
    first, same, other = (
        simulate(_twin(ModelBinding(kind="custom", name="ecm", inline=d)), ["Rest for 1 minute"])
        for d in (ECM_PS, corrected, changed)
    )
    assert first.parameters_hash == same.parameters_hash != other.parameters_hash


def test_everything_that_can_change_a_result_changes_the_hash():
    hashed = sim_module._parameters_hash
    document = {"Header": {"BPX": "1.1.0", "Model": "DFN"}, "Parameterisation": {}, "State": {}}
    described = {**document, "Validation": {"a": 1}}
    described["Header"] = {**document["Header"], "Title": "t", "Description": "d"}
    assert hashed(described) == hashed(document)
    for change in (
        {"Header": {"BPX": "1.1.0", "Model": "SPM"}},
        {"Header": {"BPX": "0.5.0", "Model": "DFN"}},
        {"State": {"Initial conditions": {"Initial electrolyte concentration [mol.m-3]": 500}}},
        {"Parameterisation": {"Cell": {}}},
        {"A section added later": {}},
    ):
        assert hashed({**document, **change}) != hashed(document), change


@needs_bpx
def test_a_skipped_step_before_the_one_that_ends_the_run_is_named():
    steps = ["Rest for 1 minute", "Discharge at 1C until 4.15 V", "Discharge at 3C for 1 hour"]
    result = _bpx(steps, initial_soc=0.5)
    assert result.completed is False
    assert "step 2 of 3" in result.warnings[0]


def test_equal_content_has_one_text():
    assert sim_module.plain({"a": [1, -0.0, True, None, "x"]}) == {"a": [1.0, 0.0, True, None, "x"]}
    assert str(sim_module.plain(-0.0)) == "0.0"


@needs_pybamm
def test_the_hash_of_the_parameters_depends_on_their_values_only():
    whole = json.loads(json.dumps(ECM_PS))
    cell = whole["Parameterisation"]["Cell"]
    cell["Nominal cell capacity [A.h]"] = 4
    fraction = json.loads(json.dumps(whole))
    fraction["Parameterisation"]["Cell"]["Nominal cell capacity [A.h]"] = 4.0
    first, second = (
        simulate(_twin(ModelBinding(kind="custom", name="ecm", inline=d)), ["Rest for 1 minute"])
        for d in (whole, fraction)
    )
    assert first.parameters_hash == second.parameters_hash


@needs_pybamm
def test_the_stored_profile_is_the_given_one():
    profile = {"test_time_second": [0.0, 60.0], "current_ampere": [-1.0, -2.0]}
    result = simulate(_twin(ECM_BINDING), profile, initial_soc=0.5)
    assert {name: result.profile[name] for name in profile} == profile


def test_a_long_rest_of_a_bmgen_program_keeps_all_digits():
    step = {"type": "Rest", "value": 1234567, "unit": "Second"}
    program = {"instructions": [{"sequence": [step]}]}
    assert steps_from_bmgen(program, nominal_capacity_ah=1.0) == ["Rest for 1234567 seconds"]


@pytest.mark.parametrize(
    ("version", "bpx", "found"),
    [("26.3.0", True, "PyBaMM 26.3.0 is installed"), ("26.12.1", False, "bpx is not installed")],
)
def test_a_bpx_set_says_which_packages_it_needs(monkeypatch, version, bpx, found):
    pybamm = type("PyBaMM", (), {"__version__": version})
    monkeypatch.setattr(sim_module.importlib.util, "find_spec", lambda name: bpx or None)
    with pytest.raises(ImportError, match=f"{found}.*battwin.sim"):
        sim_module._bpx_model(pybamm, {}, 25.0, [])


@needs_pybamm
@pytest.mark.parametrize(("chosen", "off"), [(None, True), ("false", False)])
def test_pybamm_reports_nothing_unless_the_user_wants_it(chosen, off):
    env = {k: v for k, v in os.environ.items() if k != "PYBAMM_DISABLE_TELEMETRY"}
    if chosen:
        env["PYBAMM_DISABLE_TELEMETRY"] = chosen
    code = (
        "from battwin.sim import _require_pybamm as r; import os; r(); "
        "print(os.environ['PYBAMM_DISABLE_TELEMETRY'] != 'false')"
    )
    ran = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert ran.stdout.split() == [str(off)], ran.stderr
