"""Write the BDF vocabulary of the installed batterydf to tests/interop/bdf_vocabulary.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

TARGET = Path(__file__).resolve().parents[1] / "tests" / "interop" / "bdf_vocabulary.json"


def vocabulary() -> dict[str, Any]:
    from bdf import spec

    ontology = spec.COLUMN_ONTOLOGY
    quantities = {}
    for name, quantity in sorted(ontology):
        entry = {
            "label": quantity.label_template.replace("{unit}", quantity.unit or ""),
            "unit": quantity.unit,
            "synonyms": sorted(quantity.synonyms),
        }
        if quantity.deprecated:
            entry["replaced_by"] = quantity.replaced_by
        quantities[name] = entry
    return {"ontology_version": ontology.ontology_version, "quantities": quantities}


if __name__ == "__main__":
    text = json.dumps(vocabulary(), indent=2, ensure_ascii=False) + "\n"
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {TARGET}")
