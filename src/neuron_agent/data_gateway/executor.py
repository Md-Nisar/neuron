# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Runs validated SQL read-only under the caller's own data login (ADR 0016 decisions 3, 5).

Per statement: connect as the mapped data role's login; `BEGIN READ ONLY`; `SET LOCAL ROLE`
to that data role; `SET LOCAL standard_conforming_strings` (the validator parses strings that
way); `SET LOCAL statement_timeout` immediately before the statement; run it; fetch at most
`max_rows + 1` rows and a bounded number of bytes; `ROLLBACK`. The database, not the model,
decides what the role sees: row-level security is forced on every table (decision 5).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr

from neuron_agent.data_gateway.sources import SourceConfig
from neuron_agent.data_gateway.validator import ValidatedSql

MAX_BYTES = 256 * 1024
_CONNECT_TIMEOUT = 5


class ExecutionFailed(Exception):
    """The statement did not run; deliberately carries no database detail for the caller."""


class ExecutionTimeout(ExecutionFailed):
    pass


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

    def _connect(self, login: str) -> psycopg.Connection[tuple[Any, ...]]:
        conninfo = make_conninfo(
            host=self._database.host,
            port=self._database.port,
            dbname=self._database.dbname,
            sslmode=self._database.sslmode,
            user=login,
            password=self._passwords[login].get_secret_value(),
            connect_timeout=_CONNECT_TIMEOUT,
            application_name="neuron-data-gateway",
        )
        return psycopg.connect(conninfo)

    def run(
        self, statement: ValidatedSql, *, role: str, max_rows: int, max_bytes: int = MAX_BYTES
    ) -> Rows:
        if not isinstance(statement, ValidatedSql):  # the type is the rule; check it anyway
            raise TypeError("only validated SQL runs")
        login = self._source.logins.get(role)
        if login is None:
            raise ExecutionFailed("no login for the data role")
        try:
            with self._connect(login) as conn:
                conn.read_only = True  # the first statement opens `BEGIN READ ONLY`
                try:
                    return self._fetch(conn, statement, role, max_rows, max_bytes)
                finally:
                    conn.rollback()
        except psycopg.errors.QueryCanceled as exc:
            raise ExecutionTimeout from exc
        except psycopg.Error as exc:
            raise ExecutionFailed(type(exc).__name__) from exc

    def _fetch(
        self,
        conn: psycopg.Connection[tuple[Any, ...]],
        statement: ValidatedSql,
        role: str,
        max_rows: int,
        max_bytes: int,
    ) -> Rows:
        timeout = self._source.statement_timeout_ms
        with conn.cursor() as cur:
            cur.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
            cur.execute("SET LOCAL standard_conforming_strings = on")
            cur.execute(sql.SQL("SET LOCAL statement_timeout = {}").format(sql.Literal(timeout)))
            # Bytes and no parameters: the text runs exactly as validated, `%` included.
            cur.execute(statement.sql.encode(), prepare=False)
            columns = [column.name for column in cur.description or []]
            rows: list[tuple[Any, ...]] = []
            size = 0
            for row in cur.fetchmany(max_rows + 1):
                size += sum(len(str(value)) for value in row)
                if size > max_bytes:
                    return Rows(columns, rows, truncated=True)
                rows.append(row)
        return Rows(columns, rows[:max_rows], truncated=len(rows) > max_rows)

    def reachable(self) -> bool:
        """Whether every login can connect and run a trivial query."""
        try:
            for login in sorted(set(self._source.logins.values())):
                with self._connect(login) as conn:
                    conn.execute("SELECT 1")
                    conn.rollback()
        except psycopg.Error:
            return False
        return True
