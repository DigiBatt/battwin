# Verify a twin's version chain

Any consumer can check that a claimed successor document really derives from its predecessor, without trusting the party that produced it.

## From the command line

```console
$ battwin diff cell.twin.json cell.v2.twin.json
versions: 1 -> 2
changed sections: state
version chain: intact (b.previous == hash(a))
```

`diff` exits `0` when the chain is intact and `1` when the documents belong to different twins or the link is broken.

To get a single document's content hash:

```console
$ battwin hash cell.twin.json
sha256:3f7a...
```

## From Python

The check is one comparison:

```python
from battwin import load

a = load("cell.twin.json")
b = load("cell.v2.twin.json")
assert b.version.previous == a.content_hash()
```

For a longer history, walk the files pairwise; each document's `version.previous` must equal the content hash of the one before it.

## Without battwin

For a document of format 0.2, remove `@context`, `@id` and `@type`, write the rest with any RFC 8785 (JSON Canonicalization Scheme) library and take the SHA-256 of the UTF-8 bytes. [`conformance/check.mjs`](https://github.com/DigiBatt/battwin/blob/main/conformance/check.mjs) does this in 40 lines of JavaScript, and [`conformance/hash-vectors.json`](https://github.com/DigiBatt/battwin/blob/main/conformance/hash-vectors.json) has documents to test your own code with. The rules are in [SPEC §4](../reference/specification.md#4-versioning-and-immutability). Documents of format 0.1 follow the rule in the appendix of the specification.

## Related

- [Versioning and immutability](../explanation/versioning.md) explains why the format is built this way.
