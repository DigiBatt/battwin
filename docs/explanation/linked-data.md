# Namespaces and linked data

Every conforming envelope also renders as JSON-LD ([how to do it](../howto/jsonld.md)). This page explains the naming decisions behind that rendering.

## Where the terms are defined

The terms of the format are a vocabulary of their own, `https://w3id.org/battinfo/def/1004`, with the short name `bte:`. For example, `bte:stateOfHealth` is `https://w3id.org/battinfo/def/1004/stateOfHealth`. BattINFO keeps a register of numbered prefixes for organisations that define battery terms, and 1004 is held by SINTEF for the Battery Twin Envelope format.

The vocabulary belongs to the format and not to battwin, because other tools write twins too. This is the [package-is-not-the-format principle](design.md#the-package-is-not-the-format) again.

A prefix of its own does not mean a second battery vocabulary. The terms say where a twin writes something, such as the estimated state of charge, and name the EMMO quantity it stands for. Names, makers and dates use schema.org and Dublin Core.

Each format has a release with the same number, so format 0.2 goes with release 0.2.0. A released term keeps its meaning for good, and a twin written today can still be read when later releases add terms.

```{admonition} Terms of format 0.2 are provisional
:class: warning

Release 0.2.0 is not published yet. Until then its addresses do not resolve and its terms can change.
```

Twins of format 0.1 keep the terms they were written with, under `https://w3id.org/battinfo/twin#`. Those addresses do not resolve.

## Why a SHACL layer exists at all

Once an envelope is RDF, constraints can be stated and checked in RDF's own terms, and some things are naturally checked there (the range of a state of charge, for instance). The packaged SHACL shapes make that check portable to any RDF toolchain, not just battwin's. How the SHACL layer relates to the other two is covered in [how the validation layers fit together](validation.md).

## Where this connects to the rest of the stack

`identity.battinfo_iri` and `specification.battinfo_record` are ordinary fields in JSON, but in the JSON-LD rendering they become first-class links into the BattINFO knowledge graph, which is what lets a twin sit in a triple store next to the records it cites. The ECM Parameter Set format follows the same philosophy: its concepts are typed against the EMMO domain-equivalent-circuit-model ontology while the values stay in a plain JSON document.
