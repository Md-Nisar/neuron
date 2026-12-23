# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The tamper-evident audit log on Postgres (ADR 0021): who may write, and what `verify` sees."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess  # nosec B404
import sys
from datetime import timedelta
from typing import Any

import psycopg
import pytest
import structlog.testing
from psycopg.rows import dict_row
from tests.integration.test_postgres_roles import (
    RoleDatabase,
    _denied,
    _rows,
    _settings,
    _setup,
    role_db,
    roles,
)

from neuron_agent.observability.audit import audit
from neuron_agent.persistence.audit_log import GENESIS_HASH, Anchor, append, prune, verify
from neuron_agent.persistence.checkpointer import build_persistence

__all__ = ["role_db", "roles"]  # fixtures

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]


async def _connect(dsn: str) -> psycopg.AsyncConnection[dict[str, Any]]:
    return await psycopg.AsyncConnection.connect(dsn, autocommit=True, row_factory=dict_row)


async def _filled(db: RoleDatabase, entries: int = 5) -> Anchor:
    await _setup(db)
    async with await _connect(db.app_dsn) as conn:
        return await append(conn, [json.dumps({"event": f"é{i}"}) for i in range(entries)])


async def _verdict(db: RoleDatabase, anchor: Anchor | None = None) -> str | None:
    async with await _connect(db.migrator_dsn) as conn:
        return (await verify(conn, anchor)).problem


async def _as_owner(db: RoleDatabase, *statements: str) -> None:
    async with await _connect(db.migrator_dsn) as conn:
        for statement in statements:
            await conn.execute(statement)  # type: ignore[call-overload]


async def test_the_app_role_can_append_and_do_nothing_else(role_db: RoleDatabase) -> None:
    await _filled(role_db)
    for statement in (
        "SELECT * FROM neuron_audit_log",
        "UPDATE neuron_audit_log SET payload = '{}'",
        "DELETE FROM neuron_audit_log",
        "TRUNCATE neuron_audit_log",
        "INSERT INTO neuron_audit_log VALUES (9, now(), '{}', '', '')",
        "SELECT * FROM neuron_audit_head",
        "UPDATE neuron_audit_head SET seq = 0",
        "ALTER FUNCTION neuron_audit_append(text[]) SECURITY INVOKER",
    ):
        await _denied(role_db.app_dsn, statement)
    assert await _verdict(role_db) is None


async def test_public_cannot_append(role_db: RoleDatabase) -> None:
    await _setup(role_db)
    acl = await _rows(
        role_db.migrator_dsn,
        "SELECT count(*) FROM pg_proc p, aclexplode(p.proacl) a"
        " WHERE p.proname = 'neuron_audit_append' AND a.grantee = 0",
    )
    assert acl == [(0,)]


@pytest.mark.parametrize(
    ("statement", "problem"),
    [
        ("UPDATE neuron_audit_log SET payload = '{}' WHERE seq = 3", "entry 3 was changed"),
        (
            "UPDATE neuron_audit_log SET recorded_at = recorded_at - interval '1 us' WHERE seq = 2",
            "entry 2 was changed",
        ),
        ("DELETE FROM neuron_audit_log WHERE seq = 1", "entry 1 is missing"),
        ("DELETE FROM neuron_audit_log WHERE seq = 4", "entry 4 is missing"),
        ("DELETE FROM neuron_audit_log WHERE seq = 5", "the log ends at entry 4, not 5"),
        ("DELETE FROM neuron_audit_log", "the log ends at entry 0, not 5"),
        ("DELETE FROM neuron_audit_head", "the head row is missing"),
    ],
)
async def test_verify_names_what_was_tampered_with(
    role_db: RoleDatabase, statement: str, problem: str
) -> None:
    await _filled(role_db)
    assert await _verdict(role_db) is None
    await _as_owner(role_db, statement)
    assert await _verdict(role_db) == problem


async def test_only_an_anchor_shows_a_log_its_owner_rebuilt(role_db: RoleDatabase) -> None:
    anchor = await _filled(role_db)
    # The owner wipes the log and writes a new, valid chain with other content.
    await _as_owner(
        role_db,
        "TRUNCATE neuron_audit_log",
        "UPDATE neuron_audit_head SET seq = 0, hash = repeat('0', 64)",
        "SELECT neuron_audit_append(ARRAY['{}','{}','{}','{}','{}','{}'])",
    )
    assert await _verdict(role_db) is None
    assert await _verdict(role_db, anchor) == "entry 5 differs from the anchor"
    later = Anchor(99, anchor.hash)
    assert await _verdict(role_db, later) == "the log ends before entry 99, the anchor"


async def test_concurrent_writers_make_one_chain(role_db: RoleDatabase) -> None:
    await _setup(role_db)

    async def write() -> None:
        async with await _connect(role_db.app_dsn) as conn:
            for _ in range(20):
                await append(conn, ["{}", "{}"])

    await asyncio.gather(*(write() for _ in range(5)))
    async with await _connect(role_db.migrator_dsn) as conn:
        verdict = await verify(conn)
    assert (verdict.problem, verdict.entries, verdict.head.seq) == (None, 200, 200)


async def test_prune_keeps_the_rest_verifiable_and_records_itself(role_db: RoleDatabase) -> None:
    anchor = await _filled(role_db)
    async with await _connect(role_db.migrator_dsn) as conn:
        assert await prune(conn, older_than=timedelta(days=1)) == 0
        assert await prune(conn, older_than=timedelta(0)) == 5
        assert (await verify(conn)).entries == 1
    # The last pruned entry is the base, so its anchor still holds; an older one is gone.
    assert await _verdict(role_db, anchor) is None
    assert await _verdict(role_db, Anchor(5, GENESIS_HASH)) == "entry 5 differs from the anchor"
    assert await _verdict(role_db, Anchor(2, anchor.hash)) == "entry 2 of the anchor was pruned"
    rows = await _rows(role_db.migrator_dsn, "SELECT payload FROM neuron_audit_log")
    entry = json.loads(rows[0][0])
    assert (entry["event"], entry["count"]) == ("audit_log_pruned", 5)


async def test_a_cut_off_start_is_not_mistaken_for_a_prune(role_db: RoleDatabase) -> None:
    anchor = await _filled(role_db)
    # No hash is rebuilt, so the newest anchor still matches.
    await _as_owner(
        role_db,
        "UPDATE neuron_audit_head SET base_seq = 3, base_hash ="
        " (SELECT hash FROM neuron_audit_log WHERE seq = 3)",
        "DELETE FROM neuron_audit_log WHERE seq <= 3",
    )
    assert await _verdict(role_db, anchor) == "entries up to 3 are gone and no prune is recorded"


async def test_open_persistence_writes_audit_events_and_an_anchor(role_db: RoleDatabase) -> None:
    await _setup(role_db)
    persistence = build_persistence(_settings(role_db, audit_log_enabled=True))
    with structlog.testing.capture_logs() as logs:
        await persistence.open()
        assert await persistence.is_ready()
        audit("auth_failed", outcome="denied", reason="expired", resource_id="a\x00b")
        await persistence.close()
        audit("after_close", outcome="allowed")
    rows = await _rows(role_db.migrator_dsn, "SELECT payload FROM neuron_audit_log")
    assert [json.loads(row[0])["event"] for row in rows] == ["auth_failed"]
    (line,) = [entry for entry in logs if entry["event"] == "audit_log_anchor"]
    assert await _verdict(role_db, Anchor(line["seq"], line["hash"])) is None


async def test_the_last_entry_is_anchored_when_nothing_follows_it(role_db: RoleDatabase) -> None:
    await _setup(role_db)
    persistence = build_persistence(_settings(role_db, audit_log_enabled=True))
    with structlog.testing.capture_logs() as logs:
        await persistence.open()
        for entries in (1, 2):
            audit("x", outcome="allowed")
            async with asyncio.timeout(10):
                while await _rows(
                    role_db.migrator_dsn, "SELECT count(*) FROM neuron_audit_log"
                ) != [(entries,)]:
                    await asyncio.sleep(0.05)
        await asyncio.sleep(1)  # the second entry is written, and too soon to be anchored
        await persistence.close()
    assert [e["seq"] for e in logs if e["event"] == "audit_log_anchor"] == [1, 2]


async def test_events_wait_for_a_database_that_refuses_them(role_db: RoleDatabase) -> None:
    await _setup(role_db)
    await _as_owner(role_db, "ALTER FUNCTION neuron_audit_append(text[]) RENAME TO away")
    persistence = build_persistence(_settings(role_db, audit_log_enabled=True))
    with structlog.testing.capture_logs() as logs:
        await persistence.open()
        audit("kept", outcome="allowed")
        async with asyncio.timeout(10):
            while not any(entry["event"] == "audit_log_write_failed" for entry in logs):
                await asyncio.sleep(0.05)
        await _as_owner(role_db, "ALTER FUNCTION away(text[]) RENAME TO neuron_audit_append")
        await persistence.close()
    events = [entry["event"] for entry in logs]
    assert events.count("audit_log_write_failed") == 1
    assert "audit_log_write_recovered" in events
    assert "audit_log_events_lost" not in events
    rows = await _rows(role_db.migrator_dsn, "SELECT payload FROM neuron_audit_log")
    assert [json.loads(row[0])["event"] for row in rows] == ["kept"]


def _cli(db: RoleDatabase, *args: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "APP_ENV": "test",
        "APP_CHECKPOINTER": "postgres",
        "APP_POSTGRES_DSN": db.app_dsn,
        "APP_POSTGRES_MIGRATION_DSN": db.migrator_dsn,
        "APP_POSTGRES_APP_ROLE": db.roles.app,
        "APP_IDENTITY_HASH_KEY": "k" * 40,
        "APP_AUDIT_LOG_ENABLED": "true",
    }
    return subprocess.run(  # noqa: S603  # nosec B603
        [sys.executable, "-m", "neuron_agent.persistence.cli", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


async def test_the_cli_records_setup_verifies_and_will_not_prune_a_broken_log(
    role_db: RoleDatabase,
) -> None:
    setup = _cli(role_db, "setup")
    assert setup.returncode == 0, setup.stderr
    rows = await _rows(role_db.migrator_dsn, "SELECT payload FROM neuron_audit_log")
    assert [json.loads(row[0])["event"] for row in rows] == ["identity_key_check_written"]

    intact = _cli(role_db, "audit-log", "verify")
    assert intact.returncode == 0, intact.stderr
    anchor = intact.stdout.strip().rsplit(" ", 1)[1]
    assert _cli(role_db, "audit-log", "verify", "--anchor", anchor).returncode == 0

    await _as_owner(role_db, "UPDATE neuron_audit_log SET payload = '{}'")
    broken = _cli(role_db, "audit-log", "verify")
    assert (broken.returncode, "entry 1 was changed" in broken.stderr) == (2, True)
    refused = _cli(role_db, "audit-log", "prune", "--older-than-days", "1")
    assert (refused.returncode, "does not verify" in refused.stderr) == (1, True)
