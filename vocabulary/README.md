# Battery twin vocabulary (draft)

These are the terms that a document of the Battery Twin Envelope format uses as linked data. The files are a draft. battwin does not use them yet, and nothing in them is released.

`build.py` holds one list with every key of the format and the term it stands for, and writes the three files in `0.2.0/` from it. Run `python vocabulary/build.py` after a change. `tests/test_vocabulary.py` fails when the files, the list and the JSON Schema of the format disagree.

- `vocab.ttl` defines the terms.
- `context.jsonld` maps the keys of a document to them.
- `twin-envelope.schema.json` is the schema of format 0.2 under the address it would have in the release.

## Address

The files follow the rules for publisher vocabularies in `def/README.md` of the BattINFO repository. A term is `https://w3id.org/battinfo/def/{prefix}/{term}`. The prefix has not been allocated, so the files say `0000`, which can never be a real one. `python vocabulary/build.py --prefix N --out DIR` writes them for another number. The short name in documents stays `bte:`.

A release has the number of the format it belongs to, so release 0.2.0 belongs to format 0.2. Released terms can't be renamed, removed or given another meaning.

## Choices

- Quantities are those of EMMO. A term such as `bte:stateOfCharge` says where a document writes the quantity, and `skos:broadMatch` names the quantity itself. Units are in the definitions.
- `schema.org`, Dublin Core and PROV terms are used where they fit, as BattINFO does.
- `chemistry` and `form_factor` are left out of the graph. BattINFO has placeholders for both until EMMO defines them. A key that is left out can be added in a later release.
- The battery and its design have a term each, `bte:batteryRecord` and `bte:specificationRecord`. The present context uses one term for both.
- The range of a validity window is an ordered list with terms of its own. The present context writes it as two values without order, under the term for the state of the battery.
- Documents of format 0.1 keep the context they were written with.

## Open

- The number of the prefix, which SINTEF will hold.
- EMMO has no quantity for equivalent full cycles.
- The format does not say which state of health, internal resistance, energy throughput, full cycle or temperature it means. The scope notes say so for all but the temperature.
- A relative path in `source`, `uri` or `source_data` becomes an address that depends on where the document was read. Only absolute addresses are safe in the graph.
- The SHACL shapes have to change with the context: new terms, `dcterms:created` and `xsd:dateTime`.
