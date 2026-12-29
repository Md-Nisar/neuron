# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Prepare a PostgreSQL source before the gateway serves it (DG-01.19).

`check` reports what the gateway would refuse and what an administrator should look at, and
`draft_tables` writes the start of a source's `tables`. Both read only the database's catalog, as
each data role, in a read-only transaction: no row of the source is read or printed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg import sql
from pydantic import SecretStr

from neuron_agent.data_gateway.executor import (
    connect,
    login_not_read_only,
    not_hardened,
    set_role,
)
from neuron_agent.data_gateway.sources import SourceConfig, is_column, is_table
from neuron_agent.data_gateway.validator import Column, PiiPolicy, Tag, readable

type Connection = psycopg.Connection[tuple[Any, ...]]
type PasswordFor = Callable[[str, str], SecretStr | None]
type OpenConnection = Callable[..., Connection]

# A table's columns with their types, and whether the current data role may read each. A
# partition is reached through its parent, and row-level security has no meaning on a view.
_COLUMNS = sql.SQL(
    "SELECT n.nspname || '.' || c.relname, a.attname, format_type(a.atttypid, NULL),"
    " has_schema_privilege(n.oid, 'USAGE') AND has_column_privilege(c.oid, a.attnum, 'SELECT')"
    " FROM pg_catalog.pg_class c"
    " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
    " JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid"
    " WHERE a.attnum > 0 AND NOT a.attisdropped AND {where}"
    " ORDER BY n.nspname, c.relname, a.attnum"
)
# Roles this session could switch to besides its data role and what that role itself holds.
_OTHER_ROLES = (
    "SELECT rolname FROM pg_catalog.pg_roles WHERE rolname NOT IN (session_user, current_user)"
    " AND pg_has_role(session_user, oid, 'MEMBER') AND NOT pg_has_role(current_user, oid, 'MEMBER')"
    " ORDER BY rolname"
)
# Every policy of the tables: whom it applies to, and what its condition reads. In a stored
# condition each column read, a mapping table's included, is a `{VAR` node.
_POLICIES = sql.SQL(
    "SELECT n.nspname || '.' || c.relname, p.polname, p.polpermissive, p.polcmd::text,"
    " {applies_to_me}, {applies_to_owner},"
    " coalesce(p.polqual::text LIKE '%{{VAR %', false),"
    " coalesce(pg_get_expr(p.polqual, p.polrelid) ILIKE '%current_setting%', false)"
    " FROM pg_catalog.pg_policy p"
    " JOIN pg_catalog.pg_class c ON c.oid = p.polrelid"
    " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
    " WHERE n.nspname || '.' || c.relname = ANY({tables})"
    " ORDER BY 1, 2"
)
_APPLIES = (
    "(0 = ANY(p.polroles) OR EXISTS (SELECT 1 FROM unnest(p.polroles) AS r(oid)"
    " WHERE r.oid <> 0 AND pg_has_role({who}, r.oid, 'USAGE')))"
)
# The owner of each table, unless row-level security never applies to it.
_OWNERS = sql.SQL(
    "SELECT n.nspname || '.' || c.relname, o.rolname FROM pg_catalog.pg_class c"
    " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
    " JOIN pg_catalog.pg_roles o ON o.oid = c.relowner"
    " WHERE n.nspname || '.' || c.relname = ANY({tables})"
    " AND NOT o.rolsuper AND NOT o.rolbypassrls ORDER BY 1"
)
_COMMANDS = {"r": "SELECT", "a": "INSERT", "w": "UPDATE", "d": "DELETE"}


@dataclass
class Report:
    """Dicts used as ordered sets: two data roles often find the same thing."""

    problems: dict[str, None] = field(default_factory=dict)
    warnings: dict[str, None] = field(default_factory=dict)

    def fail(self, text: str) -> None:
        self.problems[text] = None

    def warn(self, text: str) -> None:
        self.warnings[text] = None


@contextmanager
def _as_role(
    source: SourceConfig,
    role: str,
    login: str,
    password: SecretStr,
    open_connection: OpenConnection,
) -> Iterator[Connection]:
    assert source.database is not None  # noqa: S101 # nosec B101 - callers check it
    timeout = source.statement_timeout_ms
    with open_connection(source.database, login, password, timeout_ms=timeout) as conn:
        conn.read_only = True
        conn.execute(
            f"SET LOCAL search_path = pg_catalog, pg_temp; SET LOCAL statement_timeout = {timeout}"
        )
        set_role(conn, source, role)
        yield conn
        conn.rollback()


def check(
    source: SourceConfig, password_for: PasswordFor, open_connection: OpenConnection = connect
) -> Report:
    report = Report()
    if source.database is None:
        report.fail("the source has no database")
        return report
    if source.database.sslmode != "verify-full":
        report.warn("sslmode is not verify-full: staging and production refuse to start")
    for role, login in sorted(source.logins.items()):
        password = password_for(source.source_id, login)
        if password is None:
            report.fail(f"login {login}: no readable secret file {source.source_id}__{login}")
            continue
        try:
            with _as_role(source, role, login, password, open_connection) as conn:
                _check_role(conn, source, role, login, report)
        except (psycopg.Error, UnicodeError) as exc:
            report.fail(f"login {login}: {_reason(exc)}")
    return report


def _reason(exc: Exception) -> str:
    """Why the database refused, without its message: that may name hosts and addresses."""
    text = str(exc)
    if "password authentication failed" in text:
        return "wrong password, or the login does not exist"
    if "root certificate file" in text:
        return "no CA file for this source (ca_file), or it cannot be read"
    if "certificate" in text:
        return "the server's certificate does not match its host name or the CA"
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return "it is not a member of its data role"
    return f"the check could not run ({type(exc).__name__}): is the server reachable?"


def _check_role(
    conn: Connection, source: SourceConfig, role: str, login: str, report: Report
) -> None:
    present = _check_columns(conn, source, role, report)
    if source.shared_login:
        found = login_not_read_only(conn)
        if "bypasses" in found:
            report.fail(
                f"login {login} is a superuser, bypasses row-level security, or may create roles"
                " or use the server's files or programs"
            )
        for table in found.get("writable", ()):
            report.fail(f"{table}: login {login} may write to it")
        return
    found = not_hardened(conn, present)
    if "bypasses" in found:
        report.fail(f"role {role} or login {login} is a superuser or bypasses row-level security")
    else:
        # Every role is open to a superuser: listing them would say nothing more.
        for (other,) in conn.execute(_OTHER_ROLES):
            report.fail(f"login {login} may also act as {other}: give it its data role only")
    for table in found.get("not_forced", ()):
        report.fail(f"{table}: row-level security is not enabled and forced (a view has none)")
    for table in found.get("writable", ()):
        report.fail(f"{table}: role {role} or login {login} may write to it")
    _check_policies(conn, present, role, report)


def _check_columns(conn: Connection, source: SourceConfig, role: str, report: Report) -> list[str]:
    """The source's tables found in the database, after comparing each column."""
    where = sql.SQL("n.nspname || '.' || c.relname = ANY({})").format(
        sql.Literal(sorted(source.tables))
    )
    live: dict[str, dict[str, tuple[str, bool]]] = {}
    for table, column, kind, allowed in conn.execute(_COLUMNS.format(where=where)):
        live.setdefault(table, {})[column] = (kind, allowed)
    for table, columns in source.tables.items():
        if table not in live:
            report.fail(f"{table}: not in the database")
            continue
        for name, declared in columns.items():
            if name not in live[table]:
                report.fail(f"{table}.{name}: not in the database")
                continue
            kind, allowed = live[table][name]
            if not allowed and not _never_read(declared.tag, source.pii):
                report.fail(f"{table}.{name}: role {role} may not read it")
            # The validator trusts the declared type: text declared as a number would be read
            # with no tag.
            as_declared = Column(declared.type, declared.tag)
            if declared.tag is None and readable(as_declared) and not readable(Column(kind)):
                report.fail(f"{table}.{name}: declared {declared.type} but is {kind}; tag it")
    return sorted(live)


def column_types(
    source: SourceConfig, password_for: PasswordFor, open_connection: OpenConnection = connect
) -> dict[str, dict[str, str]]:
    """The type now of each column of the source's tables that a data role may read."""
    where = sql.SQL("n.nspname || '.' || c.relname = ANY({})").format(
        sql.Literal(sorted(source.tables))
    )
    found: dict[str, dict[str, str]] = {}
    for role, login in source.logins.items():
        password = password_for(source.source_id, login)
        assert password is not None  # noqa: S101 # nosec B101 - the executor's own
        with _as_role(source, role, login, password, open_connection) as conn:
            for table, column, kind, allowed in conn.execute(_COLUMNS.format(where=where)):
                if allowed:
                    found.setdefault(table, {})[column] = kind
    return found


def probe(
    source: SourceConfig, password_for: PasswordFor, open_connection: OpenConnection = connect
) -> str:
    """Whether a workspace's login works and only reads: `ok`, or a `source_contract.Problem`."""
    ((role, login),) = source.logins.items()
    password = password_for(source.source_id, login)
    assert password is not None  # noqa: S101 # nosec B101 - the executor's own
    try:
        with _as_role(source, role, login, password, open_connection) as conn:
            return "login_can_write" if login_not_read_only(conn) else "ok"
    except (psycopg.Error, UnicodeError) as exc:
        # The server's words choose only between fixed codes. Anything else that answered, such as a
        # web server, is `unreachable` too: a test must not tell which ports are open.
        text = str(exc)
        if any(said in text for said in ("authentication failed", "does not exist", "pg_hba")):
            return "wrong_login"
        if any(said in text for said in ("certificate verify failed", "does not match host name")):
            return "certificate_not_trusted"
        return "unreachable"


MOST_LISTED = 20_000  # columns, over all tables


def list_tables(
    source: SourceConfig, password_for: PasswordFor, open_connection: OpenConnection = connect
) -> dict[str, Any]:
    """Every table and view a workspace's login can see, from the catalog only: the columns it may
    read with their types, and the names that cannot be used."""
    ((role, login),) = source.logins.items()
    password = password_for(source.source_id, login)
    assert password is not None  # noqa: S101 # nosec B101 - the executor's own
    tables: dict[str, dict[str, str]] = {}
    unusable: dict[str, str] = {}
    where = sql.SQL(
        "n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'"
        " AND has_schema_privilege(n.oid, 'USAGE')"
        " AND c.relkind IN ('r', 'p', 'v', 'm') AND NOT c.relispartition"
    )
    with _as_role(source, role, login, password, open_connection) as conn:
        rows = conn.execute(
            sql.SQL("{} LIMIT {}").format(_COLUMNS.format(where=where), MOST_LISTED + 1)
        ).fetchall()
    for table, column, kind, allowed in rows[:MOST_LISTED]:
        if not is_table(table):
            unusable[table] = "name"
        elif not allowed:
            unusable.setdefault(table if table not in tables else f"{table}.{column}", _UNREADABLE)
        elif not is_column(column):
            unusable[f"{table}.{column}"] = "name"
        else:
            tables.setdefault(table, {})[column] = kind
            unusable.pop(table, None)
    return {"tables": tables, "unusable": unusable, "truncated": len(rows) > MOST_LISTED}


_UNREADABLE = "not_readable"


def _never_read(tag: Tag | None, pii: PiiPolicy) -> bool:
    """Whether no statement may name the column, so its role needs no grant on it."""
    return tag is Tag.FREE_TEXT or (tag is Tag.PII and pii is PiiPolicy.DENY)


def _check_policies(conn: Connection, tables: list[str], role: str, report: Report) -> None:
    listed = sql.Literal(tables)
    policies = conn.execute(
        _POLICIES.format(
            tables=listed,
            applies_to_me=sql.SQL(_APPLIES).format(who=sql.SQL("current_user")),
            applies_to_owner=sql.SQL(_APPLIES).format(who=sql.SQL("c.relowner")),
        )
    ).fetchall()
    scoped: set[str] = set()
    owner_may: dict[str, set[str]] = {table: set() for table in tables}
    for table, name, permissive, command, mine, owners, reads_column, reads_setting in policies:
        if owners and permissive:
            owner_may[table] |= set(_COMMANDS) if command == "*" else {command}
        if not mine or command not in ("r", "*"):
            continue
        if reads_setting:
            report.fail(f"{table}: policy {name} reads a session setting, which a session can set")
        if permissive:
            scoped.add(table)
            if not reads_column:
                report.warn(
                    f"{table}: policy {name} depends on no column, so role {role} sees every row"
                    " or none"
                )
    for table in tables:
        if table not in scoped:
            report.warn(f"{table}: no policy lets role {role} see a row")
    for table, owner in conn.execute(_OWNERS.format(tables=listed)):
        lost = [name for code, name in _COMMANDS.items() if code not in owner_may[table]]
        if lost:
            report.warn(
                f"{table}: once row-level security is forced, an application that connects as its"
                f" owner {owner} has no policy for {', '.join(lost)}: a SELECT, UPDATE or DELETE"
                " then finds no rows and an INSERT fails"
            )


def draft_tables(
    source: SourceConfig,
    password_for: PasswordFor,
    schema: str,
    open_connection: OpenConnection = connect,
) -> tuple[Mapping[str, Mapping[str, Mapping[str, str]]], list[str]]:
    """The tables and columns any data role of the source may read in `schema`, and notes on what
    is left to decide. No tag is guessed: an untagged text column cannot be read."""
    tables: dict[str, dict[str, dict[str, str]]] = {}
    skipped: dict[str, None] = {}
    where = sql.SQL("n.nspname = {} AND c.relkind IN ('r', 'p') AND NOT c.relispartition").format(
        sql.Literal(schema)
    )
    for role, login in sorted(source.logins.items()):
        password = password_for(source.source_id, login)
        if password is None:
            raise ValueError(f"no secret file {source.source_id}__{login}")
        try:
            with _as_role(source, role, login, password, open_connection) as conn:
                rows = conn.execute(_COLUMNS.format(where=where)).fetchall()
        except (psycopg.Error, UnicodeError) as exc:
            raise ValueError(f"login {login}: {_reason(exc)}") from None
        for table, column, kind, allowed in rows:
            if not allowed:
                continue
            if is_table(table):
                tables.setdefault(table, {})[column] = {"type": kind}
            else:
                skipped[table] = None
    notes = [
        f"{table}: skipped, its name is not a plain lower-case identifier" for table in skipped
    ]
    for table, columns in tables.items():
        untagged = [name for name, c in columns.items() if not readable(Column(c["type"]))]
        if untagged:
            notes.append(
                f"{table}: cannot be read until tagged category, pii or free_text:"
                f" {', '.join(untagged)}"
            )
    if tables:
        notes.append(
            "check every other column too: a number or a date can be personal data, and needs"
            " the pii tag"
        )
    return tables, notes
