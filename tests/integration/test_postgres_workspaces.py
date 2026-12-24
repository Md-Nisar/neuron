"""The company and member tables (ADR 0023; WS-01.01)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
from psycopg import errors
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from neuron_agent.errors.base import PersistenceError
from neuron_agent.persistence.workspaces import PostgresWorkspaces
from neuron_agent.security.workspaces import WorkspaceMembership

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

_WORKSPACE = uuid.uuid4()
_OTHER = uuid.uuid4()
_MEMBER: dict[str, Any] = {
    "workspace_id": _WORKSPACE,
    "owner_key": "a" * 64,
    "member_key": "b" * 64,
    "role": "member",
    "display_name": "Asha",
}


@pytest.fixture
async def conn(database: str) -> AsyncIterator[psycopg.AsyncConnection[Any]]:
    async with await psycopg.AsyncConnection.connect(database, autocommit=True) as connection:
        for workspace, name in ((_WORKSPACE, "Acme"), (_OTHER, "Globex")):
            await connection.execute(
                "INSERT INTO neuron_workspaces (workspace_id, name) VALUES (%s, %s)",
                (workspace, name),
            )
        yield connection


async def _add_member(conn: psycopg.AsyncConnection[Any], **changes: Any) -> None:
    await conn.execute(
        "INSERT INTO neuron_workspace_members"
        " (workspace_id, owner_key, member_key, role, display_name) VALUES"
        " (%(workspace_id)s, %(owner_key)s, %(member_key)s, %(role)s, %(display_name)s)",
        _MEMBER | changes,
    )


async def test_a_person_has_one_row_and_one_key_in_each_company(
    conn: psycopg.AsyncConnection[Any],
) -> None:
    await _add_member(conn)
    with pytest.raises(errors.UniqueViolation):
        await _add_member(conn, member_key="c" * 64)
    with pytest.raises(errors.UniqueViolation):
        await _add_member(conn, workspace_id=_OTHER)  # the same key in two companies
    await _add_member(conn, workspace_id=_OTHER, member_key="c" * 64)


@pytest.mark.parametrize(
    "bad",
    [
        {"role": "superuser"},
        {"role": None},
        {"owner_key": "someone@example.com"},
        {"owner_key": "A" * 64},
        {"member_key": "b" * 63},
        {"member_key": "a" * 64},  # the person's own key: company data would be personal
        {"display_name": " \t"},
        {"display_name": "x" * 101},
        {"workspace_id": uuid.uuid4()},
    ],
)
async def test_a_malformed_member_is_refused(
    conn: psycopg.AsyncConnection[Any], bad: dict[str, Any]
) -> None:
    with pytest.raises(errors.IntegrityError):
        await _add_member(conn, **bad)


@pytest.mark.parametrize(("column", "value"), [("status", "paused"), ("name", " ")])
async def test_a_malformed_workspace_is_refused(
    conn: psycopg.AsyncConnection[Any], column: str, value: str
) -> None:
    with pytest.raises(errors.CheckViolation):
        await conn.execute(f"UPDATE neuron_workspaces SET {column} = %s", (value,))  # noqa: S608


async def test_a_company_cannot_be_deleted_while_it_has_members(
    conn: psycopg.AsyncConnection[Any],
) -> None:
    """Also removed ones: their row holds the only key that finds their data."""
    await _add_member(conn)
    await conn.execute("UPDATE neuron_workspace_members SET removed_at = now()")
    with pytest.raises(errors.ForeignKeyViolation):
        await conn.execute("DELETE FROM neuron_workspaces")


async def test_membership_is_read_afresh_and_only_for_active_members(
    conn: psycopg.AsyncConnection[Any], database: str
) -> None:
    await _add_member(conn, role="admin")
    owner = _MEMBER["owner_key"]
    async with AsyncConnectionPool(
        database, min_size=1, open=False, kwargs={"autocommit": True, "row_factory": dict_row}
    ) as pool:
        store = PostgresWorkspaces(lambda: pool)
        found = WorkspaceMembership(_WORKSPACE, "admin", _MEMBER["member_key"])
        assert await store.membership(_WORKSPACE, owner) == found
        assert await store.membership(_OTHER, owner) is None
        assert await store.membership(uuid.uuid4(), owner) is None
        assert await store.membership(_WORKSPACE, "d" * 64) is None
        for status in ("suspended", "deleting"):
            await conn.execute("UPDATE neuron_workspaces SET status = %s", (status,))
            assert await store.membership(_WORKSPACE, owner) is None
        await conn.execute("UPDATE neuron_workspaces SET status = 'active'")
        assert await store.membership(_WORKSPACE, owner) == found
        await conn.execute("UPDATE neuron_workspace_members SET removed_at = now()")
        assert await store.membership(_WORKSPACE, owner) is None

        await conn.execute("DROP TABLE neuron_workspace_members")
        with pytest.raises(PersistenceError):
            await store.membership(_WORKSPACE, owner)
    without_pool = PostgresWorkspaces(lambda: None)
    with pytest.raises(PersistenceError):
        await without_pool.membership(_WORKSPACE, owner)
