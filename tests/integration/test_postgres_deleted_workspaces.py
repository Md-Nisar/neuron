"""A company goes completely 30 days after an owner asked for it (ADR 0023; WS-04.03)."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
import structlog.testing
from pg_harness import until_blocked
from psycopg.rows import dict_row
from test_postgres_knowledge_api import api  # noqa: F401
from test_postgres_removed_members import _keep, _kept, _left, left  # noqa: F401
from test_postgres_roles import (  # noqa: F401
    _KEY_B,
    RoleDatabase,
    _denied,
    _rows,
    _setup,
    role_db,
    roles,
)
from test_postgres_workspace_knowledge import _key, client  # noqa: F401
from test_postgres_workspace_status import _asked
from tests.conftest import ACME, GLOBEX

from neuron_agent.api import main as api_main
from neuron_agent.errors.base import PersistenceError
from neuron_agent.knowledge.blobs import LocalBlobStore
from neuron_agent.knowledge.purge import Purger
from neuron_agent.persistence import cli
from neuron_agent.schemas.knowledge import KnowledgeGrant
from neuron_agent.services import data_sources

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

_COMPANY = "SELECT name, status, deleted_at IS NOT NULL FROM neuron_workspaces WHERE"
_COMPANY += " workspace_id = %s"


async def _upload(key: str, kb_id: uuid.UUID, data: bytes) -> None:
    await api_main.knowledge.upload(
        key, kb_id, data=data, claimed_type="text/plain", title="t", idempotency_key=None
    )


async def _fill(db: RoleDatabase) -> list[uuid.UUID]:  # noqa: F811
    """What Acme's people keep: private things, and shared bases with files; Acme's base IDs."""
    alice, bob = _key("alice", ACME), _key("bob", ACME)
    kept = [await _keep(db, key) for key in (alice, bob)]
    shared = (await api_main.knowledge.create(alice, "plans", "self_hosted")).kb_id
    grant = KnowledgeGrant(role="r", access="write")
    await api_main.knowledge.set_grants(alice, shared, [grant])
    for kb in (*kept, shared):
        owner = bob if kb == kept[1] else alice
        await _upload(owner, kb, b"zebra stripes")
    await _rows(
        db.migrator_dsn,
        "INSERT INTO neuron_workspace_invitations"
        " (invitation_id, workspace_id, token_hash, role, sent_by)"
        " VALUES (gen_random_uuid(), %s, repeat('a', 64), 'member', %s) RETURNING 1",
        (ACME, alice),
    )
    await _rows(
        db.migrator_dsn,
        "INSERT INTO neuron_workspace_source_passwords (entry_id, workspace_id, member_key)"
        " VALUES (gen_random_uuid(), %s, %s) RETURNING 1",
        (ACME, bob),
    )
    return [*kept, shared]


async def _mentions(db: RoleDatabase, needles: list[str]) -> dict[str, int]:  # noqa: F811
    """How many rows of each table hold any of `needles`, in any column."""
    tables = await _rows(
        db.migrator_dsn,
        "SELECT format('%%I.%%I', schemaname, tablename) FROM pg_tables"
        " WHERE schemaname IN ('public', 'knowledge') AND tablename NOT LIKE 'neuron_audit%%'"
        " AND tablename NOT LIKE 'procrastinate%%'",
        (),
    )
    found = {}
    for (table,) in tables:
        query = f"SELECT count(*) FROM {table} t WHERE t::text LIKE ANY (%s)"  # noqa: S608  # nosec B608
        [(count,)] = await _rows(db.migrator_dsn, query, ([f"%{n}%" for n in needles],))
        if count:
            found[table] = count
    return found


async def test_nothing_of_the_company_remains_and_the_rest_is_untouched(
    left: RoleDatabase,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gone: list[uuid.UUID] = []

    async def delete_sources(company: uuid.UUID) -> None:
        gone.append(company)

    monkeypatch.setattr(data_sources, "company_deleter", lambda _: delete_sources)
    others = {_key("bob", None), _key("alice", GLOBEX)}
    for key in others:
        kb = await _keep(left, key)
        await _upload(key, kb, b"mine")
    bases = await _fill(left)
    members = "SELECT member_key FROM neuron_workspace_members WHERE workspace_id = %s"
    needles = [str(ACME), *(row[0] for row in await _rows(left.migrator_dsn, members, (ACME,)))]
    await _left(left, "bob", 3)  # removed too recently for the other job
    before = await _kept(left)
    mentioned = await _mentions(left, needles)
    assert {"public.checkpoints", "public.store", "knowledge.bases"} <= mentioned.keys()

    await _asked(left, 29)
    await cli._prune(3650)
    assert await _kept(left) == before
    for table in (
        "neuron_workspace_invitations",
        "neuron_workspace_source_passwords",
        "neuron_workspace_members",
    ):
        early = f"DELETE FROM {table} WHERE workspace_id = '{ACME}'"  # noqa: S608  # nosec B608
        assert "permission denied to delete" in await _denied(left.app_dsn, early)

    await _asked(left, 30)
    await cli._prune(3650)
    assert all(keys == others for keys in (await _kept(left)).values())
    # The files wait for the worker, and the company's row and members for the files.
    assert await _rows(left.migrator_dsn, _COMPANY, (ACME,)) == [("c", "deleting", False)]

    async def connect() -> psycopg.AsyncConnection[dict[str, Any]]:
        return await psycopg.AsyncConnection.connect(
            left.migrator_dsn, autocommit=True, row_factory=dict_row
        )

    purger = Purger(connect, LocalBlobStore(tmp_path / "blobs"))
    assert [await purger.purge_base(kb) for kb in bases] == [1, 1, 1]
    with structlog.testing.capture_logs() as logs:
        await cli._prune(3650)
        await cli._prune(3650)  # nothing is left to do or to record
    assert set(gone) == {ACME}
    [event] = [line for line in logs if line["event"] == "workspace_deleted"]
    assert event["resource_id"] == str(ACME)

    # Its row alone stays, so that role sharing of personal bases does not come back.
    assert await _mentions(left, needles) == {"public.neuron_workspaces": 1}
    assert await _rows(left.migrator_dsn, _COMPANY, (ACME,)) == [("deleted", "deleting", True)]
    files = [path.read_bytes() for path in (tmp_path / "blobs").rglob("*") if path.is_file()]
    assert files == [b"mine", b"mine"]
    assert all(keys == others for keys in (await _kept(left)).values())


async def test_a_failure_is_reported_without_its_text_and_the_next_run_finishes(
    left: RoleDatabase,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _keep(left, _key("alice", ACME))
    await _asked(left, 31)

    async def fail(*_: Any) -> None:
        raise RuntimeError("secret")

    with monkeypatch.context() as broken:
        broken.setattr("neuron_agent.persistence.deleted_workspaces.delete_private_data", fail)
        with structlog.testing.capture_logs() as logs, pytest.raises(PersistenceError):
            await cli._prune(3650)
    assert "secret" not in str(logs)
    assert (await _kept(left))["chats"] == {_key("alice", ACME)}
    await cli._prune(3650)
    assert not any((await _kept(left)).values())


async def test_a_failed_member_cleanup_does_not_keep_a_company(
    left: RoleDatabase,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _asked(left, 31)

    async def fail(_: Any) -> None:
        raise PersistenceError("one person's data")

    monkeypatch.setattr(cli, "delete_removed_members_data", fail)
    with pytest.raises(PersistenceError, match="one person"):
        await cli._prune(3650)
    assert await _rows(left.migrator_dsn, _COMPANY, (ACME,)) == [("deleted", "deleting", True)]


async def test_a_company_resumed_during_the_run_keeps_everything(
    left: RoleDatabase,  # noqa: F811
) -> None:
    await _fill(left)
    await _asked(left, 31)
    before = await _kept(left)
    async with await psycopg.AsyncConnection.connect(left.migrator_dsn) as conn:
        await conn.execute(
            "UPDATE neuron_workspaces SET status = 'active', deletion_requested_at = NULL"
            " WHERE workspace_id = %s",
            (ACME,),
        )
        job = asyncio.create_task(cli._prune(3650))
        # Still due in the list it read, so it waits for the company's row.
        await until_blocked(left.migrator_dsn, job)
        await conn.commit()
    await job
    assert await _kept(left) == before


async def test_the_identity_key_can_be_rotated_again_once_every_company_is_gone(
    left: RoleDatabase,  # noqa: F811
) -> None:
    await _asked(left, 31)
    await _rows(
        left.migrator_dsn,
        "UPDATE neuron_workspaces SET status = 'deleting', deletion_requested_at = '2020-01-01'"
        " RETURNING 1",
    )
    await cli._prune(3650)
    await _setup(left, identity_hash_key="a" * 40)
    await _setup(left, identity_hash_key=_KEY_B, rotate_identity_key=True)
