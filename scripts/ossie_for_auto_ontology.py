"""Write Acme's Ossie model in the form Auto Ontology 1.5.0 imports (DG-03.04, #705; #835).

Neuron's model follows Ossie 0.3.0.dev0 (DG-00.02), as does the importer pinned by Auto Ontology
1.5.0 (`apache/ossie-converters` at `ba8c7b8`). That importer is called with no database name, so
each source must be `database.schema.table`; Neuron's are `schema.table`. This writes a copy with
the database added and leaves Neuron's own model untouched. The copy drops
`nonportable_extensions` wherever they appear (Neuron's certified terms, which are Neuron's
alone). The import is one
way: Neuron never reads a model back from Auto Ontology (ADR 0016 decision 7).

    uv run python scripts/ossie_for_auto_ontology.py deploy/acme/acme.ossie.yaml acme > out.yaml
"""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path
from typing import Any

import yaml


def _drop_extensions(node: Any) -> None:
    if isinstance(node, dict):
        node.pop("nonportable_extensions", None)
        for value in node.values():
            _drop_extensions(value)
    elif isinstance(node, list):
        for value in node:
            _drop_extensions(value)


def convert(model: dict[str, Any], database: str) -> dict[str, Any]:
    out = copy.deepcopy(model)
    _drop_extensions(out)
    for dataset in out["datasets"]:
        if dataset["source"].count(".") != 1:
            raise ValueError(f"dataset {dataset['name']!r}: source must be schema.table")
        dataset["source"] = f"{database}.{dataset['source']}"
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
