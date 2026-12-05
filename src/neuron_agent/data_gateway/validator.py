# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Every statement is parsed and checked before it reaches a database (ADR 0016 decision 4).

Ported from `nl2data-ref/guard.py` with the P0 fix (#654); DG-01.06, #683. Fails closed:

- exactly one statement, and it is a read query (`SELECT`, set operations, plain CTEs);
- no DML or DDL anywhere (so no data-modifying CTEs), no `INTO`, no locking clause, no
  recursive CTE, no command the parser does not understand;
- every function on an allowlist, every cast to an allow-listed type;
- every relation in the source's catalog: system schemas never, unqualified names never;
- every column resolved against the catalog; untagged or `free_text` text columns denied;
  `pii` columns denied, or under the `mask` policy only counted (`COUNT`, `COUNT(DISTINCT)`),
  so their values are never returned, filtered, joined or grouped;
- `LIMIT` set to at most `max_rows + 1`, and the SQL that runs re-emitted without comments.

The database role stays the boundary (decision 5); this is defence in depth. The reason codes
are for the audit log only: callers get `validation_failed`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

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


@dataclass(frozen=True)
class Verdict:
    sql: str | None = None
    reason: Rejection | None = None
    detail: str = field(default="", compare=False)  # for the audit log, never the caller

    @property
    def ok(self) -> bool:
        return self.reason is None


def _reject(reason: Rejection, detail: str = "") -> Verdict:
    return Verdict(reason=reason, detail=detail[:120])


def _function_name(node: exp.Func) -> str:
    return (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).upper()


def _table_name(table: exp.Table) -> str:
    """The name as Postgres resolves it: unquoted parts fold to lower case, quoted parts do not."""
    parts = (table.args.get(k) for k in ("catalog", "db", "this"))
    return ".".join(
        p.this if p.quoted else p.this.lower() for p in parts if isinstance(p, exp.Identifier)
    )


def validate(sql: str, catalog: Catalog, *, max_rows: int) -> Verdict:
    """The SQL to run, re-emitted and limited, or why it was refused."""
    if len(sql) > MAX_SQL_CHARS:
        return _reject(Rejection.TOO_LONG)
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except (SqlglotError, RecursionError) as exc:
        return _reject(Rejection.PARSE, type(exc).__name__)
    if len(statements) != 1:
        return _reject(Rejection.MULTI_STATEMENT, str(len(statements)))
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        return _reject(Rejection.NOT_READ_QUERY, type(tree).__name__)
    refused = _check_nodes(tree) or _check_tables(tree, catalog)
    if refused:
        return refused
    try:
        tree = qualify(
            tree, schema=catalog.schema(), dialect=DIALECT, validate_qualify_columns=True
        )
    except (OptimizeError, SqlglotError) as exc:
        return _reject(Rejection.UNKNOWN_IDENTIFIER, str(exc))
    refused = _check_columns(tree, catalog)
    if refused:
        return refused
    return Verdict(sql=_limited(tree, max_rows + 1).sql(dialect=DIALECT, comments=False))


def _check_nodes(tree: exp.Expr) -> Verdict | None:
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            return _reject(Rejection.FORBIDDEN_NODE, type(node).__name__)
        if isinstance(node, exp.With) and node.args.get("recursive"):
            return _reject(Rejection.RECURSIVE_CTE)
        if isinstance(node, exp.ObjectIdentifier) or (
            isinstance(node, exp.DataType) and node.this not in _ALLOWED_CAST_TYPES
        ):
            return _reject(Rejection.CAST_NOT_ALLOWED, node.sql(dialect=DIALECT))
        # sqlglot models AND, OR, XOR and EXISTS as functions; they are operators (P0 F4, #654).
        if isinstance(node, exp.Func) and not isinstance(node, (exp.Connector, exp.Exists)):
            name = _function_name(node)
            if name not in _ALLOWED_FUNCTIONS:
                return _reject(Rejection.FUNCTION_NOT_ALLOWED, name.lower())
    return None


def _check_tables(tree: exp.Expr, catalog: Catalog) -> Verdict | None:
    ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    # Only an unqualified name can mean a CTE: `pg_catalog.pg_shadow` never does.
    tables = [t for t in tree.find_all(exp.Table) if t.db or t.name.lower() not in ctes]
    if len(tables) > MAX_TABLES:
        return _reject(Rejection.TOO_MANY_TABLES, str(len(tables)))
    for table in tables:
        if not table.name:
            return _reject(Rejection.TABLE_FUNCTION)
        if table.db.lower() in _SYSTEM_SCHEMAS:
            return _reject(Rejection.SYSTEM_SCHEMA, _table_name(table))
        if _table_name(table) not in catalog.tables:
            return _reject(Rejection.FORBIDDEN_TABLE, _table_name(table))
    return None


def _check_columns(tree: exp.Expr, catalog: Catalog) -> Verdict | None:
    for scope in traverse_scope(tree):
        for column in scope.columns:
            if _orders_by_output(column, scope):
                continue  # `ORDER BY total` names an output column, already checked
            source = _source_of(scope, column.table)
            if source is None:
                return _reject(Rejection.UNKNOWN_IDENTIFIER, column.sql(dialect=DIALECT))
            if not isinstance(source, exp.Table):
                continue  # a CTE or subquery: its own scope checks the base columns
            info = catalog.tables[_table_name(source)].get(column.name)
            if info is None:
                return _reject(Rejection.UNKNOWN_IDENTIFIER, column.name)
            if info.tag is Tag.FREE_TEXT or (
                info.tag is None and info.type.strip().lower() not in _UNTAGGED_TYPES
            ):
                return _reject(Rejection.FREE_TEXT_COLUMN, column.name)
            if info.tag is Tag.PII and not (catalog.pii is PiiPolicy.MASK and _counted(column)):
                return _reject(Rejection.PII_COLUMN, column.name)
    return None


def _orders_by_output(column: exp.Column, scope: Scope) -> bool:
    """Postgres reads a bare `ORDER BY name` as an output column; anywhere else (inside an
    expression, in `GROUP BY`) the same name is an input column and must be checked."""
    query = scope.expression
    return (
        not column.table
        and isinstance(column.parent, exp.Ordered)
        and isinstance(query, exp.Query)
        and column.name in {s.alias_or_name for s in query.selects}
    )


def _source_of(scope: Scope | None, name: str) -> exp.Expression | Scope | None:
    while scope is not None:  # a correlated column belongs to an outer scope
        if name in scope.sources:
            source: exp.Expression | Scope = scope.sources[name]
            return source
        scope = scope.parent
    return None


def _counted(column: exp.Column) -> bool:
    parent = column.parent
    if isinstance(parent, exp.Distinct):
        parent = parent.parent
    return isinstance(parent, exp.Count)


def _limited(tree: exp.Query, cap: int) -> exp.Query:
    limit = tree.args.get("limit")
    value = limit.expression if isinstance(limit, exp.Limit) else None
    if isinstance(value, exp.Literal) and value.is_int and 0 <= int(value.this) <= cap:
        return tree
    return tree.limit(cap)  # replaces any LIMIT or FETCH the statement had
