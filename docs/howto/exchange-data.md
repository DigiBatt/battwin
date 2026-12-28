# Exchange data with a battery database

A twin can be built from the records of a linked battery database such as the [Battery Genome](https://www.battery-genome.org), run on profiles from several sources, and its results written as records of their own. This page goes through the steps. Every `<uid>` stands for the identifier of a record.

Reading works with a plain `pip install battwin` and needs no account, except that time series stored as Parquet need `pip install "battwin[data]"`. Simulating needs `battwin[sim]`, and writing records needs `battwin[records]`. battwin never submits anything and never asks for a key.

## Pull a twin

```python
from battwin import pull, save

twin = pull(
    "https://w3id.org/battinfo/cell/<uid>",
    parameters="https://w3id.org/battinfo/dataset/<uid>",
)
save(twin, "cell.twin.json")
```

The same from the command line:

```bash
battwin pull https://w3id.org/battinfo/cell/<uid> \
    --parameters https://w3id.org/battinfo/dataset/<uid> -o cell.twin.json
```

The twin refers to the records and copies none of them:

- `identity.battinfo_iri` is the physical cell, `specification.battinfo_record` its product specification;
- `data` links each dataset measured on the cell, with `role` telling `measurement` from `simulation` and `kind` saying whether it holds a BDF time series;
- `models` binds each BPX parameter set named with `parameters`.

A cell record lists the datasets that were known when it was published. Link a newer one by passing its IRI, as `datasets=["https://..."]` or `--dataset`. `datasets=False` links none.

You can also pull from a specification. Such a twin describes a product and not one cell, so its results cannot be written back.

## Load what the twin links

```python
from battwin import load_dataset, load_parameters

measured = load_dataset(twin.data[0].uri)        # {"test_time_second": [...], "voltage_volt": [...], ...}
bpx = load_parameters(twin.models[0].source)     # the BPX document
```

`load_dataset` reads CSV and Parquet, and keeps the numeric columns under their [BDF](https://github.com/battery-data-alliance/battery-data-format) names. Most registries store time series as Parquet. Files are checked against the SHA-256 in their record when it states one. A busy registry and a dropped connection are tried again a few times before the call gives up.

`fetch_dataset(iri, folder)` downloads the file and saves it without reading it. Use it for long series, since `load_dataset` stops at 200 MB or 50 million values, and open the saved file with a tool that reads only the columns you need.

Not every dataset can be loaded, and the error says why:

| Message | Meaning |
|---|---|
| the file is not public yet | The data is under embargo. When the host gives the date it opens, the message repeats it. |
| is inside a ZIP archive | The time series is packed together with other files. Download the archive from the link in the message. |
| the dataset has no BDF time series | The record lists no time series, for example because it holds impedance data only. |
| not a BDF time series | The file lacks a numeric column for time, voltage or current. |
| does not match the SHA-256 in its record | The file differs from the one that was registered. Do not use it, and tell the publisher. |

battwin sends no access tokens. If you were given one for data under embargo, pass your own `download` function, which takes a URL and returns the bytes.

## Run it

`battwin.sim.simulate` runs the model a twin binds, a BPX parameter set or an [ECM Parameter Set](../reference/ecm-ps.md). The profile can come from three places:

```python
import json
from battwin.sim import simulate, steps_from_bmgen

# A virtual test, as PyBaMM experiment steps.
result = simulate(twin, ["Discharge at 1C until 2.5 V", "Rest for 30 minutes"])

# The program a cycler ran, written with BMGen and exported as JSON.
program = json.load(open("rate-test.json"))
steps = steps_from_bmgen(program, nominal_capacity_ah=5.0)
result = simulate(twin, steps, initial_soc=0.3)

# A recorded current, in the BDF sign convention (positive charges the cell).
result = simulate(twin, measured, initial_soc=0.5, profile_source="https://w3id.org/battinfo/dataset/<uid>")
```

The model of a twin made by `pull` is a web address. Name the host to let `simulate` fetch it:

```python
result = simulate(twin, steps, allow_hosts=["w3id.org"])
```

A twin may come from someone else, so `simulate` contacts no host that you did not name, and reads files only inside `base_dir`, the current folder unless you set it. A record or a redirect on the public web is never followed to an address on your own network.

`result.columns` has BDF names and signs, so it compares directly with a measured dataset. `step_id` is the number of the experiment step. An equivalent-circuit run also has `state_of_charge`, a fraction from 0 to 1, which BDF does not define. `bdf.read` leaves such a column out unless it is called with `include_unknown=True`. `result.warnings` says when a run stopped early, when steps were skipped and when something in the parameter set was read in a particular way. Check it before you use the numbers.

`result.completed` is false when the run did not get through its profile. The reason is the last of the warnings. These are the usual ones:

- The voltage left the limits of the cell in the parameter set. The result ends there, whatever the steps ask for. Where a step holds or ends at a limit, the solver gets 50 mV of room. A warning says when a held voltage drifts by more than 5 mV.
- A step took longer than 24 hours without naming a duration, which is where PyBaMM stops. Write `"Discharge at 0.1 A for 100 hours or until 2.5 V"`. `steps_from_bmgen` does this for slow steps.
- The solver failed. When that happens in the first step or with a recorded current, there is no result and the call raises an error.

A step whose end condition is already met is skipped, as on a cycler. Such a run is completed, `warnings` names the steps, and `step_id` keeps the numbers of the steps that ran.

A recorded current is followed until the simulated voltage reaches a limit. A measured charge with a constant-voltage phase at the limit therefore often ends there, because the model is a few millivolts off. A recording that begins with a rest on a full cell needs `initial_soc=0.9999`, so that the cell does not start at its limit.

Function strings in a BPX file become Python code when it is read. battwin allows only numbers, `x`, `exp`, `tanh`, `cosh` and arithmetic in them. That is a check and not a sandbox, so run parameter sets only from sources you trust.

A BPX set runs isothermally at `ambient_celsius`. A step that `steps_from_bmgen` cannot translate raises an error, so a virtual test never quietly differs from the physical one.

## Write the result as records

```python
from battwin import write_records

written = write_records(
    twin,
    result,
    folder="virtual-tests",
    name="Virtual rate test, cell 1",
    kind="rate_capability",
    license="cc-by-4.0",
)
print(written.folder, written.dataset_iri)
save(written.twin, "cell.v2.twin.json")
```

This writes a test record and a dataset record about the same cell as the measurements. Both say `source_type: simulation`. The dataset has three files:

| File | Content |
|---|---|
| `*.bdf.csv` | the simulated time series |
| `*.twin.json` | the twin as it was when it ran |
| `*.run.json` | model, parameters, software, mesh, starting state of charge, temperature and profile |

Together they are enough to repeat the run from the records alone, if the twin binds its model by IRI or holds it inline. A model read from a local file is named in the run settings but not stored.

The stored twin is complete. Everything in it is published under the licence you give, including links to local files and a parameter set held inline. `written.twin` is the next version of the twin, with the new dataset linked.

Nothing leaves your machine. Each run gets a folder of its own, and the files in it are named after their content. You can move the folder or hand it to a colleague, since its records name the files relative to the folder.

The identifiers are made from what defines the run, which includes the `name` and `kind` you give. Change the profile, the parameters or the starting state of charge, and the run gets new records. Write the same run again, and the records keep their identifiers, so a registry stores the result as a new version beside the earlier one.

A result with missing values is refused. A run that stopped before the end of its profile is recorded as `aborted`.

## Submit the records

battwin does not submit. Sending records to a registry takes a publisher key, and files need write access to its storage, so this is a separate step for the person who holds them. It uses [BattINFO](https://github.com/BIG-MAP/BattINFO) (`pip install "battinfo[storage]"`) on the folder of one run:

```python
import battinfo

battinfo.workspace(written.folder).upload()
battinfo.workspace(written.folder).submit(submit_all=True)
```

The folder is opened a second time on purpose: after an upload, BattINFO 0.8 submits only the records that the upload changed. By default a submission waits for review. Look at the records in `written.folder` before you send them.

```{warning}
Files are public as soon as they are uploaded, also when the record still waits for review. Treat a waiting record as readable by others unless your registry says otherwise, and do not use either for confidential data.
```
