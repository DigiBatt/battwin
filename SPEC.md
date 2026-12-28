# Battery Twin Envelope (BTE) Specification

**Version:** 0.2 (draft)
**Status:** Draft for community review
**Editor:** Simon Clark
**License:** Apache-2.0 (specification text and reference implementation)

## 1. Motivation

Battery digital twins are being built by labs, OEMs, service platforms, and
regulators — but there is no shared answer to the question *"what is a battery
digital twin, as a data artifact?"* Parameter sets have BPX, time-series data
has BDF, semantic records have BattINFO, and regulatory data has the EU
Battery Passport, yet the **composition** — one exchangeable object that says
*this battery, this specification, these models, this state, this data* — is
reinvented privately by every platform.

The Battery Twin Envelope (BTE) is that composition layer: a small, versioned
document format for **expressing and encapsulating** a battery digital twin so
it can be exchanged between tools, registries, and platforms.

BTE deliberately specifies **documents, not engines**. How a twin is hosted,
simulated, or synchronized is an implementation concern (commercial or
otherwise); how it is *expressed* is a community concern.

## 2. Relationship to existing standards

A BTE envelope composes by **reference**, not duplication:

| Concern | Referenced standard | Envelope section |
|---|---|---|
| Semantic identity and cell records | [BattINFO](https://github.com/BIG-MAP/BattINFO) IRIs / records | `identity`, `specification` |
| Physics/empirical parameter sets | [BPX](https://github.com/FaradayInstitution/BPX), BattMo parameter sets | `models` |
| Time-series measurement data | [BDF](https://github.com/battery-data-alliance/battery-data-format) datasets, live feeds | `data` |
| Regulatory identity | EU Digital Product Passport identifiers | `identity.passport_id` |
| Ontology grounding | EMMO domain-battery, via the JSON-LD context | all sections |

Implementations MAY resolve these references with the corresponding
toolchains (battinfo, batterydf, bpx, …); the envelope itself requires none of
them.

## 3. Document model

An envelope is a JSON object (media type suggestion:
`application/battery-twin+json`; conventional filename suffix `.twin.json`).
JSON-LD rendering is defined in §6.

### 3.1 Top level

| Field | Type | Req. | Meaning |
|---|---|---|---|
| `bte_version` | string | MUST | The format of this document, `0.2`. Appendix A covers `0.1.x`. |
| `id` | string | MUST | Stable identifier of the *twin* (URN or IRI). Identical across versions of the same twin. |
| `identity` | object | MUST | What the twin mirrors (§3.2). |
| `specification` | object | MAY | Design-level description (§3.3). |
| `models` | array | MAY | Model/parameter-set bindings (§3.4). |
| `state` | object | MAY | Latest estimated state (§3.5). |
| `data` | array | MAY | Links to datasets and feeds (§3.6). |
| `provenance` | object | MUST | Creation metadata (§3.7). |
| `extensions` | object | MAY | Namespaced vendor/tool-specific facts (§3.8). |
| `version` | object | MUST | Version-chain record (§4). |

Unknown top-level fields are invalid. Vendor- or tool-specific facts belong in `extensions` (§3.8). A reader MUST refuse a document whose `bte_version` it does not know, because it cannot know how that document is hashed. Any change to the fields or rules of this specification gets a new version.

### 3.2 `identity`

`label` (MUST); `manufacturer`, `model`, `serial_number`, `battinfo_iri`
(IRI of a BattINFO cell/cell-instance record), `passport_id` (all MAY).

`identity` says which battery is meant, and the top-level `id` which twin. Two twins describe the same battery when their `battinfo_iri` names the same record. If one of them has none, their `passport_id` decides, and after that `manufacturer` together with `serial_number`. `label` identifies nothing. One battery may have several twins, for example from two platforms, so an issuer MUST choose an `id` that no other twin has.

### 3.3 `specification`

Prefer referencing a BattINFO record via `battinfo_record` (IRI or relative
path) over duplicating fields. Convenience fields for standalone use:
`chemistry`, `form_factor`, `nominal_capacity_ah`, `nominal_voltage_volt`.
Numeric field names carry unit suffixes following the BDF naming convention
(`{quantity}_{unit}`, snake_case).

### 3.4 `models[]`

Each binding: `kind` (`bpx` | `battmo` | `pybamm` | `custom`, MUST), `name`
(MUST), and **exactly one** of `source` (path/IRI) or `inline` (embedded
document, e.g. a BPX JSON object). Optional `solver_hint` (non-binding) and
`validity` (operating window: `temperature_celsius: [low, high]`,
`state_of_charge: [low, high]`).

Envelopes describe *which* models apply and *when they are valid* — never how
to execute them.

### 3.5 `state`

A snapshot: `as_of` (ISO 8601, MUST); `state_of_charge` (0–1),
`state_of_health` (0–1.5), `cycle_count`, `internal_resistance_ohm`,
`energy_throughput_kwh` (lifetime cumulative energy throughput, kWh, ≥ 0),
`equivalent_full_cycles` (lifetime equivalent full cycles, ≥ 0, may be
fractional), `method` (estimation method), `source_data` (URI of the dataset
the estimate derives from) — all MAY.

A document carries only the latest state. Earlier states are in the earlier versions of the twin, so an issuer SHOULD keep every version it has issued.

### 3.6 `data[]`

Each link: `kind` (`bdf` | `feed` | `other`, MUST), `uri` (MUST), `role`
(e.g. `cycling`, `field`, `characterization`), `description`. `bdf` links
SHOULD point at conforming BDF datasets (e.g. `*.bdf.csv`).

### 3.7 `provenance`

`created` (ISO 8601, MUST); `created_by`, `tool`, `funding` (MAY).

### 3.8 `extensions`

A JSON object carrying vendor- or tool-specific facts that are not (yet)
canonical, without forking the schema. Every key MUST match, in its
entirety, the pattern

```
^(?!(?:bte|schema|battinfo):)[a-z][a-z0-9_-]*:\S+(?![\s\S])
```

i.e. `<prefix>:<name>` where the prefix matches `[a-z][a-z0-9_-]*` and the
name is one or more non-whitespace characters (no spaces, tabs, carriage
returns, or newlines anywhere in the key). Keys are case-sensitive. The
prefixes `bte:`, `schema:`, and `battinfo:` — and any other prefix bound in
the published JSON-LD context (§6) — are RESERVED and MUST NOT be used for
extensions. Non-ASCII characters are permitted in the name but discouraged.
Example: `"lab:fixture_id": "bench-07"`.

Values are arbitrary JSON, but extension values MUST NOT be JSON null
(absence is expressed by omitting the key).

Extensions participate in canonical serialization and content hashing (§4)
exactly like every other field — there is no special-casing. Consumers MUST
ignore extension entries they do not understand.

## 4. Versioning and immutability

Envelope documents are **immutable**. Updating a twin means issuing a new
document with:

1. the same `id`;
2. `version.number` incremented by 1;
3. `version.previous` set to the **content hash** of the prior document;
4. `version.changed` listing the updated top-level sections;
5. a new `version.timestamp`.

### 4.1 Normal form

A document MUST be stored and exchanged in one normal form, so that the content hash follows from the file alone:

- Every time (`state.as_of`, `provenance.created`, `version.timestamp`) is RFC 3339 in UTC with a `Z` suffix. Fractional seconds have at most six digits, no trailing zeros, and are left out when zero. `12:00:00Z`, `12:00:00.5Z` and `12:00:00.123456Z` are in normal form.
- A field without a value is left out. No field defined here is null, and `models`, `data`, `version.changed` and `extensions` are left out when empty. Embedded documents (`models[].inline`) and the inside of extension values are kept as they are, nulls and empty lists included.
- Numbers are written as JSON numbers, not as text. An integer that RFC 8785 would write with other digits, such as `9007199254740993`, is not allowed anywhere in the document. Write such a value as text.
- No object repeats a key, and no text holds a lone surrogate.

Whitespace, the order of keys and the spelling of a number (`1` or `1.0`) are free, since the hash does not depend on them. A reader MUST refuse a document that is not in normal form and MUST NOT correct it silently.

### 4.2 Content hash

Remove the top-level members `@context`, `@id` and `@type` if they are present, write the rest as [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) (JSON Canonicalization Scheme) prescribes, and take the SHA-256 of those UTF-8 bytes. The content hash is `"sha256:"` followed by the digest in lower-case hexadecimal.

The rule belongs to the format that the hashed document declares. `version.previous` of a 0.2 document that follows a 0.1.1 document is therefore the 0.1 hash of that predecessor (Appendix A). Where a hash is given without its document, name the format beside it.

[`conformance/hash-vectors.json`](https://github.com/DigiBatt/battwin/blob/main/conformance/hash-vectors.json) lists documents with their hashes, documents that must be refused, and a chain from 0.1.1 to 0.2. A published vector does not change.

### 4.3 New versions

When issuing a new version, each updated top-level section REPLACES the
previous section wholesale — there is no merging.

A twin of format 0.1 may continue in 0.2. It does not return to an earlier format.

This yields a
verifiable hash chain: any consumer can check that a claimed successor really
derives from its predecessor. (Implementations proved this pattern in
production twin platforms; BTE standardizes the *shape*, not the platform.)

## 5. Validation and conformance

A document conforms to BTE 0.2 if it validates against the JSON Schema of this version (`battwin/schemas/twin-envelope-0.2.schema.json`) **and** satisfies the semantic rules above (one-of `source`/`inline`; ordered windows; the normal form of §4.1; version-chain rules when a predecessor is available). Each format has its own schema with its own identifier, `https://w3id.org/battinfo/def/1004/0.2.0/twin-envelope.schema.json` for this one, and a published schema does not change. The address resolves once release 0.2.0 of the vocabulary (§6) is published.

The reference SDK (`pip install battwin`) implements both layers:
`battwin validate <file>`.

The JSON Schema asserts the normal form of times with a pattern, and refuses empty lists and null fields. It cannot see repeated keys, large integers or lone surrogates, which a parser has to check.

## 6. JSON-LD rendering

Adding `"@context"` (the context published with this spec), `"@id"` (= `id`)
and `"@type": "TwinEnvelope"` to a conforming document yields JSON-LD, mapping
identity fields to schema.org and domain terms to the `bte:` prefix, with
BattINFO IRIs as first-class references. `@id` MUST equal `id`. These members are not part of the content hash, so a reader should take the terms from the published context rather than from an unknown one.

The terms are defined in a vocabulary of their own, `https://w3id.org/battinfo/def/1004`. BattINFO's register of publisher prefixes gives the number 1004 to SINTEF for it, and BattINFO's rules for such vocabularies apply:

- A term is `https://w3id.org/battinfo/def/1004/{term}`, for example `bte:stateOfHealth` = `https://w3id.org/battinfo/def/1004/stateOfHealth`. Units are in the definition of a term and not in its name.
- Each format has a release of the vocabulary with the same number. Release 0.2.0 belongs to format 0.2 and holds `vocab.ttl`, `context.jsonld` and `twin-envelope.schema.json` under `https://w3id.org/battinfo/def/1004/0.2.0/`. A document can refer to the context by that address or contain it.
- A released term is never removed or given another meaning.
- Quantities are those of EMMO, which the terms name. Terms of schema.org, Dublin Core and PROV are used where they fit.

`chemistry` and `form_factor` have no term yet and are left out of the graph. A relative path in `source`, `uri` or `source_data` becomes an address that depends on where the document was read, so only absolute addresses are safe in the graph.

Until release 0.2.0 is published, treat the terms as provisional. `https://w3id.org/battinfo/twin/{id}` is reserved for twins that a registry holds.

## 7. Non-goals

BTE intentionally does **not** specify:

- executing simulations (that is the job of PyBaMM, BattMo, and platforms);
- hosting, APIs, or synchronization protocols for live twins;
- fleet/tenant management;
- acquisition of measurement data (see the `battfeed` collector toolkit and
  the BDF ecosystem);
- replacing BattINFO records, BPX files, or BDF datasets — it links them.

## 8. Example

See [`examples/cr2032.twin.json`](examples/cr2032.twin.json) for a complete
envelope: a CR2032 cell with a BattINFO spec reference, an inline custom
model stub, one state snapshot, a BDF data link, and a small `extensions`
block.

## 9. Acknowledgements

Developed in continuity with the DigiBatt project, funded by the European
Union under grant agreement 101103997.

## Appendix A. Documents of format 0.1

Documents that declare `0.1.x` stay valid and keep their hashes. Their schema is `battwin/schemas/twin-envelope.schema.json`. They differ from 0.2 as follows:

- They have a JSON-LD context and SHACL shapes of their own, with terms under `https://w3id.org/battinfo/twin#`. These addresses do not resolve.
- `state_history` MAY hold prior state snapshots, oldest first. When a new snapshot replaces `state`, the old one SHOULD be appended.
- A document MUST declare a `bte_version` at least as new as the earliest version that defines every field it uses. `extensions`, `energy_throughput_kwh` and `equivalent_full_cycles` need `0.1.1`.
- A stored document need not be in canonical form. For hashing, times are converted to the form of §4.1 (a time without an offset is taken as UTC), null fields and an empty `extensions` are left out, and `models`, `state_history`, `data` and `version.changed` are written as `[]` when empty or absent. Fields defined as decimal numbers are written with a decimal point (`5.0`).
- The canonical text has keys sorted by Unicode code point, the separators `","` and `":"`, every character outside ASCII as `\uXXXX`, and numbers as Python's `repr` writes them (`1.0`, `1e-05`). Numbers inside embedded documents and extensions keep the type they were written with, so `1` and `1.0` differ there.

## Revision history

- **0.1.0** — initial draft.
- **0.1.1** — additive, backward compatible: `state.energy_throughput_kwh`
  and `state.equivalent_full_cycles` (§3.5); top-level `extensions` object
  with namespaced keys, reserved prefixes, and no null values (§3.8); the
  version-declaration rule (§3.1); the canonical datetime form and
  wholesale-replacement update semantics (§4). Documents declaring
  `bte_version: "0.1.0"` remain valid so long as they use no 0.1.1 fields.
- **0.2** — the content hash follows RFC 8785 over the stored document, which has to be in normal form (§4). `state_history` is removed, because it made every version carry all earlier states. Empty lists are left out. `bte_version` has no patch number. §3.2 says what identifies a battery and what identifies a twin. Documents of format 0.1 are covered by Appendix A.
