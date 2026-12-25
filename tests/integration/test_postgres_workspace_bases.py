"""Companies' knowledge bases under row-level security (ADR 0023 decision 5; WS-02.02).

Rows are written by the migrator, whom RLS does not bind; they are then read and written as the
app and worker roles, which it does.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row
from pydantic import SecretStr
from test_postgres_knowledge_tables import _knowledge_db, _superuser, worker  # noqa: F401
from test_postgres_roles import _KEY_A, RoleDatabase, _setup, role_db, roles  # noqa: F401
from tests.conftest import jwt_settings

from neuron_agent.config.settings import Settings
from neuron_agent.knowledge.worker import verify_worker_role
from neuron_agent.persistence.checkpointer import build_persistence
from neuron_agent.persistence.roles import AppRoleError
from neuron_agent.persistence.startup_checks import StartupCheckError, verify_bases_policy

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

_OWNER = "a" * 64
_ACME, _GLOBEX = uuid.uuid4(), uuid.uuid4()
_PLACES = (None, _ACME, _GLOBEX)
_INSERT = (
    "INSERT INTO knowledge.bases (kb_id, owner_key, name, profile_id, workspace_id)"
    " VALUES (gen_random_uuid(), %s, 'kb', 1, %s)"
)


async def _seed(db: RoleDatabase) -> None:
    """One base in the personal workspace and one in each of two companies."""
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        for company in (_ACME, _GLOBEX):
            await conn.execute(
                "INSERT INTO neuron_workspaces (workspace_id, name) VALUES (%s, 'c')", (company,)
            )
        for place in _PLACES:
            await conn.execute(_INSERT, (_OWNER, place))


async def _enter(conn: psycopg.AsyncConnection[Any], place: uuid.UUID | None) -> None:
    if place is not None:
        await conn.execute("SELECT set_config('neuron.workspace_id', %s, true)", (str(place),))


async def _seen(conn: psycopg.AsyncConnection[Any], place: uuid.UUID | None) -> set[Any]:
    async with conn.transaction():
        await _enter(conn, place)
        cursor = await conn.execute("SELECT workspace_id FROM knowledge.bases")
        return {row[0] for row in await cursor.fetchall()}


async def test_the_app_role_sees_only_the_company_it_sets_and_for_one_transaction(
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    await _knowledge_db(role_db)
    await _seed(role_db)
    # One connection, as a pool hands it out to request after request.
    async with await psycopg.AsyncConnection.connect(role_db.app_dsn, autocommit=True) as conn:
        assert await _seen(conn, None) == {None}
        assert await _seen(conn, _ACME) == {None, _ACME}
        assert await _seen(conn, _GLOBEX) == {None, _GLOBEX}
        assert await _seen(conn, None) == {None}


async def test_the_app_role_cannot_write_into_or_move_a_base_to_another_company(
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    await _knowledge_db(role_db)
    await _seed(role_db)
    async with await psycopg.AsyncConnection.connect(role_db.app_dsn, autocommit=True) as conn:
        for place in (None, _GLOBEX):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                async with conn.transaction():
                    await _enter(conn, place)
                    await conn.execute(_INSERT, (_OWNER, _ACME))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            async with conn.transaction():
                await _enter(conn, _ACME)
                await conn.execute(
                    "UPDATE knowledge.bases SET workspace_id = %s WHERE workspace_id = %s",
                    (_GLOBEX, _ACME),
                )
        async with conn.transaction():
            await _enter(conn, _ACME)
            for change in ("UPDATE knowledge.bases SET name = 'x'", "DELETE FROM knowledge.bases"):
                cursor = await conn.execute(f"{change} WHERE workspace_id = %s", (_GLOBEX,))
                assert cursor.rowcount == 0
            assert (await conn.execute(_INSERT, (_OWNER, _ACME))).rowcount == 1


async def test_only_the_worker_role_sees_every_company_and_a_renamed_one_takes_over(
    role_db: RoleDatabase,  # noqa: F811
    worker: tuple[str, str],  # noqa: F811
) -> None:
    worker_dsn = await _knowledge_db(role_db, worker)
    await _seed(role_db)
    assert worker_dsn is not None
    settings = Settings(_env_file=None, env="test", postgres_worker_dsn=SecretStr(worker_dsn))
    async with await psycopg.AsyncConnection.connect(worker_dsn, autocommit=True) as conn:
        assert await _seen(conn, None) == set(_PLACES)
        await verify_worker_role(settings)

        # The policy belongs to another role: the worker refuses to start rather than miss bases,
        # and the next setup gives it back.
        await _superuser(
            role_db, f'ALTER POLICY worker_all_rows ON knowledge.bases TO "{role_db.roles.app}"'
        )
        assert await _seen(conn, None) == {None}
        with pytest.raises(AppRoleError, match="every company"):
            await verify_worker_role(settings)
        await _setup(role_db, knowledge=True, worker_role=worker[0])
        assert await _seen(conn, None) == set(_PLACES)
        # The same with no such policy.
        await _superuser(role_db, "DROP POLICY worker_all_rows ON knowledge.bases")
        with pytest.raises(AppRoleError, match="every company"):
            await verify_worker_role(settings)
    async with await psycopg.AsyncConnection.connect(role_db.app_dsn, autocommit=True) as conn:
        assert await _seen(conn, None) == {None}


async def test_the_api_itself_refuses_to_start_on_a_changed_policy(
    role_db: RoleDatabase,  # noqa: F811
    worker: tuple[str, str],  # noqa: F811
) -> None:
    """Through the start-up the API runs, not the check alone."""
    await _knowledge_db(role_db, worker)
    await _setup(role_db, knowledge=True, worker_role=worker[0], identity_hash_key=_KEY_A)
    settings = jwt_settings(
        workspaces_enabled=True,
        knowledge_enabled=True,
        checkpointer="postgres",
        postgres_dsn=SecretStr(role_db.app_dsn),
        postgres_app_role=role_db.roles.app,
        identity_hash_key=_KEY_A,
    )
    persistence = build_persistence(settings)
    await persistence.open()
    await persistence.close()
    await _superuser(role_db, "DROP POLICY worker_all_rows ON knowledge.bases")
    with pytest.raises(StartupCheckError, match="row-level security"):
        await build_persistence(settings).open()


@pytest.mark.parametrize(
    "tamper",
    [
        "ALTER TABLE knowledge.bases DISABLE ROW LEVEL SECURITY",
        "DROP POLICY workspace_scope ON knowledge.bases",
        "ALTER POLICY workspace_scope ON knowledge.bases USING (true)",
        "ALTER POLICY workspace_scope ON knowledge.bases WITH CHECK (true)",
        "ALTER TABLE knowledge.bases FORCE ROW LEVEL SECURITY",
        "CREATE POLICY open ON knowledge.bases USING (true)",
        "CREATE POLICY hide ON knowledge.bases AS RESTRICTIVE USING (workspace_id IS NULL)",
    ],
)
async def test_setup_and_start_up_refuse_a_changed_policy(
    role_db: RoleDatabase,  # noqa: F811
    worker: tuple[str, str],  # noqa: F811
    tamper: str,
) -> None:
    await _knowledge_db(role_db, worker)
    await _superuser(role_db, tamper)
    with pytest.raises(StartupCheckError) as caught:
        await _setup(role_db, knowledge=True, worker_role=worker[0])
    assert caught.value.code == "knowledge_schema_untrusted"
    with pytest.raises(StartupCheckError):
        await _start_up(role_db.app_dsn)


async def _start_up(dsn: str, *, need_worker: bool = False) -> None:
    async with await psycopg.AsyncConnection.connect(dsn, row_factory=dict_row) as conn:
        await verify_bases_policy(conn, least_privilege=True, need_worker=need_worker)


async def test_start_up_needs_the_workers_policy_with_companies_on_and_an_app_role_rls_binds(
    role_db: RoleDatabase,  # noqa: F811
    worker: tuple[str, str],  # noqa: F811
) -> None:
    await _knowledge_db(role_db, worker)
    await _start_up(role_db.app_dsn, need_worker=True)
    with pytest.raises(StartupCheckError):  # the table's owner is not bound by RLS
        await _start_up(role_db.migrator_dsn)
    await _superuser(role_db, f'GRANT "{worker[0]}" TO "{role_db.roles.app}"')
    with pytest.raises(StartupCheckError):  # a member of the worker role sees what it sees
        await _start_up(role_db.app_dsn)
    await _superuser(role_db, f'REVOKE "{worker[0]}" FROM "{role_db.roles.app}"')
    for everyone in (role_db.roles.app, "public"):
        name = everyone if everyone == "public" else f'"{everyone}"'
        await _superuser(role_db, f"ALTER POLICY worker_all_rows ON knowledge.bases TO {name}")
        with pytest.raises(StartupCheckError):
            await _start_up(role_db.app_dsn)
    await _superuser(role_db, "DROP POLICY worker_all_rows ON knowledge.bases")
    await _start_up(role_db.app_dsn)
    with pytest.raises(StartupCheckError):
        await _start_up(role_db.app_dsn, need_worker=True)


async def test_a_company_cannot_be_deleted_while_it_has_bases(
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    await _knowledge_db(role_db)
    await _seed(role_db)
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn) as conn:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            await conn.execute("DELETE FROM neuron_workspaces WHERE workspace_id = %s", (_ACME,))
