# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""`query_metric` compiled from a source's Ossie model, without a model call (ADR 0016
decisions 6 and 7, amendment A5; DG-02.01, #758).

The request names a certified metric, certified dimensions and filters; the SQL comes from the
model file and the request only:

- each table is aliased by its dataset's name, and every column is qualified by one;
- joins follow declared relationships only, from the `from` side to a `to` side keyed by its
  whole primary key, so a join never multiplies rows; a dataset is joined along its one
  shortest path from the metric's dataset, and two shortest paths are refused as ambiguous;
- the time grain and range apply to the certified time field nearest the metric's dataset,
  counted in whole days with both ends included;
- each filter value becomes a typed literal node (`FilterOp` is closed), never text spliced in;
  a text field takes only `eq` and `in`, so the exact-value check covers every text value;
- a measure filter compares the metric's own expression to one number in a `HAVING`, before the
  limit, so "which are over 20?" returns every such group, or shows that the list was cut.

The result is SQL text for the validator, which checks it like any other statement before it
runs. Same request, same model: byte-identical SQL.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import date

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from neuron_agent.data_gateway.contract import (
    FilterOp,
    MeasureFilter,
    MetricFilter,
    QueryMetricRequest,
    ReasonCode,
    Status,
)
from neuron_agent.data_gateway.semantic import Model, ModelField, Relationship
from neuron_agent.data_gateway.validator import DIALECT

MAX_EXPRESSION_CHARS = 2_000
_MAX_TEXT = 200
_MAX_NUMBER = 1e15
_COMPARE = {
    FilterOp.EQ: exp.EQ,
    FilterOp.NE: exp.NEQ,
    FilterOp.LT: exp.LT,
    FilterOp.LTE: exp.LTE,
    FilterOp.GT: exp.GT,
    FilterOp.GTE: exp.GTE,
}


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
    time = None
    if request.time_grain is not None or request.time_range is not None:
        time = field(_time_field(model, paths))
    if time is not None and request.time_grain is not None:
        # "By month" is often asked as the date field and a grain: the grain says how to group it.
        if time in dimensions:
            del grouped[dimensions.index(time)]
        truncated = exp.func("DATE_TRUNC", exp.Literal.string(request.time_grain), _day(time))
        grouped.append(exp.alias_(_as_date(truncated), time.name, quoted=True))
    names = [g.alias for g in grouped] + [metric.name]
    if len(set(names)) != len(names):
        raise _invalid()
    conditions = [_condition(field(f.dimension), f) for f in request.filters]
    if time is not None and request.time_range is not None:
        start, end = request.time_range.start, request.time_range.end
        if start > end:
            raise _invalid()
        # Whole days, both ends included, whether the field is a date or a timestamp.
        conditions.append(exp.Between(this=_day(time), low=_date(start), high=_date(end)))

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
    if conditions:
        select = select.where(exp.and_(*conditions))
    if grouped:
        keys = [g.this.copy() for g in grouped]
        order = [k.copy() for k in keys]
        if request.time_grain is None:
            # Largest first, so the limit keeps the top groups: ordered by key, a ranking over
            # more groups than the limit returned the alphabetical first ones (demo evaluation).
            order.insert(0, exp.Ordered(this=measure.copy(), desc=True, nulls_first=False))
        select = select.group_by(*keys).order_by(*order)
        if request.measure_filter is not None:
            select = select.having(_over(measure, request.measure_filter))
    elif request.measure_filter is not None:  # one figure, not a list of groups to keep from
        raise _invalid()
    select = select.limit(request.limit + 1)  # one over, so the executor can see a cut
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


def _time_field(model: Model, paths: dict[str, tuple[Relationship, ...] | None]) -> str:
    """The certified time field nearest the metric's dataset."""
    nearest: dict[int, list[str]] = {}
    for term_id, f in model.fields.items():
        route = paths.get(f.dataset)
        if f.is_time and term_id in model.certified and route is not None:
            nearest.setdefault(len(route), []).append(term_id)
    if not nearest:
        raise _Refuse(Refused(Status.NO_ANSWER, ReasonCode.OUT_OF_SCOPE))
    closest = nearest[min(nearest)]
    if len(closest) > 1:
        raise _Refuse(Refused(Status.NEEDS_CLARIFICATION, ReasonCode.AMBIGUOUS_TERM))
    return closest[0]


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


def _condition(target: ModelField, f: MetricFilter) -> exp.Expr:
    """One filter. A text field takes only `eq` and `in`: the exact-value check covers those, so
    a misspelt value is reported as not in the data instead of matching everything."""
    column = _column(target)
    if target.datatype == "String" and f.op not in {FilterOp.EQ, FilterOp.IN}:
        raise _invalid()
    if f.op in _COMPARE:
        if isinstance(f.value, list):
            raise _invalid()
        return _COMPARE[f.op](this=column, expression=_literal(target, f.value))
    if not isinstance(f.value, list) or not f.value:
        raise _invalid()
    values = [_literal(target, v) for v in f.value]
    if f.op is FilterOp.BETWEEN:
        if len(values) != 2:
            raise _invalid()
        return exp.Between(this=column, low=values[0], high=values[1])
    inside = exp.In(this=column, expressions=values)
    return inside if f.op is FilterOp.IN else exp.Not(this=inside)


def _over(measure: exp.Expr, f: MeasureFilter) -> exp.Expr:
    if abs(f.value) >= _MAX_NUMBER:
        raise _invalid()
    compare = _COMPARE[FilterOp(f.op)]
    return compare(this=exp.paren(measure.copy()), expression=exp.Literal.number(f.value))


def _literal(target: ModelField, value: str | int | float | bool) -> exp.Expr:
    """`value` as a literal of the field's type, or a refusal when it is not one."""
    kind = target.datatype
    if kind == "String" and isinstance(value, str):
        if 0 < len(value) <= _MAX_TEXT and value.isprintable() and "\\" not in value:
            return exp.Literal.string(value)
    elif kind == "Boolean" and isinstance(value, bool):
        return exp.Boolean(this=value)
    elif kind == "Integer" and isinstance(value, int) and not isinstance(value, bool):
        if abs(value) < 2**63:
            return exp.Literal.number(value)
    elif kind in {"Decimal", "Float"} and isinstance(value, int | float):
        if not isinstance(value, bool) and value == value and abs(value) < _MAX_NUMBER:  # not NaN
            return exp.Literal.number(value)
    elif kind == "Date" and isinstance(value, str):
        try:
            return _date(date.fromisoformat(value))
        except ValueError:
            pass
    raise _invalid()


def _date(value: date) -> exp.Expr:
    return _as_date(exp.Literal.string(value.isoformat()))


def _as_date(node: exp.Expr) -> exp.Expr:
    return exp.Cast(this=node, to=exp.DataType.build("date"))


def _day(target: ModelField) -> exp.Expr:
    return _as_date(_column(target)) if target.datatype != "Date" else _column(target)


def _column(target: ModelField) -> exp.Column:
    return _qualified(target.dataset, target.column)


def _qualified(dataset: str, column: str) -> exp.Column:
    return exp.column(column, table=dataset, quoted=True)


def _column_of(model: Model, dataset: str, field_name: str) -> str:
    return model.fields[f"{dataset}.{field_name}"].column


def _table(model: Model, dataset: str) -> exp.Table:
    schema, name = model.datasets[dataset].table.split(".", 1)
    return exp.table_(name, db=schema, alias=exp.to_identifier(dataset, quoted=True))
