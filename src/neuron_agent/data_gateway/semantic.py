# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Certified business terms from Apache Ossie models (ADR 0016 decision 7; DG-01.08, #685).

Each source may name one Ossie YAML model. A model is accepted only when it:
- passes the pinned Ossie schema (spec 0.3.0.dev0; `ossie/README.md`);
- has unique names and resolvable keys and relationships;
- reads only tables in the source's registry entry;
- lists its certified terms in the `neuron` entry under `nonportable_extensions`, the only
  place certification is read from (Ossie core has no such notion; DG-00.02, D13).

`search_semantics` serves certified terms only: names, kinds, definitions and synonyms, never
raw columns or values. A changed file is reloaded; an invalid one keeps the previous version
serving and is logged.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Literal

import jsonschema
import structlog
import yaml  # type: ignore[import-untyped]

SPEC_VERSION = "0.3.0.dev0"
_SCHEMA = Path(__file__).with_name("ossie") / f"ossie-schema-{SPEC_VERSION}.json"
_MAX_BYTES = 1024 * 1024
_RELOAD_CHECK_SECONDS = 5.0
_WORD = re.compile(r"[a-z0-9]+")

log = structlog.get_logger(__name__)


class InvalidModel(ValueError):
    pass


@dataclass(frozen=True)
class Term:
    id: str
    name: str
    kind: Literal["metric", "dimension", "entity"]
    definition: str
    synonyms: tuple[str, ...]

    def score(self, words: set[str]) -> int:
        name = set(_WORD.findall(self.name.lower().replace("_", " ")))
        synonyms = set(_WORD.findall(" ".join(self.synonyms).lower()))
        definition = set(_WORD.findall(self.definition.lower()))
        return 3 * len(words & name) + 2 * len(words & synonyms) + len(words & definition)


def _refuse_duplicate_keys(node: Any) -> None:
    """Walk the composed YAML (nothing is constructed) and refuse a mapping with a repeated
    key, which would otherwise silently replace an earlier definition."""
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, yaml.MappingNode):
            keys = [key.value for key, _ in current.value]
            if len(keys) != len(set(keys)):
                raise InvalidModel("duplicate key")
            stack.extend(value for _, value in current.value)
        elif isinstance(current, yaml.SequenceNode):
            stack.extend(current.value)


@cache
def _schema_validator() -> jsonschema.Draft202012Validator:
    return jsonschema.Draft202012Validator(json.loads(_SCHEMA.read_text(encoding="utf-8")))


def load_terms(path: Path, allowed_tables: frozenset[str]) -> tuple[Term, ...]:
    """The certified terms of the model at `path`, or `InvalidModel`."""
    raw = path.read_bytes()
    if len(raw) > _MAX_BYTES:
        raise InvalidModel("model file too large")
    try:
        text = raw.decode("utf-8")
        _refuse_duplicate_keys(yaml.compose(text, Loader=yaml.SafeLoader))
        model = yaml.safe_load(text)
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise InvalidModel("not valid YAML") from exc
    errors = sorted(_schema_validator().iter_errors(model), key=lambda e: list(e.path))
    if errors:
        raise InvalidModel(f"schema: {errors[0].message[:200]}")
    if model["version"] != SPEC_VERSION:
        raise InvalidModel(f"spec version {model['version']} is not {SPEC_VERSION}")
    return _certified(model, allowed_tables)


def _certified(model: dict[str, Any], allowed_tables: frozenset[str]) -> tuple[Term, ...]:
    datasets = {d["name"]: d for d in model["datasets"]}
    if len(datasets) != len(model["datasets"]):
        raise InvalidModel("duplicate dataset name")
    terms: dict[str, Term] = {}
    for name, dataset in datasets.items():
        if dataset["source"].lower() not in allowed_tables:
            raise InvalidModel(f"dataset {name} reads a table outside the source")
        fields = {f["name"]: f for f in dataset.get("fields", [])}
        metrics = {m["name"]: m for m in dataset.get("metrics", [])}
        if len(fields) != len(dataset.get("fields", [])) or set(fields) & set(metrics):
            raise InvalidModel(f"duplicate name in dataset {name}")
        if not set(dataset.get("primary_key", [])) <= set(fields):
            raise InvalidModel(f"dataset {name} keys an undeclared field")
        terms[name] = _term(name, name, "entity", dataset)
        for field in fields.values():
            terms[f"{name}.{field['name']}"] = _term(
                f"{name}.{field['name']}", field["name"], "dimension", field
            )
        for metric in metrics.values():
            terms[f"{name}.{metric['name']}"] = _term(
                f"{name}.{metric['name']}", metric["name"], "metric", metric
            )
    for relationship in model.get("relationships", []):
        for side, columns in (("from", "from_columns"), ("to", "to_columns")):
            dataset = datasets.get(relationship[side])
            declared = {f["name"] for f in (dataset or {}).get("fields", [])}
            if dataset is None or not set(relationship[columns]) <= declared:
                raise InvalidModel(f"relationship {relationship['name']} is unresolved")
    for metric in model.get("metrics", []):
        if metric["name"] in terms:
            raise InvalidModel(f"duplicate name {metric['name']}")
        terms[metric["name"]] = _term(metric["name"], metric["name"], "metric", metric)
    certified = _certified_names(model)
    unknown = certified - set(terms)
    if unknown:
        raise InvalidModel(f"certified term not in the model: {sorted(unknown)[0]}")
    return tuple(terms[name] for name in sorted(certified))


def _certified_names(model: dict[str, Any]) -> set[str]:
    entries = [
        e for e in model.get("nonportable_extensions", []) if e.get("vendor_name") == "neuron"
    ]
    if len(entries) > 1:
        raise InvalidModel("more than one neuron extension")
    names = entries[0].get("data", {}).get("certified_terms", []) if entries else []
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise InvalidModel("certified_terms must be a list of names")
    return set(names)


def _term(
    term_id: str,
    name: str,
    kind: Literal["metric", "dimension", "entity"],
    node: dict[str, Any],
) -> Term:
    synonyms = (node.get("ai_context") or {}).get("synonyms") or []
    return Term(
        id=term_id,
        name=name,
        kind=kind,
        definition=" ".join(str(node.get("description", "")).split())[:500],
        synonyms=tuple(str(s)[:100] for s in synonyms[:20]),
    )


class SemanticStore:
    """One source's certified terms, reloaded when the file changes."""

    def __init__(self, path: Path, allowed_tables: frozenset[str]) -> None:
        self._path = path
        self._tables = allowed_tables
        self._lock = threading.Lock()
        self._checked = 0.0
        self._loaded: tuple[int, int] | None = None
        self._terms: tuple[Term, ...] = load_terms(path, allowed_tables)  # must start valid
        self._loaded = self._version()

    def _version(self) -> tuple[int, int]:
        stat = self._path.stat()
        return stat.st_mtime_ns, stat.st_size

    def terms(self) -> tuple[Term, ...]:
        with self._lock:
            now = time.monotonic()
            if now - self._checked >= _RELOAD_CHECK_SECONDS:
                self._checked = now
                self._reload_if_changed()
            return self._terms

    def _reload_if_changed(self) -> None:
        try:
            version = self._version()
        except OSError as exc:
            log.error("semantic_model_unreadable", path=str(self._path), error=type(exc).__name__)
            return
        if version == self._loaded:
            return
        # Whatever happens, this version is not tried again until the file changes once more.
        self._loaded = version
        try:
            self._terms = load_terms(self._path, self._tables)
        except (OSError, InvalidModel) as exc:
            # Keep serving the previous version.
            log.error("semantic_model_reload_failed", path=str(self._path), error=str(exc))
            return
        log.info("semantic_model_reloaded", path=str(self._path), terms=len(self._terms))

    def search(self, query: str, limit: int) -> list[Term]:
        words = set(_WORD.findall(query.lower()))
        scored = [(term.score(words), term.id, term) for term in self.terms()]
        return [term for score, _, term in sorted(scored, key=lambda s: (-s[0], s[1])) if score][
            :limit
        ]
