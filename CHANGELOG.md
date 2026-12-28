# Changelog

All notable changes to this project are documented in this file.

The format is based on Keep a Changelog and this project follows Semantic Versioning.

## [Unreleased]

### Added

- `SimulationResult.parameters_sha256` is the hash that a published parameter set states, and `parameters_file_sha256` that of the file that ran. `write_records` writes both to the run settings. Run identifiers do not depend on them.
- BTE 0.2. The content hash is the SHA-256 of the stored document as RFC 8785 writes it. A 0.2 document is refused unless it is in the normal form of SPEC.md section 4: UTC times with `Z`, no null fields, no empty lists. Documents of format 0.1 load, validate and hash as before.
- `next_version(bte_version="0.2")` continues a twin of format 0.1 in 0.2. Without it a twin keeps its format.
- `conformance/hash-vectors.json`: documents with their hashes, and documents that have to be refused.
- `load_schema(version)`, `load_context(version)` and `load_shapes(version)`, and `--bte-version` for `battwin schema` and `battwin context`.
- `vocabulary/`: the terms of format 0.2, with the script that writes them and the JSON-LD context from one list.

### Changed

- `pull` and `envelope_from_battinfo` store the address that a record states as its own, for the cell, its specification, datasets and parameter sets. A cell pulled by its older address gets the same stored address as one pulled by `/id/1001/`. Addresses in existing twins are not changed.
- New twins declare BTE 0.2, which battwin 0.6 and older cannot read. `load_schema()` returns the schema of 0.2.
- Format 0.2 has a JSON-LD context and SHACL shapes of its own, with terms under `https://w3id.org/battinfo/def/1004/`. The battery and its design have different terms, validity windows keep their order, numbers are `xsd:double`, times are `xsd:dateTime`, and `chemistry` and `form_factor` are left out of the graph. Format 0.1 keeps its context. `load_context()` and `load_shapes()` return those of 0.2.
- Format 0.2 has no `state_history`. Earlier states are in the earlier versions of a twin.
- A JSON file in which an object repeats a key is refused.

## [0.6.0] - 2026-12-28

### Added

- `battwin[ecm]` installs PyBaMM 26.3 or newer for equivalent-circuit models. Running a BPX set still needs `battwin[sim]`, and says so when PyBaMM is too old or `bpx` is missing.
- `read_bdf` and `load_dataset` read gzip files, up to 200 MB unpacked.

### Fixed

- `simulate` refuses a BPX function string with a name or character that BPX does not define, before the `bpx` package reads it. `bpx` accepts any function name and runs the string as Python.
- `simulate` says so when a BPX set has no electrolyte, which BPX allows for an SPM and PyBaMM cannot read.
- `simulate` runs BPX sets with a `description` in the User-defined section.
- `simulate` runs BPX sets with a blend of two active materials in an electrode. They failed with a `KeyError`. A blend of three or more is refused.

### Changed

- PyBaMM's telemetry is off when battwin imports PyBaMM, unless `PYBAMM_DISABLE_TELEMETRY` is already set.
- `simulate` fetches a model from the web only if its host is in the new argument `allow_hosts`, for example `simulate(twin, steps, allow_hosts=["w3id.org"])`, and reads a model file only inside `base_dir`.
- Files and records named by a record, and redirects, are not followed from a public address to one on a private network. A registry on your own network still works.
- SHACL validation reports a context given as an address or file name instead of fetching it.
- NaN and infinity are refused anywhere in an envelope or parameter set, as is nesting of more than 200 levels. JSON has no such numbers, and other parsers reject the file. JSON files of more than 200 MB are refused.
- A generated twin `id` ends in 16 random characters. Two twins with the same label made on the same day had the same `id` before. Existing identifiers stay as they are.
- `read_bdf` and `load_dataset` convert more units to those of BDF: milli-, kilo- and mega-units, minutes, hours, kelvin, kPa, MPa and bar. Percentages become fractions. The case of a unit decides between milli and mega. A time, voltage or current in a unit that is not known is refused, and any other column keeps its own name.
- `simulate` writes the number of the experiment step as `step_id`. It was `step_index`, which BDF defines as a counter of the rows within a step. `read_bdf` leaves a `step_index` column in a file under its own name, since files use it for both.
- A document that declares a `bte_version` other than 0.1.x is refused when it is loaded, hashed or continued. Before, it was hashed by the rule of 0.1.
- battwin needs Python 3.11 or newer.

## [0.5.0] - 2026-12-15

### Added

- `battwin.pull` and `battwin pull`: build a twin from the IRI of a cell in a registry of BattINFO records. Links the cell, its specification, its datasets and any BPX parameter sets by IRI. Standard library only.
- `battwin.load_dataset`, `fetch_dataset` and `load_parameters`: fetch the BDF time series or BPX document behind a record IRI, checked against the SHA-256 in the record. Data under embargo, time series inside ZIP archives and files too large to load are refused with the reason.
- `battwin.read_bdf` and `write_bdf`: read BDF files as CSV or Parquet and write them as CSV. Labels such as `Power / W` become their machine-readable BDF names, and columns in milliseconds, millivolts or milliamperes are converted.
- `battwin[data]`: installs `pyarrow`, needed for Parquet.
- `battwin.sim.simulate`: run a twin's BPX or ECM-PS binding on PyBaMM experiment steps or on a recorded current profile. `battwin.sim.steps_from_bmgen` translates a bmgen program (JSON) into experiment steps.
- `battwin.write_records` (`battwin[records]`, Python 3.11 or newer): describe a simulation as a test record and a dataset record about the twin's cell, in a folder of its own with the time series, the twin and the run settings. Nothing is uploaded or submitted.
- `SimulationResult` states whether the run got through its whole profile (`completed`), the type of the model, the `mesh`, a hash of the parameters and the twin it started from. `simulate` accepts profiles that repeat a time at a step boundary.
- A run ends where the voltage leaves the limits of the cell. `warnings` gives the reason when a run stops early, and names skipped experiment steps.
- How-to guide "Exchange data with a battery database".

### Changed

- `battwin[sim]` needs PyBaMM 26.5 or newer and installs `bpx`, which PyBaMM needs to read a BPX document.
- `battwin.fit.read_bdf` is the same function as `battwin.read_bdf`. It returns machine-readable BDF names, leaves out columns that are not numeric, and refuses files without time, voltage and current.
- `envelope_from_battinfo` writes the IRI of a physical cell to `identity.battinfo_iri` and the specification it names to `specification.battinfo_record`. Before, the cell IRI went to `specification.battinfo_record`.

### Fixed

- `envelope_from_battinfo` reads records served inside a JSON-LD `@graph`, the `cell_spec` and `properties` blocks, and quantities given as value and unit. Twins made from such records had no identity or specification facts.
- Requests answered with HTTP 429, 502, 503 or 504 are retried, honouring `Retry-After` up to one minute. Dropped connections and timeouts are retried twice, and an answer that was cut off is an error.

## [0.4.1] - 2026-08-13

### Changed (breaking, draft format)

- ECM-PS draft **0.2** restyles the format after BPX for maximum
  interoperability (decision 2026-08-10): `Header`/`Parameterisation`/`State`/
  `Validation` sections, natural-language parameter names with bracketed
  SI dot-notation units (`"R0 [Ohm]"`, `"Entropic change [V.K-1]"`), values
  as constants or interpolated tables (BPX's `{x, y}` plus a minimal 2-D
  `{x, y, z}` extension for (SoC, temperature) grids), temperatures in
  Kelvin, and a `User-defined` extension section. Conventions (SoC 0–1
  fraction, no executable expression strings) are fixed by the spec rather
  than declared per file; EMMO grounding moves to spec level with an
  optional `Header` `BattINFO record` IRI. Documents are now
  self-contained: the external-CSV table mechanism and
  `battwin.sim.load_table` are gone, and `build_thevenin` loses its
  `table`/`base_dir` arguments. A `Header` field says `"ECM-PS version"`,
  never `"BPX"`, so a file cannot falsely claim BPX conformance. ECM-PS 0.1
  documents are not accepted; no 0.1 documents exist outside this repo.
  `examples/p45b/` regenerated accordingly (single self-contained JSON;
  simulation results unchanged: same 1C trajectory and RMSE vs measurement).

### Added

- `battwin[fit]`: fit a twin's ECM parameters against the measured data it
  links, via PyBOP (>=26.3). `battwin.fit.fit_thevenin` identifies named R/C
  circuit parameters as constants (driving the model with the measured
  current profile, RMS voltage cost, SciPyMinimize), returning a new
  schema-valid ECM-PS document with the fitted values in place and full fit
  provenance (optimiser, initial/fitted values, residuals, conditions,
  source-data URI) recorded under `User-defined.pybop`; `read_bdf` loads a
  linked BDF file's columns. Table values replaced by fitted constants are
  surfaced as warnings, OCV curves are not fittable by design, and the CI
  extras job now proves the combined `[sim,fit]` install resolves. Verified
  end to end against the P45B tutorial chain: fitting R0 to the measured 1C
  discharge (6.6 -> 18.7 mOhm, an aged cell's effective resistance) cut the
  model-vs-measurement error from 77 to 56 mV RMSE.

- `examples/p45b/`: the About:Energy release for the Molicel INR21700-P45B
  (Zenodo 10.5281/zenodo.19052626, CC-BY-4.0; accompanying paper: Dickinson
  et al., SSRN 6861858; attribution in the folder README and in the ECM-PS
  file's `Header.References`) as tutorial material: the ECM converted to the draft ECM-PS format,
  plus the measured 1C/25 °C validation discharge converted to BDF column
  naming. These power the hands-on documentation tutorials (twin from the
  live registry record → attach ECM → 1C PyBaMM discharge → link measured
  data → coulomb-counted SoH → hash-chained versions, with real outputs and
  a measured-vs-simulated comparison, RMSE 77 mV).
- Documentation site at https://digibatt.github.io/battwin/ (Sphinx with MyST
  Markdown and the pydata theme, structured along Diátaxis lines: tutorials,
  how-to guides, reference, explanation; `SPEC.md` and `CHANGELOG.md` are
  rendered into the site from the repository root). Deployed to GitHub Pages
  on every push to `main`; build locally with `pip install -e ".[docs]" &&
  sphinx-build -W -b html docs site`.

- `battwin[sim]`: run a twin's ECM model binding in PyBaMM. `battwin.sim`
  builds a `pybamm.equivalent_circuit.Thevenin` model from an ECM-PS payload
  (`build_thevenin`) and runs experiments against it (`run_experiment`),
  returning BDF-named columns (sign flipped to the BDF positive-= charging
  convention) ready to attach to the envelope as data links and state
  snapshots. Lookups are 2-D over (temperature, SoC) with per-temperature
  grids resampled onto a common axis; OCV hysteresis branches are averaged
  (PyBaMM-basic has a single OCV) with an explicit warning. The spec fence
  is unchanged -- the format never specifies execution; this is a
  convenience of the reference SDK. Verified end to end against the
  About:Energy Molicel INR21700-P45B parameter release: 1C discharge, twin
  version chain spec -> model -> simulated state.

- ECM Parameter Set (ECM-PS) validation: battwin now packages the draft
  ECM-PS JSON Schema (`battwin/schemas/ecm-params.schema.json`, validation
  only -- battwin still never executes models) with a small API:
  `battwin.ecm.ecm_ps_problems()` / `validate_ecm_ps_file()` /
  `load_ecm_schema()`. An ECM-PS document carries equivalent-circuit-model
  parameters (topology, conventions, cell limits, lookup table) for
  attachment to a twin via a model binding; the format is co-developed with
  the EMMO domain-equivalent-circuit-model work and its `$id` is provisional
  until the w3id redirects land. Exercised against the About:Energy Molicel
  INR21700-P45B parameter release (Zenodo 10.5281/zenodo.19052626,
  CC-BY-4.0).

- Twin a cell straight from its BattINFO IRI: `battwin init --from-battinfo
  <IRI>` (and `battwin.envelope_from_battinfo()`) dereferences the registry
  record and seeds `identity` and `specification` from it, with
  `specification.battinfo_record` carrying the IRI. Standard library only --
  no new dependencies; the registry's `"unknown"` placeholders become absent
  fields, and `--label`/`--chemistry` override a sparse record. Verified
  against the live registry (Molicel INR2170-P45B via w3id.org).
- `python -m battwin ...` now runs the CLI, mirroring the `battwin` console
  script (new `battwin.__main__`).

### Changed

- The ruff lint ruleset is now pinned explicitly in `pyproject.toml`
  (`E4/E7/E9/F/I`, the selection this codebase was written against): ruff
  0.16 changed its defaults and an unpinned gate went red without any code
  change.

### Fixed

- JSON Schema `format` is now **asserted**, not merely annotated:
  `validate_dict` / `validate_file` build the Draft 2020-12 validator with a
  format checker, so a malformed `date-time` (`state.as_of`,
  `provenance.created`, `version.timestamp`) or `uri` (`identity.battinfo_iri`)
  is reported by the schema layer — closing a gap where the language-neutral
  contract caught these but the SDK did not. The assertion stays dependency-free:
  `date-time` / `uri` fall back to lightweight RFC 3339 / URI checks when the
  `jsonschema[format]` extra is absent, and defer to its stricter native
  checkers when present. Canonical UTC-`Z` datetime narrowing (SPEC §4) remains
  the model and SHACL layers' responsibility (documented in SPEC §5).
- The pydantic model now enforces the schema's `minLength: 1` on
  `identity.label`, `id`, `models[].name`, and `data[].uri`, so the SDK can no
  longer construct — nor `battwin init --label ""` write — a document its own
  schema would reject.
- SHACL datetime shapes no longer false-pass non-canonical fractional seconds:
  a trailing-zero (`.500Z`) or all-zero (`.000Z`) fraction is now rejected,
  while `.5Z`, `.123456Z`, and a fraction-less `Z` stay valid — consistently
  across the `asOf`, `dateCreated`, and `versionTimestamp` shapes.

## [0.4.0] - 2026-07-20

### Added

- BTE spec revision **0.1.1** (backward compatible): `state.energy_throughput_kwh`
  and `state.equivalent_full_cycles` (SPEC §3.5); a top-level `extensions` object
  for vendor/tool-specific facts (SPEC §3.8) with a single portable key grammar
  (`^(?!(?:bte|schema|battinfo):)[a-z][a-z0-9_-]*:\S+(?![\s\S])`) enforced
  identically by the JSON Schema and the pydantic model, reserved
  `bte:`/`schema:`/`battinfo:` prefixes, no null values, and empty-object
  omission from the canonical form; and the version-declaration rule
  (SPEC §3.1), reported by `validate_dict` when a `0.1.0` document uses
  `0.1.1` fields.
- Canonical datetime form (SPEC §4): all datetimes serialize as RFC 3339 UTC
  with `Z`, offsets normalized, fractional seconds without trailing zeros —
  `load(save(env))` is a content-hash fixed point.
- JSON-LD context terms `bte:energyThroughputKilowattHour`,
  `bte:equivalentFullCycles`, `bte:extensions` (`@json`).
- Optional SHACL validation layer: packaged shapes
  (`battwin/shapes/twin-envelope.shapes.ttl`), `shacl_problems()` /
  `load_shapes()`, `validate_dict(..., shacl=True)`, and
  `battwin validate --shacl` — install with `pip install "battwin[shacl]"`.
- `battwin schema` and `battwin context` print the packaged JSON Schema and
  JSON-LD context, so non-Python consumers can pull the contracts without
  touching the SDK.

### Fixed

- `battwin validate` on a directory or undecodable binary file now exits 2
  with a clean one-line error instead of a traceback.

### Changed

- Envelope and all section models are now frozen (immutable after
  construction), matching the spec's immutability language; `next_version()`
  documents wholesale section replacement (no merging).

## [0.3.0] - 2026-07-08

Renamed from `echoed` to **battwin**. The **Battery Twin Envelope (BTE)**
format name is unchanged, as is its namespace `https://w3id.org/battinfo/twin#`
(BattINFO remains the IRI authority), the `bte:` JSON-LD prefix, the `urn:bte:`
id scheme, and the `.twin.json` suffix — a package name is not a format name
(cf. `batterydf` ≠ BDF). Renaming also unblocks PyPI publication: `echoed` was
squatted by an unrelated project, whereas `battwin` is free.

> Note: the `gleaned` collector package referenced in the older entries below
> is today's **battfeed** (renamed in the same round).

### Changed (breaking)

- Import package, console script, and PyPI distribution are now `battwin`
  (`import echoed` no longer exists). The packaged JSON Schema / JSON-LD context
  resource paths move from `echoed/…` to `battwin/…` accordingly.

### Removed

- Legacy pre-BTE harvester outputs `assets/data/battery_data.{csv,json,parquet}`
  (2024-era artifacts a spec package should not ship).

## [0.2.0] - 2026-07-07 (as echoed)

Complete refocus: echoed is now the **Battery Twin Envelope (BTE)**
specification and reference SDK. The earlier framework skeleton
(`DigitalTwin` orchestration class, harvester wiring, placeholder metamodel /
workflow / visualization modules) has been removed; the source/harvester
protocol design lives on in the `gleaned` collector package.

### Added

- `SPEC.md` — BTE v0.1.0 draft specification.
- Envelope document model (`echoed.envelope`): identity, specification, model
  bindings (BPX/BattMo/PyBaMM/custom), state snapshots, BDF data links,
  provenance, and a content-hash version chain (`next_version()`).
- Packaged JSON Schema (2020-12) and JSON-LD context.
- Two-layer validation (`echoed.validate`): JSON Schema + model rules.
- `echoed` CLI: `init`, `validate`, `show`, `hash`, `diff`.
- Worked example: `examples/cr2032.twin.json`.
- Baseline repository governance files (`CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`,
  `SECURITY.md`).
- CI workflow for linting, type-checking, and tests.

### Changed

- License: BSD-3-Clause → Apache-2.0 (with NOTICE).
- Dependencies reduced to `pydantic` + `jsonschema` (previously declared
  rdflib/EMMOntoPy/owlrl/jinja2/requests were never used and are dropped).

### Removed

- `DigitalTwin`, harvester protocols (moved to `gleaned`), BDF ingestion
  helper (superseded by `batterydf`), and all placeholder subpackages.
