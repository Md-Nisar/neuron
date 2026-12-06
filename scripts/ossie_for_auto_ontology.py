"""Write Acme's Ossie model in the form Auto Ontology 1.3.0 imports (DG-03.04, #705).

Neuron's model follows Ossie 0.3.0.dev0 (DG-00.02). Auto Ontology's importer at the pinned
commit reads 0.2.x: sources as `database.schema.table` and each expression as a list of
dialects. This writes a copy in that form and leaves Neuron's own model untouched. The copy
drops `nonportable_extensions` (Neuron's certified terms, which Auto Ontology rejects). The
import is one way: Neuron never reads a model back from Auto Ontology (ADR 0016 decision 7).

    uv run python scripts/ossie_for_auto_ontology.py deploy/acme/acme.ossie.yaml acme > out.yaml
"""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path
from typing import Any

import yaml

VERSION = "0.2.0.dev0"
DIALECT = "ANSI_SQL"


def _expression(item: dict[str, Any]) -> None:
    sql = item["expression"]["sql"]
    item["expression"] = {"dialects": [{"dialect": DIALECT, "expression": sql}]}


def convert(model: dict[str, Any], database: str) -> dict[str, Any]:
    out = copy.deepcopy(model)
    out.pop("nonportable_extensions", None)
    out["version"] = VERSION
    for dataset in out["datasets"]:
        if dataset["source"].count(".") != 1:
            raise ValueError(f"dataset {dataset['name']!r}: source must be schema.table")
        dataset["source"] = f"{database}.{dataset['source']}"
        for field in dataset.get("fields", []):
            _expression(field)
    for metric in out.get("metrics", []):
        _expression(metric)
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model", type=Path)
    parser.add_argument("database")
    args = parser.parse_args(argv)
    model = yaml.safe_load(args.model.read_text(encoding="utf-8"))
    yaml.safe_dump(convert(model, args.database), sys.stdout, sort_keys=False)


if __name__ == "__main__":
    main()
