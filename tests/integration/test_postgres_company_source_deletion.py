"""A company's data sources go before its deletion finishes (ADR 0024 decision 11; DG-05.12)."""

from __future__ import annotations

import sys
import uuid
from typing import Any

import pytest
import structlog.testing
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import SecretStr
from test_postgres_roles import RoleDatabase, _rows, _setup, role_db, roles  # noqa: F401
from tests.data_gateway_support import DELETION_PEM, ISSUER, SERVICE_TOKEN
from tests.integration.test_postgres_data_gateway_onboard import shop as shop  # the fixtures
from tests.integration.test_postgres_data_gateway_shared_login import plain as plain
from tests.integration.test_postgres_data_gateway_store import database as database
from tests.integration.test_postgres_data_gateway_workspaces import OURS, Gateway
from tests.integration.test_postgres_data_gateway_workspaces import gateway as gateway
from tests.integration.test_postgres_data_gateway_workspaces import server as server

from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import PersistenceError
from neuron_agent.persistence.checkpointer import Persistence, build_persistence
from neuron_agent.persistence.deleted_workspaces import delete_due_workspaces
from neuron_agent.persistence.workspaces import PostgresWorkspaces
from neuron_agent.security import egress
from neuron_agent.security.workspaces import WorkspaceMembership
from neuron_agent.services.data_sources import company_deleter

pytestmark = [
    pytest.mark.integration,
    pytest.mark.postgres,
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform != "linux", reason="the child is confined by Linux"),
]
COMPANY = OURS.workspace_id
OWNER = WorkspaceMembership(COMPANY, "owner", member_key="d" * 64)
ADMIN = WorkspaceMembership(COMPANY, "admin", member_key="e" * 64)
SOURCES = [f"ws_{letter * 32}" for letter in "ab"]


@pytest.fixture
async def neuron(role_db: RoleDatabase) -> RoleDatabase:  # noqa: F811
    """A company with an owner and an admin."""
    await _setup(role_db)
    await _rows(
        role_db.migrator_dsn,
        "WITH company AS (INSERT INTO neuron_workspaces (workspace_id, name) VALUES (%s, 'c'))"
        " INSERT INTO neuron_workspace_members"
        " (workspace_id, owner_key, member_key, role, display_name)"
        " VALUES (%s, repeat('1', 64), %s, 'owner', 'o'),"
        " (%s, repeat('2', 64), %s, 'admin', 'a') RETURNING 1",
        (COMPANY, COMPANY, OWNER.member_key, COMPANY, ADMIN.member_key),
    )
    return role_db


async def _change(db: RoleDatabase, what: str) -> None:  # noqa: F811
    await _rows(db.migrator_dsn, f"UPDATE {what} RETURNING 1")  # noqa: S608


async def _closed(db: RoleDatabase, days: int) -> None:  # noqa: F811
    await _change(
        db,
        "neuron_workspaces SET status = 'deleting',"
        f" deletion_requested_at = now() - interval '{days} days'",
    )


def _settings(db: RoleDatabase, **more: Any) -> Settings:  # noqa: F811
    return Settings(
        env="test",
        checkpointer="postgres",
        postgres_dsn=SecretStr(db.app_dsn),
        **more,
    )


async def _prune(settings: Settings) -> None:
    persistence: Persistence = build_persistence(settings)
    await persistence.open()
    try:
        await delete_due_workspaces(persistence, company_deleter(settings))
    finally:
        await persistence.close()


async def _typed(db: RoleDatabase, *steps: tuple[WorkspaceMembership, str | None]) -> None:  # noqa: F811
    async with _pool(db) as pool:
        company = PostgresWorkspaces(lambda: pool, "i")
        for person, source in steps:
            entry = await company.typing_password(person)
            if source is not None:
                await company.typed_password(entry, source)


def _pool(db: RoleDatabase) -> AsyncConnectionPool[Any]:  # noqa: F811
    return AsyncConnectionPool(
        db.app_dsn, open=False, kwargs={"autocommit": True, "row_factory": dict_row}
    )


async def test_a_deletion_waits_for_the_gateway_and_can_be_undone_before(
    neuron: RoleDatabase,  # noqa: F811
    gateway: Gateway,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _typed(neuron, (OWNER, None))  # even one that no reply came for
    replies: list[int] = []
    up = False

    async def post(
        _: egress.OriginClient, path: str, body: dict[str, Any], *, headers: dict[str, str]
    ) -> tuple[int, bytes]:
        if not up:
            raise OSError("unreachable")
        reply = gateway.client.post(path, json=body, headers=headers)
        replies.append(reply.status_code)
        return reply.status_code, reply.content

    monkeypatch.setattr(egress.OriginClient, "post", post)
    alone = _settings(neuron)
    job = _settings(
        neuron,
        data_gateway_url="http://gateway.test",
        data_gateway_service_token=SERVICE_TOKEN,
        identity_assertion_issuer=ISSUER,
        data_gateway_deletion_key=DELETION_PEM,
    )

    async def state() -> tuple[Any, ...]:
        [company] = await _rows(
            neuron.migrator_dsn, "SELECT name, deleted_at IS NOT NULL FROM neuron_workspaces"
        )
        [(members,)] = await _rows(
            neuron.migrator_dsn, "SELECT count(*) FROM neuron_workspace_members"
        )
        return (*company, members)

    up = True
    await _closed(neuron, 29)
    await _prune(job)
    assert replies == []
    await _change(
        neuron, "neuron_workspaces SET status = 'active', deletion_requested_at = NULL"
    )  # undone
    await _prune(job)
    assert replies == [] and gateway.ask()["status"] == "ok"

    await _closed(neuron, 31)
    up = False
    for settings in (alone, job):  # not configured, then unreachable
        with pytest.raises(PersistenceError):
            await _prune(settings)
        assert await state() == ("c", False, 2)
    up = True
    monkeypatch.setattr(gateway.store, "delete_all", _fails)
    with pytest.raises(PersistenceError):
        await _prune(job)
    assert await state() == ("c", False, 2)
    monkeypatch.undo()
    monkeypatch.setattr(egress.OriginClient, "post", post)
    with structlog.testing.capture_logs() as logs:
        await _prune(job)
    assert await state() == ("deleted", True, 0)
    assert "workspace_deleted" in str(logs)
    assert gateway.rows() == "[]"
    assert await _rows(neuron.migrator_dsn, "SELECT 1 FROM neuron_workspace_source_passwords") == []
    assert gateway.audit.records[-1].workspace_id == str(COMPANY)  # the audit is kept
    await _prune(alone)  # done, so nobody is asked again


def _fails(_: object) -> list[str]:
    raise OSError("the store is down")


async def test_a_company_that_never_connected_one_needs_no_gateway(
    neuron: RoleDatabase,  # noqa: F811
) -> None:
    await _closed(neuron, 31)
    await _prune(_settings(neuron))
    assert await _rows(neuron.migrator_dsn, "SELECT name FROM neuron_workspaces") == [("deleted",)]


async def test_a_password_is_to_be_changed_once_someone_who_typed_it_stops_managing(
    neuron: RoleDatabase,  # noqa: F811
) -> None:
    first, second = SOURCES
    # The owner typed it after the admin, perhaps the same one for another address.
    await _typed(neuron, (ADMIN, first), (OWNER, first), (OWNER, second), (ADMIN, None))
    async with _pool(neuron) as pool:
        company = PostgresWorkspaces(lambda: pool, "i")
        assert await company.passwords_to_change(OWNER) == frozenset()
        members = "neuron_workspace_members SET updated_at = clock_timestamp(),"
        who = f"WHERE member_key = '{ADMIN.member_key}'"
        await _change(neuron, f"{members} role = 'member' {who}")
        assert await company.passwords_to_change(OWNER) == {first}
        await _change(neuron, f"{members} role = 'admin', removed_at = clock_timestamp() {who}")
        assert await company.passwords_to_change(OWNER) == {first}
        other = WorkspaceMembership(uuid.uuid4(), "owner", member_key="f" * 64)
        assert await company.passwords_to_change(other) == frozenset()
        await _typed(neuron, (OWNER, first))  # changed since
        assert await company.passwords_to_change(OWNER) == frozenset()
