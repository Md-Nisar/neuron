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
raw columns, expressions or values. Metric expressions are not checked here (only whether one may
be shown in the engine prompt, `_shown`, DG-02.21): anything that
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
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any, Literal

import jsonschema
import sqlglot
import structlog
import yaml  # type: ignore[import-untyped]
from sqlglot import exp
from sqlglot.errors import SqlglotError

from neuron_agent.data_gateway.validator import DIALECT, Catalog, Column, Tag, readable

SPEC_VERSION = "0.3.0.dev0"
_SCHEMA = Path(__file__).with_name("ossie") / f"ossie-schema-{SPEC_VERSION}.json"
_MAX_BYTES = 1024 * 1024
_RELOAD_CHECK_SECONDS = 5.0
_WORD = re.compile(r"[a-z0-9]+")
_COLUMN = re.compile(r"[a-z_][a-z0-9_]{0,62}")
MAX_STORED_VALUES = 100  # per field: a longer list is not a short category
MAX_STORED_CHARS = 20_000  # every listed value of the model, in every engine prompt
_MAX_UNKNOWN = 1e15  # a number that stands for "not known"; also refuses NaN and infinity
_UNKNOWN_KINDS: dict[str, type | tuple[type, ...]] = {
    "String": str,
    "Integer": int,
    "Decimal": (int, float),
    "Float": (int, float),
}
MAX_SHOWN_EXPRESSION = 500  # per metric, in every engine prompt (DG-02.21)
_STORED = re.compile(
    r"[\w.,;:&'()/+-](?:[\w .,;:&'()/+-]{0,98}[\w.,;:&'()/+-])?"
)  # a stored value the engine prompt may quote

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
    # DG-02.16: every value a short category field stores, as the data owner lists them, so the
    # engine can match a name written differently (case, commas) to the one stored value.
    values: tuple[str, ...] = ()
    # DG-02.28: `values` again, under each value of the term `by` they belong to, when the data
    # owner lists them so: products have near-identical issue names.
    by: str = ""
    groups: tuple[tuple[str, tuple[str, ...]], ...] = ()
    # DG-02.28: "schema.table.column", when a field is not named as its column is: the engine
    # wrote the field's name into its SQL.
    column: str = ""
    # DG-02.24: the values this field stores for "not known" (0, "-"), as the data owner lists them:
    # the engine otherwise reads a weight of 0 as a weight.
    unknown: tuple[str | int | float, ...] = ()
    # DG-02.21: a metric's SQL expression, as the data owner wrote it, so the engine sees how a
    # certified metric is computed (a rate was refused as `not_in_data`); "" unless it is one
    # plain expression over readable, non-personal columns of the model (`_shown`), since it goes
    # to the engine's prompt beside a schema that leaves such columns out.
    expression: str = ""

    def score(self, words: set[str]) -> int:
        name = set(_WORD.findall(self.name.lower().replace("_", " ")))
        synonyms = set(_WORD.findall(" ".join(self.synonyms).lower()))
        definition = set(_WORD.findall(self.definition.lower()))
        return 3 * len(words & name) + 2 * len(words & synonyms) + len(words & definition)


@dataclass(frozen=True)
class ModelField:
    """A dataset's field: one plain column of the dataset's table (`_check_field`)."""

    dataset: str
    name: str
    column: str
    datatype: str | None
    is_time: bool


@dataclass(frozen=True)
class ModelDataset:
    name: str
    table: str  # "schema.table", a registry table
    primary_key: tuple[str, ...]  # field names
    columns: frozenset[str]  # the registry columns of `table`


@dataclass(frozen=True)
class ModelMetric:
    """A metric's expression, unchecked: `metrics.py` compiles it and the validator checks it.
    `dataset` is None for a model-level metric."""

    dataset: str | None
    name: str
    sql: str | None  # None when the expression is not a plain `sql` string


@dataclass(frozen=True)
class Relationship:
    from_dataset: str
    to_dataset: str
    pairs: tuple[tuple[str, str], ...]  # (from field, to field)


@dataclass(frozen=True)
class Model:
    """What `query_metric` compiles from: every dataset, field, metric and relationship of the
    model, keyed by term id, and the ids it certifies."""

    datasets: Mapping[str, ModelDataset]
    fields: Mapping[str, ModelField]
    metrics: Mapping[str, ModelMetric]
    relationships: tuple[Relationship, ...]
    certified: frozenset[str]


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
    return load(path, catalog)[0]


def load(path: Path, catalog: Catalog) -> tuple[tuple[Term, ...], Model]:
    """The certified terms and the model at `path`, or `InvalidModel` for any problem."""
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


def _certified(model: dict[str, Any], catalog: Catalog) -> tuple[tuple[Term, ...], Model]:
    datasets = {d["name"]: d for d in model["datasets"]}
    if len(datasets) != len(model["datasets"]):
        raise InvalidModel("duplicate dataset name")
    terms: dict[str, Term] = {}
    parts: dict[str, ModelDataset] = {}
    fields_by_id: dict[str, ModelField] = {}
    metrics_by_id: dict[str, ModelMetric] = {}

    def shown(sql: str | None, dataset: str | None) -> str:
        return _shown(sql, dataset, parts, catalog)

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
        parts[name] = ModelDataset(
            name, dataset["source"], tuple(dataset.get("primary_key", [])), frozenset(columns)
        )
        for field in fields.values():
            _check_field(name, field, columns)
            term = _term(f"{name}.{field['name']}", field["name"], "dimension", field)
            column = field["expression"]["sql"]
            named = "" if column == term.name else f"{dataset['source']}.{column}"
            add(replace(term, column=named))
            dimension = field.get("dimension")
            fields_by_id[f"{name}.{field['name']}"] = ModelField(
                name,
                field["name"],
                field["expression"]["sql"],
                field.get("datatype"),
                isinstance(dimension, dict) and dimension.get("is_time") is True,
            )
        for metric in metrics.values():
            add(_metric_term(f"{name}.{metric['name']}", name, metric, metrics_by_id, shown))
    for relationship in model.get("relationships", []):
        for side, keys in (("from", "from_columns"), ("to", "to_columns")):
            dataset = datasets.get(relationship[side])
            declared = {f["name"] for f in (dataset or {}).get("fields", [])}
            if dataset is None or not set(relationship[keys]) <= declared:
                raise InvalidModel(f"relationship {_name(relationship['name'])} is unresolved")
        if len(relationship["from_columns"]) != len(relationship["to_columns"]):
            # Not dropped: a metric across it would fail later, far from the cause.
            raise InvalidModel(f"relationship {_name(relationship['name'])} pairs no columns")
    for metric in model.get("metrics", []):
        add(_metric_term(metric["name"], None, metric, metrics_by_id, shown))
    certified = _certified_names(model)
    unknown = certified - set(terms)
    if unknown:
        raise InvalidModel(f"certified term not in the model: {_name(min(unknown))}")
    stored, groups = _ungrouped(_extension(model, "stored_values"))
    for term_id, values in _listed(stored, "stored_values", _is_stored).items():
        field = fields_by_id.get(term_id)
        tag = catalog.tables[parts[field.dataset].table][field.column].tag if field else None
        if term_id not in certified or field is None or field.datatype != "String":
            raise InvalidModel(f"stored values for {_name(term_id)}: not a certified text field")
        if tag is not Tag.CATEGORY:
            raise InvalidModel(f"stored values for {_name(term_id)}: not a category")
        terms[term_id] = replace(terms[term_id], values=values)
    for term_id, (by, grouped) in groups.items():
        if by not in certified or not {name for name, _ in grouped} <= set(terms[by].values):
            raise InvalidModel(f"stored values for {_name(term_id)}: not by a term's stored values")
        terms[term_id] = replace(terms[term_id], by=by, groups=grouped)
    for term_id, values in _listed(
        _extension(model, "unknown_values"),
        "unknown_values",
        lambda v: v == "" or _is_stored(v) or _is_number(v),
    ).items():
        field = fields_by_id.get(term_id)
        kind = _UNKNOWN_KINDS.get(field.datatype or "") if field else None
        if term_id not in certified or kind is None:
            raise InvalidModel(f"unknown values for {_name(term_id)}: not a certified field")
        if not all(isinstance(v, kind) for v in values):
            raise InvalidModel(f"unknown values for {_name(term_id)}: not of the field's type")
        terms[term_id] = replace(terms[term_id], unknown=values)
    for term_id in sorted(certified & set(fields_by_id)):
        # A text value is checked against the caller's rows only in a category column.
        field = fields_by_id[term_id]
        tag = catalog.tables[parts[field.dataset].table][field.column].tag
        if field.datatype == "String" and tag is not Tag.CATEGORY:
            raise InvalidModel(f"certified text field {_name(term_id)} is not a category")
    listed = (
        v
        for term in terms.values()
        for v in (*term.values, *term.unknown, *(v for _, group in term.groups for v in group))
    )
    if sum(len(str(v)) for v in listed) > MAX_STORED_CHARS:
        raise InvalidModel("stored and unknown values: too long in all")
    relationships = tuple(
        Relationship(
            r["from"], r["to"], tuple(zip(r["from_columns"], r["to_columns"], strict=True))
        )
        for r in model.get("relationships", [])
    )
    shape = Model(parts, fields_by_id, metrics_by_id, relationships, frozenset(certified))
    return tuple(terms[name] for name in sorted(certified)), shape


def _metric_term(
    term_id: str,
    dataset: str | None,
    node: dict[str, Any],
    metrics: dict[str, ModelMetric],
    shown: Callable[[str | None, str | None], str],
) -> Term:
    """A metric's term, with the SQL expression the engine may be shown, and its entry in
    `metrics`. Datasets are added first, so a model-level metric sees them all."""
    metrics[term_id] = metric = _metric(dataset, node)
    term = _term(term_id, node["name"], "metric", node)
    return replace(term, expression=shown(metric.sql, dataset))


def _shown(
    sql: str | None, dataset: str | None, parts: Mapping[str, ModelDataset], catalog: Catalog
) -> str:
    """`sql` on one line, when it is one expression with no subquery or window whose every
    column is a readable, non-personal column of its dataset's table; else "". Never more than
    `MAX_SHOWN_EXPRESSION` characters."""
    if not sql or len(sql) > MAX_SHOWN_EXPRESSION:
        return ""
    try:
        parsed = sqlglot.parse_one(f"SELECT {sql}", dialect=DIALECT)
    except (SqlglotError, RecursionError):
        return ""
    clauses = {key for key, value in parsed.args.items() if value} - {"expressions"}
    if not isinstance(parsed, exp.Select) or clauses or len(parsed.expressions) != 1:
        return ""
    measure = parsed.expressions[0]
    if any(isinstance(n, exp.Query | exp.Subquery | exp.Window) for n in measure.walk()):
        return ""
    for column in measure.find_all(exp.Column):
        part = parts.get(column.table or dataset or "")
        if column.args.get("db") or column.args.get("catalog") or part is None:
            return ""
        found = catalog.tables[part.table].get(column.name)
        if found is None or not readable(found) or found.tag is Tag.PII:
            return ""
    return " ".join(sql.split())


def _metric(dataset: str | None, node: dict[str, Any]) -> ModelMetric:
    expression = node.get("expression")
    sql = expression.get("sql") if isinstance(expression, dict) else None
    return ModelMetric(dataset, node["name"], sql if isinstance(sql, str) else None)


def _check_field(dataset: str, field: dict[str, Any], columns: Mapping[str, Column]) -> None:
    """A field is one plain column of its table that the registry lets callers see."""
    expression = field["expression"]
    sql = expression.get("sql") if isinstance(expression, dict) else None
    column = columns.get(sql) if isinstance(sql, str) and _COLUMN.fullmatch(sql) else None
    if column is None:
        raise InvalidModel(f"field {_name(dataset)}.{_name(field['name'])} is not a column")
    if column.tag in {Tag.PII, Tag.FREE_TEXT}:
        raise InvalidModel(f"field {_name(dataset)}.{_name(field['name'])} is {column.tag}")


def _extension(model: dict[str, Any], key: str) -> dict[Any, Any]:
    entries = [
        e for e in model.get("nonportable_extensions", []) if e.get("vendor_name") == "neuron"
    ]
    listed = entries[0].get("data", {}).get(key, {}) if entries else {}
    if not isinstance(listed, dict):
        raise InvalidModel(f"{key} must map field ids to lists of values")
    return listed


_Groups = tuple[tuple[str, tuple[str, ...]], ...]


def _ungrouped(listed: dict[Any, Any]) -> tuple[dict[Any, Any], dict[Any, tuple[str, _Groups]]]:
    """`listed` with each `{by: <term id>, values: {<its value>: [...]}}` entry as one plain list
    of its distinct values, and those entries' terms and groups (DG-02.28)."""
    plain, grouped = dict(listed), {}
    for term_id, entry in listed.items():
        if not isinstance(entry, dict):
            continue
        by, values = entry.get("by"), entry.get("values")
        if (
            set(entry) != {"by", "values"}
            or not isinstance(by, str)
            or not isinstance(values, dict)
        ):
            raise InvalidModel(f"stored values for {_name(term_id)}: not grouped by a term")
        groups = _listed(values, "stored_values", _is_stored)
        plain[term_id] = list(dict.fromkeys(v for group in groups.values() for v in group))
        grouped[term_id] = (by, tuple(groups.items()))
    return plain, grouped


def _listed(
    listed: dict[Any, Any], key: str, valid: Callable[[object], bool]
) -> dict[str, tuple[Any, ...]]:
    """`listed`, each entry checked to be a short list of `valid` values."""
    found: dict[str, tuple[Any, ...]] = {}
    for term_id, values in listed.items():
        if not (
            isinstance(term_id, str)
            and isinstance(values, list)
            and 0 < len(values) <= MAX_STORED_VALUES
            and all(valid(v) for v in values)
            and len(set(values)) == len(values)
        ):
            raise InvalidModel(f"{key} for {_name(str(term_id))}: not short plain values")
        found[term_id] = tuple(values)
    return found


def _is_stored(value: object) -> bool:
    return isinstance(value, str) and _STORED.fullmatch(value) is not None


def _is_number(value: object) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and abs(value) <= _MAX_UNKNOWN
    )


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
        # The version is read before the file, so a change made while it loads is seen later.
        self._loaded: tuple[int, int] | None = self._version()
        self._terms, self._model = load(path, catalog)  # must start valid

    def _version(self) -> tuple[int, int]:
        info = self._path.stat()
        return info.st_mtime_ns, info.st_size

    def terms(self) -> tuple[Term, ...]:
        return self.current()[0]

    def model(self) -> Model:
        return self.current()[1]

    def current(self) -> tuple[tuple[Term, ...], Model]:
        """The terms and the model of one version, reloading first if the file changed."""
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
            return self._terms, self._model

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
            terms, model = load(self._path, self._catalog)
        except InvalidModel as exc:
            # Keep serving the previous version.
            log.error("semantic_model_reload_failed", path=str(self._path), error=str(exc))
            return
        with self._lock:
            self._terms, self._model = terms, model
        log.info("semantic_model_reloaded", path=str(self._path), terms=len(terms))

    def search(self, query: str, limit: int) -> list[Term]:
        words = set(_WORD.findall(query.lower()))
        scored = [(term.score(words), term.id, term) for term in self.terms()]
        return [term for score, _, term in sorted(scored, key=lambda s: (-s[0], s[1])) if score][
            :limit
        ]
