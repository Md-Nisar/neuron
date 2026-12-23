# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The audit log's queue, hashes, settings and CLI arguments (ADR 0021), without a database."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, cast

import pytest
import structlog.testing
from pydantic import SecretStr, ValidationError
from tests.unit.test_startup_checks import _Conn

from neuron_agent.config.settings import Settings
from neuron_agent.observability.audit import audit
from neuron_agent.persistence import cli
from neuron_agent.persistence.audit_log import (
    MAX_BATCH,
    Anchor,
    AuditLogWriter,
    AuditQueue,
    entry_hash,
    queued,
)
from neuron_agent.persistence.checkpointer import build_persistence
from neuron_agent.persistence.startup_checks import (
    AUDIT_LOG_MISSING,
    AUDIT_LOG_WRITABLE,
    StartupCheckError,
    verify_audit_log,
)

_HASH = "ab" * 32


def _refuse(request_id: str, reason: str = "request_rate") -> None:
    audit("limit_exceeded", outcome="denied", reason=reason, request_id=request_id)


def test_audit_events_are_queued_only_while_recording() -> None:
    audit("before", outcome="allowed")
    with queued() as queue:
        audit("thread_deleted", outcome="allowed", actor="0123", count=2)
    audit("after", outcome="allowed")

    (payload,) = queue.take()
    entry = json.loads(payload)
    assert entry.pop("event_id")
    assert entry.pop("timestamp")
    assert entry == {"event": "thread_deleted", "outcome": "allowed", "actor": "0123", "count": 2}
    assert queue.take() == []


def test_values_are_cut_and_control_characters_escaped() -> None:
    with queued() as queue:
        audit("x", outcome="denied", resource_id="a\x00\n\ud800" + "b" * 5000)
    (payload,) = queue.take()
    assert payload.isascii()
    assert "\n" not in payload
    assert len(json.loads(payload)["resource_id"]) == 256


def test_a_flood_of_refused_requests_becomes_one_entry_per_kind() -> None:
    with queued() as queue:
        for i in range(1000):
            _refuse(f"r{i}")
        _refuse("other", reason="token_budget")
    entries = [json.loads(p) for p in queue.take()]
    assert {(e["reason"], e["count"]) for e in entries} == {
        ("request_rate", 1000),
        ("token_budget", 1),
    }
    assert all("request_id" not in e for e in entries)


def test_a_flood_of_failed_sign_ins_becomes_one_entry_and_drops_nothing() -> None:
    queue = AuditQueue(max_queued=2)
    for i in range(1000):
        queue.record({"event": "auth_failed", "reason": "missing_token", "request_id": str(i)})
    queue.record({"event": "thread_deleted"})
    assert queue.unwritten == 1001
    entries = [json.loads(p) for p in queue.take()]
    assert [(e["event"], e.get("count")) for e in entries] == [
        ("thread_deleted", None),
        ("auth_failed", 1000),
    ]


def test_events_a_full_queue_refuses_are_counted_in_the_log() -> None:
    queue = AuditQueue(max_queued=2)
    for name in ("a", "b", "c", "d"):
        queue.record({"event": name})
    entries = [json.loads(p) for p in queue.take()]
    assert [e["event"] for e in entries] == ["a", "b", "audit_events_dropped"]
    assert entries[-1]["count"] == 2
    assert queue.take() == []


def test_a_batch_is_bounded_and_keeps_the_order() -> None:
    queue = AuditQueue()
    for i in range(MAX_BATCH + 1):
        queue.record({"event": str(i)})
    first, second = queue.take(), queue.take()
    assert [json.loads(p)["event"] for p in first + second] == [
        str(i) for i in range(MAX_BATCH + 1)
    ]
    assert len(second) == 1


def test_every_part_of_an_entry_changes_its_hash() -> None:
    at = datetime(2026, 12, 24, 1, 2, 3, 456789, tzinfo=UTC)
    base = entry_hash(_HASH, 1, at, "{}")
    assert base != entry_hash("cd" * 32, 1, at, "{}")
    assert base != entry_hash(_HASH, 2, at, "{}")
    assert base != entry_hash(_HASH, 1, at.replace(microsecond=456788), "{}")
    assert base != entry_hash(_HASH, 1, at, "{ }")


def test_an_anchor_reads_what_it_prints() -> None:
    anchor = Anchor(12, _HASH)
    assert Anchor.parse(str(anchor)) == anchor
    for text in (
        "",
        "12",
        f"-1:{_HASH}",
        "12:ab",
        f"x:{_HASH}",
        f"12:{'g' * 64}",
        f"12:{'ab ' * 21}a",
    ):
        with pytest.raises(ValueError):
            Anchor.parse(text)


def test_the_log_needs_the_postgres_checkpointer_and_is_off_by_default() -> None:
    postgres: dict[str, Any] = {
        "env": "test",
        "checkpointer": "postgres",
        "postgres_dsn": SecretStr("postgresql://localhost/x"),
    }
    with pytest.raises(ValidationError, match="APP_AUDIT_LOG_ENABLED"):
        Settings(env="test", checkpointer="memory", audit_log_enabled=True)
    assert build_persistence(Settings(**postgres)).audit_log_enabled is False
    assert build_persistence(Settings(**postgres, audit_log_enabled=True)).audit_log_enabled is True


class _BrokenPool:
    def connection(self) -> Any:
        raise RuntimeError("not a database error")


@pytest.mark.anyio
async def test_an_unexpected_failure_neither_stops_the_writer_nor_breaks_shutdown() -> None:
    writer = AuditLogWriter(cast("Any", _BrokenPool()))
    with structlog.testing.capture_logs() as logs:
        writer.start()
        audit("x", outcome="allowed")
        for _ in range(3):
            audit("limit_exceeded", outcome="denied")
        await writer.close()  # before the task first ran
    assert [e["event"] for e in logs if e["event"].startswith("audit_log")] == [
        "audit_log_write_failed",
        "audit_log_events_lost",
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("row", "append_only", "code"),
    [
        ({"can_append": True, "writable": False}, True, None),
        ({"can_append": True, "writable": True}, False, None),
        ({"can_append": True, "writable": True}, True, AUDIT_LOG_WRITABLE),
        ({"can_append": False, "writable": False}, False, AUDIT_LOG_MISSING),
    ],
)
async def test_start_up_refuses_a_log_it_cannot_append_to_or_could_change(
    row: dict[str, bool], append_only: bool, code: str | None
) -> None:
    conn: Any = _Conn(row)
    if code is None:
        await verify_audit_log(conn, append_only=append_only)
        return
    with pytest.raises(StartupCheckError) as caught:
        await verify_audit_log(conn, append_only=append_only)
    assert caught.value.code == code


@pytest.mark.parametrize(
    "argv",
    [
        ["audit-log"],
        ["audit-log", "start"],
        ["audit-log", "prune"],
        ["audit-log", "verify", "--anchor", "12"],
        ["audit-log", "verify", "--older-than-days", "3"],
        ["reindex", "verify"],
        ["setup", "verify"],
        ["prune", "--anchor", f"1:{_HASH}"],
    ],
)
def test_the_cli_refuses_arguments_that_do_not_fit(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        cli.main(argv)
    assert caught.value.code == 2
