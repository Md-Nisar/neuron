"""Suspending a company and bringing it back (ADR 0023; WS-04.03)."""

from __future__ import annotations

import uuid
from argparse import Namespace
from typing import Any, Literal

import psycopg
import pytest
import structlog.testing
from psycopg.rows import dict_row
from test_postgres_knowledge_api import api  # noqa: F401
from test_postgres_roles import RoleDatabase, _rows, role_db, roles  # noqa: F401
from test_postgres_workspace_knowledge import _bases, _create, _in, _key, client  # noqa: F401
from test_postgres_workspace_sharing import Headers, acme, signed_in  # noqa: F401
from tests.conftest import ACME, GLOBEX, JwtApi

from neuron_agent.errors.base import KnowledgeBaseNotFoundError
from neuron_agent.knowledge.authorization import enter_workspace
from neuron_agent.persistence import cli
from neuron_agent.persistence.workspace_status import WorkspaceStatusError, change_workspace_status

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]


async def _change(
    db: RoleDatabase,  # noqa: F811
    action: Literal["suspend", "resume"],
    company: uuid.UUID = ACME,
    dsn: str | None = None,
) -> None:
    async with await psycopg.AsyncConnection.connect(
        dsn or db.migrator_dsn, autocommit=True, row_factory=dict_row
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


async def test_it_refuses_what_changes_nothing_and_the_app_role(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
) -> None:
    _, db = acme
    with pytest.raises(WorkspaceStatusError, match="no company"):
        await _change(db, "suspend", uuid.uuid4())
    with pytest.raises(WorkspaceStatusError, match="already active"):
        await _change(db, "resume")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await _change(db, "suspend", dsn=db.app_dsn)
