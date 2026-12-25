"""The operator's command that creates a company (ADR 0023; WS-03.01)."""

from __future__ import annotations

import asyncio
import json
import uuid
from argparse import Namespace
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
import structlog.testing
from pg_harness import until_blocked
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import SecretStr
from test_postgres_knowledge_tables import _knowledge_db, worker  # noqa: F401
from test_postgres_roles import (  # noqa: F401
    _KEY_A,
    _KEY_B,
    RoleDatabase,
    _rows,
    _setup,
    role_db,
    roles,
)
from tests.conftest import JWT_ISSUER, workspace_person

from neuron_agent.persistence import cli
from neuron_agent.persistence.create_workspace import CreateWorkspaceError, create_workspace
from neuron_agent.persistence.workspaces import PostgresWorkspaces
from neuron_agent.security.auth import member_key, principal_owner_key

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]


async def _create(db: RoleDatabase, dsn: str | None = None, **changes: Any) -> Any:  # noqa: F811
    options: dict[str, Any] = {
        "name": "Acme",
        "issuer": JWT_ISSUER,
        "subject": "alice",
        "display_name": "Alice",
        "identity_hash_key": _KEY_A,
    }
    async with await psycopg.AsyncConnection.connect(
        dsn or db.migrator_dsn, autocommit=True, row_factory=dict_row
    ) as conn:
        return await create_workspace(conn, **options | changes)


async def _count(db: RoleDatabase) -> int:  # noqa: F811
    return int((await _rows(db.migrator_dsn, "SELECT count(*) FROM neuron_workspaces"))[0][0])


async def test_the_named_person_signs_in_as_the_owner(role_db: RoleDatabase) -> None:  # noqa: F811
    await _setup(role_db, identity_hash_key=_KEY_A)
    # Through the command line's own wiring of its options and settings.
    parsed = Namespace(name=" Acme  Ltd", owner_subject="alice", owner_name="Alice", confirm=False)
    settings: Any = SimpleNamespace(auth_issuer=JWT_ISSUER, identity_hash_key=SecretStr(_KEY_A))
    with structlog.testing.capture_logs() as logs:
        created, ending = await cli._create_workspace(settings, role_db.migrator_dsn, parsed)
    stored = "SELECT w.name, m.display_name FROM neuron_workspaces w"
    stored += " JOIN neuron_workspace_members m USING (workspace_id)"
    assert await _rows(role_db.migrator_dsn, stored) == [("Acme Ltd", "Alice")]
    alice = workspace_person("alice")
    async with AsyncConnectionPool(
        role_db.app_dsn, min_size=1, open=False, kwargs={"row_factory": dict_row}
    ) as pool:
        store = PostgresWorkspaces(lambda: pool, "idp")
        place = await store.membership(created, principal_owner_key(alice, _KEY_A))
    assert place is not None
    assert (place.role, place.member_key) == ("owner", member_key(alice, created, _KEY_A))

    assert ending == []
    [event, added] = [line for line in logs if line.get("audit")]
    assert (added["event"], added["workspace_id"]) == ("workspace_member_added", str(created))
    assert added["resource_id"] == place.member_key[:12]
    assert (event["event"], event["resource_id"]) == ("workspace_created", str(created))
    assert event["workspace_id"] == str(created)
    assert "Acme" not in str(logs)
    assert "lice" not in str(logs)


async def test_the_first_company_needs_confirmation_when_it_ends_role_sharing(
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    await _knowledge_db(role_db)
    await _setup(role_db, knowledge=True, identity_hash_key=_KEY_A)
    [(shared,)] = await _rows(
        role_db.migrator_dsn,
        "INSERT INTO knowledge.bases (kb_id, name, owner_key, profile_id)"
        " VALUES (gen_random_uuid(), 'secret plans', repeat('a', 64), 1) RETURNING kb_id",
    )
    await _rows(
        role_db.migrator_dsn,
        "INSERT INTO knowledge.grants (kb_id, subject_type, subject, access, granted_by) VALUES"
        " (%s, 'owner', repeat('a', 64), 'admin', repeat('a', 64)),"
        " (%s, 'role', 'finance', 'read', repeat('a', 64))"
        " RETURNING 1",
        (shared, shared),
    )
    await _rows(  # a deleted base's grant has already stopped
        role_db.migrator_dsn,
        "WITH gone AS (INSERT INTO knowledge.bases (kb_id, name, owner_key, profile_id, deleted_at)"
        " VALUES (gen_random_uuid(), 'gone', repeat('a', 64), 1, now()) RETURNING kb_id)"
        " INSERT INTO knowledge.grants (kb_id, subject_type, subject, access, granted_by)"
        " SELECT kb_id, 'role', 'old', 'read', repeat('a', 64) FROM gone RETURNING 1",
    )
    with pytest.raises(CreateWorkspaceError) as refused:
        await _create(role_db)
    assert f"base {shared}  role finance" in str(refused.value)
    assert str(refused.value).count("  role ") == 1  # not the owner's own grant
    assert "secret plans" not in str(refused.value)
    assert await _count(role_db) == 0
    with structlog.testing.capture_logs() as logs:
        _, ending = await _create(role_db, confirmed=True)
    assert ending == [f"  base {shared}  role finance"]
    assert next(line for line in logs if line["event"] == "workspace_created")["count"] == 1
    assert (await _create(role_db, name="Globex"))[1] == []  # nothing is left to stop
    assert await _count(role_db) == 2


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"identity_hash_key": _KEY_B}, "not the key this database uses"),
        ({"name": " "}, "company name"),
        ({"name": "Ac\u200bme"}, "invisible"),
        ({"display_name": "x" * 101}, "owner's name"),
        ({"subject": "alice "}, "subject"),
    ],
)
async def test_a_company_nobody_could_enter_or_name_is_refused(
    role_db: RoleDatabase,  # noqa: F811
    changes: dict[str, str],
    message: str,
) -> None:
    await _setup(role_db, identity_hash_key=_KEY_A)
    with pytest.raises(CreateWorkspaceError, match=message):
        await _create(role_db, **changes)
    assert await _count(role_db) == 0


async def test_it_needs_a_recorded_identity_key_and_the_migration_role(
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    await _setup(role_db)
    with pytest.raises(CreateWorkspaceError, match="run `setup` first"):
        await _create(role_db)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await _create(role_db, role_db.app_dsn)
    assert await _count(role_db) == 0


async def test_a_grant_being_made_is_waited_for_and_listed(
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    await _knowledge_db(role_db)
    await _setup(role_db, knowledge=True, identity_hash_key=_KEY_A)
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn, autocommit=True) as app:
        async with app.transaction():
            await app.execute(
                "WITH made AS (INSERT INTO knowledge.bases (kb_id, name, owner_key, profile_id)"
                " VALUES (gen_random_uuid(), 'new', repeat('a', 64), 1) RETURNING kb_id)"
                " INSERT INTO knowledge.grants (kb_id, subject_type, subject, access, granted_by)"
                " SELECT kb_id, 'role', 'finance', 'read', repeat('a', 64) FROM made"
            )
            creating = asyncio.create_task(_create(role_db))
            await until_blocked(role_db.migrator_dsn, creating)
        with pytest.raises(CreateWorkspaceError, match="role finance"):
            await creating


def _cli_settings(db: RoleDatabase) -> Any:  # noqa: F811
    return SimpleNamespace(
        env="test",
        workspaces_enabled=True,
        audit_log_enabled=True,
        auth_issuer=JWT_ISSUER,
        identity_hash_key=SecretStr(_KEY_A),
        postgres_migration_dsn=SecretStr(db.migrator_dsn),
    )


async def test_the_command_ends_role_sharing_only_with_confirm(
    role_db: RoleDatabase,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    await _knowledge_db(role_db)
    await _setup(role_db, knowledge=True, identity_hash_key=_KEY_A)
    await _rows(
        role_db.migrator_dsn,
        "WITH made AS (INSERT INTO knowledge.bases (kb_id, name, owner_key, profile_id)"
        " VALUES (gen_random_uuid(), 'plans', repeat('a', 64), 1) RETURNING kb_id)"
        " INSERT INTO knowledge.grants (kb_id, subject_type, subject, access, granted_by)"
        " SELECT kb_id, 'role', 'finance', 'read', repeat('a', 64) FROM made RETURNING 1",
    )
    settings = _cli_settings(role_db)
    parsed = Namespace(
        action="create", name="Acme", owner_subject="alice", owner_name="Alice", confirm=False
    )
    with pytest.raises(SystemExit):
        await asyncio.to_thread(cli._workspace, settings, parsed)
    assert "role finance" in capsys.readouterr().err
    assert await _count(role_db) == 0
    parsed.confirm = True
    await asyncio.to_thread(cli._workspace, settings, parsed)
    assert "role finance" in capsys.readouterr().out
    assert await _count(role_db) == 1


async def test_the_command_reaches_the_audit_log(
    role_db: RoleDatabase,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    await _setup(role_db, identity_hash_key=_KEY_A)
    settings = _cli_settings(role_db)
    parsed = Namespace(
        action="create", name="Acme", owner_subject="alice", owner_name="Alice", confirm=False
    )
    await asyncio.to_thread(cli._workspace, settings, parsed)  # it runs its own event loop
    said, created = capsys.readouterr().out.strip().rsplit(" ", 1)
    assert said == "workspace created:"
    parsed = Namespace(action="suspend", id=uuid.UUID(created))
    await asyncio.to_thread(cli._workspace, settings, parsed)
    with pytest.raises(SystemExit):
        await asyncio.to_thread(cli._workspace, settings, parsed)
    assert "suspend failed: the company is already suspended" in capsys.readouterr().err
    logged = await _rows(role_db.migrator_dsn, "SELECT payload FROM neuron_audit_log ORDER BY seq")
    assert [json.loads(row[0])["event"] for row in logged] == [
        "workspace_created",
        "workspace_member_added",
        "workspace_suspended",
    ]
