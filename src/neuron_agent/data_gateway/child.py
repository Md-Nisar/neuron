# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The process that talks to one customer's server (ADR 0024 decision 7; DG-05.04).

Started by `contained.py` with an empty environment. It reads its source and that source's
passwords from standard input, gives up every other right (`sandbox.py`), and then answers one
request per line with one line of plain JSON. It exits when its input ends.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import IO, Any
from zoneinfo import ZoneInfo, available_timezones

import psycopg
from pydantic import SecretStr

from neuron_agent.data_gateway import onboard, sandbox
from neuron_agent.data_gateway.executor import (
    ExecutionFailed,
    ExecutionTimeout,
    Executor,
    NotHardened,
    connect,
)
from neuron_agent.data_gateway.sources import DatabaseConfig, SourceConfig
from neuron_agent.data_gateway.validator import received

_RELAY = "127.0.0.1"


def _open(
    database: DatabaseConfig, login: str, password: SecretStr, *, timeout_ms: int
) -> psycopg.Connection[tuple[Any, ...]]:
    return connect(database, login, password, timeout_ms=timeout_ms, hostaddr=_RELAY)


class _Relayed(Executor):
    def _connect(self, login: str) -> psycopg.Connection[tuple[Any, ...]]:
        return _open(
            self._database,
            login,
            self._passwords[login],
            timeout_ms=self._source.statement_timeout_ms,
        )


def encode(value: Any) -> Any:
    """A value `contained.decode` turns back into the type the envelope tells apart; any other
    type as the text the envelope would show."""
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, datetime):
        return ["datetime", value.isoformat()]
    if isinstance(value, date):
        return ["date", value.isoformat()]
    if isinstance(value, int | float | Decimal):
        return [type(value).__name__, str(value)]
    return str(value)


def _operations(source: SourceConfig, passwords: dict[str, SecretStr]) -> dict[str, Any]:
    executor = _Relayed(source, passwords)

    def run(sql: str, role: str, max_rows: int, max_bytes: int) -> dict[str, Any]:
        statement = received(sql, source.source_id)
        rows = executor.run(statement, role=role, max_rows=max_rows, max_bytes=max_bytes)
        return {
            "columns": rows.columns,
            "rows": [[encode(value) for value in row] for row in rows.rows],
            "truncated": rows.truncated,
        }

    def password_for(_: str, login: str) -> SecretStr | None:
        return passwords.get(login)

    def check() -> dict[str, Any]:
        report = onboard.check(source, password_for, open_connection=_open)
        return {"problems": list(report.problems), "warnings": list(report.warnings)}

    def draft_tables(schema: str) -> dict[str, Any]:
        tables, notes = onboard.draft_tables(source, password_for, schema, open_connection=_open)
        return {"tables": tables, "notes": notes}

    def column_types() -> dict[str, Any]:
        return {"tables": onboard.column_types(source, password_for, open_connection=_open)}

    return {
        "run": run,
        "check": check,
        "draft_tables": draft_tables,
        "column_types": column_types,
        "test": lambda: {"result": onboard.probe(source, password_for, open_connection=_open)},
        "list_tables": lambda: onboard.list_tables(source, password_for, open_connection=_open),
    }


def _answer(operation: Callable[..., dict[str, Any]], arguments: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": operation(**arguments)}
    except NotHardened:
        return {"error": "not_hardened"}
    except ExecutionTimeout:
        return {"error": "timeout"}
    except ExecutionFailed as exc:
        return {"error": "failed", "type": type(exc.__cause__).__name__}
    except Exception as exc:  # noqa: BLE001 - its text can hold data, so only its type leaves
        return {"error": "failed", "type": type(exc).__name__}


def _load_late_imports() -> None:
    """psycopg imports what these types need at the first value, when no file can be opened."""
    read = psycopg.adapt.Transformer()
    for name, value in (("uuid", b"0" * 32), ("inet", b"::1"), ("cidr", b"::/0")):
        read.get_loader(psycopg.adapters.types[name].oid, psycopg.pq.Format.TEXT).load(value)


def _in_memory(text: str) -> Path:
    """A file Landlock lets the child open again: it refuses files by path, but not this one."""
    if sys.platform != "linux":
        raise sandbox.Unconfined("not Linux")
    held = os.memfd_create("ca")
    os.write(held, text.encode())
    return Path(f"/proc/self/fd/{held}")


def _send(out: IO[bytes], reply: dict[str, Any]) -> None:
    out.write(json.dumps(reply).encode() + b"\n")
    out.flush()


def main() -> None:
    # Replies go out on a descriptor of their own; anything printed goes nowhere.
    out = os.fdopen(os.dup(1), "wb")
    nowhere = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, 1)
    requests = os.fdopen(os.dup(0), "rb")
    start = json.loads(requests.readline())
    source = SourceConfig.model_validate(start["source"])
    assert source.database is not None  # nosec B101 - the parent checks it
    ca_file = _in_memory(start["ca"])
    database = source.database.model_copy(update={"port": start["port"], "ca_file": ca_file})
    source = source.model_copy(update={"database": database})
    operations = _operations(source, {k: SecretStr(v) for k, v in start["passwords"].items()})
    # psycopg opens a time zone's file when a server names it; one held here is found in memory.
    zones = [ZoneInfo(name) for name in available_timezones()]
    _load_late_imports()
    try:
        sandbox.confine(start["port"])
    except (sandbox.Unconfined, OSError, ValueError) as exc:
        _send(out, {"error": "unconfined", "type": type(exc).__name__})
        return
    _send(out, {"ok": {}})
    for line in requests:
        request = json.loads(line)
        _send(out, _answer(operations[request["operation"]], request["arguments"]))
    del zones


if __name__ == "__main__":
    main()
