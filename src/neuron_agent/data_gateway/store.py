# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Workspaces' own data sources, in the gateway's schema `gateway_sources` (ADR 0024 decision 2;
DG-05.05; `deploy/data_gateway/sources.sql`).

Every read and change names the owner, taken from the caller's signed assertion, and the
password opens only for that owner. A source of another workspace is the same as none.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import psycopg
from psycopg import sql
from psycopg.rows import class_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from neuron_agent.data_gateway.audit import conninfo
from neuron_agent.data_gateway.auth import Workspace
from neuron_agent.data_gateway.vault import Binding, Unreadable, Vault

PREFIX = "ws_"
_POOL_SIZE = 8  # below the login's CONNECTION LIMIT
_CONNECT_TIMEOUT = 2
_MAX_WAITING = 8  # past this a call fails at once, so a store that is down holds few threads
_COLUMNS = (
    "source_id, owner, title, host, port, dbname, username, ca_pem, key_id, password, version,"
    " state, tables, definitions"
)
_NOT_GONE = "NOT (state = 'draft' AND updated_at <= now() - interval '24 hours')"


def owner_of(workspace: Workspace) -> str:
    if workspace.company_id is not None:
        return f"company:{workspace.company_id}"
    if workspace.owner_key is None:
        raise ValueError("a workspace is a company's or a person's")
    return f"person:{workspace.owner_key}"


@dataclass(frozen=True)
class StoredSource:
    source_id: str
    owner: str = field(repr=False)
    title: str
    host: str = field(repr=False)
    port: int
    dbname: str = field(repr=False)
    username: str = field(repr=False)
    ca_pem: str | None = field(repr=False)
    key_id: str
    password: bytes = field(repr=False)  # encrypted
    version: int  # one higher at every change
    state: Literal["draft", "on", "off"]
    tables: dict[str, dict[str, Any]] = field(repr=False)  # as `SourceConfig.tables`
    definitions: list[dict[str, str]] = field(repr=False)  # as `source_contract.Definition`

    @property
    def on(self) -> bool:
        return self.state == "on"

    @property
    def binding(self) -> Binding:
        return Binding(
            self.source_id,
            self.owner,
            self.host,
            self.port,
            self.dbname,
            self.username,
            self.ca_pem,
        )


class NotStored(Exception):
    """The database refused the source. PostgreSQL's own error would quote the row."""


class SourceStore:
    def __init__(self, dsn: str, password: SecretStr, vault: Vault, *, verify_tls: bool) -> None:
        self._vault = vault
        self._pool = ConnectionPool(
            conninfo(
                dsn, password, verify_tls=verify_tls, application="neuron-data-gateway-sources"
            ),
            min_size=1,
            max_size=_POOL_SIZE,
            timeout=_CONNECT_TIMEOUT,
            max_waiting=_MAX_WAITING,
            open=False,
        )
        self._pool.open(wait=False)

    def close(self) -> None:
        self._pool.close()

    def add(
        self,
        workspace: Workspace,
        *,
        title: str,
        host: str,
        port: int,
        dbname: str,
        username: str,
        ca_pem: str | None,
        password: SecretStr,
        most: int,
    ) -> str | None:
        """Store a source and give its new ID, or None when the owner already has `most`. Raises
        `NotStored`; the caller checks every length
        first, so that a refused row does not reach the database's own log."""
        source_id = PREFIX + secrets.token_hex(16)
        binding = Binding(source_id, owner_of(workspace), host, port, dbname, username, ca_pem)
        key_id, sealed = self._vault.seal(password, binding)
        try:
            with self._pool.connection() as conn:
                # One at a time for each owner, or two at once would both be the last one allowed.
                conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [binding.owner]
                )
                if len(self._owned(conn, binding.owner)) >= most:
                    return None
                conn.execute("INSERT INTO gateway_sources.ids VALUES (%s)", (source_id,))
                conn.execute(
                    "INSERT INTO gateway_sources.sources (source_id, owner, title, host, port,"
                    " dbname, username, ca_pem, key_id, password)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        source_id,
                        binding.owner,
                        title,
                        host,
                        port,
                        dbname,
                        username,
                        ca_pem,
                        key_id,
                        sealed,
                    ),
                )
        except psycopg.Error:
            raise NotStored from None
        return source_id

    def change(
        self,
        workspace: Workspace,
        old: StoredSource,
        new: StoredSource,
        password: SecretStr | None = None,
    ) -> bool:
        """Replace `old` by `new`, unless it changed meanwhile. A password is kept only where it
        was bound to, so a new place needs one. Raises `NotStored`."""
        values: dict[str, object] = {
            "title": new.title,
            "state": new.state,
            "tables": Jsonb(new.tables),
            "definitions": Jsonb(new.definitions),
        }
        binding = replace(new.binding, source_id=old.source_id, owner=owner_of(workspace))
        if password is not None:
            key_id, sealed = self._vault.seal(password, binding)
            values |= {
                "host": new.host,
                "port": new.port,
                "dbname": new.dbname,
                "username": new.username,
                "ca_pem": new.ca_pem,
                "key_id": key_id,
                "password": sealed,
            }
        elif binding != replace(old.binding, owner=binding.owner):
            raise ValueError("a new place needs the password")
        assignments = sql.SQL(", ").join(
            sql.SQL("{} = {}").format(sql.Identifier(name), sql.Placeholder()) for name in values
        )
        try:
            with self._pool.connection() as conn:
                done = conn.execute(
                    sql.SQL(
                        "UPDATE gateway_sources.sources SET {}, version = version + 1,"
                        " updated_at = now() WHERE source_id = %s AND owner = %s AND version = %s"
                    ).format(assignments),
                    (*values.values(), old.source_id, binding.owner, old.version),
                )
        except psycopg.Error:
            raise NotStored from None
        return done.rowcount == 1

    def purge_drafts(self) -> int:
        """Delete every draft nobody touched for a day. `get` and `owned` hide it before this."""
        with self._pool.connection() as conn:
            return conn.execute(
                "DELETE FROM gateway_sources.sources WHERE state = 'draft'"
                " AND updated_at <= now() - interval '24 hours'"
            ).rowcount

    def get(self, workspace: Workspace, source_id: str) -> StoredSource | None:
        with (
            self._pool.connection() as conn,
            conn.cursor(row_factory=class_row(StoredSource)) as cursor,
        ):
            return cursor.execute(
                f"SELECT {_COLUMNS} FROM gateway_sources.sources"  # noqa: S608 # nosec B608
                f" WHERE source_id = %s AND owner = %s AND {_NOT_GONE}",
                (source_id, owner_of(workspace)),
            ).fetchone()

    def owned(self, workspace: Workspace) -> list[StoredSource]:
        with self._pool.connection() as conn:
            return self._owned(conn, owner_of(workspace))

    @staticmethod
    def _owned(conn: psycopg.Connection[Any], owner: str) -> list[StoredSource]:
        with conn.cursor(row_factory=class_row(StoredSource)) as cursor:
            return cursor.execute(
                f"SELECT {_COLUMNS} FROM gateway_sources.sources"  # noqa: S608 # nosec B608
                f" WHERE owner = %s AND {_NOT_GONE} ORDER BY title, source_id",
                (owner,),
            ).fetchall()

    def password(self, workspace: Workspace, source: StoredSource) -> SecretStr:
        """Raises `Unreadable`. The owner comes from the caller, never from the stored row."""
        binding = replace(source.binding, owner=owner_of(workspace))
        return self._vault.open(source.key_id, source.password, binding)

    def delete(self, workspace: Workspace, source_id: str) -> bool:
        with self._pool.connection() as conn:
            done = conn.execute(
                "DELETE FROM gateway_sources.sources WHERE source_id = %s AND owner = %s",
                (source_id, owner_of(workspace)),
            )
        return done.rowcount == 1

    def delete_all(self, workspace: Workspace) -> list[str]:
        """Every source of that owner, unfinished drafts included; their IDs."""
        with self._pool.connection() as conn:
            gone = conn.execute(
                "DELETE FROM gateway_sources.sources WHERE owner = %s RETURNING source_id",
                (owner_of(workspace),),
            )
            return [row[0] for row in gone]

    def rekey(self) -> tuple[int, list[str]]:
        """Encrypt every password again that another key encrypted: how many, and the sources whose
        password does not open. Each is its own transaction, so it can be stopped and run again."""
        changed, unreadable, after = 0, list[str](), ""
        while True:
            with (
                self._pool.connection() as conn,
                conn.cursor(row_factory=class_row(StoredSource)) as cursor,
            ):
                source = cursor.execute(
                    f"SELECT {_COLUMNS} FROM gateway_sources.sources"  # noqa: S608 # nosec B608
                    " WHERE key_id <> %s AND source_id > %s ORDER BY source_id LIMIT 1 FOR UPDATE",
                    (self._vault.writing, after),
                ).fetchone()
                if source is None:
                    return changed, unreadable
                after = source.source_id
                try:
                    password = self._vault.open(source.key_id, source.password, source.binding)
                except Unreadable:
                    unreadable.append(source.source_id)
                    continue
                conn.execute(
                    "UPDATE gateway_sources.sources SET key_id = %s, password = %s"
                    " WHERE source_id = %s",
                    (*self._vault.seal(password, source.binding), source.source_id),
                )
                changed += 1
