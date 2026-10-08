# Add a physics-based model

This tutorial continues [Fit the model to your cell](fit-model.md). Your P45B twin ends that tutorial at version 7, carrying two equivalent-circuit models and the evidence that neither gets the end of discharge right. In October 2026 About:Energy published a physics-based parameterisation of the same cell: a Doyle-Fuller-Newman (DFN, or P2D) model, distributed as a [BPX](https://bpxstandard.com) file alongside the paper. In this tutorial the twin takes that model as a third binding, by reference this time, runs it in PyBaMM, and judges it against the same measurement as the ECMs. It ends with the comparison figure below.

As before, every output shown is from a real run (2026-10-08, battwin 0.4.1, PyBaMM 26.7.1, AEPyBaMM 0.2.3).

## 1. Install AEPyBaMM

```bash
pip install aepybamm
```

The parameter file is standard BPX 1.1.1 plus two extensions that the paper documents and stores in BPX's `User-defined` section: a contact resistance for the tabs, welds and current collectors outside the modelled electrode stack, and the Landesfeind–Gasteiger electrolyte transport functions, whose joint dependence on concentration and temperature BPX 1.1 cannot express. The standard `Electrolyte` block holds zeros as placeholders. PyBaMM's own BPX import reads only the standard sections, so on this file it gives the electrolyte a conductivity of exactly 0 S/m.

[AEPyBaMM](https://github.com/About-Energy-OpenSource/AEPyBaMM) is About:Energy's open-source (BSD-3-Clause) bridge that turns those extensions into PyBaMM model equations, and it is what the authors used for their own validation runs. It pins PyBaMM to 26.7.x and the `bpx` package to 1.1.1, both inside the range the `battwin[sim]` and `battwin[fit]` extras accept, so it installs next to them. As before, set `PYBAMM_DISABLE_TELEMETRY=true` if you do not want simulation runs reported.

## 2. Get the parameter file

Copy [`molicel-p45b-dfn.bpx.json`](https://github.com/DigiBatt/battwin/blob/main/examples/p45b/molicel-p45b-dfn.bpx.json) from [`examples/p45b/`](https://github.com/DigiBatt/battwin/tree/main/examples/p45b) into your working directory, next to `p45b.v7.twin.json`. It is an unmodified copy of the BPX file in the supplementary material of E. J. F. Dickinson, C. Zor, K. Lukow, K. O'Regan and G. White, *Physics-Based Parameterization of a High-Power Silicon–Graphite Lithium-Ion Battery: Electrochemical Model of the Molicel P45B Cell*, J. Electrochem. Soc. 173, 190507 (2026), [doi:10.1149/1945-7111/aea1c1](https://doi.org/10.1149/1945-7111/aea1c1).

Open it and the structure differs from the ECM in an interesting way. The positive electrode is a single NCA material, but the negative electrode has two particle types side by side, `Graphite` and `Silicon Additive`, each with its own open-circuit potential, diffusivity and kinetics, sharing the electrode's current in parallel. Only the silicon additive carries hysteresis: separate `OCP (lithiation) [V]` and `OCP (delithiation) [V]` curves and an `OCP hysteresis decay constant`. The ECM had to describe this cell's SiOx hysteresis as two cell-level OCV branches, which battwin's runtime then averaged; the DFN puts it on the material that causes it.

Mind the licence. The ECM release in the earlier tutorials is CC-BY-4.0, but the article and its supplementary material are published under **CC BY-NC-ND 4.0**: you may use the file and share it unmodified, for non-commercial purposes, with attribution to the article. You may not distribute an altered version. Cite the article if you use the parameters beyond this tutorial.

## 3. Bind it by reference as version 8

Save as `attach_dfn.py`:

```python
import bpx
from battwin import ModelBinding, ValidityWindow, load, save

doc = bpx.parse_bpx_file("molicel-p45b-dfn.bpx.json")   # raises if not valid BPX
print("BPX", doc.header.bpx, doc.header.model, "|", doc.header.title)

v7 = load("p45b.v7.twin.json")
v8 = v7.next_version(
    models=list(v7.models) + [
        ModelBinding(
            kind="bpx",
            name="p45b-dfn (About:Energy, JES 2026)",
            source="molicel-p45b-dfn.bpx.json",     # by reference, not inline
            solver_hint="pybamm via aepybamm",
            validity=ValidityWindow(
                temperature_celsius=(10.0, 60.0),
                state_of_charge=(0.0, 1.0),
            ),
        )
    ]
)
save(v8, "p45b.v8.twin.json")
print(v8.version.number, v8.version.changed)
print("models:", [(m.kind, m.name) for m in v8.models])
```

```console
$ python attach_dfn.py
BPX 1.1.1 DFN | Parameterisation of Molicel P45B 4.5 Ah NCA|graphite-SiOx cylindrical cell.
8 ['models']
models: [('custom', 'p45b-2rc-ecm (About:Energy base set)'), ('custom', 'p45b-2rc-ecm (R0 fitted to bench 1C discharge)'), ('bpx', 'p45b-dfn (About:Energy, JES 2026)')]
```

This binding differs from the two before it in two ways.

The `kind` is `bpx`, for the first time in these tutorials. The ECM bindings had to say `custom` because BPX has no ECM model type; this file is BPX proper, and the `bpx` package confirmed that before anything was written.

The parameters travel by `source`, not `inline`. The ECM documents were embedded because they had no stable home outside this repository. The DFN file has one: it is published with a DOI'd article, and the envelope's job is to compose established formats by reference rather than copy them in. Compare the file sizes: version 8 is 361 bytes larger than version 7, where inlining would have added 313 kB. Here is the whole binding as saved:

```json
{
  "kind": "bpx",
  "name": "p45b-dfn (About:Energy, JES 2026)",
  "source": "molicel-p45b-dfn.bpx.json",
  "solver_hint": "pybamm via aepybamm",
  "validity": { "temperature_celsius": [10.0, 60.0], "state_of_charge": [0.0, 1.0] }
}
```

The validity window is the temperature range of the paper's validation suite (10, 25, 40 and 60 °C). `solver_hint` records what this twin's owner ran the model with; it is explicitly non-binding.

```{admonition} What the hash chain covers
:class: note

A binding by `source` puts the *reference* under the content hash, not the referenced bytes. Swap the BPX file for another and version 8's hash does not change. That is the right trade for a published, citable file, and the wrong one for parameters you produced yourself and cannot point to elsewhere: those belong `inline`, as the fitted ECM in version 7 is.
```

```console
$ battwin validate --shacl p45b.v8.twin.json
ok       p45b.v8.twin.json

$ battwin diff p45b.v7.twin.json p45b.v8.twin.json
versions: 7 -> 8
changed sections: models
version chain: intact (b.previous == hash(a))
```

## 4. Simulate the 1C discharge as version 9

Save as `simulate_dfn.py`:

```python
import csv

import pybamm
from aepybamm import get_params

from battwin import DataLink, load, save

v8 = load("p45b.v8.twin.json")
dfn = next(m for m in v8.models if m.kind == "bpx")

parameter_values, model = get_params(
    dfn.source,
    model_type="DFN",
    blended_electrode=(True, False),       # graphite + SiOx negative, single-material positive
    hysteresis_model="one-state",          # OCP hysteresis on the Si additive only
    SOC_init=0.995,
    hysteresis_preceding_state="charge",   # the cell has just been charged
)
experiment = pybamm.Experiment(
    ["Discharge at 1C until 2.5 V"], temperature=298.15, period="10 seconds"
)
solution = pybamm.Simulation(
    model, parameter_values=parameter_values, experiment=experiment
).solve()

t = solution["Time [s]"].entries
v = solution["Voltage [V]"].entries
i = -solution["Current [A]"].entries       # BDF sign: positive = charging
with open("p45b-sim-dfn-1c-25degC.bdf.csv", "w", newline="", encoding="utf-8") as f:
    writer = csv.writer(f)
    writer.writerow(["test_time_second", "current_ampere", "voltage_volt"])
    writer.writerows(zip(t, i, v))

v9 = v8.next_version(
    data=list(v8.data) + [
        DataLink(
            kind="other",
            uri="p45b-sim-dfn-1c-25degC.bdf.csv",
            role="simulation",
            description="PyBaMM DFN via AEPyBaMM, 1C CC discharge to 2.5 V at 25 degC, "
            "isothermal (About:Energy BPX parameter set, one-state Si hysteresis)",
        )
    ]
)
save(v9, "p45b.v9.twin.json")

q = solution["Discharge capacity [A.h]"].entries[-1]
print(f"simulated {t[-1]:.0f} s of 1C discharge ({len(t)} samples)")
print(f"voltage: {v[0]:.3f} V -> {v[-1]:.3f} V, {q:.2f} Ah delivered")
print(v9.version.number, v9.version.changed)
```

```console
$ python simulate_dfn.py
...\pybamm\models\full_battery_models\lithium_ion\base_lithium_ion_model.py:300: UserWarning: The definition of the hysteresis decay rate parameter has changed in PyBaMM v25.10. Please see the CHANGELOG for more details.
simulated 3529 s of 1C discharge (354 samples)
voltage: 4.141 V -> 2.500 V, 4.41 Ah delivered
9 ['data']
```

The `get_params` options are the ones About:Energy use in the P45B example of the AEPyBaMM repository: a DFN, a blended negative electrode, one-state hysteresis, and a start at 99.5% SoC coming off a charge. Leaving out a thermal option keeps the model isothermal, as in the paper's validation runs. The PyBaMM warning is informational: PyBaMM 25.10 redefined the hysteresis decay rate, and the BPX 1.x convention this file follows matches the new definition.

The last line of output is where the physics shows. The DFN stopped because the voltage reached the 2.5 V cut-off, after 59 minutes and 4.41 Ah. Nothing in the model counts down a nominal capacity: the end of discharge emerges from how far each electrode material can be lithiated and delithiated. Both ECM runs, by contrast, ended at their SoC floor, at 60 minutes and above the cut-off voltage.

Version 9 appends the trajectory to `data` with role `simulation`, carrying the existing links forward as in [Link measured data](link-data.md). It leaves `state` alone on purpose: the twin's current state estimate came from the measurement in version 6, and a simulation of a fresh cell has no business replacing it.

## 5. Ask the twin which model fits best

The twin now links a measurement and two simulations of the same protocol, so the comparison can iterate over its own data links. Save as `compare_models.py`:

```python
import csv
from bisect import bisect_left

from battwin import load


def read(path):
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    return ([float(r["test_time_second"]) for r in rows],
            [float(r["voltage_volt"]) for r in rows])


def interp(x, xs, ys):
    k = bisect_left(xs, x)
    if k == 0 or k >= len(xs):
        return ys[0] if k == 0 else ys[-1]
    f = (x - xs[k - 1]) / (xs[k] - xs[k - 1])
    return ys[k - 1] + f * (ys[k] - ys[k - 1])


v9 = load("p45b.v9.twin.json")
measured = next(d for d in v9.data if d.role == "characterization")
mt, mv = read(measured.uri)
print(f"measured: reaches {mv[-1]:.2f} V at {mt[-1]:.0f} s")

for link in v9.data:
    if link.role != "simulation":
        continue
    st, sv = read(link.uri)
    errors = [interp(t, st, sv) - v for t, v in zip(mt, mv)]
    rmse = (sum(e * e for e in errors) / len(errors)) ** 0.5
    model = link.description.split(",")[0]
    print(f"{model}: ends {sv[-1]:.2f} V at {st[-1]:.0f} s, RMSE {rmse*1000:.1f} mV")
```

```console
$ python compare_models.py
measured: reaches 2.50 V at 3434 s
PyBaMM Thevenin 2-RC: ends 2.62 V at 3600 s, RMSE 76.9 mV
PyBaMM DFN via AEPyBaMM: ends 2.50 V at 3529 s, RMSE 36.7 mV
```

With the fitted ECM from the previous tutorial added for completeness (its 1C trajectory is not one of the twin's data links):

| Model | Binding | RMSE vs measured | End of discharge |
|---|---|---|---|
| ECM, About:Energy base set | `custom`, inline | 76.9 mV | SoC floor at 60 min, 2.62 V |
| ECM, R0 fitted to this cell | `custom`, inline | 55.6 mV | SoC floor at 60 min |
| DFN, About:Energy JES 2026 | `bpx`, by reference | 36.7 mV | 2.5 V cut-off at 59 min |
| Measured | | | 2.5 V cut-off at 57 min |

```{figure} p45b-dfn-comparison.png
:alt: Line chart of terminal voltage against time for the 1C discharge at 25 degrees Celsius, with four curves: measured, the ECM vendor set, the ECM with fitted R0, and the DFN. For the first 45 minutes all four lie within a few tens of millivolts of each other. In the final twelve minutes the measured curve drops to the 2.5 volt cut-off at 57 minutes, the DFN follows it closely and reaches 2.5 volts at 59 minutes, and both ECMs stay higher until they stop at their state-of-charge floor at 60 minutes, above the cut-off.
:width: 100%

Measured vs all three of the twin's models for the same 1C discharge. The DFN halves the vendor ECM's error, and most of the gain is in the final 12 minutes.
```

Without being fitted to this measurement, the DFN halves the vendor ECM's error and beats the R0-fitted ECM by 19 mV. Splitting the error at 45 minutes shows where. Before that point the three models score 35, 25 and 21 mV RMSE (vendor ECM, fitted ECM, DFN), so the DFN is only modestly better through the bulk of the discharge. After it they score 152, 110 and 68 mV. The gain is at the end-of-discharge knee, the part the previous tutorial showed no resistance fit could reach: the DFN bends down with the measured cell instead of coasting to a SoC floor. Two features of the physics account for it. Capacity comes from the electrode balance (4.41 Ah against the 4.29 Ah the cell delivered, rather than the nominal 4.5), so the knee arrives about 1.5 minutes late instead of 3. And the silicon additive's hysteresis follows the current through the silicon itself, so the averaged-OCV offset that inflated the ECM error has no counterpart here.

For calibration of the 36.7 mV: Dickinson et al. report constant-current discharge errors below 45 mV RMSE at 25 °C and above for every rate except 10C, so this run sits where the paper says it should. Three quarters of the remaining squared error falls in the last 12 minutes, where the simulated cell still has 0.12 Ah more to give than the measured one; before that, the DFN reads about 18 mV high on average.

Physics has a price too. On the machine used for this run, building and solving the DFN took about 3 s against 0.2 to 0.3 s for the Thevenin model, and it needs a dedicated bridge package. That is why the twin keeps all three bindings rather than picking a winner: the ECMs for fast, embedded estimation, the DFN for questions only an electrochemical model can answer. The paper highlights one of those, the negative electrode potential during fast charging, which decides how close a charge protocol can run to lithium plating.

## 6. Where you are now

```console
$ battwin diff p45b.v8.twin.json p45b.v9.twin.json
versions: 8 -> 9
changed sections: data
version chain: intact (b.previous == hash(a))

$ battwin show p45b.v9.twin.json
Molicel INR2170-P45B (id: urn:bte:molicel-inr2170-p45b:2026-10-08)
  BTE 0.1.1 | version 9 <- sha256:c5badb5fa9b...
  battinfo record: https://w3id.org/battinfo/spec/ycek-4qa3-d4v3-rm6r
  models: p45b-2rc-ecm (About:Energy base set) [custom], p45b-2rc-ecm (R0 fitted to bench 1C discharge) [custom], p45b-dfn (About:Energy, JES 2026) [bpx]
  state (2026-10-08): SoC 0%, SoH 95%
  data links: 3
```

Nine hash-chained documents now describe one cell with two model families. The ECMs travel inside the envelope because only this repository can vouch for them; the DFN travels as a reference to a published, citable BPX file. Each binding declares where it is valid, and each simulation sits next to the measurement it was judged against, so anyone holding version 9 can rerun the comparison and get the same three numbers.

To go further: the paper itself for the teardown, parameter derivation and the full validation matrix ([doi:10.1149/1945-7111/aea1c1](https://doi.org/10.1149/1945-7111/aea1c1)), the [AEPyBaMM repository](https://github.com/About-Energy-OpenSource/AEPyBaMM) for its dynamic eVTOL and WLTP examples, and [anatomy of an envelope](../explanation/envelope.md) on `source` versus `inline` bindings.
