# Versioning and immutability

Envelope documents are **immutable**. Once written, a `.twin.json` file never changes; updating a twin means issuing a new document that points back at the old one by content hash. This page explains the mechanism and the reasoning.

## Why immutability

A twin's state estimates feed downstream decisions: warranties, second-life assessment, battery passports. For all of those, "what did the twin say, and when" has to be answerable later, and answerable in a way that does not depend on trusting whoever stored the files. Hash chaining makes the answer *verifiable*: tampering with any historical document changes its hash and breaks every link after it. The pattern is proven in production twin platforms; BTE standardizes the shape, not the platform.

## The content hash

The hash of an envelope is

```
"sha256:" + hex(sha256(canonical_json))
```

where `canonical_json` is the document as [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) writes it, without `@context`, `@id` and `@type`. The same information has to give the same bytes everywhere, so a document is also stored in one normal form: times in UTC with `Z`, no null fields, no empty lists. A file that is written differently is refused rather than corrected. Anyone with an RFC 8785 library can therefore check a hash without battwin.

Documents of format 0.1 keep the older rule, which depends on how Python writes numbers. battwin chooses the rule by the `bte_version` of the document it hashes, so a chain can pass from 0.1.1 to 0.2:

```python
v3 = v2.next_version(bte_version="0.2", state=StateSnapshot(...))
```

Without that argument a twin stays in the format it has.

## How a new version is issued

`next_version()` produces the successor. Each keyword argument replaces that top-level section **wholesale**, and the version record is maintained for you:

```python
v2 = v1.next_version(state=StateSnapshot(...))

assert v2.id == v1.id                              # same twin
assert v2.version.number == v1.version.number + 1  # incremented
assert v2.version.previous == v1.content_hash()    # chained
assert v2.version.changed == ["state"]             # what moved
```

Wholesale replacement, rather than merging, is deliberate: merge semantics are where document formats grow ambiguity, and an envelope is small enough that replacing a section costs nothing. The replaced `state` is still in the earlier version, so keep every version you issue. Format 0.1 also copied it into `state_history`. That made each new version longer than the last, and 0.2 dropped the list.

## Verifying

Verification is one comparison per link: `b.version.previous == a.content_hash()`. The CLI wraps it as `battwin diff`, and any language can reproduce it from the canonical-form rules alone. The task-shaped walkthrough is [Verify a twin's version chain](../howto/verify-chain.md); the normative rules are [SPEC §4](../reference/specification.md#4-versioning-and-immutability).
