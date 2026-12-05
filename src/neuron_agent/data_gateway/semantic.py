# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Certified business terms from Apache Ossie models (ADR 0016 decision 7; DG-01.08, #685).

Each source may name one Ossie YAML model. A model is accepted only when it:
- passes the pinned Ossie schema (spec 0.3.0.dev0; `ossie/README.md`);
- uses no YAML anchors or aliases, and has unique keys, names, term ids, keys and
  resolvable relationships;
- names, as each dataset's `source`, exactly a table in the source's registry entry, and maps
  each field to one plain registry column that is not tagged `pii` or `free_text`;
- lists its certified terms in the `neuron` entry under `nonportable_extensions`, the only
  place certification is read from (Ossie core has no such notion; DG-00.02, D13).

`search_semantics` serves certified terms only: names, kinds, definitions and synonyms, never
raw columns, expressions or values. Metric expressions are not checked here: anything that
later sends one towards a database must pass it through the SQL validator like model-written
SQL. A changed file is reloaded; an invalid one keeps the previous version serving and is
logged.
"""

from __future__ import annotations

import json
import re
import stat
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Literal

import jsonschema
import structlog
import yaml  # type: ignore[import-untyped]

from neuron_agent.data_gateway.validator import Catalog, Column, Tag

SPEC_VERSION = "0.3.0.dev0"
_SCHEMA = Path(__file__).with_name("ossie") / f"ossie-schema-{SPEC_VERSION}.json"
_MAX_BYTES = 1024 * 1024
_RELOAD_CHECK_SECONDS = 5.0
_WORD = re.compile(r"[a-z0-9]+")
_COLUMN = re.compile(r"[a-z_][a-z0-9_]{0,62}")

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


def _refuse_aliases_and_duplicate_keys(text: str) -> None:
    """Scan the YAML without constructing anything. Anchors and aliases are refused: a model
    needs none, and they let a small file expand into a huge one."""
    for event in yaml.parse(text, Loader=yaml.SafeLoader):
        if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None) is not None:
            raise InvalidModel("YAML anchors and aliases are not allowed")
    stack = [yaml.compose(text, Loader=yaml.SafeLoader)]
    while stack:
        current = stack.pop()
        if isinstance(current, yaml.MappingNode):
            keys = [key for key, _ in current.value]
            if not all(isinstance(key, yaml.ScalarNode) for key in keys):
                raise InvalidModel("mapping keys must be plain values")
            if len({key.value for key in keys}) != len(keys):
                raise InvalidModel("duplicate key")
            stack.extend(value for _, value in current.value)
        elif isinstance(current, yaml.SequenceNode):
            stack.extend(current.value)


def _name(value: object) -> str:
    """A model-written name, bounded and printable, for errors and logs."""
    return repr(str(value)[:80])


@cache
def _schema_validator() -> jsonschema.Draft202012Validator:
    return jsonschema.Draft202012Validator(json.loads(_SCHEMA.read_text(encoding="utf-8")))


def load_terms(path: Path, catalog: Catalog) -> tuple[Term, ...]:
    """The certified terms of the model at `path`, or `InvalidModel` for any problem."""
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise InvalidModel("the model is not a regular file")
        with path.open("rb") as file:
            raw = file.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise InvalidModel("model file too large")
        text = raw.decode("utf-8")
        _refuse_aliases_and_duplicate_keys(text)
        model = yaml.safe_load(text)
        errors = sorted(_schema_validator().iter_errors(model), key=lambda e: list(e.path))
        if errors:
            raise InvalidModel(f"schema: {errors[0].message[:200]}")
        if model["version"] != SPEC_VERSION:
            raise InvalidModel(f"spec version {_name(model['version'])} is not {SPEC_VERSION}")
        return _certified(model, catalog)
    except InvalidModel:
        raise
    except Exception as exc:  # noqa: BLE001 - any other surprise is an invalid model
        raise InvalidModel(f"unreadable model ({type(exc).__name__})") from exc


def _certified(model: dict[str, Any], catalog: Catalog) -> tuple[Term, ...]:
    datasets = {d["name"]: d for d in model["datasets"]}
    if len(datasets) != len(model["datasets"]):
        raise InvalidModel("duplicate dataset name")
    terms: dict[str, Term] = {}

    def add(term: Term) -> None:
        if term.id in terms:  # `a.b` the dataset and `b` in dataset `a` would collide
            raise InvalidModel(f"duplicate term {_name(term.id)}")
        terms[term.id] = term

    for name, dataset in datasets.items():
        columns = catalog.tables.get(dataset["source"])  # exact: no case folding
        if columns is None:
            raise InvalidModel(f"dataset {_name(name)} reads a table outside the source")
        fields = {f["name"]: f for f in dataset.get("fields", [])}
        metrics = {m["name"]: m for m in dataset.get("metrics", [])}
        if len(fields) != len(dataset.get("fields", [])) or set(fields) & set(metrics):
            raise InvalidModel(f"duplicate name in dataset {_name(name)}")
        if not set(dataset.get("primary_key", [])) <= set(fields):
            raise InvalidModel(f"dataset {_name(name)} keys an undeclared field")
        add(_term(name, name, "entity", dataset))
        for field in fields.values():
            _check_field(name, field, columns)
            add(_term(f"{name}.{field['name']}", field["name"], "dimension", field))
        for metric in metrics.values():
            add(_term(f"{name}.{metric['name']}", metric["name"], "metric", metric))
    for relationship in model.get("relationships", []):
        for side, keys in (("from", "from_columns"), ("to", "to_columns")):
            dataset = datasets.get(relationship[side])
            declared = {f["name"] for f in (dataset or {}).get("fields", [])}
            if dataset is None or not set(relationship[keys]) <= declared:
                raise InvalidModel(f"relationship {_name(relationship['name'])} is unresolved")
    for metric in model.get("metrics", []):
        add(_term(metric["name"], metric["name"], "metric", metric))
    certified = _certified_names(model)
    unknown = certified - set(terms)
    if unknown:
        raise InvalidModel(f"certified term not in the model: {_name(sorted(unknown)[0])}")
    return tuple(terms[name] for name in sorted(certified))


def _check_field(dataset: str, field: dict[str, Any], columns: Mapping[str, Column]) -> None:
    """A field is one plain column of its table that the registry lets callers see."""
    expression = field["expression"]
    sql = expression.get("sql") if isinstance(expression, dict) else None
    column = columns.get(sql) if isinstance(sql, str) and _COLUMN.fullmatch(sql) else None
    if column is None:
        raise InvalidModel(f"field {_name(dataset)}.{_name(field['name'])} is not a column")
    if column.tag in {Tag.PII, Tag.FREE_TEXT}:
        raise InvalidModel(f"field {_name(dataset)}.{_name(field['name'])} is {column.tag}")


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
    context = node.get("ai_context")
    synonyms = context.get("synonyms") or [] if isinstance(context, dict) else []
    return Term(
        id=term_id,
        name=name,
        kind=kind,
        definition=" ".join(str(node.get("description", "")).split())[:500],
        synonyms=tuple(str(s)[:100] for s in synonyms[:20]),
    )


class SemanticStore:
    """One source's certified terms, reloaded when the file changes. A reload runs outside
    the lock that serves terms, so searches keep the previous version while it runs."""

    def __init__(self, path: Path, catalog: Catalog) -> None:
        self._path = path
        self._catalog = catalog
        self._lock = threading.Lock()
        self._reloading = False
        self._checked = 0.0
        self._terms: tuple[Term, ...] = load_terms(path, catalog)  # must start valid
        self._loaded: tuple[int, int] | None = self._version()

    def _version(self) -> tuple[int, int]:
        info = self._path.stat()
        return info.st_mtime_ns, info.st_size

    def terms(self) -> tuple[Term, ...]:
        with self._lock:
            now = time.monotonic()
            due = not self._reloading and now - self._checked >= _RELOAD_CHECK_SECONDS
            if due:
                self._checked, self._reloading = now, True
        if due:
            try:
                self._reload_if_changed()
            finally:
                with self._lock:
                    self._reloading = False
        with self._lock:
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
            terms = load_terms(self._path, self._catalog)
        except InvalidModel as exc:
            # Keep serving the previous version.
            log.error("semantic_model_reload_failed", path=str(self._path), error=str(exc))
            return
        with self._lock:
            self._terms = terms
        log.info("semantic_model_reloaded", path=str(self._path), terms=len(terms))

    def search(self, query: str, limit: int) -> list[Term]:
        words = set(_WORD.findall(query.lower()))
        scored = [(term.score(words), term.id, term) for term in self.terms()]
        return [term for score, _, term in sorted(scored, key=lambda s: (-s[0], s[1])) if score][
            :limit
        ]
