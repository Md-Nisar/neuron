# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Workspaces' own sources, ready to answer (ADR 0024 decisions 1, 5, 7 and 9; DG-05.07).

The store is read at every call and again before every statement, so a source that was changed,
turned off or deleted runs nothing more. What is kept between calls (the executor and the
columns' types) belongs to exactly the row it was made from.
"""

from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field
from typing import Any

import psycopg
import structlog
from pydantic import SecretStr

from neuron_agent.data_gateway import valuecheck
from neuron_agent.data_gateway.ask import lookups
from neuron_agent.data_gateway.audit import Record
from neuron_agent.data_gateway.auth import Workspace
from neuron_agent.data_gateway.contained import ContainedExecutor
from neuron_agent.data_gateway.destination import Destination, Network
from neuron_agent.data_gateway.engine import Listed
from neuron_agent.data_gateway.executor import MAX_BYTES, ExecutionFailed, Rows, Runs
from neuron_agent.data_gateway.semantic import Term
from neuron_agent.data_gateway.sources import WORKSPACE_ROLE, ColumnConfig, SourceConfig
from neuron_agent.data_gateway.store import SourceStore, StoredSource, owner_of
from neuron_agent.data_gateway.validator import Column, PiiPolicy, ValidatedSql, readable
from neuron_agent.data_gateway.vault import Binding

log = structlog.get_logger(__name__)

KEPT_SECONDS = 300.0  # an executor, which holds a password, unused this long is dropped
MAX_KEPT = 64
_FIRST_PURGE_SECONDS = 60.0
_PURGE_SECONDS = 3600.0  # drafts older than a day are deleted this often
# How long the columns' types are trusted, as long as a login's rights (`HARDENED_SECONDS`): a
# column whose type changed is hidden within this.
TYPES_SECONDS = 60.0
VALUES_SECONDS = 300.0  # how long the values of listed columns are trusted


class NothingToAsk(Exception):
    """Every column was hidden: none has the type it was reviewed with any more."""


@dataclass(eq=False)
class _Kept:
    stored: StoredSource
    source: SourceConfig  # as reviewed
    executor: ContainedExecutor
    used: float
    shown: SourceConfig | None = None  # without the columns whose type changed
    checked: float = field(default=0.0)
    values: Listed | None = None  # of the listed columns
    listed: float = field(default=0.0)


@dataclass(frozen=True)
class Opened:
    source: SourceConfig
    executor: Runs
    version: Hashable  # changes with anything an answer depends on, but for `values`
    kept: _Kept = field(repr=False)


class _Guarded:
    """Runs a statement only while the source is still exactly the one the call began with."""

    def __init__(self, store: SourceStore, workspace: Workspace, kept: _Kept) -> None:
        self._store, self._workspace, self._kept = store, workspace, kept

    def run(
        self, statement: ValidatedSql, *, role: str, max_rows: int, max_bytes: int = MAX_BYTES
    ) -> Rows:
        return self._kept.executor.run(
            statement, role=role, max_rows=max_rows, max_bytes=max_bytes, still=self._still
        )

    def _still(self) -> None:
        stored = self._kept.stored
        try:
            now = self._store.get(self._workspace, stored.source_id)
        except psycopg.Error as exc:
            raise ExecutionFailed from exc
        if now is None or not now.on or now.version != stored.version:
            raise ExecutionFailed


class WorkspaceSources:
    def __init__(
        self, store: SourceStore, *, refused: Iterable[Network] = (), allow_private: bool = False
    ) -> None:
        self.store = store
        self._refused, self._allow_private = tuple(refused), allow_private
        self._lock = threading.Lock()
        self._closed = False
        self._kept: OrderedDict[str, _Kept] = OrderedDict()  # by source, last used last
        self._sweeper: threading.Timer | None = None
        self._purge_later(_FIRST_PURGE_SECONDS)

    def listed(self, workspace: Workspace) -> list[StoredSource]:
        return [stored for stored in self.store.owned(workspace) if stored.on]

    def find(self, workspace: Workspace, source_id: str) -> StoredSource | None:
        """The workspace's source, on or not. Raises `psycopg.Error` when the store is down."""
        stored = self.store.get(workspace, source_id)
        if stored is None or not stored.on:
            self._drop(source_id, owner_of(workspace))
        return stored

    def open(self, workspace: Workspace, stored: StoredSource) -> Opened:
        """What `find` gave, ready to run. Raises `Unreadable`, `NothingToAsk` or
        `ExecutionFailed`."""
        kept = self._keep(workspace, stored)
        if kept.shown is None or time.monotonic() - kept.checked > TYPES_SECONDS:
            kept.shown = _shown(kept.source, kept.executor.column_types())
            kept.checked = time.monotonic()
        shown = kept.shown
        if not shown.tables:
            raise NothingToAsk
        columns = frozenset((t, c) for t, found in shown.tables.items() for c in found)
        return Opened(shown, _Guarded(self.store, workspace, kept), (stored.version, columns), kept)

    def values(self, opened: Opened, record: Record) -> Listed:
        """Every value of the columns someone chose to list to the model (DG-05.25). Their tables
        go in the audit each time, also when the values were kept. Raises `ExecutionBusy`."""
        source, kept = opened.source, opened.kept
        columns = [(t, n) for t, found in source.tables.items() for n in found if found[n].listed]
        if not columns:
            return {}
        if kept.values is None or time.monotonic() - kept.listed > VALUES_SECONDS:
            run = lookups(
                opened.executor, source.catalog(), source.source_id, WORKSPACE_ROLE, record
            )
            kept.values = valuecheck.every_value(columns, run)
            kept.listed = time.monotonic()
        listed = {column: kept.values[column] for column in columns if column in kept.values}
        tables = dict.fromkeys(table for table, _ in listed)
        record.tables += tuple(t for t in tables if t not in record.tables)
        return listed

    def close(self) -> None:
        with self._lock:
            self._closed = True
            kept = list(self._kept.values())
            self._kept.clear()
            if self._sweeper is not None:
                self._sweeper.cancel()
            self._purger.cancel()
        for one in kept:
            one.executor.close()
        self.store.close()

    def _keep(self, workspace: Workspace, stored: StoredSource) -> _Kept:
        now = time.monotonic()
        with self._lock:
            kept = self._kept.get(stored.source_id)
            if kept is None or kept.stored != stored:
                password = self.store.password(workspace, stored)
                source, executor = self._make(stored.binding, password, stored.title, stored.tables)
                made = _Kept(stored, source, executor, used=now)
                self._kept[stored.source_id] = made
                gone = [kept] if kept is not None else []
                kept = made
            else:
                gone = []
            kept.used = now
            self._kept.move_to_end(stored.source_id)
            if len(self._kept) > MAX_KEPT:
                gone.append(self._kept.popitem(last=False)[1])
            if self._sweeper is None:
                self._sweep_later()
        for other in gone:
            other.executor.close()
        return kept

    def executor(self, place: Binding, password: SecretStr) -> ContainedExecutor:
        """For the operations that choose the tables. The caller closes it. Raises `ValueError`
        for a host that is not a public DNS name."""
        return self._make(place, password, "draft", {"draft.draft": {}})[1]

    def _make(
        self, place: Binding, password: SecretStr, title: str, tables: dict[str, dict[str, Any]]
    ) -> tuple[SourceConfig, ContainedExecutor]:
        source = SourceConfig.model_validate(
            {
                "source_id": place.source_id,
                "title": title,
                "description": "",
                "shared_login": True,
                "logins": {WORKSPACE_ROLE: place.username},
                "database": {
                    "host": place.host,
                    "port": place.port,
                    "dbname": place.dbname,
                    "sslmode": "verify-full",
                },
                "tables": tables,
                "pii": PiiPolicy.MASK,  # a column tagged `pii` is one shown only as a count
            }
        )
        server = Destination(place.host, place.port, self._refused, self._allow_private)
        executor = ContainedExecutor(
            source,
            {place.username: password},
            server.dial,
            place.ca_pem,
            owner=place.owner,
        )
        return source, executor

    def _drop(self, source_id: str, owner: str) -> None:
        with self._lock:
            kept = self._kept.get(source_id)
            if kept is None or kept.stored.owner != owner:  # asked about by another workspace
                return
            del self._kept[source_id]
        kept.executor.close()

    def _purge_later(self, seconds: float) -> None:
        self._purger = threading.Timer(seconds, self._purge)
        self._purger.daemon = True
        self._purger.start()

    def _purge(self) -> None:
        try:
            self.store.purge_drafts()
        except psycopg.Error as exc:
            log.warning("data_gateway_source_store_failed", error=type(exc).__name__)
        with self._lock:
            if not self._closed:
                self._purge_later(_PURGE_SECONDS)

    def _sweep_later(self) -> None:
        self._sweeper = threading.Timer(KEPT_SECONDS / 2, self._sweep)
        self._sweeper.daemon = True
        self._sweeper.start()

    def _sweep(self) -> None:
        with self._lock:
            oldest = time.monotonic() - KEPT_SECONDS
            gone = [self._kept.pop(i) for i, k in list(self._kept.items()) if k.used < oldest]
            self._sweeper = None
            if self._kept:
                self._sweep_later()
        for kept in gone:
            kept.executor.close()


# `format_type`'s names for PostgreSQL's own types, beside those `readable` knows.
_BUILT_IN = frozenset(
    {
        *("text", "character varying", "character", "json", "jsonb", "uuid", "bytea", "interval"),
        *("time without time zone", "time with time zone", "inet", "cidr", "money"),
    }
)
_LENGTH = re.compile(r"\([\d,]+\)")


def _named(column: ColumnConfig) -> ColumnConfig:
    """The column as the SQL model sees it. A type someone made can be named like an instruction."""
    kind = _LENGTH.sub("", column.type).removesuffix("[]")
    if kind in _BUILT_IN or readable(Column(kind)):
        return column
    return column.model_copy(update={"type": "other"})


def definitions(stored: StoredSource) -> tuple[Term, ...]:
    """What the workspace wrote, as the engine reads an operator's terms (decision 17)."""
    terms: dict[str, Term] = {}
    for n, one in enumerate(stored.definitions, 1):
        term_id = re.sub(r"[^a-z0-9]+", "_", one["name"].lower()).strip("_")
        # A name in another script has none of these letters, and "No-show" and "No show" the same.
        while not term_id or term_id in terms:
            term_id = f"definition_{n}" if not term_id else f"{term_id}_{n}"
        terms[term_id] = Term(term_id, one["name"], "entity", one["text"], (), certified=False)
    return tuple(terms.values())


def _shown(source: SourceConfig, live: dict[str, dict[str, str]]) -> SourceConfig:
    """The source without each column that is gone, unreadable, or not of the reviewed type."""
    tables = {
        table: {n: _named(c) for n, c in columns.items() if live.get(table, {}).get(n) == c.type}
        for table, columns in source.tables.items()
    }
    hidden = sum(map(len, source.tables.values())) - sum(map(len, tables.values()))
    if hidden:
        log.warning("data_gateway_columns_hidden", source_id=source.source_id, columns=hidden)
    # Not `model_copy`, which would copy the catalog the source has already made.
    return SourceConfig.model_construct(
        **{**dict(source), "tables": {table: found for table, found in tables.items() if found}}
    )
