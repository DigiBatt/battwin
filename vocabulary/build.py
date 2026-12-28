"""Write the draft of the twin vocabulary: vocab.ttl, context.jsonld and the JSON Schema.

    python vocabulary/build.py [--prefix 0000] [--out DIR]

The files follow the rules for publisher vocabularies in BattINFO's def/README.md. The prefix
0000 stands for a number that has not been allocated. FIELDS is the single source of the terms
and of the context, so the two cannot disagree. Release 0.2.0 belongs to format 0.2.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SCHEMA = HERE.parent / "src" / "battwin" / "schemas" / "twin-envelope-0.2.schema.json"
RELEASE = "0.2.0"
PLACEHOLDER = "0000"

PREFIXES = {
    "schema": "https://schema.org/",
    "dcterms": "http://purl.org/dc/terms/",
    "prov": "http://www.w3.org/ns/prov#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
}
ECHEM = "https://w3id.org/emmo/domain/electrochemistry#electrochemistry_"

IRI, JSON, TIME, LIST = "iri", "json", "time", "list"

#: Keys of single numbers that need not be whole.
DECIMALS = {
    "nominal_capacity_ah",
    "nominal_voltage_volt",
    "state_of_charge",
    "state_of_health",
    "internal_resistance_ohm",
    "energy_throughput_kwh",
    "equivalent_full_cycles",
}


@dataclass(frozen=True)
class Field:
    """One JSON key of the format, and the term it stands for.

    ``term`` is a local name of this vocabulary, which then needs a label and a definition, or a
    term of another vocabulary with its prefix. An empty one leaves the key out of the graph. ``quantity`` is the EMMO quantity (label, IRI).
    """

    block: str
    key: str
    term: str
    label: str = ""
    definition: str = ""
    kind: str = ""
    quantity: tuple[str, str] | None = None
    note: str = ""


def _q(label: str, uid: str) -> tuple[str, str]:
    return label, ECHEM + uid


SOC = _q("StateOfCharge", "8b2aaa50_bbe1_45da_8778_8898326246a2")
CELSIUS = ("CelsiusTemperature", "https://w3id.org/emmo#EMMO_66bc9029_f473_45ff_bab9_c3509ff37a22")

#: Blocks, by the path of the key that holds them. The document itself is "".
FIELDS = [
    Field("", "bte_version", "formatVersion", "format version",
          "The version of the Battery Twin Envelope format that a document declares."),
    Field("", "identity", "identity", "identity",
          "Links a twin envelope to the block that says which battery the twin describes."),
    Field("", "specification", "specification", "specification",
          "Links a twin envelope to the block that describes the design of the battery."),
    Field("", "models", "modelBinding", "model binding",
          "Links a twin envelope to a block that attaches a model or parameter set to the twin."),
    Field("", "state", "state", "state",
          "Links a twin envelope to the latest estimate of the state of the battery."),
    Field("", "data", "dataLink", "data link",
          "Links a twin envelope to a block that points to data about the battery."),
    Field("", "provenance", "provenance", "provenance",
          "Links a twin envelope to the block that says how the twin was made."),
    Field("", "extensions", "extensions", "extensions",
          "Facts that the format does not define, as one JSON object with namespaced keys.", JSON),
    Field("", "version", "version", "version",
          "Links a twin envelope to the block that places the document in the chain of versions "
          "of the twin."),
    # identity
    Field("identity", "label", "schema:name"),
    Field("identity", "manufacturer", "schema:manufacturer"),
    Field("identity", "model", "schema:model"),
    Field("identity", "serial_number", "schema:serialNumber"),
    Field("identity", "battinfo_iri", "batteryRecord", "battery record",
          "Links the identity of a twin to the BattINFO record of the individual battery.", IRI),
    Field("identity", "passport_id", "passportIdentifier", "passport identifier",
          "The identifier of the digital product passport of the battery."),
    # specification
    Field("specification", "battinfo_record", "specificationRecord", "specification record",
          "Links the specification of a twin to the BattINFO record of the battery's design.", IRI),
    # BattINFO keeps placeholders for these two until EMMO has terms. A key that is null here can
    # be defined in a later release, and one that is defined can never change.
    Field("specification", "chemistry", ""),
    Field("specification", "form_factor", ""),
    Field("specification", "nominal_capacity_ah", "nominalCapacity", "nominal capacity",
          "The nominal capacity of the battery as the specification of a twin states it, in "
          "ampere hours.", quantity=_q("NominalCapacity", "8abde9d0_84f6_4b4f_a87e_86028a397100")),
    Field("specification", "nominal_voltage_volt", "nominalVoltage", "nominal voltage",
          "The nominal voltage of the battery as the specification of a twin states it, in volts.",
          quantity=_q("NominalVoltage", "639b844a_e801_436b_985d_28926129ead6")),
    # models
    Field("models", "kind", "dcterms:type"),
    Field("models", "name", "schema:name"),
    Field("models", "source", "modelDocument", "model document",
          "Links a model binding to the document that holds the model or its parameters.", IRI),
    Field("models", "inline", "embeddedModelDocument", "embedded model document",
          "The document that holds the model or its parameters, embedded in the model binding as "
          "JSON.", JSON),
    Field("models", "solver_hint", "solverHint", "solver hint",
          "The name of a solver that is known to run the model. It binds nobody."),
    Field("models", "validity", "validityWindow", "validity window",
          "Links a model binding to the operating range within which the model is considered "
          "valid."),
    Field("models.validity", "temperature_celsius", "temperatureWindow", "temperature window",
          "The lowest and the highest temperature at which a model is considered valid, in "
          "degrees Celsius, as a list in that order.", LIST, CELSIUS),
    Field("models.validity", "state_of_charge", "stateOfChargeWindow", "state of charge window",
          "The lowest and the highest state of charge at which a model is considered valid, as "
          "fractions of one, as a list in that order.", LIST, SOC),
    # state
    Field("state", "as_of", "asOf", "as of",
          "The time at which the estimated state held.", TIME),
    Field("state", "state_of_charge", "stateOfCharge", "state of charge",
          "The estimated state of charge of the battery, as a fraction of one.", quantity=SOC),
    Field("state", "state_of_health", "stateOfHealth", "state of health",
          "The estimated state of health of the battery, as a fraction of one. Values above one "
          "are possible.",
          quantity=_q("StateOfHealth", "a7a4614f_2426_46f3_8475_cda4a9fabfce"),
          note="The format does not say whether capacity, resistance or another measure is "
          "meant. The estimation method can."),
    Field("state", "cycle_count", "cycleCount", "cycle count",
          "The number of charge-discharge cycles the battery has gone through in its life.",
          quantity=_q("CycleIndex", "5766a819_c319_48ba_ab9a_ce3bd8fedee8")),
    Field("state", "internal_resistance_ohm", "internalResistance", "internal resistance",
          "The estimated internal resistance of the battery, in ohms.",
          quantity=_q("InternalResistance", "9bf40017_3f58_4030_ada7_cb37a3dfda2d"),
          note="The format does not say whether a direct-current or an alternating-current "
          "resistance is meant."),
    Field("state", "energy_throughput_kwh", "energyThroughput", "energy throughput",
          "The energy that has passed through the battery in its life, in kilowatt hours.",
          quantity=_q("TotalEnergy", "0f986d97_445f_4075_a5ce_ddde598a47a9"),
          note="The format does not say whether charged and discharged energy are both counted."),
    Field("state", "equivalent_full_cycles", "equivalentFullCycles", "equivalent full cycles",
          "The use of the battery in its life, expressed as a number of full cycles. It can be a "
          "fraction.",
          note="EMMO has no quantity for this. The format does not say which capacity or energy "
          "one full cycle stands for."),
    Field("state", "method", "estimationMethod", "estimation method",
          "How the state was estimated, as text."),
    Field("state", "source_data", "prov:wasDerivedFrom", kind=IRI),
    # data
    Field("data", "kind", "dcterms:type"),
    Field("data", "uri", "dataLocation", "data location",
          "Links a data link to the dataset, file or feed it points to.", IRI),
    Field("data", "role", "dataRole", "data role",
          "What the data are to the twin, as text, such as cycling or reference data."),
    Field("data", "description", "dcterms:description"),
    # provenance
    Field("provenance", "created", "dcterms:created", kind=TIME),
    Field("provenance", "created_by", "schema:creator"),
    Field("provenance", "tool", "tool", "tool",
          "The name, and possibly the version, of the software that wrote the twin."),
    Field("provenance", "funding", "schema:funding"),
    # version
    Field("version", "number", "versionNumber", "version number",
          "The position of the document in the chain of versions of the twin, counted from one."),
    Field("version", "previous", "previousVersionHash", "previous version hash",
          "The content hash of the version before this one."),
    Field("version", "changed", "changedSection", "changed section",
          "The name of a section that differs from the version before."),
    Field("version", "timestamp", "versionTimestamp", "version timestamp",
          "The time at which the version was issued.", TIME),
]  # fmt: skip


def own(field: Field) -> bool:
    """Whether the term is defined here, and not in another vocabulary."""
    return bool(field.term) and ":" not in field.term


def context(space: str) -> dict[str, Any]:
    """The JSON-LD context. Each block has a context of its own, which hides the keys around it."""
    blocks = {f"{f.block}.{f.key}".lstrip(".") for f in FIELDS} & {f.block for f in FIELDS}

    def keys(block: str) -> list[str]:
        return [f.key for f in FIELDS if f.block == block]

    def block_terms(block: str) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for field in (f for f in FIELDS if f.block == block):
            if not field.term:
                found[field.key] = None
                continue
            entry: dict[str, Any] = {"@id": f"bte:{field.term}" if own(field) else field.term}
            if field.kind == LIST:
                entry["@container"] = "@list"
            if field.kind == LIST or field.key in DECIMALS:
                # Without a type, processors disagree on whether 1.0 is an integer.
                entry["@type"] = "xsd:double"
            elif field.kind:
                entry["@type"] = {IRI: "@id", JSON: "@json", TIME: "xsd:dateTime"}[field.kind]
            path = f"{block}.{field.key}".lstrip(".")
            if path in blocks:
                outer = [""] + [path.rsplit(".", n)[0] for n in range(path.count("."), 0, -1)]
                hidden = {key: None for level in outer for key in keys(level)}
                entry["@context"] = {**hidden, "TwinEnvelope": None, **block_terms(path)}
            found[field.key] = entry if len(entry) > 1 else entry["@id"]
        return found

    head = {"@version": 1.1, "bte": space, **PREFIXES, "TwinEnvelope": "bte:TwinEnvelope"}
    return {"@context": {**head, **block_terms("")}}


def vocabulary(ontology: str) -> str:
    """The vocabulary in Turtle."""
    lines = [
        f"# Battery twin vocabulary, release {RELEASE}",
        "# DRAFT, not released. Written by vocabulary/build.py in the battwin repository.",
        "#",
        f"# The prefix {PLACEHOLDER} stands for a number that has not been allocated."
        if ontology.endswith(PLACEHOLDER)
        else f"# Publisher: SINTEF, prefix {ontology.rsplit('/', 1)[1]}.",
        "# The labels of the EMMO terms are comments here, not statements about those terms.",
        "",
        f"@prefix bte:     <{ontology}/> .",
        "@prefix owl:     <http://www.w3.org/2002/07/owl#> .",
        "@prefix rdf:     <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .",
        "@prefix rdfs:    <http://www.w3.org/2000/01/rdf-schema#> .",
        "@prefix skos:    <http://www.w3.org/2004/02/skos/core#> .",
        "@prefix dcterms: <http://purl.org/dc/terms/> .",
        "@prefix foaf:    <http://xmlns.com/foaf/0.1/> .",
        "",
        f"<{ontology}> a owl:Ontology ;",
        f"    owl:versionIRI <{ontology}/{RELEASE}> ;",
        f'    owl:versionInfo "{RELEASE}" ;',
        '    dcterms:title "Battery twin vocabulary"@en ;',
        '    dcterms:description "Terms for the documents of the Battery Twin Envelope format, '
        "which describe a battery twin and link it to its records, models and data. Quantities "
        'are those of EMMO, which the terms name."@en ;',
        "    dcterms:publisher [ a foaf:Organization ;",
        '        foaf:name "SINTEF" ;',
        "        foaf:homepage <https://www.sintef.no/> ] ;",
        "    rdfs:seeAlso <https://github.com/DigiBatt/battwin> ;",
        "    dcterms:license <https://www.apache.org/licenses/LICENSE-2.0> .",
        "",
        "bte:TwinEnvelope a owl:Class ;",
        f"    rdfs:isDefinedBy <{ontology}> ;",
        '    rdfs:label "twin envelope"@en ;',
        '    skos:definition "The description of a battery twin by a document of the Battery Twin '
        'Envelope format."@en .',
    ]
    blocks = {f.block for f in FIELDS}
    for field in filter(own, FIELDS):
        is_block = f"{field.block}.{field.key}".lstrip(".") in blocks
        if field.kind == LIST:
            kind = "rdf:Property"
        else:
            kind = "owl:ObjectProperty" if is_block or field.kind == IRI else "owl:DatatypeProperty"
        lines += ["", f"bte:{field.term} a {kind} ;", f"    rdfs:isDefinedBy <{ontology}> ;"]
        if field.kind == JSON:
            lines.append("    rdfs:range rdf:JSON ;")
        if field.kind == LIST:
            lines.append("    rdfs:range rdf:List ;")
        if field.quantity:
            label, iri = field.quantity
            lines.append(f"    skos:broadMatch <{iri}> ;    # {label}")
        lines.append(f'    rdfs:label "{field.label}"@en ;')
        if field.note:
            lines.append(f'    skos:scopeNote "{field.note}"@en ;')
        lines.append(f'    skos:definition "{field.definition}"@en .')
    return "\n".join(lines) + "\n"


def files(prefix: str = PLACEHOLDER) -> dict[str, str]:
    """The files of the release, by name."""
    ontology = f"https://w3id.org/battinfo/def/{prefix}"
    schema = json.loads(SCHEMA.read_text("utf-8"))
    schema["$id"] = f"{ontology}/{RELEASE}/twin-envelope.schema.json"
    return {
        "vocab.ttl": vocabulary(ontology),
        "context.jsonld": json.dumps(context(f"{ontology}/"), indent=2) + "\n",
        "twin-envelope.schema.json": json.dumps(schema, indent=2, ensure_ascii=False) + "\n",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prefix", default=PLACEHOLDER)
    parser.add_argument("--out", type=Path, default=HERE / RELEASE)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for name, text in files(args.prefix).items():
        (args.out / name).write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
