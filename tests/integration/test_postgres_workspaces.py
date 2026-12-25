"""The company and member tables (ADR 0023; WS-01.01)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
from pg_harness import until_blocked
from psycopg import errors
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from neuron_agent.errors.base import PersistenceError
from neuron_agent.persistence.workspaces import PostgresWorkspaces
from neuron_agent.security.workspaces import WorkspaceMembership

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

_WORKSPACE = uuid.uuid4()
_OTHER = uuid.uuid4()
_THIRD = uuid.uuid4()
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
        for workspace, name in ((_WORKSPACE, "Acme"), (_OTHER, "Globex"), (_THIRD, "Initech")):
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


_LAST_OWNER = "neuron_workspace_last_owner"
_LEAVE = "UPDATE neuron_workspace_members SET removed_at = now() WHERE owner_key = %s"
_DEMOTE = "UPDATE neuron_workspace_members SET role = 'admin' WHERE owner_key = %s"
_DELETE = "DELETE FROM neuron_workspace_members WHERE owner_key = %s"
_MOVE = f"UPDATE neuron_workspace_members SET workspace_id = '{_THIRD}' WHERE owner_key = %s"  # noqa: S608


async def _two_owners(conn: psycopg.AsyncConnection[Any]) -> None:
    await _add_member(conn, role="owner")
    await _add_member(conn, role="owner", owner_key="c" * 64, member_key="d" * 64)


@pytest.mark.parametrize("change", [_LEAVE, _DEMOTE, _DELETE, _MOVE])
async def test_a_company_keeps_its_last_owner(
    conn: psycopg.AsyncConnection[Any], change: str
) -> None:
    await _two_owners(conn)
    # An owner of another company, a plain member and a removed owner do not count.
    await _add_member(
        conn, workspace_id=_OTHER, role="owner", owner_key="6" * 64, member_key="1" * 64
    )
    await _add_member(conn, owner_key="2" * 64, member_key="3" * 64)
    await conn.execute(change, ("c" * 64,))
    with pytest.raises(errors.CheckViolation) as refused:
        await conn.execute(change, ("a" * 64,))
    assert refused.value.diag.constraint_name == _LAST_OWNER
    # Nobody else is held back, and handing over in one step works.
    await conn.execute(change, ("2" * 64,))
    await _add_member(conn, role="owner", owner_key="4" * 64, member_key="5" * 64)
    await conn.execute(_DEMOTE + " AND workspace_id = %s", ("a" * 64, _WORKSPACE))


async def test_a_company_being_deleted_may_lose_its_last_owner(
    conn: psycopg.AsyncConnection[Any],
) -> None:
    await _add_member(conn, role="owner")
    await conn.execute("UPDATE neuron_workspaces SET status = 'deleting'")
    await conn.execute(_DELETE, ("a" * 64,))


@pytest.mark.parametrize("level", list(psycopg.IsolationLevel)[1:])  # not READ UNCOMMITTED
async def test_two_owners_stepping_down_at_once_cannot_both_do_so(
    conn: psycopg.AsyncConnection[Any], database: str, level: psycopg.IsolationLevel
) -> None:
    await _two_owners(conn)
    async with await psycopg.AsyncConnection.connect(database, autocommit=True) as other:
        await other.set_isolation_level(level)

        async def demote() -> None:
            async with other.transaction():  # a level applies only inside one
                await other.execute(_DEMOTE, ("c" * 64,))

        async with conn.transaction():
            await conn.execute(_LEAVE, ("a" * 64,))
            second = asyncio.create_task(demote())
            await until_blocked(database, second)  # it waits for the first to finish
        with pytest.raises((errors.CheckViolation, errors.SerializationFailure)):
            await second


async def test_membership_is_read_afresh_and_only_for_active_members(
    conn: psycopg.AsyncConnection[Any], database: str
) -> None:
    await _add_member(conn, role="admin")
    owner = _MEMBER["owner_key"]
    async with AsyncConnectionPool(
        database, min_size=1, open=False, kwargs={"autocommit": True, "row_factory": dict_row}
    ) as pool:
        store = PostgresWorkspaces(lambda: pool, "idp")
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

        await conn.execute("DROP TABLE neuron_workspace_members CASCADE")
        with pytest.raises(PersistenceError):
            await store.membership(_WORKSPACE, owner)
    without_pool = PostgresWorkspaces(lambda: None, "idp")
    with pytest.raises(PersistenceError):
        await without_pool.membership(_WORKSPACE, owner)
