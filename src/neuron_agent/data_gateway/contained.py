# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Runs everything that touches a customer's server in a child process (ADR 0024 decision 7;
DG-05.04).

The customer controls the server, and every limit in `executor.py` is one the server enforces.
So the limits here do not depend on it:

- **Time.** The gateway kills the child at a deadline, start and connection included.
- **Size.** The child has no network of its own. It connects to a relay in this process, which
  opens the real connection and closes it when the server has sent too much. The child's memory
  is capped too, and so is its reply.
- **Rights.** The child starts with an empty environment and one source's passwords, and then
  gives up the rest (`sandbox.py`). Its reply is plain JSON, checked here value by value.

Starting a child takes about half a second, so one that worked is kept briefly for its source's
next statement. It is never used for another source. Any failure but an ordinary one ends it.
"""

from __future__ import annotations

import contextlib
import json
import re
import selectors
import socket
import subprocess  # nosec B404 - one fixed command, no shell
import sys
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import Callable, Hashable, Iterator, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import certifi
import structlog
from pydantic import SecretStr

from neuron_agent.data_gateway.contract import Status
from neuron_agent.data_gateway.executor import (
    MAX_BYTES,
    ExecutionBusy,
    ExecutionFailed,
    ExecutionTimeout,
    NotGrouped,
    NotHardened,
    Rows,
)
from neuron_agent.data_gateway.onboard import Report
from neuron_agent.data_gateway.source_contract import (
    MAX_COLUMNS,
    ListedColumn,
    Problem,
    SourceTables,
    Unusable,
)
from neuron_agent.data_gateway.sources import SourceConfig, is_column, is_table
from neuron_agent.data_gateway.validator import Column, ValidatedSql, readable

log = structlog.get_logger(__name__)

# Opens the connection to the customer's server. It decides the address, on every call.
type Dial = Callable[[], socket.socket]

MAX_FROM_SERVER = 8 * 1024 * 1024  # bytes the server may send during one operation
MAX_REPLY = 2 * 1024 * 1024  # `MAX_BYTES` of values, escaped as JSON
MAX_PER_SOURCE = 2
MAX_CHILDREN = 8  # over all sources, each up to `sandbox.MEMORY_BYTES`
MAX_PER_OWNER = 2  # over all of an owner's sources; the second only while half of all are free
# A sound server answers or cancels within its statement timeout. One that takes this much longer,
# or is killed at the deadline, is left alone for a while: twice as long each time, up to an hour.
_LATE_SECONDS = 5.0
_FIRST_REST = 60.0
_LONGEST_REST = 3600.0
_MOST_RESTING = 1024
_MOST_TABLES = 500  # listed to choose from
# A child may connect to its relay's port on any address, so no other service that this process can
# reach may listen on these. Below the range Linux gives to outgoing connections.
RELAY_PORTS = range(28200, 28232)
IDLE_SECONDS = 30.0
LIFE_SECONDS = 300.0  # a busy child is replaced after this, well before its CPU limit
_WAIT_FOR_CHILD = 5.0
# Added to the source's statement timeout: starting the child, connecting, and the reply.
_OVERHEAD_SECONDS = 10.0
_DIAL_TIMEOUT = 5.0
_CHUNK = 64 * 1024
_COMMAND = [sys.executable, "-I", "-m", "neuron_agent.data_gateway.child"]
_TYPE_NAME = re.compile(r"[A-Za-z]{1,60}")


def _listen() -> socket.socket:
    for port in RELAY_PORTS:
        with contextlib.suppress(OSError):  # another child's
            return socket.create_server(("127.0.0.1", port), backlog=1)
    raise OSError("no relay port is free")


class _Relay:
    """Carries bytes between one child and the customer's server, and counts the server's."""

    def __init__(self, dial: Dial, connections: int) -> None:
        self._dial = dial
        self._listener = _listen()
        self.port: int = self._listener.getsockname()[1]
        self.received = 0
        self.flooded = False
        self._free = threading.BoundedSemaphore(connections)
        self._lock = threading.Lock()
        self._closed = False
        self._open = {self._listener}
        self._run(self._serve)

    @staticmethod
    def _run(target: Callable[..., None], *args: socket.socket) -> None:
        threading.Thread(target=target, args=args, name="data-gateway-relay", daemon=True).start()

    def new_budget(self) -> None:
        self.received = 0

    def close(self) -> None:
        """Wakes every thread, which then closes its own sockets."""
        with self._lock:
            self._closed = True
            for held in self._open:
                with contextlib.suppress(OSError):
                    held.shutdown(socket.SHUT_RDWR)

    @contextlib.contextmanager
    def _held(self, held: socket.socket) -> Iterator[socket.socket]:
        with held:
            with self._lock:
                if self._closed:
                    raise OSError("closed")
                self._open.add(held)
            try:
                yield held
            finally:
                with self._lock:
                    self._open.discard(held)

    def _serve(self) -> None:
        with self._listener, contextlib.suppress(OSError):  # raised once `close` was called
            while True:
                child = self._listener.accept()[0]
                if self._free.acquire(blocking=False):
                    self._run(self._connect, child)
                else:
                    child.close()

    def _connect(self, child: socket.socket) -> None:
        try:
            with contextlib.suppress(OSError), self._held(child):
                try:
                    server = self._dial()
                except Exception as exc:  # noqa: BLE001 - a refused address too: never the host
                    log.warning("data_gateway_source_unreachable", error=type(exc).__name__)
                    return
                with self._held(server):
                    self._carry(child, server)
        finally:
            self._free.release()

    def _carry(self, child: socket.socket, server: socket.socket) -> None:
        with selectors.DefaultSelector() as waiting:
            for end, other in ((child, server), (server, child)):
                end.settimeout(_DIAL_TIMEOUT)
                waiting.register(end, selectors.EVENT_READ, (end, other))
            while True:
                for ready, _ in waiting.select():
                    source, target = ready.data
                    data = source.recv(_CHUNK)
                    if not data:
                        return
                    if source is server:
                        self.received += len(data)
                        if self.received > MAX_FROM_SERVER:
                            self.flooded = True
                            return
                    target.sendall(data)


class _Broken(Exception):
    """The child gave no usable reply and must not be used again."""


class _Child:
    def __init__(
        self,
        source: SourceConfig,
        passwords: Mapping[str, SecretStr],
        dial: Dial,
        ca: str | None = None,
        owner: Hashable = None,
    ) -> None:
        assert source.database is not None  # nosec B101 - checked by `ContainedExecutor`
        self.started = time.monotonic()
        self.owner = owner
        self.relay = _Relay(dial, len(source.logins) + 1)
        try:
            self._process = subprocess.Popen(  # noqa: S603 # nosec B603 - fixed command, no shell
                _COMMAND,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={},
                cwd="/",
                close_fds=True,
            )
        except OSError:
            self.relay.close()
            raise
        self._start = {
            # Paths mean nothing to the child, which can open none.
            "source": source.model_dump(
                mode="json", exclude={"semantic_model", "verified_queries"}
            ),
            "passwords": {login: p.get_secret_value() for login, p in passwords.items()},
            "port": self.relay.port,
            "ca": certifi.contents() if ca is None else ca,
        }

    def begin(self, deadline: float) -> None:
        reply = self._exchange(self._start, deadline)
        self._start = {}  # the passwords
        if reply.get("ok") != {}:
            log.error("data_gateway_sandbox_unavailable", error=_type_name(reply))
            raise _Broken

    def ask(self, operation: str, arguments: dict[str, Any], deadline: float) -> dict[str, Any]:
        self.relay.new_budget()
        return self._exchange({"operation": operation, "arguments": arguments}, deadline)

    def _exchange(self, message: dict[str, Any], deadline: float) -> dict[str, Any]:
        """One line out and one line back. The child is killed at the deadline, which ends a
        blocked read or write here too."""
        assert self._process.stdin is not None and self._process.stdout is not None  # nosec B101
        late = threading.Event()

        def expire() -> None:
            late.set()
            self._process.kill()

        timer = threading.Timer(max(deadline - time.monotonic(), 0.0), expire)
        timer.daemon = True
        timer.start()
        try:
            self._process.stdin.write(json.dumps(message).encode() + b"\n")
            self._process.stdin.flush()
            line = self._process.stdout.readline(MAX_REPLY + 1)
        except OSError:
            line = b""
        finally:
            timer.cancel()
        if late.is_set():
            raise ExecutionTimeout
        if not line.endswith(b"\n") or len(line) > MAX_REPLY:
            raise _Broken
        try:
            reply = json.loads(line)
        except (ValueError, RecursionError) as exc:
            raise _Broken from exc
        if not isinstance(reply, dict) or not isinstance(reply.get("error", ""), str):
            raise _Broken
        return reply

    def close(self) -> None:
        self._process.kill()
        self._process.wait()  # before its relay's port can be another child's
        self.relay.close()
        for pipe in (self._process.stdin, self._process.stdout):
            if pipe is not None:
                with contextlib.suppress(OSError):  # a write the child never read
                    pipe.close()


def _type_name(reply: dict[str, Any]) -> str:
    """The type of the child's error, for the log: the child may be under the server's control."""
    name = reply.get("type")
    return name if isinstance(name, str) and _TYPE_NAME.fullmatch(name) else "unknown"


_DECODE: dict[str, Callable[[str], Any]] = {
    "int": int,
    "float": float,
    "Decimal": Decimal,
    "date": date.fromisoformat,
    "datetime": datetime.fromisoformat,
}


def decode(value: Any) -> Any:
    """What `child.encode` made of a value; anything else is refused."""
    if value is None or isinstance(value, bool | str):
        return value
    kind, text = value
    if not isinstance(text, str):
        raise TypeError("a value's text must be a string")
    return _DECODE[kind](text)


def _rows(reply: dict[str, Any], max_rows: int, max_bytes: int) -> Rows:
    columns, rows, truncated = reply["columns"], reply["rows"], reply["truncated"]
    if (
        not isinstance(columns, list)
        or not all(isinstance(c, str) for c in columns)
        or not isinstance(rows, list)
        or len(rows) > max_rows
        or not all(isinstance(r, list) and len(r) == len(columns) for r in rows)
        or not isinstance(truncated, bool)
    ):
        raise TypeError("malformed rows")
    if sum(len(v) for row in rows for v in row if isinstance(v, str)) > max_bytes:
        raise ValueError("too much data")
    return Rows(columns, [tuple(decode(v) for v in row) for row in rows], truncated)


def _texts(values: Any) -> list[str]:
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise TypeError("malformed texts")
    return values


def _plain(text: str, most: int) -> str:
    """The customer's text, short and on one line."""
    return "".join(c if c.isprintable() else "?" for c in text[:most])


class _Pool:
    """Every child of this process: how many run, and the idle ones kept for their owner."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._running: Counter[Hashable] = Counter()  # by owner
        self._idle: OrderedDict[_Child, tuple[object, threading.Timer]] = OrderedDict()

    def _full(self, owner: Hashable) -> bool:
        running, held = self._running.total(), self._running[owner]
        return running >= MAX_CHILDREN or (
            held > 0 and (held >= MAX_PER_OWNER or running >= MAX_CHILDREN // 2)
        )

    def _gives_way(self, owner: Hashable) -> _Child | None:
        """The oldest idle child whose end makes room for the owner."""
        own_only = self._running[owner] >= MAX_PER_OWNER
        return next((c for c in self._idle if not own_only or c.owner == owner), None)

    def reserve(self, owner: Hashable) -> None:
        """Room for one more child. Idle ones, of any source, give way to it."""
        end = time.monotonic() + _WAIT_FOR_CHILD
        while True:
            with self._changed:
                while self._full(owner) and (child := self._gives_way(owner)) is None:
                    if not self._changed.wait(end - time.monotonic()):
                        raise ExecutionBusy
                if not self._full(owner):
                    self._running[owner] += 1
                    return
                assert child is not None  # nosec B101 - the loop above
                self._idle.pop(child)[1].cancel()
            self.end(child)

    def release(self, owner: Hashable) -> None:
        with self._changed:
            self._running[owner] -= 1
            if not self._running[owner]:
                del self._running[owner]
            # Each waits for its own room, so all look again.
            self._changed.notify_all()

    def end(self, child: _Child) -> None:
        child.close()
        self.release(child.owner)

    def take(self, owner: object) -> _Child | None:
        """The owner's newest idle child. Whoever removes one from `_idle` must end or keep it."""
        with self._changed:
            for child, (whose, timer) in reversed(self._idle.items()):
                if whose is owner:
                    del self._idle[child]
                    timer.cancel()
                    return child
        return None

    def keep(self, owner: object, child: _Child) -> None:
        timer = threading.Timer(IDLE_SECONDS, self._expire, [child])
        timer.daemon = True
        with self._changed:
            self._idle[child] = (owner, timer)
            self._changed.notify_all()  # it can give way now
        timer.start()

    def _expire(self, child: _Child) -> None:
        with self._changed:
            if self._idle.pop(child, None) is None:
                return
        self.end(child)


_pool = _Pool()


class _Resting:
    """The servers that ran past their time, each with its owner, and until when it is left alone.
    An answer in time shortens nothing: a hostile server can choose what hangs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._servers: OrderedDict[Hashable, tuple[int, float]] = OrderedDict()

    def __contains__(self, server: Hashable) -> bool:
        with self._lock:
            return time.monotonic() < self._servers.get(server, (0, 0.0))[1]

    def late(self, server: Hashable) -> None:
        now = time.monotonic()
        with self._lock:
            times, until = self._servers.get(server, (0, 0.0))
            if now < until:
                return  # it began before the rest did
            times = times + 1 if now < until + _LONGEST_REST else 1
            rest = min(_FIRST_REST * 2 ** min(times - 1, 10), _LONGEST_REST)
            self._servers[server] = times, now + rest
            self._servers.move_to_end(server)
            if len(self._servers) > _MOST_RESTING:
                self._servers.popitem(last=False)


_resting = _Resting()


class ContainedExecutor:
    """`Executor` for a source whose server is not trusted, with the checks of `onboard.py`.

    `dial` is a `Destination`'s. `ca` is the customer's CA certificate as PEM text; without one,
    the public CAs are used. The source's own `ca_file` is not. All sources of one `owner` share
    its limit; a workspace's source whose server runs late is then refused for a while."""

    def __init__(
        self,
        source: SourceConfig,
        passwords: Mapping[str, SecretStr],
        dial: Dial,
        ca: str | None = None,
        *,
        owner: Hashable = None,
    ) -> None:
        if source.database is None:
            raise ValueError(f"source {source.source_id} has no database")
        if source.shared_login and source.database.sslmode != "verify-full":
            raise ValueError("a workspace's database needs sslmode verify-full")
        for password in passwords.values():
            # libpq reads up to the NUL, and would look elsewhere for a password it finds empty.
            if not password.get_secret_value() or "\0" in password.get_secret_value():
                raise ValueError("a password must not be empty or hold a NUL")
        self._source, self._passwords, self._dial = source, dict(passwords), dial
        self._ca = ca
        self._owner: Hashable = self if owner is None else owner
        # A source moved to another server starts anew; one added again for the same one does not.
        place = source.database
        self._server = None if owner is None else (owner, place.host, place.port)
        self._slots = threading.BoundedSemaphore(MAX_PER_SOURCE)
        self._closed = False

    def run(
        self,
        statement: ValidatedSql,
        *,
        role: str,
        max_rows: int,
        max_bytes: int = MAX_BYTES,
        still: Callable[[], None] | None = None,
    ) -> Rows:
        """`still` is called when nothing is left to wait for, and may raise to stop the run."""
        if not isinstance(statement, ValidatedSql) or not statement.made_for(
            self._source.source_id
        ):
            raise TypeError("only SQL validated for this source runs")
        return self._ask(
            "run",
            {"sql": statement.sql, "role": role, "max_rows": max_rows, "max_bytes": max_bytes},
            lambda reply: _rows(reply, max_rows, max_bytes),
            still,
        )

    def check(self) -> Report:
        """`onboard.check`: what the gateway refuses about the source, and what a person judges."""
        return self._ask(
            "check",
            {},
            lambda reply: Report(
                dict.fromkeys(_texts(reply["problems"])), dict.fromkeys(_texts(reply["warnings"]))
            ),
        )

    def draft_tables(self, schema: str) -> tuple[dict[str, dict[str, dict[str, str]]], list[str]]:
        """`onboard.draft_tables`: the tables the login may read, and notes.
        Column names are the customer's own text."""

        def read(reply: dict[str, Any]) -> tuple[dict[str, dict[str, dict[str, str]]], list[str]]:
            tables = {
                table: {name: {"type": _texts([c["type"]])[0]} for name, c in columns.items()}
                for table, columns in reply["tables"].items()
            }
            if not all(is_table(table) for table in tables):
                raise ValueError("malformed tables")
            return tables, _texts(reply["notes"])

        return self._ask("draft_tables", {"schema": schema}, read)

    def column_types(self) -> dict[str, dict[str, str]]:
        """`onboard.column_types`: the types now of the source's columns the login may read."""

        def read(reply: dict[str, Any]) -> dict[str, dict[str, str]]:
            return {
                table: dict(zip(columns, _texts(list(columns.values())), strict=True))
                for table, columns in reply["tables"].items()
            }

        return self._ask("column_types", {}, read)

    def test(self) -> Problem | None:
        """`onboard.probe`: why a workspace's login cannot be used."""

        def read(reply: dict[str, Any]) -> Problem | None:
            return None if reply["result"] == "ok" else Problem(reply["result"])

        try:
            return self._ask("test", {}, read)
        except ExecutionBusy:
            raise
        except ExecutionFailed:
            return Problem.UNREACHABLE

    def list_tables(self) -> SourceTables:
        """`onboard.list_tables`. The names are the customer's own text."""

        def read(reply: dict[str, Any]) -> SourceTables:
            listed: dict[str, dict[str, ListedColumn]] = {}
            truncated = reply["truncated"] is not False
            for table, columns in reply["tables"].items():
                if not is_table(table) or not all(is_column(name) for name in columns):
                    raise ValueError("malformed tables")
                if len(listed) == _MOST_TABLES or len(columns) > MAX_COLUMNS:
                    truncated = True
                    continue
                listed[table] = {
                    name: ListedColumn(type=_plain(kind, 64), text=not readable(Column(kind)))
                    for name, kind in zip(columns, _texts(list(columns.values())), strict=True)
                }
            refused = list(reply["unusable"].items())
            return SourceTables(
                status=Status.OK,
                tables=listed,
                unusable=[Unusable(name=_plain(n, 200), why=w) for n, w in refused[:_MOST_TABLES]],
                truncated=truncated or len(refused) > _MOST_TABLES,
            )

        return self._ask("list_tables", {}, read)

    def close(self) -> None:
        """End every idle child; one at work ends when its operation does."""
        self._closed = True
        while (child := _pool.take(self)) is not None:
            _pool.end(child)

    def _ask[T](
        self,
        operation: str,
        arguments: dict[str, Any],
        read: Callable[[dict[str, Any]], T],
        still: Callable[[], None] | None = None,
    ) -> T:
        if self._server in _resting:
            raise ExecutionBusy
        if not self._slots.acquire(timeout=_WAIT_FOR_CHILD):
            raise ExecutionBusy
        try:
            if self._server in _resting:  # since the wait for the slot
                raise ExecutionBusy
            child = _pool.take(self)
            if child is None:
                _pool.reserve(self._owner)
            keep = False
            # From here, not from the wait for a place: others' servers must not make this one late.
            begun, allowed = time.monotonic(), self._source.statement_timeout_ms / 1000
            deadline = begun + allowed + _OVERHEAD_SECONDS
            try:
                if child is None:
                    child = self._start(deadline)
                if still is not None:
                    still()
                reply = child.ask(operation, arguments, deadline)
                error = reply.get("error")
                if error is None:
                    try:
                        result = read(reply["ok"])
                    except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
                        raise _Broken from None
                    keep = True
                    return result
                if child.relay.flooded:
                    raise _Broken
                # The statement's own failure, which a sound child reports: keep it.
                keep = error in {"failed", "timeout", "not_hardened"}
                raise self._failure(error, reply)
            except _Broken:
                flooded = child is not None and child.relay.flooded
                log.warning(
                    "data_gateway_contained_failure",
                    source_id=self._source.source_id,
                    error="too_much_data" if flooded else "no_usable_reply",
                )
                raise ExecutionFailed from None
            finally:
                late = time.monotonic() - begun > allowed + _LATE_SECONDS
                if self._server is not None and late:
                    _resting.late(self._server)
                if child is not None:
                    fresh = time.monotonic() - child.started < LIFE_SECONDS
                    if keep and fresh and not self._closed:
                        _pool.keep(self, child)
                    else:
                        _pool.end(child)
        finally:
            self._slots.release()

    def _failure(self, error: object, reply: dict[str, Any]) -> ExecutionFailed:
        if error == "timeout":
            return ExecutionTimeout()
        if error == "not_hardened":
            log.error("data_gateway_source_not_hardened", source_id=self._source.source_id)
            return NotHardened()
        log.warning(
            "data_gateway_statement_failed",
            source_id=self._source.source_id,
            error=_type_name(reply),
        )
        return NotGrouped() if _type_name(reply) == "GroupingError" else ExecutionFailed()

    def _start(self, deadline: float) -> _Child:
        """A child in the place reserved for it, which is given back if none starts."""
        child = None
        try:
            child = _Child(self._source, self._passwords, self._dial, self._ca, self._owner)
            child.begin(deadline)
            return child
        except BaseException as exc:
            if child is not None:
                child.close()
            _pool.release(self._owner)
            if isinstance(exc, OSError):
                raise _Broken from exc
            raise
