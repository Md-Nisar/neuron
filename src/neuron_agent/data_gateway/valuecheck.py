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
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from enum import StrEnum
from functools import cache, partial
from typing import NamedTuple

import sqlglot
from sqlglot import exp

from neuron_agent.data_gateway.engine import (
    MIN_ATTEMPT,
    Listed,
    Misplaced,
    NamedValue,
    Phrase,
    caller_seconds_left,
)
from neuron_agent.data_gateway.executor import Rows
from neuron_agent.data_gateway.sources import ValueScope
from neuron_agent.data_gateway.validator import DIALECT, Catalog, Tag, readable

SCOPE_ROWS = 200
LOOKUP_ROWS = 10  # an unscoped lookup only asks whether any visible row holds the value
MAX_QUESTION_WORDS = 60  # past it, a refused question is not searched for phrases
MIN_PHRASE = 4  # characters: "in" and "or" are state codes too
MAX_COLUMNS_SEARCHED = 40  # per question, for a value compared with a wrong column
LIVE_DAYS = 7  # rows this new: a period after the newest row is empty, not missing
MAX_LOOKUPS = 10  # per question: past it, the remaining values are inconclusive
# The values of columns that someone chose to list to the model (DG-05.25), for one source.
MAX_LISTED_VALUES, MAX_LISTED_LENGTH = 1000, 200  # per column, and characters of one value
MAX_LISTED_COLUMNS, MAX_LISTED_CHARS = 20, 40_000
LISTING_SECONDS = 5.0  # no further column is read after this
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

    def scopes_of(table: str) -> list[str]:
        return [c for c in (scope.columns if scope else ()) if c in catalog.tables.get(table, {})]

    for value in values:
        # Of `also`, those with a scope column first: only they say whether it is the caller's.
        for table in (value.table, *sorted(value.also, key=lambda t: not scopes_of(t))):
            one, scoped = replace(value, table=table), scopes_of(table)
            columns = _searchable(one, catalog)
            if not columns:
                rows = None
                break
            limit = SCOPE_ROWS if scoped else LOOKUP_ROWS
            rows = run(_lookup(one, columns, scoped, limit), limit)
            if rows is None or rows.truncated or rows.rows:
                break
        if rows is None:  # inconclusive
            continue
        if rows.truncated:
            # Cut: more scopes than one lookup returns, or a row over the byte cap. The scope
            # step cannot judge, and no rows here does not mean the value is absent.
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


def _lookup(value: NamedValue, columns: list[str], scoped: list[str], limit: int) -> str:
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
    return query.limit(limit + 1).sql(dialect=DIALECT)  # one over, so a cut shows


def _visible(scope: ValueScope, column: str, run: Run) -> set[object] | None:
    schema, table = scope.visible_in.split(".", 1)
    query = exp.select(column).distinct().from_(exp.table_(table, db=schema))
    rows = run(query.sql(dialect=DIALECT), SCOPE_ROWS)
    if rows is None or rows.truncated:
        return None  # unknown: no scope step for this column
    return {row[0] for row in rows.rows}


# --- The exact-literal check (DG-01.18, #699) ---------------------------------------------------
# The check above matches a named value loosely, so "student loans" finds "Student loan"; the
# statement may still compare the column with the engine's own spelling and match no row. Each
# string the statement compares with a `category` column, by `=`, `IN` or a `LIKE`/`ILIKE` with no
# wildcard, is looked up as compared, under the caller's role: a string no visible row holds would
# turn into a zero or an empty answer, so the question is refused instead. It also covers values
# the engine did not name.

# Column names that say nothing about what they hold: a product's `name` and a region's `name`
# are different things, so finding a string in one does not make it a value of the other.
_GENERIC = frozenset(
    {
        "name", "title", "label", "type", "status", "category", "code", "value", "kind",
        "description",
    }
)  # fmt: skip


class _Compared(NamedTuple):
    table: str
    column: str
    text: str
    any_case: bool = False  # by ILIKE


def _passes_up_to(node: exp.Expr) -> exp.Expr | None:
    """The CTE `node` is in, or else the statement, when each step up to it is a `WHERE`,
    `HAVING`, inner join or `FROM` of a query reached the same way, or a positive `IN`/`EXISTS`
    in one. None for anything else (OR, NOT, CASE, FILTER, a select list, ALL, a set operation, an
    outer join's optional side), which may hold a string absent from the data."""
    while (above := node.parent) is not None and not isinstance(node, exp.CTE):
        key = node.arg_key
        if isinstance(above, exp.Join):
            if above.side:
                return None
        elif isinstance(above, exp.Select):
            if key not in {"where", "having", "joins", "from_"}:
                return None
            if key in {"from_", "joins"}:
                joins = above.args.get("joins") or []
                later = joins if key == "from_" else joins[(node.index or 0) + 1 :]
                if any(j.side in {"RIGHT", "FULL"} for j in later):
                    return None
        elif isinstance(above, exp.In):
            if key != "query":
                return None
        elif not isinstance(
            above,
            exp.And
            | exp.Paren
            | exp.Where
            | exp.Having
            | exp.From
            | exp.Subquery
            | exp.Exists
            | exp.CTE,
        ):
            return None
        node = above
    return node


def _required_ctes(tree: exp.Expr) -> set[str]:
    """The CTEs with at least one use the statement's rows all pass through, directly or through
    another such CTE (DG-02.26). As with a subquery in `FROM`, a count over no rows is included:
    its zero would come from the absent string. A name two CTEs share is left out, since its uses
    cannot be told apart."""
    names = [cte.alias for cte in tree.find_all(exp.CTE)]
    tops: dict[str, list[exp.Expr]] = {n: [] for n in names if names.count(n) == 1}
    for table in tree.find_all(exp.Table):
        if not table.db and table.name in tops and (top := _passes_up_to(table)) is not None:
            tops[table.name].append(top)
    required: set[str] = set()
    while found := {n for n in tops.keys() - required if _reached(tops[n], required)}:
        required |= found
    return required


def _reached(tops: Sequence[exp.Expr], required: set[str]) -> bool:
    return any(not isinstance(top, exp.CTE) or top.alias in required for top in tops)


def _table_of(column: exp.Column, catalog: Catalog) -> str | None:
    """The catalog table `column` reads, by the nearest query with a source of its name; None for
    a CTE's or a subquery's column, which may be computed, or one that could be two tables'."""
    query = column.find_ancestor(exp.Select)
    while query is not None:
        clauses = [query.args.get("from_"), *(query.args.get("joins") or [])]
        sources = [clause.this for clause in clauses if clause is not None]
        if column.table:
            sources = [source for source in sources if source.alias_or_name == column.table]
        if sources:
            tables = [f"{s.db}.{s.name}" if isinstance(s, exp.Table) else "" for s in sources]
            if any(table not in catalog.tables for table in tables):
                return None
            held = [table for table in tables if column.name in catalog.tables[table]]
            return held[0] if len(held) == 1 else None
        query = query.find_ancestor(exp.Select)
    return None


def _conditions(tree: exp.Expr) -> list[exp.Expr]:
    """The conditions every row of the answer passes through: a `WHERE`, a `HAVING` or an inner
    join's `ON`, in a query reached as `_passes_up_to` and `_required_ctes` say."""
    ctes = _required_ctes(tree)
    found: list[exp.Expr] = []
    for clause in tree.find_all(exp.Where, exp.Having, exp.Join):
        if isinstance(clause, exp.Join):
            # An outer join's ON keeps the rows it does not match.
            condition = None if clause.side else clause.args.get("on")
        else:
            condition = clause.this
        if condition is None:
            continue
        top = _passes_up_to(clause)
        if top is not None and _reached([top], ctes):
            found.append(condition)
    return found


def _parts(condition: exp.Expr, kind: type[exp.Connector]) -> list[exp.Expr]:
    """What `kind` (`AND` or `OR`) joins in `condition`, parentheses aside, left to right."""
    parts, left = [], [condition]
    while left:
        node = left.pop()
        if isinstance(node, exp.Paren):
            left.append(node.this)
        elif isinstance(node, kind):
            left += [node.expression, node.this]
        else:
            parts.append(node)
    return parts


def _leaves(conditions: list[exp.Expr]) -> list[exp.Expr]:
    """The comparisons `AND`, `OR` and parentheses join in `conditions`."""
    left, leaves = list(conditions), []
    while left:
        node = left.pop()
        if isinstance(node, exp.And | exp.Or | exp.Paren):
            left += [node.this] if isinstance(node, exp.Paren) else [node.expression, node.this]
        else:
            leaves.append(node)
    return leaves


def _compared(node: exp.Expr, catalog: Catalog, *, unequal: bool = False) -> list[_Compared]:
    """The strings `node` compares with a `category` column known to be one table's; by `<>` too
    when `unequal`."""
    pairs: list[tuple[exp.Expression, exp.Expression]] = []
    if isinstance(node, exp.EQ) or (unequal and isinstance(node, exp.NEQ)):
        pairs = [(node.this, node.expression), (node.expression, node.this)]
    elif isinstance(node, exp.In):
        pairs = [(node.this, value) for value in node.expressions]
    elif isinstance(node, exp.Like | exp.ILike) and not node.args.get("negate"):  # `NOT LIKE`
        pattern = _string(node.expression)
        if pattern is not None and not re.search(r"[%_\\]", pattern):
            pairs = [(node.this, node.expression)]
    found = []
    for column, value in pairs:
        text = _string(value)
        if not isinstance(column, exp.Column) or text is None:
            continue
        table = _table_of(column, catalog)
        spec = catalog.tables[table].get(column.name) if table is not None else None
        if table is not None and spec is not None and spec.tag is Tag.CATEGORY:
            found.append(_Compared(table, column.name, text, isinstance(node, exp.ILike)))
    return found


def literals(sql: str, catalog: Catalog, *, patterns: bool = False) -> list[tuple[str, str, str]]:
    """`(table, column, string)` for each string compared with `=` or `IN` against a `category`
    column, in a condition every matching row must meet: only under `AND`, in a condition of
    `_conditions`, so never under `OR`, `NOT`, `CASE` or `FILTER`, in an outer join, a set
    operation or a select list, where a string absent from the data can be right. A string under
    `UPPER` or `LOWER` is included as Postgres computes it (`_string`). A column under a function,
    in a pattern, or not known to be one table's (`_table_of`) is not included. With `patterns`, a
    `LIKE` or `ILIKE` with no wildcard counts as `=`."""
    kinds = (exp.EQ, exp.In, exp.Like, exp.ILike) if patterns else (exp.EQ, exp.In)
    found = [
        (one.table, one.column, one.text)
        for condition in _conditions(sqlglot.parse_one(sql, dialect=DIALECT))
        for part in _parts(condition, exp.And)
        if isinstance(part, kinds)
        for one in _compared(part, catalog)
    ]
    return list(dict.fromkeys(found))


def _string(node: exp.Expression) -> str | None:
    """A string literal's text, or the text of `UPPER('…')` or `LOWER('…')` of an ASCII string
    as Postgres computes it (the same for ASCII letters in every locale); else None."""
    if isinstance(node, exp.Literal):
        return str(node.this) if node.is_string else None
    inner = node.this if isinstance(node, exp.Upper | exp.Lower) else None
    if isinstance(inner, exp.Literal) and inner.is_string and str(inner.this).isascii():
        return str(inner.this).upper() if isinstance(node, exp.Upper) else str(inner.this).lower()
    return None


def named(sql: str, catalog: Catalog, *, patterns: bool = False) -> tuple[NamedValue, ...]:
    """The strings `literals` finds, as values for `check` (a verified query's bound values,
    which no engine named). Each is looked up in another table holding its column as a category
    where there is one, such as a reference table (`states`) whose rows show which scope a
    value is in, so a value outside the caller's scope is told from one that does not exist;
    then in the compared table and the others, since a column of the same name need not hold the
    same things."""
    values = []
    for table, column, text in literals(sql, catalog, patterns=patterns):
        others = _elsewhere(table, column, catalog)
        tables = (*others[:1], table, *others[1:])
        values.append(NamedValue(text, text, tables[0], (column,), also=tables[1:]))
    return tuple(values)


def _elsewhere(table: str, column: str, catalog: Catalog) -> list[str]:
    """The other tables with a category column of this name; none for a generic name."""
    if column.lower() in _GENERIC:
        return []
    return sorted(
        t
        for t, columns in catalog.tables.items()
        if t != table and (spec := columns.get(column)) and spec.tag is Tag.CATEGORY
    )


def outside_scope(sql: str, catalog: Catalog, scope: ValueScope, run: Run) -> bool:
    """Whether a string every row must match is only of scopes the caller sees no row of. `check`
    looks strings up one by one and passes those after `MAX_LOOKUPS`, so a total could leave one
    out in silence; here a column's strings share one lookup. A lookup that cannot run refuses
    nothing."""
    strings = literals(sql, catalog)
    if len(strings) < 2:
        return False  # `check` has lookups enough for one
    visible = cache(lambda column: _visible(scope, column, run))
    asked: dict[tuple[str, str], list[str]] = {}
    for table, column, text in strings:
        asked.setdefault((table, column), []).append(text)
    for (table, column), texts in asked.items():
        mine, others = set[object](), set[object]()  # strings in a scope of the caller's, or not
        for name in (*_elsewhere(table, column, catalog), table):
            scoped = [c for c in scope.columns if c in catalog.tables[name]]
            if not scoped or (name == scope.visible_in and not (name == table and others - mine)):
                continue
            schema, short = name.split(".", 1)
            query = (
                exp.select(exp.column(column), *scoped)
                .distinct()
                .from_(exp.table_(short, db=schema))
            )
            query = query.where(exp.column(column).isin(*map(exp.Literal.string, texts)))
            rows = run(query.sql(dialect=DIALECT), SCOPE_ROWS * len(texts))
            if rows is None or rows.truncated:
                continue
            for text in {row[0] for row in rows.rows}:
                seen = [
                    allowed is None or {row[n] for row in rows.rows if row[0] == text} & allowed
                    for n, allowed in enumerate(map(visible, scoped), start=1)
                ]
                (mine if all(seen) else others).add(text)
        if others - mine:
            return True
    return False


def check_literals(sql: str, catalog: Catalog, run: Run) -> Outcome:
    """`NOT_IN_DATA` if a condition every row must meet can match none, because of strings with
    no row the caller can see: one such string under `AND`, or one in every branch of an `OR`.
    A lookup that cannot be built or run refuses nothing, as above."""
    try:
        conditions = _conditions(sqlglot.parse_one(sql, dialect=DIALECT))
    except sqlglot.errors.ParseError:
        return Outcome.FOUND
    run = _bounded(run, MAX_LOOKUPS)
    absent = _absent(catalog, run)
    parts = [part for condition in conditions for part in _parts(condition, exp.And)]
    parts.sort(key=lambda part: isinstance(part, exp.Or))  # last: an OR could use every lookup
    for part in parts:
        if isinstance(part, exp.In):
            dead = _misses_one(_compared(part, catalog), catalog, run, absent)
        else:
            dead = _dead(part, catalog, absent)
        if dead:
            return Outcome.NOT_IN_DATA
    return Outcome.FOUND


def _misses_one(
    compared: list[_Compared], catalog: Catalog, run: Run, absent: Callable[[_Compared], bool]
) -> bool:
    """Whether one of an `IN`'s strings is in no table `absent` looks in, with one lookup a table
    for all of them: one by one, a list longer than `MAX_LOOKUPS` was not checked to its end, and
    a total left a misspelt string out in silence. The strings left are looked up one by one only
    when that cannot tell: a lookup failed or was cut, or returned a value that is none of them."""
    if len(compared) < 2:
        return any(map(absent, compared))
    left, seen, certain = compared, set[str](), True
    for name in [left[0].table, *_elsewhere(left[0].table, left[0].column, catalog)]:
        schema, table = name.split(".", 1)
        column = exp.column(left[0].column)
        query = exp.select(column).distinct().from_(exp.table_(table, db=schema))
        query = query.where(column.isin(*(exp.Literal.string(one.text) for one in left)))
        rows = run(query.sql(dialect=DIALECT), len(left))
        if rows is None or rows.truncated:
            certain = False
        asked, held = {one.text for one in left}, set[str]()
        for value in (str(row[0]) for row in (rows.rows if rows is not None else ())):
            # Not exactly one of them: padded (`char(n)`), or equal by a collation without case.
            same = {value} & asked or {text for text in asked if _loosely(text) == _loosely(value)}
            certain = certain and bool(same)
            held |= same
            seen.add(_loosely(value))
        left = [one for one in left if one.text not in held]
        if not left:
            return False
    if certain and not any(_loosely(one.text) in seen for one in left):
        return True
    return any(map(absent, left))


def _loosely(text: str) -> str:
    return text.rstrip(" ").casefold()


def _dead(
    node: exp.Expr, catalog: Catalog, absent: Callable[[_Compared], bool], *, branch: bool = False
) -> bool:
    """Whether `node` is known to match no row. An `IN` counts as soon as one of its strings is
    absent, since the answer would silently leave it out; in a `branch` of an `OR`, whose strings
    may be spellings to try, only when all are."""
    if len(parts := _parts(node, exp.And)) > 1:
        return any(_dead(part, catalog, absent, branch=branch) for part in parts)
    if len(parts := _parts(node, exp.Or)) > 1:
        return all(_dead(part, catalog, absent, branch=True) for part in parts)
    node = parts[0]
    compared = _compared(node, catalog)
    if branch and isinstance(node, exp.In):
        return 0 < len(compared) == len(node.expressions) and all(map(absent, compared))
    return any(map(absent, compared))


def _absent(catalog: Catalog, run: Run) -> Callable[[_Compared], bool]:
    """Whether a string is known to be in no row the caller can see: in its column, nor in a
    category column of the same name in another table (`_elsewhere`). At most `MAX_LOOKUPS`
    lookups in all."""
    run = _bounded(run, MAX_LOOKUPS)
    known: dict[_Compared, bool] = {}

    def absent(one: _Compared) -> bool:
        if one not in known:
            # The compared table first, then the others: a fact table's rows are filtered by the
            # caller's scope, so a state code with no visible complaint still exists in `states`,
            # and the answer zero is right.
            known[one] = True
            for table in [one.table, *_elsewhere(one.table, one.column, catalog)]:
                if _held(run, table, one) is not False:  # None: inconclusive
                    known[one] = False
                    break
        return known[one]

    return absent


def stored_spelling(sql: str, catalog: Catalog, run: Run, *, names: bool = False) -> str:
    """The statement with each string that is in no row the caller can see replaced by the one
    stored value that differs from it only in letter case or a plural "s" (DG-05.16): 'student
    loans' becomes 'Student loan'. Only from rows the caller can see; with none or several such
    values the string stays. The strings `check_literals` checks come first, then those anywhere
    else (DG-05.29), such as an outer join's `ON`, where a string in no row makes a wrong zero.
    With `names`, 'PayPal' becomes 'Paypal Holdings, Inc' too (DG-05.21)."""
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    run = _bounded(run, MAX_LOOKUPS)
    absent = _absent(catalog, run)
    alike = cache(partial(_spelt_alike, run=run, names=names))  # a repeat costs no lookup
    nodes, changed = _leaves(_conditions(tree)), False
    seen = {id(node) for node in nodes}
    others = tree.find_all(exp.EQ, exp.NEQ, exp.In, exp.Like, exp.ILike)
    nodes += [node for node in others if id(node) not in seen]
    for node in nodes:
        left = caller_seconds_left()
        if id(node) not in seen and left is not None and left <= MIN_ATTEMPT:
            break  # no time to look further
        for one in _compared(node, catalog, unequal=True):
            stored = alike(one) if absent(one) else None
            if stored is not None and _replaced(node, one.text, stored):
                changed = True
    return tree.sql(dialect=DIALECT) if changed else sql


def _replaced(node: exp.Expr, text: str, stored: str) -> bool:
    """Put `stored` where `node` compares `text`, and whether it did. Not in a `LIKE` when it has a
    wildcard: as a pattern it would match other values too."""
    if isinstance(node, exp.Like | exp.ILike) and re.search(r"[%_\\]", stored):
        return False
    sides = [node.this, node.args.get("expression"), *node.expressions]
    same = [side for side in sides if side is not None and _string(side) == text]
    for side in same:
        side.replace(exp.Literal.string(stored))
    return bool(same)


def phrases(question: str, catalog: Catalog, run: Run) -> tuple[Phrase, ...]:
    """The longest phrases of the question that are, spelt alike, a whole value of a `category`
    column in a row the caller can see, and those columns (DG-05.22). One lookup a column.
    None at all when a lookup fails or finds too many: `uses` could not tell that a word of that
    column was left out."""
    words = list(re.finditer(r"\w+", question))
    if len(words) > MAX_QUESTION_WORDS:
        return ()
    held: dict[str, list[str]] = {}
    columns = [
        (table, name)
        for table, specs in sorted(catalog.tables.items())
        for name, spec in specs.items()
        if spec.tag is Tag.CATEGORY and _TEXT.match(spec.type)
    ]
    for table, name in columns[:MAX_COLUMNS_SEARCHED]:
        values = _values_in(question, table, name, run)
        if values is None:
            return ()
        for value in values:
            held.setdefault(_singular(value), []).append(f"{table}.{name}")
    spans = [
        (first.start(), last.end())
        for i, first in enumerate(words)
        for last in words[i:]
        if last.end() - first.start() >= MIN_PHRASE
    ]
    found: dict[tuple[int, int], Phrase] = {}
    for start, end in sorted(spans, key=lambda span: (span[0] - span[1], span[0])):
        held_in = held.get(_singular(question[start:end]))
        if held_in and not any(start < b and a < end for a, b in found):
            found[start, end] = Phrase(question[start:end], tuple(dict.fromkeys(held_in)))
    return tuple(found[span] for span in sorted(found))


def every_value(columns: Sequence[tuple[str, str]], run: Run) -> Listed:
    """All the values of each `(table, column)` (DG-05.25), for `LISTING_SECONDS` at most. A
    column with too many, or one too long, has none here: the model must not take a part for all."""
    until = time.monotonic() + LISTING_SECONDS
    found: dict[tuple[str, str], tuple[str, ...]] = {}
    room = MAX_LISTED_CHARS
    for table, name in columns[:MAX_LISTED_COLUMNS]:
        left = caller_seconds_left()
        if time.monotonic() > until or (left is not None and left <= MIN_ATTEMPT):
            break
        schema, relation = table.split(".", 1)
        column = exp.column(name)
        query = (
            exp.select(column)
            .distinct()
            .from_(exp.table_(relation, db=schema))
            .where(exp.Not(this=exp.Is(this=column.copy(), expression=exp.null())))
            .limit(MAX_LISTED_VALUES + 1)
        )
        rows = run(query.sql(dialect=DIALECT), MAX_LISTED_VALUES)
        values = [] if rows is None or rows.truncated else [row[0] for row in rows.rows]
        texts = tuple(sorted(value for value in values if isinstance(value, str)))
        size = sum(map(len, texts))
        if not texts or len(texts) < len(values) or size > room:
            continue
        if max(map(len, texts)) <= MAX_LISTED_LENGTH:
            found[table, name] = texts
            room -= size
    return found


_TEXT = re.compile(r"text|varchar|character|char|bpchar|citext", re.IGNORECASE)


def _values_in(question: str, table: str, name: str, run: Run) -> list[str] | None:
    """The column's values that the question may hold, a plural "s" aside; `phrases` compares
    them exactly."""
    schema, relation = table.split(".", 1)
    column = exp.column(name)
    stem = exp.Trim(this=column.copy(), expression=exp.Literal.string("sS"), position="TRAILING")
    pattern = exp.Concat(expressions=[exp.Literal.string("%"), stem, exp.Literal.string("%")])
    texts = dict.fromkeys((question.lower(), _singular(question)))
    query = (
        exp.select(column)
        .distinct()
        .from_(exp.table_(relation, db=schema))
        .where(exp.GTE(this=exp.Length(this=column.copy()), expression=exp.convert(MIN_PHRASE)))
        .where(
            exp.or_(
                *(exp.ILike(this=exp.Literal.string(t), expression=pattern.copy()) for t in texts)
            )
        )
        .limit(SCOPE_ROWS + 1)
    )
    rows = run(query.sql(dialect=DIALECT), SCOPE_ROWS)
    if rows is None or rows.truncated:
        return None
    return [row[0] for row in rows.rows if isinstance(row[0], str)]


def uses(sql: str, wanted: Sequence[Phrase], catalog: Catalog) -> bool:
    """Whether every row the statement counts must have each phrase in a column that holds it. It
    may refuse a right statement: only one `SELECT` with no `OR` is taken, each table joined on a
    column of another, and a list of values holds nothing but the phrases. The catalog names no
    keys, so whether the joined columns belong together is not checked."""
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    if len(list(tree.find_all(exp.Select))) != 1 or tree.find(exp.Or, exp.SetOperation):
        return False
    if not all(_is_tied(join) for join in tree.find_all(exp.Join)):
        return False
    texts = {_singular(phrase.text) for phrase in wanted}
    compared = {
        (f"{one.table}.{one.column}", _singular(one.text))
        for condition in _conditions(tree)
        for part in _parts(condition, exp.And)
        if not isinstance(part, exp.In)
        or all(_singular(_string(value) or "") in texts for value in part.expressions)
        for one in _compared(part, catalog)
    }
    return all(any((c, _singular(p.text)) in compared for c in p.held_in) for p in wanted)


def _is_tied(join: exp.Join) -> bool:
    """Whether the join has a condition that a column of its table equals one of another."""
    on = join.args.get("on")
    return on is not None and any(
        isinstance(part, exp.EQ)
        and isinstance(part.this, exp.Column)
        and isinstance(part.expression, exp.Column)
        and part.this.table != part.expression.table
        and join.alias_or_name in (part.this.table, part.expression.table)
        for part in _parts(on, exp.And)
    )


# A year of its own: not part of a longer number, a price, a share or an identifier.
_NAMED_YEAR = re.compile(r"(?<![\w.,$€£₹#-])(?:19|20)\d\d(?![\w%]|[.,]\d)")
# One in the SQL: also at the start of 202601 or 20260131, and not inside another number.
_YEAR_IN_SQL = re.compile(r"(?<!\d)(?:19|20)\d\d(?:(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01])?)?(?!\d)")


def leaves_out_year(question: str, sql: str) -> bool:
    """Whether the question names a year and the statement holds none at all, so its figures are of
    every year (#1020, A14). A label such as `leavers_2026` limits nothing, so it does not count;
    today's date does, and so does any year: "over five years on 31 December 2026" is a limit in
    2021. So it does not notice a year that is only on one part of a figure, or a wrong one."""
    if not _NAMED_YEAR.search(question):
        return False
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    if tree.find(exp.CurrentDate, exp.CurrentTimestamp):
        return False
    labels = {
        node.alias
        for node in tree.find_all(exp.Alias, exp.CTE, exp.Subquery)
        if not (isinstance(node.this, exp.Column) and node.this.name == node.alias)
    }
    for node in tree.find_all(exp.Literal, exp.Column, exp.Table):
        if isinstance(node, exp.Literal):
            holder = node.parent.parent if isinstance(node.parent, exp.Alias) else node.parent
            if isinstance(holder, exp.Select):  # a value it shows, not a limit
                continue
        elif node.name in labels:
            continue
        if _YEAR_IN_SQL.search(node.name):
            return False
    return True


def outside_dates(sql: str, catalog: Catalog, run: Run, today: date) -> bool:
    """Whether a condition every row must meet limits a date column to a period wholly before or
    after the rows the caller can see (DG-05.23): counting them gives a zero that says nothing.
    Each limit is looked up on its own, so a quiet day between other days stays a true zero. A
    period after the newest row counts only when no row is of the last `LIVE_DAYS` days: where rows
    still come in, none today is an answer. A lookup that cannot run refuses nothing."""
    run = _bounded(run, MAX_LOOKUPS)
    known: dict[str, bool | None] = {}
    since = exp.cast(exp.Literal.string(str(today - timedelta(days=LIVE_DAYS))), "date")

    def none_where(table: str, condition: exp.Expr) -> bool | None:
        schema, name = table.split(".", 1)
        source = exp.table_(name, db=schema, quoted=True)
        query = exp.select("1").from_(source).where(condition).limit(1).sql(dialect=DIALECT)
        if query not in known:
            rows = run(query, 1)
            known[query] = None if rows is None else not rows.rows
        return known[query]

    def is_outside(table: str, column: str, limit: exp.Expr) -> bool:
        if not none_where(table, limit):
            return False
        recent = exp.GTE(this=exp.column(column, quoted=True), expression=since)
        return isinstance(limit, exp.LT | exp.LTE) or bool(none_where(table, recent))

    return any(
        is_outside(*limit)
        for condition in _conditions(sqlglot.parse_one(sql, dialect=DIALECT))
        for part in _parts(condition, exp.And)
        for limit in _date_limits(part, catalog)
    )


def unused_join(sql: str) -> str | None:
    """A table the statement joins with a left join and uses nowhere but in that join (#1020, K01).
    It leaves out no row, so a model that wrote one meant to use it: it joined the people who left
    and then counted the active ones, so each department lost 100%. None when a column does not say
    its table, or the rows themselves are counted, as `COUNT(*)` does."""
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    for query in tree.find_all(exp.Select):
        if any(count.find(exp.Column) is None for count in query.find_all(exp.Count)):
            continue
        for join in query.args.get("joins") or []:
            if join.side != "LEFT" or not isinstance(join.this, exp.Table):
                continue
            own = {id(column) for column in join.find_all(exp.Column)}
            # Sorting by a label of the select list uses no table.
            others = [
                c
                for c in query.find_all(exp.Column)
                if id(c) not in own
                and (c.table or c.name not in query.named_selects or not c.find_ancestor(exp.Order))
            ]
            name = join.this.alias_or_name
            if all(c.table and c.table != name for c in others):
                return str(join.this.name)
    return None


def blank_date(sql: str, catalog: Catalog, run: Run, *, limited: bool) -> tuple[str, str] | None:
    """The table and its date column with no date in any row that meets the statement's other
    conditions, while such rows exist (#1020, N08): an overdue course has no `completed_on`, so
    "overdue in 2026" on it is always 0. With `limited`, a column the statement limits to a period;
    without, the only date column of the only table it reads, so that no other could say when.
    Looked up under the caller's role; None also when a lookup cannot run."""
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    parts = [part for one in _conditions(tree) for part in _parts(one, exp.And)]
    read = [f"{table.db}.{table.name}" for table in tree.find_all(exp.Table) if table.db]
    if limited:
        dates = {(table, name) for part in parts for table, name, _ in _date_limits(part, catalog)}
    else:
        dates = {(t, n) for t in read for n, c in catalog.tables[t].items() if _DATED.match(c.type)}
        if len(read) != 1:
            return None
    if len(dates) != 1:
        return None
    ((table, name),) = dates
    if read.count(table) != 1 or not readable(catalog.tables[table][name]):
        return None
    others = [
        part.copy().transform(_without_table)
        for part in parts
        if not part.find(exp.Query, exp.AggFunc, exp.Window)
        and (columns := list(part.find_all(exp.Column)))
        and all(_table_of(c, catalog) == table and c.name != name for c in columns)
    ]
    schema, bare = table.split(".", 1)
    rows = exp.select("1").from_(exp.table_(bare, db=schema, quoted=True)).where(*others).limit(1)
    dated = rows.where(exp.column(name, quoted=True).is_(exp.null()).not_())
    some, none = (run(one.sql(dialect=DIALECT), 1) for one in (rows, dated))
    blank = some and some.rows and none is not None and not none.rows
    return (table, name) if blank else None


def without_date(sql: str, table: str, column: str, catalog: Catalog) -> str:
    """The statement without the conditions every row must meet that are on this one column, but for
    `IS NULL`. Every other condition stays, and so does one on a figure, such as a count of it."""

    def goes(part: exp.Expr) -> bool:
        columns = list(part.find_all(exp.Column))
        return (
            bool(columns)
            and all(c.name == column and _table_of(c, catalog) == table for c in columns)
            and not part.find(exp.Query, exp.AggFunc, exp.Window)
            and not _is_null(part)
        )

    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    for condition in _conditions(tree):
        parts = _parts(condition, exp.And)
        kept = [part for part in parts if not goes(part)]
        if len(kept) < len(parts) and isinstance(condition.parent, exp.Where):
            if kept:
                condition.replace(exp.and_(*kept, copy=True))
            else:
                condition.parent.pop()
    return tree.sql(dialect=DIALECT)


def limits_no_date(sql: str, column: str) -> bool:
    """Whether the statement holds no year and no current date, and a `column` is only shown or
    `IS NULL` in it."""
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    return leaves_out_year("2026", sql) and all(
        isinstance(one.parent, exp.Select | exp.Alias) or _is_null(one.parent)
        for one in tree.find_all(exp.Column)
        if one.name == column
    )


def _is_null(node: exp.Expr | None) -> bool:
    return (
        isinstance(node, exp.Is)
        and isinstance(node.expression, exp.Null)
        and not isinstance(node.parent, exp.Not)
    )


_FLIPPED: dict[type[exp.Expr], type[exp.Binary]] = {
    exp.GT: exp.LT,
    exp.GTE: exp.LTE,
    exp.LT: exp.GT,
    exp.LTE: exp.GTE,
    exp.EQ: exp.EQ,
}


def _date_limits(node: exp.Expr, catalog: Catalog) -> list[tuple[str, str, exp.Expr]]:
    """The table, the column and each limit (`<`, `<=`, `>`, `>=`) that `node` sets to a date
    column by a value no column is in; a `=` and a `BETWEEN` are two."""
    found: list[tuple[str, str, exp.Expr]] = []
    for side, kind, value in _sides(node):
        column = _dated(side)
        table = _table_of(column, catalog) if column is not None else None
        if column is None or table is None or value.find(exp.Column, exp.Query, exp.AggFunc):
            continue
        spec = catalog.tables[table].get(column.name)
        if spec is None or not _DATED.match(spec.type):
            continue
        plain = side.copy().transform(_without_table)
        for one in (exp.GTE, exp.LTE) if kind is exp.EQ else (kind,):
            found.append((table, column.name, one(this=plain.copy(), expression=value.copy())))
    return found


def _sides(node: exp.Expr) -> list[tuple[exp.Expr, type[exp.Binary], exp.Expr]]:
    """What `node` compares, each side first in turn, with the comparison read from it."""
    if isinstance(node, exp.Between):
        return [(node.this, exp.GTE, node.args["low"]), (node.this, exp.LTE, node.args["high"])]
    if isinstance(node, exp.Binary) and (flipped := _FLIPPED.get(type(node))):
        return [(node.this, type(node), node.expression), (node.expression, flipped, node.this)]
    return []


def _without_table(node: exp.Expr) -> exp.Expr:
    return exp.column(node.name, quoted=True) if isinstance(node, exp.Column) else node


_DATED = re.compile(r"date|timestamp", re.IGNORECASE)


def _dated(side: exp.Expr) -> exp.Column | None:
    """The column `side` is, or is the day, the start of the period or the year of."""
    while not isinstance(side, exp.Column):
        if isinstance(side, exp.Extract) and side.name.upper() == "YEAR":
            side = side.expression
        elif isinstance(side, exp.Paren | exp.Date | exp.TimestampTrunc) or (
            isinstance(side, exp.Cast) and _DATED.match(side.to.sql(dialect=DIALECT))
        ):
            side = side.this
        else:
            return None
    return side


def _is_part_of(table: str, columns: Mapping[str, object]) -> bool:
    """Whether a table with these `columns` belongs to `table` by name: `sub_products`, which has a
    `product_id`, to `products`. Without this a product named like a company would find it."""
    name = table.split(".", 1)[1].lower()
    singular = re.sub("ies$", "y", name) if name.endswith("ies") else name.removesuffix("s")
    return f"{singular}_id" in columns


def misplaced(
    sql: str, catalog: Catalog, run: Run, *, names: bool = False
) -> tuple[Misplaced, ...]:
    """The strings `check_literals` checks that no visible row holds in the compared column, though
    a visible row holds them, spelt alike, in another `category` column of that table or of one
    that belongs to it, and which (DG-05.18)."""
    try:
        conditions = _conditions(sqlglot.parse_one(sql, dialect=DIALECT))
    except sqlglot.errors.ParseError:
        return ()
    absent, search = _absent(catalog, run), _bounded(run, MAX_COLUMNS_SEARCHED)
    columns = [
        (table, name)
        for table, specs in sorted(catalog.tables.items())
        for name, spec in specs.items()
        if spec.tag is Tag.CATEGORY
    ]
    found: dict[str, Misplaced] = {}
    for one in [one for node in _leaves(conditions) for one in _compared(node, catalog)]:
        if one.text in found or not absent(one) or _spelt_alike(one, search, names) is not None:
            continue
        held = tuple(
            f"{table}.{name}"
            for table, name in columns
            if name != one.column or table != one.table
            if table == one.table or _is_part_of(one.table, catalog.tables[table])
            if _spelt_alike(_Compared(table, name, one.text), search, names) is not None
        )
        if held:
            found[one.text] = Misplaced(one.text, f"{one.table}.{one.column}", held)
    return tuple(found.values())


def still_asks(first: str, second: str, moved: Sequence[Misplaced], catalog: Catalog) -> bool:
    """Whether the `second` statement asks what the `first` did, but for the columns of the strings
    `moved`: each now compared in a column that holds it, every other string where it was, and the
    same values in the conditions, combined no more loosely. It may refuse a statement that means
    the same; it is there so that a wider question is not answered."""
    before, after = (sqlglot.parse_one(sql, dialect=DIALECT) for sql in (first, second))

    def strings(tree: exp.Expr) -> set[tuple[str, str]]:
        found = (one for node in _leaves(_conditions(tree)) for one in _compared(node, catalog))
        return {(f"{one.table}.{one.column}", _singular(one.text)) for one in found}

    held = {_singular(one.text): one.held_in for one in moved}
    now = strings(after)
    if not all(
        any((column, text) in now for column in held.get(text, (was,)))
        for was, text in strings(before)
    ):
        return False
    old, new = _Filters.of(before), _Filters.of(after)
    return (
        new.values == old.values
        and new.negated == old.negated
        and new.either <= old.either
        and new.loose <= old.loose
    )


class _Filters(NamedTuple):
    """What `still_asks` compares of a statement's conditions."""

    values: set[str]  # every literal, spelt alike, with `true`, `false` and `null`
    negated: set[str]  # those under a `NOT` or `<>`
    either: set[str]  # those under an `OR`
    loose: int  # each `OR`, and each `EXISTS` or join without a condition: they can widen

    @classmethod
    def of(cls, tree: exp.Expr) -> _Filters:
        clauses = [c.args.get("on") if isinstance(c, exp.Join) else c.this for c in _clauses(tree)]
        nodes = [n for c in clauses if c for n in c.find_all(exp.Literal, exp.Boolean, exp.Null)]
        return cls(
            {_value(n) for n in nodes},
            {_value(n) for n in nodes if n.find_ancestor(exp.Not, exp.NEQ)},
            {_value(n) for n in nodes if n.find_ancestor(exp.Or)},
            len(list(tree.find_all(exp.Or, exp.Exists))) + clauses.count(None),
        )


def _clauses(tree: exp.Expr) -> list[exp.Expr]:
    return list(tree.find_all(exp.Where, exp.Having, exp.Join))


def _value(node: exp.Expr) -> str:
    text = node.name if isinstance(node, exp.Literal) else node.sql()
    return _singular(text.strip("%"))


def _singular(text: str) -> str:
    """Lower case, each word of letters without a plural "s"; a code such as `AB12S` keeps it."""
    return re.sub(r"\b([^\W\d_]{3,})(?<!s)s\b", r"\1", text.casefold())


# What a company's registered name adds to the one people use. Left out on purpose: words that make
# it another company, such as "financial" ("General Motors" is not "General Motors Financial") or
# "group" ("United" is not "United Group Inc.").
_COMPANY_FORMS = frozenset(
    "inc incorporated corp corporation co company llc llp lp ltd limited plc pc pllc na"
    " holding holdings intermediate the and us usa".split()
)


def _is_name_of(asked: str, stored: str) -> bool:
    """Whether `stored` is the words `asked`, with nothing after them but company forms."""

    def in_words(text: str) -> list[str]:
        plain = re.sub(r"[.'\u2019]", "", text.casefold())
        return re.findall(r"\w+", plain.replace("national association", "na"))

    words, all_words = in_words(asked), in_words(stored)
    rest = all_words[len(words) :]
    return bool(words) and all_words[: len(words)] == words and _COMPANY_FORMS.issuperset(rest)


def _spelt_alike(one: _Compared, run: Run, names: bool = False) -> str | None:
    """The one stored value that is `one.text` in another letter case or, if there is none, in
    another number or, with `names`, as a company's full name; None when there are several, or too
    many to tell."""
    words = re.findall(r"\w+", _singular(one.text))
    if not words:
        return None
    schema, name = one.table.split(".", 1)
    column = exp.column(one.column)
    query = (
        exp.select(column)
        .distinct()
        .from_(exp.table_(name, db=schema))
        .where(*(exp.ILike(this=column.copy(), expression=_like(word)) for word in words))
        .limit(SCOPE_ROWS + 1)
    )
    rows = run(query.sql(dialect=DIALECT), SCOPE_ROWS)
    if rows is None or rows.truncated:
        return None
    held = [row[0] for row in rows.rows if isinstance(row[0], str)]
    for alike in (str.casefold, _singular):
        if same := [value for value in held if alike(value) == alike(one.text)]:
            return same[0] if len(same) == 1 else None
    same = [value for value in held if names and _is_name_of(one.text, value)]
    return same[0] if len(same) == 1 else None


def _held(run: Run, table: str, one: _Compared) -> bool | None:
    schema, name = table.split(".", 1)
    compare = exp.ILike if one.any_case else exp.EQ
    query = (
        exp.select("1")
        .from_(exp.table_(name, db=schema))
        .where(compare(this=exp.column(one.column), expression=exp.Literal.string(one.text)))
        .limit(1)
    )
    rows = run(query.sql(dialect=DIALECT), 1)
    return None if rows is None else bool(rows.rows)


# --- Every literal, for engines that see rows (C7; DG-03.03, #704) ------------------------------
# Engine T4's writer runs its own probes and sees rows outside the caller's scope (F16). The SQL
# shown with an answer must not carry those rows' values, so every string literal anywhere in its
# statement must be harmless (a date, an interval, a format, one character) or held by a row the
# caller can see in some `category` column (a pattern: matched by such a row, case ignored). Unlike
# the checks above, this one fails closed: a lookup that cannot run, or a statement needing more
# lookups than allowed, raises `Inconclusive`, and `ask` refuses `error`/`internal`.
# Numbers are not checked: a residual risk recorded in the stack's security review.

MAX_EVERY_LITERAL_LOOKUPS = 60
MAX_SHORT_LITERALS = 2  # one-character strings, such as the `'Q'` of a quarter label (D35)
_UNITS = "microsecond|millisecond|second|minute|hour|day|week|month|quarter|year|decade"
_INTERVAL = re.compile(rf"^\d+(\.\d+)?(\s*({_UNITS})s?)?$", flags=re.IGNORECASE)
_UNIT = re.compile(rf"^({_UNITS}|dow|doy|isodow|isoyear|epoch|century)s?$", flags=re.IGNORECASE)
MAX_DATE_LITERALS = 10  # dates carry digits: bound that channel too
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?)?$")
# Common output formats only, as sqlglot writes them (`TO_CHAR(x, 'YYYY-MM')` is `'%Y-%m'`):
# arbitrary directives could spell a value a letter at a time.
_FORMATS = frozenset(
    {
        "%Y", "%m", "%d", "%H", "%b", "%B", "%a", "%A", "%j",
        "%Y-%m", "%Y-%m-%d", "%Y/%m", "%m/%Y", "%b %Y", "%B %Y", "%Y %b", "%Y-%m-%d %H:%M:%S",
        "%H:%M", "%H:%M:%S", "%d/%m/%Y", "%m/%d/%Y",
    }
)  # fmt: skip
_FORMATTING = (exp.TimeToStr, exp.StrToTime, exp.StrToDate)


class Inconclusive(Exception):
    """The check could not decide: fail closed."""


def check_every_literal(sql: str, catalog: Catalog, run: Run) -> Outcome:
    """`NOT_IN_DATA` if a string literal of the statement is neither harmless nor visible to the
    caller in a `category` column; raises `Inconclusive` when it cannot decide."""
    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECT)
    except sqlglot.errors.ParseError as exc:
        raise Inconclusive("unparsed") from exc
    pairs = [
        (table, name)
        for table, columns in sorted(catalog.tables.items())
        for name, spec in columns.items()
        if spec.tag is Tag.CATEGORY
    ]
    _only_plain_strings(tree)
    left = [MAX_EVERY_LITERAL_LOOKUPS]
    checked: set[tuple[str, bool]] = set()
    short = dates = 0
    for literal in tree.find_all(exp.Literal):
        if not literal.is_string:
            continue
        pattern = isinstance(literal.parent, exp.Like | exp.ILike)
        text: str = literal.this
        if _harmless(literal):  # first: `INTERVAL '7 days'` reads as the one character '7'
            continue
        fixed = re.sub(r"\\(.)|[%_]", lambda m: m.group(1) or "", text) if pattern else text
        # The caps count every occurrence, repeats included: the order of two letters, or of a
        # few dates, repeated, would spell a value as a code.
        if len(fixed.strip()) <= 1:  # padded or not: characters spelling a value one at a time
            short += 1
            if short > MAX_SHORT_LITERALS:
                return Outcome.NOT_IN_DATA
            continue
        if _is_date(text):
            dates += 1
            if dates > MAX_DATE_LITERALS:
                return Outcome.NOT_IN_DATA
            continue
        if (text, pattern) in checked:
            continue
        checked.add((text, pattern))
        near = _compared_column(literal)
        ordered = sorted(pairs, key=lambda pair: pair[1] != near)
        if not _visible_anywhere(text, pattern, ordered, run, left):
            return Outcome.NOT_IN_DATA
    return Outcome.FOUND


def _only_plain_strings(tree: exp.Expr) -> None:
    """Fail closed on any string the rules above do not read: `E'…'`, `X'…'`, `N'…'`, `B'…'`,
    `U&'…'` and any other node holding text, except plain literals, names (made neutral by
    `neutral_names`) and date-part units."""
    for node in tree.walk():
        if not isinstance(node.args.get("this"), str):
            continue
        if isinstance(node, exp.Literal | exp.Identifier):
            continue
        if isinstance(node, exp.Var) and _UNIT.match(node.this):
            continue
        raise Inconclusive(f"unchecked string node {type(node).__name__}")


def neutral_names(sql: str, catalog: Catalog) -> str:
    """The statement with every name that is not a catalog schema, table or column renamed `n1`,
    `n2`, …, consistently: an alias, a CTE or a subquery name cannot carry text (C7)."""
    known = {part for table in catalog.tables for part in table.split(".")}
    known |= {column for columns in catalog.tables.values() for column in columns}
    renamed: dict[str, str] = {}
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    for node in tree.find_all(exp.Identifier):
        name: str = node.this if node.quoted else node.this.lower()  # Postgres folds unquoted
        if name in known:
            continue
        if name not in renamed:
            index = len(renamed) + 1
            while f"n{index}" in known or f"n{index}" in renamed.values():
                index += 1
            renamed[name] = f"n{index}"
        node.set("this", renamed[name])
    return tree.sql(dialect=DIALECT)


def with_asker(sql: str, placeholder: str, employee_id: str) -> str | None:
    """The statement with each literal that is `placeholder` replaced by the asker's own id; None
    when one stands anywhere but in `=`, `<>` or `IN`. In a pattern, `_` in an id would match
    other people's."""
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    for literal in list(tree.find_all(exp.Literal)):
        if literal.is_string and literal.this == placeholder:
            if not isinstance(literal.parent, exp.EQ | exp.NEQ | exp.In):
                return None
            literal.set("this", employee_id)
    return tree.sql(dialect=DIALECT)


def exact_division(sql: str) -> str:
    """The statement with no output figure that lost its decimals in a division, as PostgreSQL's
    does between two whole numbers: `SUM(days) / COUNT(*)` gave 0 for 0.86 (#1020, N20). `* 1.0`
    changes no other number, nor an interval."""
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    lossy = [division for division in tree.find_all(exp.Div) if _loses_decimals(division)]
    for division in lossy:
        one = exp.Literal.number("1.0")
        division.set("this", exp.Mul(this=division.this, expression=one))
    return tree.sql(dialect=DIALECT) if lossy else sql


def _loses_decimals(division: exp.Div) -> bool:
    """Whether the quotient is itself a figure the statement gives, or sorts by. Anywhere else a
    whole number can be meant: a median's row, a date plus half a period, a cast to completed
    years. So it can beside a `%` (hours and minutes), in a group, and in a column divided by a
    plain number (`age / 10 * 10`)."""
    divisor = division.expression.unnest()
    if isinstance(divisor, exp.Literal) and division.this.find(exp.AggFunc) is None:
        return False
    node: exp.Expr = division
    while isinstance(node.parent, _KEEPS_FIGURE) and not (
        isinstance(node.parent, exp.Case | exp.If) and node.arg_key == "this"
    ):
        node = node.parent
        if isinstance(node, exp.Mul) and divisor in (node.this.unnest(), node.expression.unnest()):
            return False  # `MAX(age) / 10 * 10`
    if isinstance(node.parent, exp.Order):
        node = node.parent
    select = node.parent
    if not isinstance(select, exp.Select) or select.find_ancestor(exp.Where, exp.Having):
        return False
    if isinstance(divisor, exp.Literal) and select.parent is not None:
        return False  # half the rows, for a median outside
    group = select.args.get("group")
    return not any(one.find(exp.Mod) for one in select.expressions) and (
        group is None or group.find(exp.Div) is None
    )


_KEEPS_FIGURE = (
    exp.Alias,
    exp.Paren,
    exp.Round,
    exp.Coalesce,
    exp.Mul,
    exp.Div,
    exp.Case,
    exp.If,
    exp.Ordered,
)


def _is_date(value: str) -> bool:
    if not _DATE.match(value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _harmless(literal: exp.Literal) -> bool:
    value: str = literal.this
    if isinstance(literal.parent, exp.Interval):
        return bool(_INTERVAL.match(value))
    return isinstance(literal.parent, _FORMATTING) and value in _FORMATS


def _compared_column(literal: exp.Literal) -> str | None:
    parent = literal.parent
    if isinstance(parent, exp.In):
        parent = parent if isinstance(parent.this, exp.Column) else None
    if isinstance(parent, exp.EQ | exp.NEQ | exp.In | exp.Like | exp.ILike):
        for side in (parent.this, parent.args.get("expression")):
            if isinstance(side, exp.Column):
                return side.name
    return None


def _visible_anywhere(
    text: str, pattern: bool, pairs: list[tuple[str, str]], run: Run, left: list[int]
) -> bool:
    for table, column in pairs:
        if left[0] <= 0:
            raise Inconclusive("too many lookups")
        left[0] -= 1
        schema, name = table.split(".", 1)
        condition: exp.Expr = (
            exp.ILike(this=exp.column(column), expression=exp.Literal.string(text))
            if pattern
            else exp.EQ(this=exp.column(column), expression=exp.Literal.string(text))
        )
        query = exp.select("1").from_(exp.table_(name, db=schema)).where(condition).limit(1)
        rows = run(query.sql(dialect=DIALECT), 1)
        if rows is None:
            raise Inconclusive("a lookup did not run")
        if rows.rows:
            return True
    return False
