# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""`query_metric` compiled from a source's Ossie model, without a model call (ADR 0016
decisions 6 and 7, amendment A5; DG-02.01, #758).

The request names a certified metric and certified dimensions; the SQL comes from the
model file and the request only:

- each table is aliased by its dataset's name, and every column is qualified by one;
- joins follow declared relationships only, from the `from` side to a `to` side keyed by its
  whole primary key, so a join never multiplies rows; a dataset is joined along its one
  shortest path from the metric's dataset, and two shortest paths are refused as ambiguous;
- filters and a time grain or range are refused until their part of the story lands.

The result is SQL text for the validator, which checks it like any other statement before it
runs. Same request, same model: byte-identical SQL.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from neuron_agent.data_gateway.contract import QueryMetricRequest, ReasonCode, Status
from neuron_agent.data_gateway.semantic import Model, ModelField, Relationship
from neuron_agent.data_gateway.validator import DIALECT

MAX_EXPRESSION_CHARS = 2_000


@dataclass(frozen=True)
class Compiled:
    sql: str
    refs: tuple[str, ...]  # the certified terms the statement uses, metric first


@dataclass(frozen=True)
class Refused:
    status: Status
    reason: ReasonCode
    unknown: str | None = None  # a term the model does not certify, for clarification


class _Refuse(Exception):
    def __init__(self, refused: Refused) -> None:
        self.refused = refused


def _invalid() -> _Refuse:
    return _Refuse(Refused(Status.NO_ANSWER, ReasonCode.INVALID_REQUEST))


def compile_metric(request: QueryMetricRequest, model: Model) -> Compiled | Refused:
    """The statement for `request`, or why there is none."""
    try:
        return _compile(request, model)
    except _Refuse as refusal:
        return refusal.refused


def _compile(request: QueryMetricRequest, model: Model) -> Compiled:
    if request.filters or request.time_grain is not None or request.time_range is not None:
        raise _invalid()  # filters and time come next (DG-02.01, second part)
    metric = model.metrics.get(request.metric) if request.metric in model.certified else None
    if metric is None:
        raise _Refuse(
            Refused(Status.NEEDS_CLARIFICATION, ReasonCode.AMBIGUOUS_METRIC, request.metric)
        )
    base, measure = _measure(metric.dataset, metric.sql, model)
    paths = _paths(base, model)
    refs = [request.metric]

    def field(term_id: str) -> ModelField:
        found = model.fields.get(term_id) if term_id in model.certified else None
        if found is None:
            raise _Refuse(Refused(Status.NEEDS_CLARIFICATION, ReasonCode.AMBIGUOUS_TERM, term_id))
        if found.dataset not in paths:
            raise _Refuse(Refused(Status.NO_ANSWER, ReasonCode.OUT_OF_SCOPE))
        if paths[found.dataset] is None:
            raise _Refuse(Refused(Status.NEEDS_CLARIFICATION, ReasonCode.AMBIGUOUS_TERM, term_id))
        if term_id not in refs:
            refs.append(term_id)
        return found

    if len(set(request.dimensions)) != len(request.dimensions):
        raise _invalid()
    dimensions = [field(d) for d in request.dimensions]
    grouped = [exp.alias_(_column(d), d.name, quoted=True) for d in dimensions]
    names = [g.alias for g in grouped] + [metric.name]
    if len(set(names)) != len(names):
        raise _invalid()

    joined = _joins([model.fields[r].dataset for r in refs[1:]], paths)
    select = exp.select(*grouped, exp.alias_(measure, metric.name, quoted=True)).from_(
        _table(model, base)
    )
    for relationship in joined:
        on = exp.and_(
            *(
                exp.EQ(
                    this=_qualified(
                        relationship.from_dataset, _column_of(model, relationship.from_dataset, a)
                    ),
                    expression=_qualified(
                        relationship.to_dataset, _column_of(model, relationship.to_dataset, b)
                    ),
                )
                for a, b in relationship.pairs
            )
        )
        select = select.join(_table(model, relationship.to_dataset), on=on, join_type="left")
    if grouped:
        keys = [g.this.copy() for g in grouped]
        select = select.group_by(*keys).order_by(*(k.copy() for k in keys))
    select = select.limit(request.limit)
    return Compiled(select.sql(dialect=DIALECT), tuple(refs))


def _measure(dataset: str | None, sql: str | None, model: Model) -> tuple[str, exp.Expr]:
    """The metric's dataset and its expression with every column qualified by a dataset.

    A metric is one aggregate over one dataset's columns: no subquery, window, clause or column
    from elsewhere, so a slip in the model cannot return row-level values."""
    if sql is None or len(sql) > MAX_EXPRESSION_CHARS:
        raise _Refuse(Refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED))
    try:
        parsed = sqlglot.parse_one(f"SELECT {sql}", dialect=DIALECT)
    except (SqlglotError, RecursionError):
        raise _Refuse(Refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED)) from None
    clauses = {key for key, value in parsed.args.items() if value} - {"expressions"}
    expressions = parsed.expressions if isinstance(parsed, exp.Select) and not clauses else []
    if (
        len(expressions) != 1
        or any(isinstance(n, exp.Query | exp.Subquery | exp.Window) for n in expressions[0].walk())
        or not any(isinstance(n, exp.AggFunc) for n in expressions[0].walk())
    ):
        raise _Refuse(Refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED))
    measure = expressions[0]
    columns = list(measure.find_all(exp.Column))
    if any(c.args.get("db") or c.args.get("catalog") for c in columns):
        raise _Refuse(Refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED))
    named = {c.table for c in columns if c.table}
    if dataset is None:  # model level: every column names its dataset, and only one is named
        if len(named) != 1 or any(not c.table for c in columns):
            raise _Refuse(Refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED))
        dataset = next(iter(named))
    if named - {dataset} or dataset not in model.datasets:
        raise _Refuse(Refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED))
    for column in columns:
        if column.name not in model.datasets[dataset].columns:
            raise _Refuse(Refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED))
        column.set("table", exp.to_identifier(dataset, quoted=True))
        column.set("this", exp.to_identifier(column.name, quoted=True))
    return dataset, measure


def _paths(base: str, model: Model) -> dict[str, tuple[Relationship, ...] | None]:
    """Each dataset reachable from `base` along many-to-one relationships: its one shortest
    path, or None when there are two or more."""
    keyed = [
        r
        for r in model.relationships
        if r.from_dataset in model.datasets
        and r.to_dataset in model.datasets
        and {b for _, b in r.pairs} == set(model.datasets[r.to_dataset].primary_key)
        and len(r.pairs) == len(model.datasets[r.to_dataset].primary_key)
    ]
    depth = {base: 0}
    count = {base: 1}
    path: dict[str, tuple[Relationship, ...]] = {base: ()}
    queue = deque([base])
    while queue:
        here = queue.popleft()
        for r in keyed:
            if r.from_dataset != here:
                continue
            there = r.to_dataset
            if there not in depth:
                depth[there], count[there], path[there] = depth[here] + 1, 0, (*path[here], r)
                queue.append(there)
            if depth[there] == depth[here] + 1:
                count[there] += count[here]
    return {d: (path[d] if count[d] == 1 else None) for d in depth}


def _joins(
    datasets: list[str], paths: dict[str, tuple[Relationship, ...] | None]
) -> list[Relationship]:
    """The relationships to join, each once, in the order the datasets need them."""
    joined: list[Relationship] = []
    for dataset in datasets:
        for relationship in paths[dataset] or ():
            if relationship not in joined:
                joined.append(relationship)
    return joined


def _column(target: ModelField) -> exp.Column:
    return _qualified(target.dataset, target.column)


def _qualified(dataset: str, column: str) -> exp.Column:
    return exp.column(column, table=dataset, quoted=True)


def _column_of(model: Model, dataset: str, field_name: str) -> str:
    return model.fields[f"{dataset}.{field_name}"].column


def _table(model: Model, dataset: str) -> exp.Table:
    schema, name = model.datasets[dataset].table.split(".", 1)
    return exp.table_(name, db=schema, alias=exp.to_identifier(dataset, quoted=True))
