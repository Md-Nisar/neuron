# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Every statement is parsed and checked before it reaches a database (ADR 0016 decision 4).

Ported from `nl2data-ref/guard.py` with the P0 fix (#654); DG-01.06, #683. Fails closed:

- exactly one statement, and it is a read query (`SELECT`, set operations, plain CTEs);
- no DML or DDL anywhere (so no data-modifying CTEs), no `INTO`, no locking clause, no
  recursive CTE, no command the parser does not understand;
- every function on an allowlist, every cast to an allow-listed type; `age` only with two
  arguments (Postgres resolves them to timestamps), and `~` only with a written pattern that
  tests whether text is a number. `LIKE`, `ILIKE` and `SIMILAR TO` were already allowed, so the
  narrow `~` keeps the change small rather than closing a channel;
- every relation in the source's catalog: system schemas never, unqualified names never;
- every column resolved against the catalog, and none left out of that check; untagged or
  `free_text` text columns denied;
  `pii` columns denied, or under the `mask` policy only counted (`COUNT`, `COUNT(DISTINCT)`),
  so their values are never returned, filtered, joined or grouped;
- `LIMIT` set to at most `max_rows + 1`, and the SQL that runs re-emitted without comments.

The database role stays the boundary (decision 5); this is defence in depth. The reason codes
are for the audit log only: callers get `validation_failed`.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cached_property

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, build_scope, traverse_scope
from sqlglot.schema import MappingSchema

DIALECT = "postgres"
MAX_SQL_CHARS = 10_000
MAX_TABLES = 8

_FORBIDDEN_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Into,
    exp.Lock,
    exp.Copy,
)

# What an analytics question needs. Extend deliberately and only after review: every addition
# is a potential side channel.
_ALLOWED_FUNCTIONS = frozenset(
    {
        # aggregates
        *("SUM", "COUNT", "AVG", "MIN", "MAX", "STDDEV", "STDDEV_POP", "STDDEV_SAMP"),
        *("VARIANCE", "VAR_POP", "VAR_SAMP", "PERCENTILE_CONT", "PERCENTILE_DISC", "MEDIAN"),
        # conditionals, nulls, casts
        *("CASE", "IF", "COALESCE", "NULLIF", "GREATEST", "LEAST", "CAST", "TRY_CAST"),
        # math
        *("ABS", "ROUND", "CEIL", "FLOOR", "POWER", "SQRT", "LN", "LOG", "EXP", "MOD", "SIGN"),
        *("DIV", "SAFE_DIVIDE"),
        # strings
        *("LOWER", "UPPER", "TRIM", "LTRIM", "RTRIM", "LENGTH", "SUBSTRING", "CONCAT"),
        *("REPLACE", "LEFT", "RIGHT", "STARTS_WITH", "SPLIT_PART"),
        # dates
        *("CURRENT_DATE", "CURRENT_TIMESTAMP", "EXTRACT", "DATE_TRUNC", "TIMESTAMP_TRUNC"),
        *("DATE_ADD", "DATE_SUB", "DATE_DIFF", "DATEDIFF", "TS_OR_DS_ADD", "TS_OR_DS_TO_DATE"),
        *("TO_DATE", "STR_TO_DATE", "DATE", "TIME_TO_STR", "LAST_DAY"),
        # window
        *("ROW_NUMBER", "RANK", "DENSE_RANK", "NTILE", "LAG", "LEAD", "FIRST_VALUE"),
        *("LAST_VALUE", "PERCENT_RANK", "CUME_DIST"),
    }
)

# The same allowlist as an engine is told it, in the names PostgreSQL uses (a test checks that
# the validator takes each one).
FUNCTIONS_TEXT = (
    "SUM, COUNT, AVG, MIN, MAX, STDDEV, VARIANCE, PERCENTILE_CONT, PERCENTILE_DISC, COALESCE, "
    "NULLIF, GREATEST, LEAST, ABS, ROUND, CEIL, FLOOR, POWER, SQRT, LN, EXP, MOD, SIGN, LOWER, "
    "UPPER, TRIM, LENGTH, SUBSTRING, CONCAT, REPLACE, LEFT, RIGHT, SPLIT_PART, CURRENT_DATE, "
    "EXTRACT, DATE_TRUNC, TO_CHAR, TO_DATE, ROW_NUMBER, RANK, DENSE_RANK, NTILE, LAG, LEAD, "
    "FIRST_VALUE, LAST_VALUE"
)

# The characters of a pattern that tests whether text is a number: digits, `\d`, a literal
# point, ranges, anchors, groups, quantifiers, alternation, and a sign, colon or comma.
_NUMBER_PATTERN = re.compile(r"(?:\\[d.]|[0-9\[\]^$+*?(){},|:.\-])+")
_MAX_PATTERN_CHARS = 100

# A cast to `regclass`, `regproc` and the like looks names up in the system catalog.
_ALLOWED_CAST_TYPES = frozenset(
    {
        *(exp.DataType.Type.SMALLINT, exp.DataType.Type.INT, exp.DataType.Type.BIGINT),
        *(exp.DataType.Type.DECIMAL, exp.DataType.Type.FLOAT, exp.DataType.Type.DOUBLE),
        *(exp.DataType.Type.TEXT, exp.DataType.Type.VARCHAR, exp.DataType.Type.CHAR),
        *(exp.DataType.Type.DATE, exp.DataType.Type.TIMESTAMP, exp.DataType.Type.TIMESTAMPTZ),
        *(exp.DataType.Type.BOOLEAN, exp.DataType.Type.INTERVAL),
    }
)

_SYSTEM_SCHEMAS = frozenset({"pg_catalog", "information_schema", "pg_toast"})
# Untagged columns are usable only with one of these types; any other type (text, json, arrays,
# user-defined) needs a tag, so a new column is denied until someone classifies it.
# A size or precision, as in `numeric(12,2)` or `timestamp(3) with time zone`, does not change
# what a type holds.
_TYPE_MODIFIER = re.compile(r"\(\s*\d+\s*(?:,\s*\d+\s*)?\)")
_UNTAGGED_TYPES = frozenset(
    {
        *("smallint", "int", "integer", "bigint", "int2", "int4", "int8", "numeric", "decimal"),
        *("real", "double precision", "float4", "float8", "boolean", "bool", "date"),
        *("timestamp", "timestamptz", "timestamp with time zone", "timestamp without time zone"),
    }
)


class Rejection(StrEnum):
    PARSE = "parse"
    TOO_LONG = "too_long"
    MULTI_STATEMENT = "multi_statement"
    NOT_READ_QUERY = "not_read_query"
    FORBIDDEN_NODE = "forbidden_node"
    RECURSIVE_CTE = "recursive_cte"
    FUNCTION_NOT_ALLOWED = "function_not_allowed"
    CAST_NOT_ALLOWED = "cast_not_allowed"
    TOO_MANY_TABLES = "too_many_tables"
    TABLE_FUNCTION = "table_function"
    SYSTEM_SCHEMA = "system_schema"
    FORBIDDEN_TABLE = "forbidden_table"
    UNKNOWN_IDENTIFIER = "unknown_identifier"
    FREE_TEXT_COLUMN = "free_text_column"
    PII_COLUMN = "pii_column"
    WHOLE_ROW = "whole_row"
    UNCHECKED_COLUMNS = "unchecked_columns"
    ROW_LIMIT = "row_limit"  # its LIMIT or FETCH is not a plain number of rows
    NOT_GROUPED = "not_grouped"  # found by the database, not here (`executor.NotGrouped`)
    UNUSED_JOIN = "unused_join"  # it joins a table and uses none of it (`valuecheck.unused_join`)
    BLANK_DATE = "blank_date"  # it limits a date none of its rows has (`valuecheck.blank_date`)
    NO_YEAR = "no_year"  # the question names one, the SQL holds none (`valuecheck.leaves_out_year`)
    INTERNAL = "internal"


class Tag(StrEnum):
    CATEGORY = "category"  # a text column whose values may be returned
    FREE_TEXT = "free_text"
    PII = "pii"


class PiiPolicy(StrEnum):
    DENY = "deny"
    MASK = "mask"  # counted only, never returned


@dataclass(frozen=True)
class Column:
    type: str
    tag: Tag | None = None


@dataclass(frozen=True)
class Catalog:
    """What one source lets the gateway query: `"schema.table"` -> column name -> `Column`."""

    tables: Mapping[str, Mapping[str, Column]]
    pii: PiiPolicy = PiiPolicy.DENY

    def schema(self) -> dict[str, object]:
        nested: dict[str, dict[str, dict[str, str]]] = {}
        for name, columns in self.tables.items():
            schema, table = name.split(".", 1)
            nested.setdefault(schema, {})[table] = {c: col.type for c, col in columns.items()}
        return dict(nested)

    @cached_property
    def mapping_schema(self) -> MappingSchema:
        """sqlglot's schema of `schema()`, built once per catalog (DG-06): building it was most
        of a validation on a wide catalog. Qualifying only reads it; its own lookup caches are
        filled with the same values whichever thread fills them."""
        return MappingSchema(self.schema(), dialect=DIALECT)


_KEY = secrets.token_bytes(32)  # per process: a statement validated here runs only here


def _mac(source_id: str, text: str) -> bytes:
    return hmac.new(_KEY, f"{source_id}\0{text}".encode(), hashlib.sha256).digest()


class ValidatedSql:
    """SQL this module passed for one source. The executor runs nothing else (DG-01.07): a
    changed text, or a statement validated for another source, fails `made_for`."""

    __slots__ = ("_mac", "source_id", "sql")

    def __init__(self, sql: str, source_id: str, mac: bytes) -> None:
        if not hmac.compare_digest(mac, _mac(source_id, sql)):
            raise TypeError("only the validator creates ValidatedSql")
        self.sql, self.source_id, self._mac = sql, source_id, mac

    def made_for(self, source_id: str) -> bool:
        return self.source_id == source_id and hmac.compare_digest(
            self._mac, _mac(source_id, self.sql)
        )


def received(sql: str, source_id: str) -> ValidatedSql:
    """A statement the parent process checked with `made_for` before sending it. For `child.py`
    only, which has no other way to be given SQL (DG-05.04)."""
    return ValidatedSql(sql, source_id, _mac(source_id, sql))


@dataclass(frozen=True)
class Verdict:
    statement: ValidatedSql | None = None
    reason: Rejection | None = None
    tables: tuple[str, ...] = ()  # the catalog tables the statement reads
    counted: tuple[str, ...] = ()  # `table.column` of `pii` columns it only counts
    # Per output column, a name built only from registry column names and function names
    # (`labels`), or None; empty when the statement's outputs could not be named.
    labels: tuple[str | None, ...] = ()
    detail: str = field(default="", compare=False)  # for the audit log, never the caller

    @property
    def ok(self) -> bool:
        return self.reason is None

    @property
    def sql(self) -> str | None:
        return self.statement.sql if self.statement else None


def _reject(reason: Rejection, detail: str = "") -> Verdict:
    # The detail can hold text the model wrote: printable characters only, bounded.
    return Verdict(
        reason=reason, detail="".join(c if c.isprintable() else "?" for c in detail[:120])
    )


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _fold(identifier: exp.Identifier) -> str:
    """As Postgres folds a name: unquoted ASCII letters to lower case, nothing else."""
    name = str(identifier.this)
    return name if identifier.quoted else name.translate(_ASCII_LOWER)


def _allowed_in_one_form(node: exp.Func, name: str) -> bool:
    """Functions allowed only in the form an analytics question needs (EVAL-03, DG-02.22)."""
    # An age between two timestamps. `age` with one argument also takes an `xid`, which would
    # read transaction ids.
    if name == "AGE":
        return isinstance(node, exp.Anonymous) and len(node.expressions) == 2
    # `~`: whether text holds a number, against a written pattern of digits and number syntax.
    # Any argument beyond the text and the pattern, such as a flag, fails closed.
    extra = (v for k, v in node.args.items() if k not in ("this", "expression"))
    if type(node) is exp.RegexpLike and all(v in (None, False) for v in extra):
        pattern = node.expression
        return (
            isinstance(pattern, exp.Literal)
            and pattern.is_string
            and len(pattern.this) <= _MAX_PATTERN_CHARS
            and _NUMBER_PATTERN.fullmatch(pattern.this) is not None
        )
    return False


def _function_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        name = str(node.name)
        # `ſum` upper-cases to SUM in Python; Postgres would call a different function.
        return name.upper() if name.isascii() else ""
    return node.sql_name().upper()


def _table_name(table: exp.Table) -> str:
    parts = (table.args.get(k) for k in ("catalog", "db", "this"))
    return ".".join(_fold(p) for p in parts if isinstance(p, exp.Identifier))


def validate(sql: str, catalog: Catalog, *, max_rows: int, source_id: str = "") -> Verdict:
    """The SQL to run on `source_id`, re-emitted and limited, or why it was refused."""
    if len(sql) > MAX_SQL_CHARS:
        return _reject(Rejection.TOO_LONG)
    if "\0" in sql:  # libpq would cut the text at a NUL
        return _reject(Rejection.PARSE, "NUL")
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except (SqlglotError, RecursionError) as exc:
        return _reject(Rejection.PARSE, type(exc).__name__)
    if len(statements) != 1:
        return _reject(Rejection.MULTI_STATEMENT, str(len(statements)))
    try:
        return _checked(statements[0], catalog, max_rows, source_id)
    except Exception as exc:  # noqa: BLE001 - any surprise from the parser fails closed
        return _reject(Rejection.INTERNAL, type(exc).__name__)


def _checked(statement: exp.Expr, catalog: Catalog, max_rows: int, source_id: str) -> Verdict:
    counted: set[str] = set()
    tree = _qualified(statement, catalog, counted)
    if isinstance(tree, Verdict):
        return tree
    limited = _limited(tree, max_rows + 1)
    if isinstance(limited, Verdict):
        return limited
    emitted = limited.sql(dialect=DIALECT, comments=False)
    # Writing the SQL can rewrite it (a `SEMI JOIN`, a `QUALIFY`), so the text is checked too.
    again = _qualified(sqlglot.parse_one(emitted, read=DIALECT), catalog, counted)
    if isinstance(again, Verdict):
        return again
    tables = {_table_name(t) for t in tree.find_all(exp.Table) if not _is_cte_reference(t)}
    return Verdict(
        statement=ValidatedSql(emitted, source_id, _mac(source_id, emitted)),
        tables=tuple(sorted(tables)),
        counted=tuple(sorted(counted)),
        labels=labels(tree),
    )


def _qualified(tree: exp.Expr, catalog: Catalog, counted: set[str]) -> exp.Query | Verdict:
    """The statement with every name resolved, or why it was refused."""
    if not isinstance(tree, exp.Query):
        return _reject(Rejection.NOT_READ_QUERY, type(tree).__name__)
    refused = _check_nodes(tree) or _check_tables(tree, catalog)
    if refused:
        return refused
    try:
        tree = qualify(
            tree, schema=catalog.mapping_schema, dialect=DIALECT, validate_qualify_columns=True
        )
    except (OptimizeError, SqlglotError) as exc:
        return _reject(Rejection.UNKNOWN_IDENTIFIER, str(exc))
    # Checked again on the qualified tree: the names checked are the names emitted.
    return (
        _check_whole_rows(tree)
        or _check_tables(tree, catalog)
        or _check_columns(tree, catalog, counted)
        or tree
    )


_AGGREGATES: dict[type[exp.Expr], str] = {
    exp.Count: "count",
    exp.Sum: "sum",
    exp.Avg: "avg",
    exp.Min: "min",
    exp.Max: "max",
}
# A closed set: the unit is the engine's text, so no other one becomes part of a name.
_DATE_UNITS = frozenset({"year", "quarter", "month", "week", "day", "hour"})
_LABEL = re.compile(r"[a-z][a-z0-9_]{0,62}")
_MAX_DEPTH = 8
_MAX_NAME_BYTES = 63


def labels(tree: exp.Query) -> tuple[str | None, ...]:
    """A name for each output column of a qualified statement, from what it reads, never from
    an alias: `d.name AS department` is `name`, `COUNT(x.employee_id) AS resignations` is
    `count_employee_id`, `COUNT(*)` is `count`, and a date truncated to a month, or its month
    extracted, is `month_exit_date`. A column read through a CTE or subquery is
    followed to its base column. Anything else, or a name that is not a plain lower-case
    identifier, is None. Empty when the statement is not one `SELECT`."""
    try:
        scope = build_scope(tree)
        if scope is None or not isinstance(tree, exp.Select):
            return ()
        return tuple(_label(s.unalias(), scope, 0) for s in tree.selects)
    except Exception:  # noqa: BLE001 - a name is optional: anything unexpected names nothing
        return ()


def _label(node: exp.Expr, scope: Scope, depth: int) -> str | None:
    if depth > _MAX_DEPTH:
        return None
    while isinstance(node, (exp.Round, exp.Cast, exp.Paren, exp.Distinct)):
        node = node.this if not isinstance(node, exp.Distinct) else node.expressions[0]
    name: str | None = None
    if isinstance(node, exp.Column):
        source = next(iter(_sources_of(scope, node.table)), None)
        if isinstance(source, exp.Table):
            name = node.name
        elif isinstance(source, Scope) and isinstance(source.expression, exp.Select):
            inner = [s for s in source.expression.selects if s.alias_or_name == node.name]
            if len(inner) == 1:
                name = _label(inner[0].unalias(), source, depth + 1)
    elif type(node) in _AGGREGATES:
        argument = node.this
        if isinstance(argument, exp.Star):
            name = _AGGREGATES[type(node)]
        elif argument is not None:
            inner_name = _label(argument, scope, depth + 1)
            name = f"{_AGGREGATES[type(node)]}_{inner_name}" if inner_name else None
    elif isinstance(node, (exp.DateTrunc, exp.TimestampTrunc, exp.Extract)):
        extract = isinstance(node, exp.Extract)
        unit_node = node.this if extract else node.args.get("unit")
        unit = unit_node.name.lower() if isinstance(unit_node, exp.Expr) else ""
        inner_name = _label(node.expression if extract else node.this, scope, depth + 1)
        name = f"{unit}_{inner_name}" if inner_name and unit in _DATE_UNITS else None
    return name if name is not None and _LABEL.fullmatch(name) else None


def _check_nodes(tree: exp.Expr) -> Verdict | None:
    for node in tree.walk():
        # `OPERATOR(schema.op)` can call any function; `schema.fn(...)` and `(row).field`
        # reach past the allowlist and the column checks.
        if isinstance(node, (*_FORBIDDEN_NODES, exp.Operator, exp.Dot)):
            return _reject(Rejection.FORBIDDEN_NODE, type(node).__name__)
        # Python and Postgres fold non-ASCII case differently (`K`, the Kelvin sign).
        if isinstance(node, exp.Identifier) and not node.quoted and not str(node.this).isascii():
            return _reject(Rejection.FORBIDDEN_NODE, "non-ASCII identifier")
        # Postgres cuts a longer name short, so two names that differ here are one there.
        if isinstance(node, exp.Identifier) and len(str(node.this).encode()) > _MAX_NAME_BYTES:
            return _reject(Rejection.FORBIDDEN_NODE, "long identifier")
        if isinstance(node, exp.Join) and node.method.upper() == "NATURAL":
            return _reject(Rejection.FORBIDDEN_NODE, "natural join")
        if isinstance(node, exp.With) and node.args.get("recursive"):
            return _reject(Rejection.RECURSIVE_CTE)
        if isinstance(node, exp.ObjectIdentifier) or (
            isinstance(node, exp.DataType) and node.this not in _ALLOWED_CAST_TYPES
        ):
            return _reject(Rejection.CAST_NOT_ALLOWED, node.sql(dialect=DIALECT))
        # sqlglot models AND, OR, XOR and EXISTS as functions; they are operators (P0 F4, #654).
        if isinstance(node, exp.Func) and not isinstance(node, (exp.Connector, exp.Exists)):
            name = _function_name(node)
            if name not in _ALLOWED_FUNCTIONS and not _allowed_in_one_form(node, name):
                # As PostgreSQL writes it: sqlglot calls STRING_AGG "group_concat", and an engine
                # told that name repeats the call (#1020, A4).
                written = re.match(r"[A-Z_]+(?=\()", node.sql(dialect=DIALECT))
                return _reject(
                    Rejection.FUNCTION_NOT_ALLOWED, (written[0] if written else name).lower()
                )
    return None


def _check_tables(tree: exp.Expr, catalog: Catalog) -> Verdict | None:
    tables = [t for t in tree.find_all(exp.Table) if not _is_cte_reference(t)]
    if len(tables) > MAX_TABLES:
        return _reject(Rejection.TOO_MANY_TABLES, str(len(tables)))
    for table in tables:
        if not table.name:
            return _reject(Rejection.TABLE_FUNCTION)
        if table.db.translate(_ASCII_LOWER) in _SYSTEM_SCHEMAS:
            return _reject(Rejection.SYSTEM_SCHEMA, _table_name(table))
        if _table_name(table) not in catalog.tables:
            return _reject(Rejection.FORBIDDEN_TABLE, _table_name(table))
        # `complaints AS c(a, b)` renames the table's columns, so a denied one could take an
        # allowed one's name.
        if table.alias_column_names:
            return _reject(Rejection.FORBIDDEN_NODE, "column aliases")
    return None


def _is_cte_reference(table: exp.Table) -> bool:
    """Whether an unqualified name means a CTE visible at that point, as Postgres scopes it: a
    query's body sees all its CTEs; a CTE's body sees only the CTEs written before it (and
    never itself, since recursive CTEs are refused). Otherwise the name is a real relation."""
    if table.args.get("db") is not None or not isinstance(table.this, exp.Identifier):
        return False
    name = _fold(table.this)
    node: exp.Expr = table
    while (parent := node.parent) is not None:
        if isinstance(parent, exp.With) and isinstance(node, exp.CTE):
            earlier = parent.expressions[: parent.expressions.index(node)]
            if name in {_fold(cte.args["alias"].this) for cte in earlier}:
                return True
        elif isinstance(parent, exp.Query) and node is not parent.args.get("with_"):
            with_ = parent.args.get("with_")
            if with_ is not None and name in {
                _fold(c.args["alias"].this) for c in with_.expressions
            }:
                return True
        node = parent
    return False


def _check_whole_rows(tree: exp.Expr) -> Verdict | None:
    # Postgres reads a bare table name (`SELECT c`, `c::text`) or `c.*` as a whole row: every
    # column. After qualify has expanded projection stars, only a bare `COUNT(*)` may remain.
    for node in tree.walk():
        if isinstance(node, exp.TableColumn) or (
            isinstance(node, exp.Star) and not isinstance(node.parent, exp.Count)
        ):
            return _reject(Rejection.WHOLE_ROW)
    return None


def readable(column: Column) -> bool:
    """Whether a column's values may be read at all: never `free_text`, nor an untagged column
    of a type that could hold free text."""
    if column.tag is Tag.FREE_TEXT:
        return False
    if column.tag is not None:
        return True
    kind = " ".join(_TYPE_MODIFIER.sub(" ", column.type).lower().split())
    return kind in _UNTAGGED_TYPES


def _check_columns(tree: exp.Expr, catalog: Catalog, counted: set[str]) -> Verdict | None:
    scopes = traverse_scope(tree)
    if _has_unscoped(tree, scopes):
        return _reject(Rejection.UNCHECKED_COLUMNS)
    for scope in scopes:
        for column in scope.columns:
            if _names_output(column):
                continue  # `ORDER BY total`: an output column, already checked
            sources = _sources_of(scope, column.table) if column.table else []
            if not sources:
                return _reject(Rejection.UNKNOWN_IDENTIFIER, column.sql(dialect=DIALECT))
            # Every table the name could mean, not only the nearest: sqlglot also lists names
            # Postgres cannot see from there (`(VALUES (k.x)) AS k`, a CTE not in the FROM).
            for source in sources:
                if not isinstance(source, exp.Table):
                    continue  # a CTE or subquery: its own scope checks the base columns
                table = catalog.tables.get(_table_name(source))
                if table is None:
                    return _reject(Rejection.FORBIDDEN_TABLE, _table_name(source))
                info = table.get(column.name)
                if info is None:
                    # Postgres reads `k.to_jsonb` as `to_jsonb(k)`, the whole row, when table `k`
                    # has no such column. A CTE or subquery names its columns as it likes, so one
                    # called `k` with a column `to_jsonb` must not hide that. A nearer table can.
                    if source is sources[0] or not isinstance(sources[0], exp.Table):
                        return _reject(Rejection.UNKNOWN_IDENTIFIER, column.name)
                    continue
                if not readable(info):
                    return _reject(Rejection.FREE_TEXT_COLUMN, column.name)
                if info.tag is Tag.PII:
                    if not (catalog.pii is PiiPolicy.MASK and _counted(column)):
                        return _reject(Rejection.PII_COLUMN, column.name)
                    counted.add(f"{_table_name(source)}.{column.name}")
    return None


def _has_unscoped(tree: exp.Expr, scopes: list[Scope]) -> bool:
    """Whether part of the statement is in no scope, so that its columns would go unchecked.

    sqlglot gives none to a subquery in the LIMIT, OFFSET or ORDER BY of a set operation, nor to
    the ORDER BY of a query in parentheses, `(SELECT ...) ORDER BY x`, where Postgres reads `x` as
    a column of the query inside."""
    queries = {id(scope.expression) for scope in scopes}
    columns = {id(column) for scope in scopes for column in scope.columns}
    return (
        any(id(select) not in queries for select in tree.find_all(exp.Select))
        or any(subquery.args.get("order") for subquery in tree.find_all(exp.Subquery))
        or any(
            id(column) not in columns and not _names_output(column)
            for column in tree.find_all(exp.Column)
        )
    )


def _names_output(column: exp.Column) -> bool:
    """Postgres reads a bare `ORDER BY name` or `DISTINCT ON (name)` as an output column; anywhere
    else (inside an expression, in `GROUP BY`, in a window) the same name is an input column and
    must be checked."""
    holder, clause = column.parent, column.parent.parent if column.parent else None
    if column.table or not (
        isinstance(holder, exp.Ordered)
        or (isinstance(clause, exp.Distinct) and holder is clause.args.get("on"))
    ):
        return False
    query = clause.parent if clause is not None else None
    return isinstance(query, (exp.Select, exp.SetOperation)) and column.name in {
        s.alias_or_name for s in query.selects
    }


def _sources_of(scope: Scope | None, name: str) -> list[exp.Expression | Scope]:
    """What `name` stands for in this scope and in each one around it, nearest first: a
    correlated column belongs to an outer scope."""
    found: list[exp.Expression | Scope] = []
    while scope is not None:
        if name in scope.sources:
            found.append(scope.sources[name])
        scope = scope.parent
    return found


def _counted(column: exp.Column) -> bool:
    parent = column.parent
    if isinstance(parent, exp.Distinct):
        parent = parent.parent
    return isinstance(parent, exp.Count)


def _limited(tree: exp.Query, cap: int) -> exp.Query | Verdict:
    """The statement with its own `LIMIT` or `FETCH`, at most `cap`. One that is not a plain number
    of rows is refused: widened to the cap, "the top 3" would come back as `cap` rows."""
    limit = tree.args.get("limit")
    rows = cap
    if limit is not None:
        options = limit.args.get("limit_options")
        if options is not None and (options.args.get("with_ties") or options.args.get("percent")):
            return _reject(Rejection.ROW_LIMIT)
        if isinstance(limit, exp.Fetch):
            value = limit.args.get("count") or exp.Literal.number(1)  # `FETCH FIRST ROW ONLY`
        else:
            value = limit.expression
        value = value.unnest()  # `LIMIT (3)`
        if isinstance(value, exp.Literal) and value.is_int:
            rows = min(int(value.this), cap)
        elif not isinstance(value, exp.Null) and value.name.upper() != "ALL":
            return _reject(Rejection.ROW_LIMIT)
    return tree.limit(rows)  # replaces any LIMIT or FETCH the statement had
