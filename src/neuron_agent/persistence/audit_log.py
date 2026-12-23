# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The tamper-evident audit log: audit events as a hash chain in Postgres (ADR 0021).

Every event `observability.audit.audit` emits is also queued here and appended by
`neuron_audit_append` (migration 39), the only access the app role has: it can add entries, never
read, change or delete them. Each entry's hash covers the previous one, so a change or a gap
breaks the chain and `verify` names the entry. The table's owner could rebuild the whole chain,
so its newest hash (an anchor) also goes to the audit logger, for a store the owner cannot edit.

Writes are asynchronous and never fail a request: the log line stays the immediate record, and
events a full queue refuses are counted in the chain itself.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import threading
import time
import uuid
from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import structlog
from psycopg_pool import AsyncConnectionPool

from neuron_agent.observability.audit import recording

GENESIS_HASH = "0" * 64
MAX_QUEUED = 10_000
MAX_BATCH = 500  # `neuron_audit_append` refuses over 1000
_MAX_VALUE_CHARS = 256
_FLUSH_SECONDS = 0.5
_WRITE_TIMEOUT_SECONDS = 5.0
_ANCHOR_SECONDS = 60.0
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Events anyone can cause without signing in, or by sending too many requests.
_COUNTED = frozenset({"auth_failed", "limit_exceeded"})
_PRUNED = "audit_log_pruned"
# What differs between two refusals of the same kind.
_PER_REQUEST = frozenset({"request_id", "run_id", "timestamp"})
_ANCHOR = re.compile(r"[0-9]{1,18}:[0-9a-f]{64}")

logger = structlog.get_logger(__name__)
_anchor_logger = structlog.get_logger("neuron_agent.audit")


@dataclass(frozen=True)
class Anchor:
    """An entry's number and hash. Kept elsewhere, it shows whether the log up to it changed."""

    seq: int
    hash: str

    @classmethod
    def parse(cls, text: str) -> Anchor:
        """Read `SEQ:HASH`, as `verify` prints it; `ValueError` otherwise."""
        if not _ANCHOR.fullmatch(text):
            raise ValueError("an anchor is SEQ:HASH, as verify prints it")
        seq, _, digest = text.partition(":")
        return cls(int(seq), digest)

    def __str__(self) -> str:
        return f"{self.seq}:{self.hash}"


@dataclass(frozen=True)
class Verdict:
    """What `verify` found: `problem` is None when the chain is whole."""

    entries: int
    head: Anchor
    base: Anchor
    problem: str | None = None


def entry_hash(prev_hash: str, seq: int, recorded_at: datetime, payload: str) -> str:
    """The hash `neuron_audit_append` stores, computed here without the database."""
    micros = (recorded_at - _EPOCH) // timedelta(microseconds=1)
    return hashlib.sha256(f"{prev_hash}\n{seq}\n{micros}\n{payload}".encode()).hexdigest()


def _payload(event: Mapping[str, object]) -> str:
    """ASCII JSON of the fields that are set, with a unique ID and long values cut."""
    fields = {
        name: value[:_MAX_VALUE_CHARS] if isinstance(value, str) else value
        for name, value in event.items()
        if value is not None
    }
    return json.dumps({**fields, "event_id": str(uuid.uuid4())}, sort_keys=True, default=str)


class AuditQueue:
    """Audit events waiting to be written; `record` may be called from any thread."""

    def __init__(self, max_queued: int = MAX_QUEUED) -> None:
        self._max_queued = max_queued
        self._lock = threading.Lock()
        self._events: deque[str] = deque()
        self._refusals: dict[tuple[tuple[str, object], ...], int] = {}
        self._dropped = 0

    def __len__(self) -> int:
        return len(self._events) + len(self._refusals)

    @property
    def unwritten(self) -> int:
        """How many events are waiting or were dropped, each refusal counted."""
        with self._lock:
            return len(self._events) + sum(self._refusals.values()) + self._dropped

    def record(self, event: Mapping[str, object]) -> None:
        with self._lock:
            if event["event"] in _COUNTED:
                # One entry per kind and flush, with a count: a flood of refused requests must
                # not become a flood of rows.
                key = tuple(sorted((k, v) for k, v in event.items() if k not in _PER_REQUEST))
                if key in self._refusals:
                    self._refusals[key] += 1
                    return
                if len(self) < self._max_queued:
                    self._refusals[key] = 1
                    return
            elif len(self) < self._max_queued:
                self._events.append(_payload(event))
                return
            self._dropped += 1

    def take(self) -> list[str]:
        """Remove and return up to `MAX_BATCH` payloads, oldest first."""
        with self._lock:
            batch = [self._events.popleft() for _ in range(min(len(self._events), MAX_BATCH))]
            if self._events:
                return batch
            now = datetime.now(UTC).isoformat()
            while self._refusals and len(batch) < MAX_BATCH:
                key, count = self._refusals.popitem()
                batch.append(_payload({**dict(key), "count": count, "timestamp": now}))
            if self._dropped and not self._refusals:
                batch.append(
                    _payload(
                        {"event": "audit_events_dropped", "count": self._dropped, "timestamp": now}
                    )
                )
                self._dropped = 0
            return batch


class AuditLogWriter:
    """Writes this process's audit events to the log in the background, in order.

    A batch that fails is kept and sent again, so entries can repeat (same `event_id`) when the
    connection was lost after the commit, but are never skipped while the process lives.
    """

    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self._pool = pool
        self._queue = AuditQueue()
        self._recording = recording(self._queue.record)
        self._batch: list[str] = []
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._failing = False
        self._head: Anchor | None = None  # written and not anchored yet
        self._anchored_at = float("-inf")

    def start(self) -> None:
        self._recording.__enter__()
        self._task = asyncio.create_task(self._run())

    async def close(self) -> None:
        """Stop recording and write what is queued; what cannot be written is logged as lost."""
        self._recording.__exit__(None, None, None)
        self._stop.set()
        if self._task is not None:
            await self._task
        if lost := len(self._batch) + self._queue.unwritten:
            logger.error("audit_log_events_lost", count=lost)

    async def _run(self) -> None:
        stopping = False
        while not stopping:
            try:
                await asyncio.wait_for(self._stop.wait(), _FLUSH_SECONDS)
            except TimeoutError:
                pass
            stopping = self._stop.is_set()  # read first: then this flush takes the last events
            await self._flush()
            self._anchor()

    async def _flush(self) -> None:
        while batch := self._batch or self._queue.take():
            self._batch = batch
            try:
                async with asyncio.timeout(_WRITE_TIMEOUT_SECONDS), self._pool.connection() as conn:
                    self._head = await append(conn, batch)
            except Exception as exc:  # noqa: BLE001 - the writer must outlive any failure
                if not self._failing:
                    logger.error("audit_log_write_failed", error_type=type(exc).__name__)
                self._failing = True
                return
            self._batch = []
            if self._failing:
                self._failing = False
                logger.info("audit_log_write_recovered")

    def _anchor(self) -> None:
        """Log the newest entry this process wrote: once a minute at most, and at the end."""
        due = time.monotonic() - self._anchored_at >= _ANCHOR_SECONDS or self._stop.is_set()
        if self._head is not None and due:
            _anchor_logger.info(
                "audit_log_anchor", audit=True, seq=self._head.seq, hash=self._head.hash
            )
            self._head = None
            self._anchored_at = time.monotonic()


async def append(conn: psycopg.AsyncConnection[Any], payloads: list[str]) -> Anchor:
    """Append the payloads as one transaction; returns the new end of the chain."""
    cursor = await conn.execute(
        "SELECT head_seq, head_hash FROM neuron_audit_append(%s::text[])", (payloads,)
    )
    row = await cursor.fetchone()
    assert row is not None  # nosec B101
    return Anchor(row["head_seq"], row["head_hash"])


@contextmanager
def queued() -> Iterator[AuditQueue]:
    """Collect the audit events of an operator command, which writes them when it ends."""
    queue = AuditQueue()
    with recording(queue.record):
        yield queue


async def write_all(conn: psycopg.AsyncConnection[Any], queue: AuditQueue) -> None:
    while batch := queue.take():
        await append(conn, batch)


async def _ends(conn: psycopg.AsyncConnection[Any]) -> tuple[Anchor, Anchor]:
    """The last pruned entry (or the genesis) and the newest one, as the head row has them."""
    cursor = await conn.execute("SELECT base_seq, base_hash, seq, hash FROM neuron_audit_head")
    row = await cursor.fetchone()
    if row is None:
        return Anchor(0, GENESIS_HASH), Anchor(-1, "")
    return Anchor(row["base_seq"], row["base_hash"]), Anchor(row["seq"], row["hash"])


def _entry_problem(row: dict[str, Any], last: Anchor, anchor: Anchor | None) -> str | None:
    """What is wrong with the entry after `last`, if anything."""
    seq = row["seq"]
    if seq != last.seq + 1:
        return f"entry {last.seq + 1} is missing"
    digest = entry_hash(last.hash, seq, row["recorded_at"], row["payload"])
    if row["prev_hash"] != last.hash or row["hash"] != digest:
        return f"entry {seq} was changed"
    if anchor is not None and anchor.seq == seq and anchor.hash != digest:
        return f"entry {seq} differs from the anchor"
    return None


def _records_prune(payload: str, base: Anchor) -> bool:
    return f'"event": "{_PRUNED}"' in payload and f'"resource_id": "{base}"' in payload


def _anchor_problem(anchor: Anchor | None, base: Anchor) -> str | None:
    """Whether what was pruned already rules the anchor out."""
    if anchor is None or anchor.seq > base.seq:
        return None
    if anchor.seq < base.seq:
        return f"entry {anchor.seq} of the anchor was pruned"
    return None if anchor == base else f"entry {base.seq} differs from the anchor"


async def verify(conn: psycopg.AsyncConnection[Any], anchor: Anchor | None = None) -> Verdict:
    """Recompute every hash, as the table's owner, on one snapshot, so writers may go on."""
    async with conn.transaction():
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        base, head = await _ends(conn)
        last = base

        def verdict(problem: str | None = None) -> Verdict:
            return Verdict(last.seq - base.seq, head, base, problem)

        if head.seq < 0:
            return verdict("the head row is missing")
        if problem := _anchor_problem(anchor, base):
            return verdict(problem)
        # Cutting off the oldest entries needs no hash rebuilt, so a prune must be on record.
        # Any matching entry will do: the app can append false ones, and must not cause an alarm.
        prune_recorded = base.seq == 0
        async with conn.cursor(name="neuron_audit_verify") as cursor:
            await cursor.execute(
                "SELECT seq, recorded_at, payload, prev_hash, hash FROM neuron_audit_log"
                " ORDER BY seq"
            )
            async for row in cursor:
                if problem := _entry_problem(row, last, anchor):
                    return verdict(problem)
                last = Anchor(row["seq"], row["hash"])
                prune_recorded = prune_recorded or _records_prune(row["payload"], base)
        if last != head:
            return verdict(f"the log ends at entry {last.seq}, not {head.seq}")
        if anchor is not None and anchor.seq > last.seq:
            return verdict(f"the log ends before entry {anchor.seq}, the anchor")
        if not prune_recorded:
            return verdict(f"entries up to {base.seq} are gone and no prune is recorded")
        return verdict()


async def prune(conn: psycopg.AsyncConnection[Any], *, older_than: timedelta) -> int:
    """Delete the oldest entries, as the table's owner, and record that in the log.

    The last deleted entry's hash becomes the base, so the rest still verifies. Verify first:
    pruning a broken chain would delete the evidence.
    """
    async with conn.transaction():
        await conn.execute("SELECT 1 FROM neuron_audit_head FOR UPDATE")
        base, head = await _ends(conn)
        cursor = await conn.execute(
            "SELECT coalesce(min(seq) - 1, %s) AS seq FROM neuron_audit_log"
            " WHERE recorded_at >= now() - %s",
            (head.seq, older_than),
        )
        row = await cursor.fetchone()
        assert row is not None  # nosec B101
        last = row["seq"]
        if last <= base.seq:
            return 0
        cursor = await conn.execute(
            "UPDATE neuron_audit_head SET base_seq = e.seq, base_hash = e.hash"
            " FROM neuron_audit_log e WHERE e.seq = %s RETURNING base_hash",
            (last,),
        )
        row = await cursor.fetchone()
        assert row is not None  # nosec B101
        await conn.execute("DELETE FROM neuron_audit_log WHERE seq <= %s", (last,))
        event = {
            "event": _PRUNED,
            "outcome": "allowed",
            "action": "audit_log:prune",
            "resource_type": "audit_log",
            "resource_id": str(Anchor(last, row["base_hash"])),  # `verify` looks for it
            "count": last - base.seq,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        await append(conn, [_payload(event)])
        return int(last - base.seq)
