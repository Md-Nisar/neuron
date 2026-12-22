# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Runs validated SQL read-only under the caller's own data login (ADR 0016 decisions 3, 5).

Per statement: connect as the mapped data role's login; `BEGIN READ ONLY`; in one command,
`SET LOCAL ROLE` to that data role, `SET LOCAL search_path` and `standard_conforming_strings`
(the validator parses strings that way) and `SET LOCAL statement_timeout`; then run
it through a server-side cursor, which refuses more than one statement and streams rows; fetch
at most `max_rows + 1` rows, each refused in the database past `ROW_BYTES` (or a smaller
`max_bytes`), and a bounded number of bytes in all; `ROLLBACK`. Connections per source
are bounded, and a stalled connection is cut by TCP timeouts. The database, not the model,
decides what the role sees: row-level security is forced on every table (decision 5). The
gateway checks that it is before a data role's first statement, again once that check is
`HARDENED_SECONDS` old, and at every readiness check, and runs nothing for a role that bypasses
it or a source with a table that lacks it.

A login's connection is kept for the next statement of the same login (DG-03), for up to
`_IDLE_SECONDS`: after the `ROLLBACK`, `DISCARD ALL` returns it to a fresh session's state, so
nothing one statement set reaches the next. A kept connection that fails with a connection
error is replaced by a new one, once.
"""

from __future__ import annotations

import contextlib
import secrets
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import psycopg
import structlog
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr

from neuron_agent.data_gateway.sources import SourceConfig
from neuron_agent.data_gateway.validator import ValidatedSql

log = structlog.get_logger(__name__)

MAX_BYTES = 256 * 1024
# String functions can grow a value exponentially through CTEs (`v || v || v ...`) within the
# statement timeout, so each row is capped in the database: the guard's cast fails on a row over
# the cap, at DECLARE for a statement of constants, otherwise when the row is fetched. Its
# signal is random per process, so the model cannot raise it. The statement stays a subquery,
# with its LIMIT, and Postgres keeps its order under a plain filter. The row is measured as
# `ROW(q.*)`: a bare `q` would resolve to a column the statement names `q`.
_SIGNAL = f"neuron_row_over_cap_{secrets.token_hex(8)}"
_SIGNAL_MESSAGE = f'invalid input syntax for type integer: "{_SIGNAL}"'
_ROW_GUARD = sql.SQL(
    "SELECT q.* FROM (\n{statement}\n) AS q WHERE CAST(CASE WHEN"
    " octet_length(ROW(q.*)::text) <= {cap} THEN '1' ELSE {signal} END AS integer) = 1"
)
# A row's own cap, below `MAX_BYTES`: the envelope shows at most 12,000 bytes in all, so a wider
# row is never shown whole, and one FETCH of `max_rows + 1` rows holds at most this each.
ROW_BYTES = 16 * 1024
MAX_CONNECTIONS = 8  # per source; keep below the logins' CONNECTION LIMIT
_CONNECT_TIMEOUT = 5
_WAIT_FOR_CONNECTION = 5.0
_IDLE_SECONDS = 30.0  # a kept connection unused this long is closed instead of reused
_READY_CACHE_SECONDS = 10.0
# How long a data role found to meet decision 5 is trusted before its next statement checks
# again: row security switched off at runtime stops statements within this, probes or not.
HARDENED_SECONDS = 60.0


class ExecutionFailed(Exception):
    """The statement did not run. Carries no database detail: the cause is chained for the
    audit log only, and never reaches a caller."""


class ExecutionTimeout(ExecutionFailed):
    pass


class NotHardened(ExecutionFailed):
    """The database does not enforce decision 5 for this role: the role bypasses row-level
    security, or a table of the source does not have it enabled and forced. Nothing runs."""


# Decision 5, read from the catalog as the data role: whether it bypasses row-level security,
# and each catalog table found with security enabled and forced.
_ROLE_BYPASSES = sql.SQL(
    "SELECT rolsuper OR rolbypassrls FROM pg_catalog.pg_roles WHERE rolname = current_user"
)
_TABLES_FORCED = sql.SQL(
    "SELECT n.nspname || '.' || c.relname FROM pg_catalog.pg_class c"
    " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
    " WHERE n.nspname || '.' || c.relname = ANY({tables})"
    " AND c.relrowsecurity AND c.relforcerowsecurity"
)


class ExecutionBusy(ExecutionFailed):
    """No connection slot came free in time: the source is saturated (DG-04). A value-check
    lookup that meets this fails the call instead of counting as inconclusive, which would let
    the value through unchecked under load."""


@dataclass(frozen=True)
class Rows:
    columns: list[str]
    rows: list[tuple[Any, ...]]
    truncated: bool


class Executor:
    def __init__(self, source: SourceConfig, passwords: Mapping[str, SecretStr]) -> None:
        if source.database is None:
            raise ValueError(f"source {source.source_id} has no database")
        missing = set(source.logins.values()) - set(passwords)
        if missing:
            raise ValueError(f"source {source.source_id} has no password for its logins")
        self._source = source
        self._database = source.database
        self._passwords = dict(passwords)
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._ready: tuple[float, bool] | None = None
        self._ready_lock = threading.Lock()
        self._checking = False
        # Data roles found to meet decision 5, with when each was last found to.
        self._hardened: dict[str, float] = {}
        # Kept connections per login, newest last, with the time each was put back.
        self._idle: dict[str, list[tuple[float, psycopg.Connection[tuple[Any, ...]]]]] = {}
        self._idle_lock = threading.Lock()

    def _take(self, login: str) -> psycopg.Connection[tuple[Any, ...]] | None:
        """The newest kept connection of `login`, if any. Expired ones of every login are
        closed, so an unused login's connections do not hold database backends."""
        stale: list[psycopg.Connection[tuple[Any, ...]]] = []
        with self._idle_lock:
            now = time.monotonic()
            for name, kept in self._idle.items():
                fresh = [(t, c) for t, c in kept if now - t < _IDLE_SECONDS and not c.closed]
                stale += [c for t, c in kept if (t, c) not in fresh]
                self._idle[name] = fresh
            found = self._idle[login].pop()[1] if self._idle.get(login) else None
        for conn in stale:
            with contextlib.suppress(psycopg.Error):
                conn.close()
        return found

    def _keep(self, login: str, conn: psycopg.Connection[tuple[Any, ...]]) -> None:
        """Reset a connection to a fresh session's state and keep it, or close it."""
        try:
            if conn.closed or conn.broken:
                raise psycopg.OperationalError("connection lost")
            conn.rollback()
            conn.autocommit = True
            conn.execute("DISCARD ALL", prepare=False)
            conn.autocommit = False
        except psycopg.Error:
            with contextlib.suppress(psycopg.Error):
                conn.close()
            return
        with self._idle_lock:
            self._idle.setdefault(login, []).append((time.monotonic(), conn))

    def close(self) -> None:
        with self._idle_lock:
            kept = [conn for conns in self._idle.values() for _, conn in conns]
            self._idle.clear()
        for conn in kept:
            with contextlib.suppress(psycopg.Error):
                conn.close()

    def _connect(self, login: str) -> psycopg.Connection[tuple[Any, ...]]:
        timeout = self._source.statement_timeout_ms
        conninfo = make_conninfo(
            host=self._database.host,
            port=self._database.port,
            dbname=self._database.dbname,
            sslmode=self._database.sslmode,
            user=login,
            password=self._passwords[login].get_secret_value(),
            connect_timeout=_CONNECT_TIMEOUT,
            keepalives=1,
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=3,
            tcp_user_timeout=timeout + 10_000,
            options=f"-c idle_in_transaction_session_timeout={timeout * 2}",
            application_name="neuron-data-gateway",
        )
        return psycopg.connect(conninfo)

    def run(
        self, statement: ValidatedSql, *, role: str, max_rows: int, max_bytes: int = MAX_BYTES
    ) -> Rows:
        if not isinstance(statement, ValidatedSql) or not statement.made_for(
            self._source.source_id
        ):
            raise TypeError("only SQL validated for this source runs")
        login = self._source.logins.get(role)
        if login is None:
            raise ExecutionFailed
        if not self._slots.acquire(timeout=_WAIT_FOR_CONNECTION):
            raise ExecutionBusy
        try:
            kept = self._take(login)
            if kept is not None:
                try:
                    return self._run_on(kept, login, statement, role, max_rows, max_bytes)
                except psycopg.OperationalError:
                    if not kept.broken:
                        raise
                    # The server closed the kept connection (a restart, an idle timeout): the
                    # read-only statement runs again once, on a new connection.
            return self._run_on(self._connect(login), login, statement, role, max_rows, max_bytes)
        except psycopg.errors.QueryCanceled as exc:
            raise ExecutionTimeout from exc
        except psycopg.Error as exc:
            raise ExecutionFailed from exc
        finally:
            self._slots.release()

    def _run_on(
        self,
        conn: psycopg.Connection[tuple[Any, ...]],
        login: str,
        statement: ValidatedSql,
        role: str,
        max_rows: int,
        max_bytes: int,
    ) -> Rows:
        conn.read_only = True  # the first statement opens `BEGIN READ ONLY`
        try:
            return self._fetch(conn, statement, role, max_rows, max_bytes)
        finally:
            # A failed reset must not hide why the statement failed; the connection is closed.
            self._keep(login, conn)

    def _fetch(
        self,
        conn: psycopg.Connection[tuple[Any, ...]],
        statement: ValidatedSql,
        role: str,
        max_rows: int,
        max_bytes: int,
    ) -> Rows:
        timeout = self._source.statement_timeout_ms
        # The role and the settings in one round trip, sent unprepared (a prepared statement
        # holds one command); each is local to the read-only transaction the first one opens.
        conn.execute(
            sql.SQL(
                "SET LOCAL ROLE {}; SET LOCAL search_path = pg_catalog, pg_temp;"
                " SET LOCAL standard_conforming_strings = on; SET LOCAL statement_timeout = {}"
            ).format(sql.Identifier(role), sql.Literal(timeout)),
            prepare=False,
        )
        checked = self._hardened.get(role)
        if checked is None or time.monotonic() - checked > HARDENED_SECONDS:
            if not self._is_hardened(conn):
                self._hardened.pop(role, None)
                log.error("data_gateway_source_not_hardened", source_id=self._source.source_id)
                raise NotHardened
            self._hardened[role] = time.monotonic()
        # A server-side cursor: `DECLARE ... CURSOR FOR` takes exactly one query, and rows
        # stream. The statement runs as validated inside the row guard, so one FETCH, under one
        # statement timeout, holds at most `max_rows + 1` rows of at most `max_bytes` each.
        guarded = _ROW_GUARD.format(
            statement=sql.SQL(statement.sql),
            cap=sql.Literal(min(max_bytes, ROW_BYTES)),
            signal=sql.Literal(_SIGNAL),
        )
        columns: list[str] = []
        rows: list[tuple[Any, ...]] = []
        size = 0
        try:
            with conn.cursor(name="gateway") as cur:
                cur.execute(guarded)
                columns = [column.name for column in cur.description or []]
                for row in cur.fetchmany(max_rows + 1):
                    size += sum(len(str(value).encode()) for value in row)
                    if size > max_bytes:
                        return Rows(columns, rows, truncated=True)
                    rows.append(row)
        except psycopg.errors.InvalidTextRepresentation as exc:
            # The message text is the server's: a non-English `lc_messages` fails closed.
            if exc.diag.message_primary != _SIGNAL_MESSAGE:
                raise
            return Rows(columns, [], truncated=True)
        return Rows(columns, rows[:max_rows], truncated=len(rows) > max_rows)

    def _is_hardened(self, conn: psycopg.Connection[tuple[Any, ...]]) -> bool:
        """Whether the current data role meets decision 5 on every table of the source."""
        bypasses = conn.execute(_ROLE_BYPASSES).fetchone()
        tables = list(self._source.tables)
        forced = conn.execute(_TABLES_FORCED.format(tables=sql.Literal(tables))).fetchall()
        return bypasses == (False,) and {row[0] for row in forced} == set(tables)

    def reachable(self) -> bool:
        """Whether every login can connect, take its data role and finds decision 5 enforced.
        Cached briefly, since an unauthenticated probe must not open connections on every call;
        one probe checks at a time, and the others meanwhile get the last result."""
        with self._ready_lock:
            now = time.monotonic()
            fresh = self._ready is not None and now - self._ready[0] <= _READY_CACHE_SECONDS
            if fresh or self._checking:
                return self._ready[1] if self._ready is not None else False
            self._checking = True
        ready = False
        try:
            ready = self._check_logins()
        finally:
            with self._ready_lock:
                self._ready, self._checking = (time.monotonic(), ready), False
        return ready

    def _check_logins(self) -> bool:
        try:
            for role, login in sorted(self._source.logins.items()):
                with self._connect(login) as conn:
                    _set_role(conn, role)
                    hardened = self._is_hardened(conn)
                    conn.rollback()
                if not hardened:
                    # Statements are refused again until a check finds it enforced.
                    self._hardened.pop(role, None)
                    log.error("data_gateway_source_not_hardened", source_id=self._source.source_id)
                    return False
        except psycopg.Error:
            return False
        return True


def _set_role(conn: psycopg.Connection[tuple[Any, ...]], role: str) -> None:
    conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
