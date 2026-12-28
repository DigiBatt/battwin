"""Run a twin's model bindings in PyBaMM (the ``battwin[sim]`` extra).

:func:`simulate` runs whichever model the twin binds, a BPX parameter set or an
ECM Parameter Set, on a profile from any of three origins: PyBaMM experiment
steps, a measured or recorded current over time, or a cycler program written
with bmgen (:func:`steps_from_bmgen`). The rest of this module is the ECM side.

This is the execution half of the ECM story: :mod:`battwin.ecm` checks that a
binding's payload is a well-formed ECM Parameter Set; this module turns that
payload into a ``pybamm.equivalent_circuit.Thevenin`` model and runs an
experiment against it. ECM-PS 0.2 is styled after BPX (Header/Parameterisation
sections, bracketed-unit parameter names, scalar-or-table values, Kelvin), and
the mapping here follows the parameter names' own ``-> PyBaMM`` annotations in
the packaged schema.

The spec fence is unchanged: the *format* never specifies execution. This
module is an optional convenience of the reference SDK -- ``pip install
"battwin[sim]"`` -- and everything it computes flows back into the envelope
as ordinary spec objects (data links, state snapshots) via
:meth:`TwinEnvelope.next_version`.

Deliberate simplifications, surfaced in :attr:`TheveninBuild.warnings` or as
errors:

* ``Open-circuit voltage [V]`` is the mean of the charge/discharge branches
  when both are present -- PyBaMM's basic Thevenin has a single OCV, so the
  hysteresis branches and decay rate are dropped (kept in the ECM-PS for
  round-trip).
* Expression-string values are not part of ECM-PS and are rejected with a
  clear error; only constants and 1-D/2-D interpolated tables are evaluated.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import math
import os
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from ._sources import file_inside, parse_json, read_limited

if TYPE_CHECKING:
    from .envelope import ModelBinding, TwinEnvelope

__all__ = [
    "SimulationResult",
    "TheveninBuild",
    "build_thevenin",
    "run_experiment",
    "simulate",
    "steps_from_bmgen",
]

logger = logging.getLogger(__name__)

#: Simulation-environment defaults (thermal jig, initial state) used when the
#: ECM-PS carries no thermal keys. These describe the virtual test bench, not
#: the cell; values follow PyBaMM's ECM example set.
_BENCH_DEFAULTS: dict[str, float] = {
    "Cell thermal mass [J/K]": 1000.0,
    "Cell-jig heat transfer coefficient [W/K]": 10.0,
    "Jig thermal mass [J/K]": 500.0,
    "Jig-air heat transfer coefficient [W/K]": 10.0,
    "RCR lookup limit [A]": 100.0,
    "Current function [A]": 0.0,
}

#: ECM-PS Cell thermal keys (BPX dot-units) -> PyBaMM parameter names.
_THERMAL_KEYS: dict[str, str] = {
    "Cell thermal mass [J.K-1]": "Cell thermal mass [J/K]",
    "Cell-jig heat transfer coefficient [W.K-1]": "Cell-jig heat transfer coefficient [W/K]",
    "Jig thermal mass [J.K-1]": "Jig thermal mass [J/K]",
    "Jig-air heat transfer coefficient [W.K-1]": "Jig-air heat transfer coefficient [W/K]",
}


def _telemetry_off() -> None:
    """Keep PyBaMM from reporting its use, unless the user has decided on it. Call before import."""
    os.environ.setdefault("PYBAMM_DISABLE_TELEMETRY", "true")


def _require_pybamm() -> Any:
    _telemetry_off()
    try:
        import pybamm
    except ImportError as exc:
        raise ImportError(
            "simulation requires the optional dependency pybamm; install it with: "
            'pip install "battwin[sim]", or "battwin[ecm]" for equivalent-circuit models only'
        ) from exc
    return pybamm


def _require_bpx(pybamm: Any) -> None:
    release = re.match(r"([0-9]+)\.([0-9]+)", pybamm.__version__)
    if release and tuple(map(int, release.groups())) < (26, 5):
        found = f"PyBaMM {pybamm.__version__} is installed"
    elif importlib.util.find_spec("bpx") is None:
        found = "bpx is not installed"
    else:
        return
    raise ImportError(
        f"running a BPX set needs PyBaMM 26.5 or newer and bpx, but {found}; install them "
        'with: pip install "battwin[sim]"'
    )


@dataclass
class TheveninBuild:
    """A ready-to-run PyBaMM Thevenin model built from an ECM-PS document."""

    model: Any
    parameter_values: Any
    options: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


class _Value:
    """A Circuit parameter value: constant, 1-D table over SoC, or 2-D over (SoC, T[K])."""

    def __init__(self, name: str, raw: Any) -> None:
        self.name = name
        if isinstance(raw, (int, float)):
            self.kind = "const"
            self.const = float(raw)
        elif isinstance(raw, dict) and "z" in raw:
            self.kind = "2d"
            self.soc = [float(v) for v in raw["x"]]
            self.temp_k = [float(v) for v in raw["y"]]
            self.z = [[float(v) for v in row] for row in raw["z"]]
        elif isinstance(raw, dict) and {"x", "y"} <= set(raw):
            self.kind = "1d"
            self.soc = [float(v) for v in raw["x"]]
            self.vals = [float(v) for v in raw["y"]]
        else:
            raise ValueError(
                f"unsupported value for {name!r}: expected a number or an interpolated "
                "table; ECM-PS has no expression strings"
            )

    def curve_at(self, ambient_celsius: float, np: Any) -> tuple[Any, Any, float]:
        """A 1-D (soc_axis, values) view, picking the nearest temperature row for 2-D."""
        if self.kind == "const":
            axis = np.array([0.0, 1.0])
            return axis, np.full(2, self.const), ambient_celsius
        if self.kind == "1d":
            return np.array(self.soc), np.array(self.vals), ambient_celsius
        temps_c = np.array(self.temp_k) - 273.15
        i = int(np.argmin(np.abs(temps_c - ambient_celsius)))
        return np.array(self.soc), np.array(self.z[i]), float(temps_c[i])


def build_thevenin(
    ecm_ps: dict[str, Any],
    *,
    initial_soc: float = 1.0,
    ambient_celsius: float = 25.0,
) -> TheveninBuild:
    """Build a PyBaMM Thevenin model + parameter values from an ECM-PS 0.2 document.

    Constants pass through; 1-D tables become SoC interpolants; 2-D tables
    become (temperature, SoC) interpolants (the document's Kelvin axis is
    converted to the Celsius axis PyBaMM's ECM callbacks use).
    """
    pybamm = _require_pybamm()
    import numpy as np  # a pybamm dependency: guaranteed present once pybamm is

    warnings: list[str] = []

    param = ecm_ps["Parameterisation"]
    cell = param["Cell"]
    circuit = param["Circuit"]
    n_rc = int(cell["Number of RC elements"])

    def value(name: str) -> _Value:
        if name not in circuit:
            raise ValueError(f"Circuit is missing {name!r} (Number of RC elements = {n_rc})")
        return _Value(name, circuit[name])

    def rc_callable(v: _Value, label: str):
        """PyBaMM R/C callback f(T [degC], I [A], SoC); the current argument is unused."""
        if v.kind == "const":
            return v.const
        if v.kind == "1d":
            soc_axis, vals = np.array(v.soc), np.array(v.vals)

            def f1(T_cell, current, soc):
                return pybamm.Interpolant(soc_axis, vals, soc, name=label, extrapolate=True)

            return f1
        soc_axis = np.array(v.soc)
        temp_axis = np.array(v.temp_k) - 273.15
        z = np.array(v.z)

        def f2(T_cell, current, soc):
            return pybamm.Interpolant(
                [temp_axis, soc_axis], z, [T_cell, soc], name=label, extrapolate=True
            )

        return f2

    # OCV: single f(SoC); mean of the hysteresis branches when both exist
    # (lossy -- PyBaMM-basic has one OCV). 2-D branches are read at the
    # temperature nearest ambient.
    if "Open-circuit voltage [V]" in circuit:
        ocv = value("Open-circuit voltage [V]")
        ocv_soc_axis, ocv_curve, _ = ocv.curve_at(ambient_celsius, np)
    else:
        charge = value("Open-circuit voltage on charge [V]")
        discharge = value("Open-circuit voltage on discharge [V]")
        ocv_soc_axis, charge_curve, t_used = charge.curve_at(ambient_celsius, np)
        _, discharge_curve, _ = discharge.curve_at(ambient_celsius, np)
        if len(charge_curve) != len(discharge_curve):
            raise ValueError("OCV charge/discharge branches must share a SoC grid")
        ocv_curve = 0.5 * (charge_curve + discharge_curve)
        warnings.append(
            "OCV hysteresis dropped: PyBaMM basic Thevenin uses a single "
            "Open-circuit voltage [V]; the charge/discharge branches were averaged "
            f"at {t_used:g} degC and the decay rate is unused."
        )

    capacity = float(cell["Nominal cell capacity [A.h]"])
    values: dict[str, Any] = {
        "Nominal cell capacity [A.h]": capacity,
        "Cell capacity [A.h]": capacity,
        "Upper voltage cut-off [V]": float(cell["Upper voltage cut-off [V]"]),
        "Lower voltage cut-off [V]": float(cell["Lower voltage cut-off [V]"]),
        "Open-circuit voltage [V]": (
            lambda soc: pybamm.Interpolant(
                ocv_soc_axis, ocv_curve, soc, name="OCV", extrapolate=True
            )
        ),
        "R0 [Ohm]": rc_callable(value("R0 [Ohm]"), "R0"),
        # PyBaMM's Maximum/Minimum SoC events fire AT the bounds, so an
        # initial SoC of exactly 1.0 (or 0.0) terminates at t=0; clamp to the
        # open interval.
        "Initial SoC": min(max(float(initial_soc), 1e-6), 1.0 - 1e-6),
        "Initial temperature [K]": 273.15 + float(ambient_celsius),
        "Ambient temperature [K]": 273.15 + float(ambient_celsius),
        **_BENCH_DEFAULTS,
    }
    for ecm_key, pybamm_key in _THERMAL_KEYS.items():
        if ecm_key in cell:
            values[pybamm_key] = float(cell[ecm_key])
    for i in range(1, n_rc + 1):
        values[f"R{i} [Ohm]"] = rc_callable(value(f"R{i} [Ohm]"), f"R{i}")
        values[f"C{i} [F]"] = rc_callable(value(f"C{i} [F]"), f"C{i}")
        values[f"Element-{i} initial overpotential [V]"] = 0.0

    if "Entropic change [V.K-1]" in circuit:
        dudt = _Value("Entropic change [V.K-1]", circuit["Entropic change [V.K-1]"])
        if dudt.kind == "const":
            values["Entropic change [V/K]"] = dudt.const
        else:
            # PyBaMM's entropic change is f(OCV [V], T [degC]): re-axis over
            # (OCV, T) using the reference OCV curve. The curve can carry
            # duplicate values (flat regions), and the grid interpolator needs
            # a strictly monotonic axis, so keep one sample per unique OCV.
            ocv_axis, unique_idx = np.unique(ocv_curve, return_index=True)
            if dudt.kind == "1d":
                vals_on_soc = np.interp(ocv_soc_axis, np.array(dudt.soc), np.array(dudt.vals))
                on_ocv_grid = vals_on_soc[unique_idx]

                def entropic_1d(ocv, T_cell):
                    return pybamm.Interpolant(
                        ocv_axis, on_ocv_grid, ocv, name="dUdT", extrapolate=True
                    )

                values["Entropic change [V/K]"] = entropic_1d
            else:
                z = np.array([np.interp(ocv_soc_axis, np.array(dudt.soc), row) for row in dudt.z])
                dudt_by_ocv = z[:, unique_idx].T  # shape (n_unique_ocv, n_T)
                temp_axis = np.array(dudt.temp_k) - 273.15

                def entropic_2d(ocv, T_cell):
                    return pybamm.Interpolant(
                        [ocv_axis, temp_axis],
                        dudt_by_ocv,
                        [ocv, T_cell],
                        name="dUdT",
                        extrapolate=True,
                    )

                values["Entropic change [V/K]"] = entropic_2d
    else:
        values["Entropic change [V/K]"] = 0.0

    options = {"number of rc elements": n_rc}
    model = pybamm.equivalent_circuit.Thevenin(options=options)
    parameter_values = pybamm.ParameterValues(values)
    for warning in warnings:
        logger.warning(warning)
    return TheveninBuild(
        model=model, parameter_values=parameter_values, options=options, warnings=warnings
    )


def run_experiment(
    build: TheveninBuild,
    instructions: list[str],
    *,
    period_s: float = 10.0,
) -> dict[str, list[float]]:
    """Run a PyBaMM experiment against a built Thevenin model.

    ``instructions`` are PyBaMM experiment strings (e.g. ``"Discharge at 1C
    until 2.5 V"``). Returns plain column lists in BDF naming (positive
    current = charging, per the BDF sign convention -- PyBaMM's load-positive
    sign is flipped here) so callers can write a ``.bdf.csv`` and attach it
    to the envelope as a data link.
    """
    pybamm = _require_pybamm()
    experiment = pybamm.Experiment(instructions, period=f"{period_s} seconds")
    simulation = pybamm.Simulation(
        build.model, parameter_values=build.parameter_values, experiment=experiment
    )
    solution = simulation.solve()
    return {
        "test_time_second": [float(v) for v in solution["Time [s]"].entries],
        "voltage_volt": [float(v) for v in solution["Voltage [V]"].entries],
        # BDF sign: positive charges the cell; PyBaMM current is load-positive.
        "current_ampere": [-float(v) for v in solution["Current [A]"].entries],
        "state_of_charge": [float(v) for v in solution["SoC"].entries],
        "surface_temperature_celsius": [
            float(v) for v in solution["Cell temperature [degC]"].entries
        ],
    }


@dataclass(frozen=True)
class SimulationResult:
    """A finished run: BDF-named columns and what is needed to repeat it."""

    columns: dict[str, list[float]]
    model: str
    software: str
    profile: dict[str, Any]
    initial_soc: float
    ambient_celsius: float
    #: Output interval of experiment steps; ``None`` for a current profile.
    period_s: float | None = None
    #: IRI or path of the parameter set, when the model is bound by reference.
    parameters: str | None = None
    warnings: list[str] = field(default_factory=list)
    #: False when the run stopped before the end of its profile.
    completed: bool = True
    #: Mesh points of a physics-based model; ``None`` for an equivalent circuit.
    mesh: dict[str, int] | None = None
    #: SHA-256 of the parameter document in canonical JSON, without its ``Validation`` section
    #: and without title, description and references. Correcting those does not change it. It
    #: is not the checksum of the file.
    parameters_hash: str | None = None
    #: What was solved: ``"DFN"``, ``"SPMe"``, ``"SPM"`` or ``"Thevenin"``. ``model`` adds the
    #: name of the parameter set, which may change while the model stays the same.
    model_type: str | None = None
    #: The twin the run started from.
    twin: TwinEnvelope | None = None
    #: The hash of the parameters that the record of a published set states. The file that ran
    #: may be a converted copy, so this need not follow from it.
    parameters_sha256: str | None = None
    #: SHA-256 of the file that ran; ``None`` when the parameters are inside the twin.
    parameters_file_sha256: str | None = None


def simulate(
    twin: TwinEnvelope,
    profile: Sequence[str] | Mapping[str, Sequence[float]],
    *,
    model: str | None = None,
    initial_soc: float = 1.0,
    ambient_celsius: float = 25.0,
    period_s: float = 10.0,
    base_dir: str | Path = ".",
    allow_hosts: Collection[str] = (),
    var_pts: Mapping[str, int] | None = None,
    profile_source: str | None = None,
) -> SimulationResult:
    """Run a model the twin binds on ``profile``.

    ``profile`` is a list of PyBaMM experiment steps (``"Discharge at 1C until
    2.5 V"``), or columns with ``test_time_second`` and ``current_ampere`` in the
    BDF sign convention (positive charges the cell), as :func:`battwin.read_bdf`
    and :func:`battwin.load_dataset` return them.

    ``model`` names the binding to run and may be left out when the twin has
    one. A BPX set runs as the model its header asks for (DFN, SPMe or SPM), an
    ECM Parameter Set as a Thevenin model. The cell is isothermal at
    ``ambient_celsius`` in a BPX run.

    A run ends where the voltage leaves the limits of the cell in the parameter
    set, whatever the steps ask for, and is then not ``completed``. A step whose
    end condition is already met when its turn comes is skipped, as a cycler
    does, and ``warnings`` says which.

    ``initial_soc``, from 0 to 1, is where the run starts. ``period_s`` is the output interval
    of experiment steps; a current profile is returned at its own times.
    ``profile_source`` is the IRI a recorded profile came from, kept with the
    result. A file that a binding names is read if it lies inside
    ``base_dir``. A web address is fetched if its host is one of ``allow_hosts``, such as
    ``["w3id.org"]`` for a twin made by :func:`battwin.pull`. Redirects are followed, but not
    to an address on a private network.
    """
    pybamm = _require_pybamm()
    if not 0 <= initial_soc <= 1:
        raise ValueError(f"initial_soc is a fraction from 0 to 1, not {initial_soc!r}")
    binding = _binding(twin, model)
    document, file_sha256, stated_sha256 = _payload(binding, Path(base_dir), allow_hosts)
    warnings: list[str] = []
    stopped: str | None = None  # why the run ended before its profile did

    steps: list[str] | None = None
    current: tuple[Any, Any] | None = None
    if isinstance(profile, Mapping):
        current = _current_profile(profile, warnings)
        described: dict[str, Any] = {
            "kind": "current",
            "source": profile_source,
            "test_time_second": [float(v) for v in current[0]],
            "current_ampere": [-float(v) for v in current[1]],
        }
    else:
        steps = list(profile)
        if not steps or not all(isinstance(step, str) for step in steps):
            raise ValueError("a profile is a list of experiment steps or a table of current")
        described = {"kind": "experiment", "source": profile_source, "steps": steps}

    solve_options: dict[str, Any] = {}
    if binding.kind == "bpx":
        pybamm_model, values, label = _bpx_model(pybamm, document, ambient_celsius, warnings)
        solve_options["initial_soc"] = initial_soc
        points = {"x_n": 20, "x_s": 20, "x_p": 20, "r_n": 30, "r_p": 30}
        for radius, phases in zip(("r_n", "r_p"), _phases(document)):
            if phases == "2":  # a mesh for the particles of each material
                points |= {f"{radius}_prim": 30, f"{radius}_sec": 30}
        points |= var_pts or {}
        voltage, temperature, soc = "Voltage [V]", None, None
    else:
        build = build_thevenin(document, initial_soc=initial_soc, ambient_celsius=ambient_celsius)
        pybamm_model, values, label = build.model, build.parameter_values, "Thevenin"
        warnings += build.warnings
        points = None
        voltage, temperature, soc = "Voltage [V]", "Cell temperature [degC]", "SoC"

    settings: dict[str, Any] = {"parameter_values": values}
    if points:
        settings["var_pts"] = points
    if steps is not None:
        settings["experiment"] = pybamm.Experiment(steps, period=f"{period_s} seconds")
        ran = _StepsRun()
        solution = pybamm.Simulation(pybamm_model, **settings).solve(
            callbacks=_callbacks(pybamm, ran), **solve_options
        )
        if not ran.numbers or isinstance(solution, pybamm.EmptySolution):
            reason = (
                f"step {ran.stopped[0]} failed: {ran.stopped[1]}"
                if ran.stopped
                else "their end conditions are already met"
            )
            raise ValueError(f"none of the steps gave a result, {reason}; check initial_soc")
        ended = str(solution.termination)
        if ran.stopped is None and not (
            ended == "final time"
            or ended.endswith("[experiment]")
            or ended == "Event exceeded in initial conditions"
        ):  # pragma: no cover - an end PyBaMM reports in no other way
            ran.stopped = (ran.numbers[-1], ended)
        if ran.stopped:
            stopped = (
                f"The run stopped at {float(solution['Time [s]'].entries[-1]):.0f} s, in step "
                f"{ran.stopped[0]} of {len(steps)}: {ran.stopped[1]}."
            )
    else:
        assert current is not None
        times, load = current
        values["Current function [A]"] = pybamm.Interpolant(
            times, load, pybamm.t, name="profile", extrapolate=False
        )
        # The solver stops at every time of the profile, so no change of current is
        # stepped over, and returns the solution there.
        try:
            solution = pybamm.Simulation(pybamm_model, **settings).solve(
                times, t_interp=times, **solve_options
            )
        except pybamm.SolverError as exc:
            if "initial conditions" not in str(exc):
                raise
            raise ValueError(
                "the voltage or state of charge is at a limit of the cell from the start; "
                "check initial_soc and the first current"
            ) from exc
        reached = float(solution["Time [s]"].entries[-1])
        if reached < times[-1] - 1e-6:
            stopped = (
                f"The run stopped at {reached:.0f} s of {times[-1]:.0f} s: {solution.termination}."
            )

    columns = {
        "test_time_second": [float(v) for v in solution["Time [s]"].entries],
        "voltage_volt": [float(v) for v in solution[voltage].entries],
        # BDF sign: positive charges the cell; PyBaMM current is load-positive.
        "current_ampere": [-float(v) for v in solution["Current [A]"].entries],
    }
    if steps is not None:
        columns["step_id"] = _step_ids(solution, ran.numbers, columns["test_time_second"])
    if soc is not None:
        columns["state_of_charge"] = [float(v) for v in solution[soc].entries]
    if temperature is not None:
        columns["surface_temperature_celsius"] = [float(v) for v in solution[temperature].entries]
    limits = document["Parameterisation"]["Cell"]
    lower = float(limits["Lower voltage cut-off [V]"])
    upper = float(limits["Upper voltage cut-off [V]"])
    numbers = columns.get("step_id", [])
    slack = _slack(steps or [], numbers, lower, upper)
    kept = _within_limits(columns["voltage_volt"], lower, upper, slack)
    if kept < len(columns["voltage_volt"]):
        if kept == 0:
            raise ValueError(
                f"the voltage is outside the limits of the cell from the start "
                f"({columns['voltage_volt'][0]:.3f} V); check initial_soc and the first step"
            )
        where = f", in step {numbers[kept]:.0f} of {len(steps or [])}" if numbers else ""
        stopped = (
            f"The voltage left the limits of the cell ({lower:g} to {upper:g} V) after "
            f"{columns['test_time_second'][kept - 1]:.0f} s{where}, and the result ends there."
        )
        columns = {name: values[:kept] for name, values in columns.items()}
    if steps is not None:
        # Which steps are missing, up to where the result ends.
        if kept < len(numbers):
            end = int(numbers[kept])
        else:
            end = ran.stopped[0] if ran.stopped else len(steps) + 1
        if skipped := [n for n in range(1, end) if n not in ran.numbers]:
            warnings.append(
                f"Skipped, because their end condition was already met: step "
                f"{', '.join(map(str, skipped))} of {len(steps)}."
            )
        targets = {n: _asked_voltage(_HOLD, step) for n, step in enumerate(steps, 1)}
        drift = max(
            (
                abs(value - target)
                for value, n in zip(columns["voltage_volt"], numbers)
                if (target := targets[int(n)]) is not None
            ),
            default=0.0,
        )
        if drift > 5e-3:
            warnings.append(
                f"The solver let a held voltage drift by up to {drift * 1e3:.0f} mV, so the "
                "current of that step is not reliable."
            )
    if stopped:
        warnings.append(stopped)
    for warning in warnings:
        logger.warning(warning)
    return SimulationResult(
        columns=columns,
        model=f"{binding.name} ({label})",
        model_type=label,
        software=f"PyBaMM {pybamm.__version__}",
        profile=described,
        initial_soc=float(initial_soc),
        ambient_celsius=float(ambient_celsius),
        period_s=float(period_s) if steps is not None else None,
        parameters=binding.source,
        warnings=warnings,
        completed=stopped is None,
        mesh=points,
        parameters_hash=_parameters_hash(document),
        parameters_sha256=stated_sha256,
        parameters_file_sha256=file_sha256,
        twin=twin,
    )


def _binding(twin: TwinEnvelope, name: str | None) -> ModelBinding:
    if name is not None:
        for binding in twin.models:
            if binding.name == name:
                return binding
        raise ValueError(f"the twin binds no model named {name!r}: {[m.name for m in twin.models]}")
    if len(twin.models) != 1:
        raise ValueError(
            f"the twin binds {len(twin.models)} models; "
            + ("pass model= with one of " if twin.models else "add one to run it ")
            + str([m.name for m in twin.models])
        )
    return twin.models[0]


def _payload(
    binding: ModelBinding, base_dir: Path, allow_hosts: Collection[str]
) -> tuple[dict[str, Any], str | None, str | None]:
    """The parameters a model binds, the SHA-256 of their file and the one their record states."""
    if binding.kind not in ("bpx", "custom"):
        raise ValueError(f"cannot run a {binding.kind!r} binding, only BPX and ECM parameter sets")
    file_sha256 = stated_sha256 = None
    if binding.inline is not None:
        document = binding.inline
    else:
        source = binding.source or ""
        if source.startswith(("https://", "http://")):
            from .genome import _load_parameter_set

            host = urlsplit(source).hostname or ""
            allowed = [allow_hosts] if isinstance(allow_hosts, str) else allow_hosts
            if host not in {name.lower() for name in allowed}:
                raise ValueError(
                    f"the model {binding.name!r} is on the web at {source}; pass "
                    f"allow_hosts=[{host!r}] to fetch it"
                )

            document, file_sha256, stated_sha256 = _load_parameter_set(source)
        else:
            body = read_limited(file_inside(base_dir, source))
            document = parse_json(body.decode("utf-8"))
            file_sha256 = hashlib.sha256(body).hexdigest()
    if binding.kind == "custom":
        from .ecm import ecm_ps_problems

        problems = ecm_ps_problems(document)
        if problems:
            raise ValueError(f"{binding.name!r} is not an ECM Parameter Set: {problems[0]}")
    return document, file_sha256, stated_sha256


def _bpx_model(
    pybamm: Any, document: dict[str, Any], ambient_celsius: float, warnings: list[str]
) -> tuple[Any, Any, str]:
    """The PyBaMM model and parameter values of a BPX document, isothermal."""
    _require_bpx(pybamm)
    # A copy, because it is completed below and PyBaMM rewrites what it is given.
    document = json.loads(json.dumps(document))
    for section in ("Parameterisation", "State", "Validation"):
        _check_functions(document.get(section, {}), section)
    header = document.get("Header", {}).get("Model", "DFN")
    parameterisation = document.get("Parameterisation", {})
    if "Electrolyte" not in parameterisation:
        raise ValueError(
            f"the BPX set for model {header!r} has no electrolyte; PyBaMM cannot read such a set"
        )
    entropic = "Entropic change coefficient [V.K-1]"
    unstated = []
    for name in ("Negative electrode", "Positive electrode"):
        materials = _materials(parameterisation.get(name))
        if len(materials) > 2:
            raise ValueError(
                f"the {name.lower()} blends {len(materials)} materials; PyBaMM runs at most two"
            )
        if len(materials) == 1 and "Particle" in parameterisation[name]:
            # PyBaMM fails on a blend of one; it is the same as an electrode without a blend.
            electrode = parameterisation[name]
            del electrode["Particle"]
            electrode.update(materials[0])
            materials = [electrode]
        for material in materials:
            if entropic not in material:
                # Optional in BPX, required by PyBaMM. It only matters away from the
                # reference temperature.
                material[entropic] = 0.0
                if name.lower() not in unstated:
                    unstated.append(name.lower())
    kelvin = 273.15 + float(ambient_celsius)
    cell = parameterisation.get("Cell", {})
    if unstated and abs(cell.get("Reference temperature [K]", kelvin) - kelvin) > 0.5:
        warnings.append(
            f"The parameter set states no entropic change for the {' and '.join(unstated)}; "
            f"zero was used at {ambient_celsius:g} degC."
        )
    extra = parameterisation.get("User-defined", {})
    resistance = None
    if isinstance(extra, dict):
        resistance = extra.get("Contact resistance [Ohm]")
        extra.pop("description", None)  # text, which BPX allows and PyBaMM reads as a number
    phases = _phases(document)  # before PyBaMM rewrites the document
    values = pybamm.ParameterValues.create_from_bpx_obj(document)
    updates: dict[str, Any] = {
        "Ambient temperature [K]": kelvin,
        "Initial temperature [K]": kelvin,
    }
    models = {
        "DFN": pybamm.lithium_ion.DFN,
        "SPMe": pybamm.lithium_ion.SPMe,
        "SPM": pybamm.lithium_ion.SPM,
    }
    if header not in models:
        raise ValueError(f"cannot run a BPX set for model {header!r}, only {sorted(models)}")
    # PyBaMM reads the values in the User-defined section, but a contact
    # resistance has no effect until the model is told to include one.
    options: dict[str, Any] = {}
    if "2" in phases:
        options["particle phases"] = phases
    if isinstance(resistance, (int, float)) and resistance > 0:
        options["contact resistance"] = "true"
        warnings.append(
            f"The model includes the contact resistance of {resistance * 1e3:.2f} mOhm from the "
            "User-defined section."
        )
    try:
        values.update(updates, check_already_exists=False)
    except TypeError:  # PyBaMM 26.12 dropped the check and the argument
        values.update(updates)
    return models[header](options=options or None), values, header


#: What a function string of BPX consists of: numbers, ``x``, three functions and operators.
_FUNCTION_TOKEN = re.compile(
    r"[ \t]+|(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?|(?:exp|tanh|cosh|x)(?![A-Za-z0-9_])|[-+*/()]"
)


def _check_functions(block: Any, where: str) -> None:
    """Refuse a function string with anything in it that BPX does not define.

    The parser of ``bpx`` accepts any function name, and the string is then run as Python.
    """
    if isinstance(block, Mapping):
        for name, value in block.items():
            if name == "description" and isinstance(value, str) and "User-defined" in where:
                continue  # the one text field BPX has among the parameters
            _check_functions(value, f"{where} / {name}" if where else str(name))
    elif isinstance(block, (list, tuple)):
        for value in block:
            _check_functions(value, where)
    elif isinstance(block, str):
        position = 0
        while position < len(block):
            token = _FUNCTION_TOKEN.match(block, position)
            if token is None:
                word = re.match(r"\w+|.", block[position:], re.DOTALL)
                raise ValueError(
                    f"{where}: {word.group() if word else block!r} is not allowed in a function; "
                    "BPX defines numbers, x, exp, tanh, cosh and the operators + - * / **"
                )
            position = token.end()


def _materials(electrode: Any) -> list[dict[str, Any]]:
    """The blocks of an electrode that hold its active materials: one for each of a blend."""
    if not isinstance(electrode, dict):
        return []
    blend = electrode.get("Particle")
    return list(blend.values()) if isinstance(blend, dict) else [electrode]


def _phases(document: Mapping[str, Any]) -> tuple[str, str]:
    """How many active materials the negative and the positive electrode have."""
    electrodes = document.get("Parameterisation", {})
    negative, positive = (
        str(max(1, len(_materials(electrodes.get(name)))))
        for name in ("Negative electrode", "Positive electrode")
    )
    return negative, positive


def _current_profile(
    columns: Mapping[str, Sequence[float]], warnings: list[str]
) -> tuple[Any, Any]:
    """Times from zero and the current PyBaMM expects (positive discharges).

    Cyclers and :func:`simulate` itself write a step boundary twice with one
    time. Of rows that share a time, the last is kept.
    """
    import numpy as np  # a pybamm dependency

    for name in ("test_time_second", "current_ampere"):
        if name not in columns:
            raise ValueError(f"a current profile needs the column {name}")
    times = np.asarray(columns["test_time_second"], dtype=float)
    load = -np.asarray(columns["current_ampere"], dtype=float)
    if times.shape != load.shape or times.size < 2:
        raise ValueError("time and current must have the same length, at least two rows")
    if not (np.isfinite(times).all() and np.isfinite(load).all()):
        raise ValueError("the current profile has missing values")
    if (np.diff(times) < 0).any():
        raise ValueError("the times of a current profile must not run backwards")
    last = np.append(np.diff(times) > 0, True)
    if not last.all():
        warnings.append(
            f"{int((~last).sum())} rows of the profile repeat a time and were left out."
        )
        times, load = times[last], load[last]
    if times.size < 2:
        raise ValueError("the times of a current profile must increase")
    return times - times[0], load


def plain(value: Any) -> Any:
    """``value`` with every number as a float and without a minus zero, so that equal
    content has one JSON text."""
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) + 0.0
    return value


class _StepsRun:
    """The experiment steps that ran, and what cut the run short."""

    def __init__(self) -> None:
        #: The numbers of the steps with a result, in order; skipped ones are missing.
        self.numbers: list[int] = []
        #: The step that ended in a way its profile does not ask for, and why.
        self.stopped: tuple[int, str] | None = None


def _callbacks(pybamm: Any, ran: _StepsRun) -> Any:
    """A PyBaMM callback that fills ``ran``. Each step of a profile is a cycle to PyBaMM."""

    class Recorder(pybamm.callbacks.Callback):  # type: ignore[misc]
        def on_cycle_end(self, logs: dict[str, Any]) -> None:
            ran.numbers.append(int(logs["cycle number"][0]))

        def on_experiment_infeasible_event(self, logs: dict[str, Any]) -> None:
            ran.stopped = (int(logs["cycle number"][0]), str(logs["termination"]))

        def on_experiment_infeasible_time(self, logs: dict[str, Any]) -> None:
            hours = float(logs["step duration"]) / 3600
            ran.stopped = (
                int(logs["cycle number"][0]),
                f"the step did not end within {hours:g} hours, the limit for a step that names "
                'no duration; write "for 100 hours or until ..."',
            )

        def on_experiment_error(self, logs: dict[str, Any]) -> None:
            reason = " ".join(str(logs["error"]).split())
            ran.stopped = (int(logs["cycle number"][0]), f"the solver failed ({reason[:200]})")

    return Recorder()


#: What a parameter document says about itself. Everything else can change a result: PyBaMM
#: reads concentrations from ``State``, and the format version decides how the rest is read.
_DESCRIPTIVE = frozenset({"Title", "Description", "References", "BattINFO record"})


def _parameters_hash(document: Mapping[str, Any]) -> str:
    content = {name: part for name, part in document.items() if name != "Validation"}
    header = content.get("Header")
    if isinstance(header, Mapping):
        content["Header"] = {n: value for n, value in header.items() if n not in _DESCRIPTIVE}
    text = json.dumps(plain(content), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_HOLD = re.compile(r"\s*hold at ([0-9.]+) *(mv|v)\b", re.IGNORECASE)
_UNTIL = re.compile(r".*\buntil ([0-9.]+) *(mv|v)\b", re.IGNORECASE)

#: How far a sample may lie outside the limits of the cell [V]: in general, and where the
#: solver is at the voltage a step asks for and that voltage is within the limits. At high
#: rates it holds and finds such a voltage to some ten millivolts only.
_TOLERANCE, _TOLERANCE_AT_TARGET = 1e-3, 50e-3


def _asked_voltage(pattern: re.Pattern[str], step: str) -> float | None:
    found = pattern.match(step)
    if found is None:
        return None
    return float(found[1]) * (1e-3 if found[2].lower() == "mv" else 1.0)


def _slack(
    steps: Sequence[str], numbers: Sequence[float], lower: float, upper: float
) -> list[float]:
    """The tolerance of every sample: wider during a hold and at the end a step asks for."""

    def within(pattern: re.Pattern[str]) -> set[int]:
        asked = {n: _asked_voltage(pattern, step) for n, step in enumerate(steps, 1)}
        return {
            n
            for n, value in asked.items()
            if value is not None and lower - _TOLERANCE <= value <= upper + _TOLERANCE
        }

    held, ending = within(_HOLD), within(_UNTIL)
    slack = []
    for index, number in enumerate(numbers):
        last = index + 1 == len(numbers) or numbers[index + 1] != number
        at_target = number in held or (last and number in ending)
        slack.append(_TOLERANCE_AT_TARGET if at_target else _TOLERANCE)
    return slack


def _within_limits(
    voltage: Sequence[float], lower: float, upper: float, slack: Sequence[float] = ()
) -> int:
    """How many samples come before the voltage leaves the limits."""
    for index, value in enumerate(voltage):
        allowed = slack[index] if slack else _TOLERANCE
        if not lower - allowed <= value <= upper + allowed:
            return index
    return len(voltage)


def _step_ids(solution: Any, numbers: list[int], times: list[float]) -> list[float]:
    """The 1-based number of the experiment step each output time belongs to."""
    index: list[float] = []
    for number, cycle in zip(numbers, solution.cycles):
        index += [float(number)] * len(cycle["Time [s]"].entries)
    if len(index) != len(times):  # pragma: no cover - depends on the solver's bookkeeping
        raise RuntimeError("the step boundaries of the solution do not match its time axis")
    return index


def steps_from_bmgen(program: Mapping[str, Any], *, nominal_capacity_ah: float) -> list[str]:
    """PyBaMM experiment steps for a cycler program in bmgen's JSON format.

    The same program then drives the cycler and the twin. Rates become
    currents through ``nominal_capacity_ah``, as they do on the cycler. bmgen
    counts discharge current as positive. Charge, discharge, rest and
    constant-voltage steps are translated; anything else raises, so that a
    virtual test never silently differs from the physical one.
    """
    steps: list[str] = []
    for block in program.get("instructions", []):
        once = [_bmgen_step(item, nominal_capacity_ah) for item in block.get("sequence", [])]
        steps += once * int(block.get("repeat") or 1)
    if not steps:
        raise ValueError("the program has no steps")
    return steps


def _bmgen_step(item: Mapping[str, Any], capacity: float) -> str:
    def ampere(value: float, unit: str) -> float:
        if unit == "CRate":
            return value * capacity
        if unit == "Ampere":
            return value
        raise ValueError(f"cannot translate a current in {unit!r}")

    kind, value, unit = item.get("type"), item.get("value"), item.get("unit")
    ends = item.get("termination") or []
    if not isinstance(value, (int, float)) or not isinstance(unit, str):
        raise ValueError(f"cannot translate the step {dict(item)}")
    if kind == "Rest" and unit == "Second" and not ends:
        return f"Rest for {value:.15g} seconds"
    if len(ends) == 1 and isinstance(ends[0], Mapping):
        end, limit, end_unit = ends[0].get("type"), ends[0].get("value"), ends[0].get("unit")
        if not isinstance(limit, (int, float)):
            raise ValueError(f"cannot translate the step {dict(item)}")
        if kind == "ElectricCurrent" and (end, end_unit) == ("Voltage", "Volt"):
            load = ampere(value, unit)
            verb = "Discharge" if load > 0 else "Charge"
            # PyBaMM ends a step that names no duration after 24 hours. Steps that may need
            # longer get ten times what the whole capacity takes, so that the voltage ends them.
            hours = capacity / abs(load) if load else 0.0
            lasting = f" for {math.ceil(10 * hours)} hours or" if hours > 12 else ""
            return f"{verb} at {abs(load):g} A{lasting} until {limit:g} V"
        if kind == "Voltage" and unit == "Volt" and end == "ElectricCurrent":
            return f"Hold at {value:g} V until {abs(ampere(limit, str(end_unit))):g} A"
    raise ValueError(f"cannot translate the step {dict(item)}")
