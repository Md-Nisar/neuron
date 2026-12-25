"""Suspending a company, asking for its deletion, and bringing it back (ADR 0023; WS-04.03)."""

from __future__ import annotations

import asyncio
import uuid
from argparse import Namespace
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import psycopg
import pytest
import structlog.testing
from pg_harness import until_blocked
from psycopg.rows import dict_row
from test_postgres_knowledge_api import api  # noqa: F401
from test_postgres_roles import RoleDatabase, _denied, _rows, role_db, roles  # noqa: F401
from test_postgres_workspace_knowledge import (  # noqa: F401
    _bases,
    _create,
    _in,
    _key,
    _staff,
    client,
)
from test_postgres_workspace_sharing import Headers, acme, signed_in  # noqa: F401
from tests.conftest import ACME, GLOBEX, JwtApi

from neuron_agent.errors.base import KnowledgeBaseNotFoundError, WorkspaceRoleError
from neuron_agent.knowledge.authorization import enter_workspace
from neuron_agent.persistence import cli
from neuron_agent.persistence.workspace_status import WorkspaceStatusError, change_workspace_status

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]


async def _change(
    db: RoleDatabase,  # noqa: F811
    action: Literal["suspend", "resume"],
    company: uuid.UUID = ACME,
) -> None:
    async with await psycopg.AsyncConnection.connect(
        db.migrator_dsn, autocommit=True, row_factory=dict_row
    ) as conn:
        await change_workspace_status(conn, company, action)


async def _asked(db: RoleDatabase, days: int) -> None:  # noqa: F811
    await _rows(
        db.migrator_dsn,
        "UPDATE neuron_workspaces SET status = 'deleting',"
        " deletion_requested_at = now() - make_interval(days => %s) WHERE workspace_id = %s"
        " RETURNING 1",
        (days, ACME),
    )


async def test_a_suspended_company_is_closed_at_once_and_comes_back_whole(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
    signed_in: Headers,  # noqa: F811
) -> None:
    http, db = acme
    bob, elsewhere = signed_in("bob"), signed_in("alice", GLOBEX)
    kb = _create(http, bob)["kb_id"]
    # Through the command line's own wiring.
    with structlog.testing.capture_logs() as logs:
        await cli._change_workspace_status(db.migrator_dsn, Namespace(id=ACME, action="suspend"))
    [event] = [line for line in logs if line.get("audit")]
    assert (event["event"], event["resource_id"]) == ("workspace_suspended", str(ACME))

    path = "/v1/knowledge/bases"
    for who in ("bob", "alice"):  # its owner too
        refused = http.client.get(path, headers=signed_in(who))
        assert (refused.status_code, refused.json()) == (404, {"detail": "workspace_not_found"})
    # A run in progress loses it at its next tool call.
    async with await psycopg.AsyncConnection[Any].connect(db.app_dsn, row_factory=dict_row) as conn:
        with pytest.raises(KnowledgeBaseNotFoundError):
            await enter_workspace(conn, _key("bob", ACME))
    for headers in (elsewhere, signed_in("bob", None)):
        assert http.client.get(path, headers=headers).status_code == 200

    await _change(db, "resume")
    assert _bases(http, bob) == [kb]


async def test_a_deletion_can_be_undone_only_while_it_waits_and_an_owner_is_left(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
    signed_in: Headers,  # noqa: F811
) -> None:
    http, db = acme
    status = "SELECT status, deletion_requested_at IS NULL FROM neuron_workspaces"
    status += f" WHERE workspace_id = '{ACME}'"
    await _asked(db, 30)
    with pytest.raises(WorkspaceStatusError, match="30 days"):
        await _change(db, "resume")
    await _asked(db, 29)
    with pytest.raises(WorkspaceStatusError, match="being deleted"):
        await _change(db, "suspend")
    # The last-owner rule is lifted while a company is being deleted.
    owners = "UPDATE neuron_workspace_members SET removed_at = %s WHERE role = 'owner' RETURNING 1"
    await _rows(db.migrator_dsn, owners, ("2026-01-01",))
    with pytest.raises(WorkspaceStatusError, match="no owner"):
        await _change(db, "resume")
    assert await _rows(db.migrator_dsn, status) == [("deleting", False)]

    await _rows(db.migrator_dsn, owners, (None,))
    await _change(db, "resume")
    assert await _rows(db.migrator_dsn, status) == [("active", True)]
    assert _bases(http, signed_in("alice")) == []


async def test_it_refuses_what_changes_nothing(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
) -> None:
    _, db = acme
    with pytest.raises(WorkspaceStatusError, match="no company"):
        await _change(db, "suspend", uuid.uuid4())
    with pytest.raises(WorkspaceStatusError, match="already active"):
        await _change(db, "resume")


async def test_an_operator_names_an_owner_when_the_only_one_is_gone(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
) -> None:
    _, db = acme
    find = "SELECT member_id, role FROM neuron_workspace_members WHERE member_key = %s"
    [(bob, before)] = await _rows(db.migrator_dsn, find, (_key("bob", ACME),))
    assert before == "member"
    args = Namespace(id=ACME, member_id=bob, action="set-owner")
    with structlog.testing.capture_logs() as logs:
        await cli._change_workspace_status(db.migrator_dsn, args)
    assert await _rows(db.migrator_dsn, find, (_key("bob", ACME),)) == [(bob, "owner")]
    [event] = [line for line in logs if line.get("audit")]
    assert (event["event"], event["role"]) == ("workspace_member_role_changed", "owner")
    assert (event["resource_id"], event["workspace_id"]) == (_key("bob", ACME)[:12], str(ACME))

    [(carol, _)] = await _rows(db.migrator_dsn, find, (_key("carol", GLOBEX),))
    [(dan, _)] = await _rows(db.migrator_dsn, find, (_key("dan", ACME),))
    gone = "UPDATE neuron_workspace_members SET removed_at = now() WHERE member_id = %s RETURNING 1"
    await _rows(db.migrator_dsn, gone, (dan,))
    for member in (bob, carol, dan):  # an owner already, another company's, and one who left
        with pytest.raises(WorkspaceStatusError, match="no such member"):
            args = Namespace(id=ACME, member_id=member, action="set-owner")
            await cli._change_workspace_status(db.migrator_dsn, args)
    assert await _rows(db.migrator_dsn, find, (_key("carol", GLOBEX),)) == [(carol, "member")]


async def test_an_owner_closes_the_company_with_its_typed_name(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
    signed_in: Headers,  # noqa: F811
    make_token: Callable[..., str],
) -> None:
    http, db = acme
    path = "/v1/workspace/deletion"
    scopes = "knowledge:read workspaces:manage"
    owner, admin = (_in(ACME, make_token(who, scopes=scopes)) for who in ("alice", "bob"))
    await _rows(
        db.migrator_dsn,
        "UPDATE neuron_workspace_members SET role = 'admin' WHERE member_key = %s RETURNING 1",
        (_key("bob", ACME),),
    )
    for headers, code in (
        (admin, "workspace_role_insufficient"),
        (signed_in("alice"), "authorization_error"),  # the token's scopes must allow it too
    ):
        refused = http.client.post(path, json={"name": "c"}, headers=headers)
        assert (refused.status_code, refused.json()["detail"]) == (403, code)
    outsider = _in(ACME, make_token("mallory", scopes=scopes))
    assert http.client.post(path, json={"name": "c"}, headers=outsider).status_code == 404
    # Stored by an older build, and shown with one space.
    await _rows(
        db.migrator_dsn,
        "UPDATE neuron_workspaces SET name = 'c  d' WHERE workspace_id = %s RETURNING 1",
        (ACME,),
    )
    for typed in ("C d", "cd", ""):
        wrong = http.client.post(path, json={"name": typed}, headers=owner)
        assert (wrong.status_code, wrong.json()["detail"]) == (409, "workspace_name_mismatch")
    assert _bases(http, owner) == []  # still open

    with structlog.testing.capture_logs() as logs:
        asked = http.client.post(path, json={"name": " c d "}, headers=owner)
    assert asked.status_code == 202
    wait = datetime.fromisoformat(asked.json()["deletes_after"]) - datetime.now(UTC)
    assert timedelta(days=29, hours=23) < wait <= timedelta(days=30)
    [event] = [line for line in logs if line["event"] == "workspace_deletion_requested"]
    assert event["issuer_id"] == "idp"
    for who in ("alice", "bob"):
        closed = http.client.get("/v1/knowledge/bases", headers=signed_in(who))
        assert (closed.status_code, closed.json()) == (404, {"detail": "workspace_not_found"})
    status = "SELECT status FROM neuron_workspaces WHERE workspace_id = %s"
    assert await _rows(db.migrator_dsn, status, (ACME,)) == [("deleting",)]
    # Only the named company, and an operator can undo it.
    for headers in (signed_in("alice", GLOBEX), signed_in("alice", None)):
        assert http.client.get("/v1/knowledge/bases", headers=headers).status_code == 200
    await _change(db, "resume")
    assert _bases(http, owner) == []


async def test_the_app_role_may_write_only_a_companys_deletion(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
) -> None:
    _, db = acme
    assert await _rows(
        db.migrator_dsn,
        "SELECT attname::text FROM pg_attribute WHERE attrelid = 'neuron_workspaces'::regclass"
        " AND attnum > 0 AND has_column_privilege(%s, attrelid, attnum, 'UPDATE') ORDER BY 1",
        (db.roles.app,),
    ) == [(c,) for c in ("deleted_at", "deletion_requested_at", "name", "status", "updated_at")]


@pytest.mark.parametrize(
    ("before", "change"),
    [
        ("suspended", "status = 'active'"),
        ("suspended", "status = 'deleting', deletion_requested_at = now()"),
        ("active", "status = 'suspended'"),
        ("active", "name = 'x'"),
        ("active", "status = 'deleting', deletion_requested_at = now() - interval '31 days'"),
        ("active", "status = 'deleting'"),
        ("deleting", "status = 'active', deletion_requested_at = NULL"),
        ("deleting", "deletion_requested_at = now() - interval '31 days'"),
        ("deleting", "deleted_at = now(), name = 'deleted'"),  # only 29 days have passed
    ],
)
async def test_the_app_role_cannot_reopen_close_or_backdate_a_company(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
    before: str,
    change: str,
) -> None:
    _, db = acme
    if before == "suspended":
        await _change(db, "suspend")
    elif before == "deleting":
        await _asked(db, 29)
    assert "permission denied to change" in await _denied(
        db.app_dsn,
        f"UPDATE neuron_workspaces SET {change} WHERE workspace_id = '{ACME}'",  # noqa: S608  # nosec B608
    )


async def test_a_deletion_that_came_due_while_resume_waited_is_not_undone(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
) -> None:
    """The retention job may have started: `now()` is still the time before the wait."""
    _, db = acme
    await _rows(
        db.migrator_dsn,
        "UPDATE neuron_workspaces SET status = 'deleting', deletion_requested_at = now()"
        " - make_interval(days => 30) + interval '1 second' WHERE workspace_id = %s RETURNING 1",
        (ACME,),
    )
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn) as job:
        await job.execute(
            "SELECT 1 FROM neuron_workspaces WHERE workspace_id = %s FOR UPDATE", (ACME,)
        )
        resume = asyncio.create_task(_change(db, "resume"))
        await until_blocked(db.migrator_dsn, resume)
        await asyncio.sleep(1)  # until it is due
        await job.commit()
    with pytest.raises(WorkspaceStatusError, match="30 days"):
        await resume


async def test_two_owners_asking_at_once_start_one_wait(
    client: tuple[JwtApi, RoleDatabase],  # noqa: F811
) -> None:
    """Else the second would move the date, after the first was told it."""
    _, db = client
    store = await _staff(db)
    places = [await store.membership(ACME, _key(who, None)) for who in ("alice", "dan")]
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn) as conn:
        await conn.execute(
            "SELECT 1 FROM neuron_workspaces WHERE workspace_id = %s FOR UPDATE", (ACME,)
        )
        both = [
            asyncio.create_task(store.request_deletion(place, "c")) for place in places if place
        ]
        await until_blocked(db.migrator_dsn, *both)
        await conn.commit()
    ends = await asyncio.gather(*both, return_exceptions=True)
    assert sorted(type(end) for end in ends if isinstance(end, Exception)) == [WorkspaceRoleError]
    query = "SELECT deletion_requested_at + interval '30 days' FROM neuron_workspaces"
    query += " WHERE workspace_id = %s"
    assert (await _rows(db.migrator_dsn, query, (ACME,)))[0][0] in ends
