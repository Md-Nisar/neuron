# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The value check: P0's v4, ported (D25, D28; amendment A8; DG-01.09, #686).

Each value an engine says the question depends on is looked up live, under the caller's data
role, through the validator and the executor like any other statement. There is no shared
value index. A value with no visible row refuses the question (`not_in_data`): an empty answer
would be wrong, not zero. When the value's table carries a scope column (`value_scope` in the
sources file, such as `region_id`), the rows found must fall in a scope the caller can see, or
the question is refused (`out_of_scope`); the caller's scopes are read from their own visible
rows, so no lookup runs outside their role. A lookup that cannot be built or run is
inconclusive and refuses nothing, as in P0.

Only columns tagged `category` are searched: a `pii` or `free_text` column never is, so the check
cannot reveal whether a personal value exists.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from enum import StrEnum

from sqlglot import exp

from neuron_agent.data_gateway.engine import NamedValue
from neuron_agent.data_gateway.executor import Rows
from neuron_agent.data_gateway.sources import ValueScope
from neuron_agent.data_gateway.validator import DIALECT, Catalog, Tag

SCOPE_ROWS = 200
MAX_LOOKUPS = 10  # per question: past it, the remaining values are inconclusive
_WORD = re.compile(r"[\w+#.-]+")

# Runs one statement under the caller's role; None when it was refused or failed.
Run = Callable[[str, int], Rows | None]


class Outcome(StrEnum):
    FOUND = "found"
    NOT_IN_DATA = "not_in_data"
    OUT_OF_SCOPE = "out_of_scope"


def check(
    values: Sequence[NamedValue], catalog: Catalog, scope: ValueScope | None, run: Run
) -> Outcome:
    visible: dict[str, set[object] | None] = {}  # scope column -> values the caller sees
    run = _bounded(run, MAX_LOOKUPS)
    for value in values:
        columns = _searchable(value, catalog)
        if not columns:
            continue  # inconclusive
        scoped = [c for c in (scope.columns if scope else ()) if c in catalog.tables[value.table]]
        rows = run(_lookup(value, columns, scoped), 10)
        if rows is None:
            continue
        if not rows.rows:
            return Outcome.NOT_IN_DATA
        for index, column in enumerate(scoped):
            if scope is not None and column not in visible:
                visible[column] = _visible(scope, column, run)
            mine = visible[column]
            if mine is not None and not {row[index] for row in rows.rows} & mine:
                return Outcome.OUT_OF_SCOPE
    return Outcome.FOUND


def _bounded(run: Run, lookups: int) -> Run:
    left = [lookups]

    def bounded(sql: str, limit: int) -> Rows | None:
        if left[0] <= 0:
            return None
        left[0] -= 1
        return run(sql, limit)

    return bounded


def _searchable(value: NamedValue, catalog: Catalog) -> list[str]:
    table = catalog.tables.get(value.table)
    if table is None:
        return []
    return [c for c in value.columns if (column := table.get(c)) and column.tag is Tag.CATEGORY]


def forms(value: NamedValue) -> list[list[str]]:
    """Ways the value may be written, each a list of fragments that must all occur in a row: the
    question's wording, the stored form the engine gave, and the words without a plural "s"."""
    words = [
        w[:-1] if len(w) > 3 and w.lower().endswith("s") and not w.lower().endswith("ss") else w
        for w in _WORD.findall(value.text)
        if len(w) > 1  # a stray letter ("Texas's" -> "s") would match almost any row
    ]
    found = [[value.text], [value.stored] if value.stored else [], words]
    return [f for i, f in enumerate(found) if f and f not in found[:i]]


def _like(fragment: str) -> exp.Expr:
    escaped = fragment.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return exp.Literal.string(f"%{escaped}%")


def _lookup(value: NamedValue, columns: list[str], scoped: list[str]) -> str:
    def anywhere(fragment: str) -> exp.Expr:
        return exp.or_(
            *(exp.ILike(this=exp.column(c), expression=_like(fragment)) for c in columns)
        )

    condition = exp.or_(
        *(exp.and_(*(anywhere(fragment) for fragment in form)) for form in forms(value))
    )
    schema, table = value.table.split(".", 1)
    query = exp.select(*(scoped or ["1"])).from_(exp.table_(table, db=schema)).where(condition)
    if scoped:
        query = query.distinct()
    return query.limit(10).sql(dialect=DIALECT)


def _visible(scope: ValueScope, column: str, run: Run) -> set[object] | None:
    schema, table = scope.visible_in.split(".", 1)
    query = exp.select(column).distinct().from_(exp.table_(table, db=schema))
    rows = run(query.sql(dialect=DIALECT), SCOPE_ROWS)
    if rows is None or rows.truncated:
        return None  # unknown: no scope step for this column
    return {row[0] for row in rows.rows}
