# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Suspend a company, bring it back or name an owner (ADR 0023; WS-04.03), for the operator's
command line.

A company that is not active is refused like an unknown one, from the next request and at the next
tool call of a run in progress; nothing in it changes. `resume` also undoes a deletion an owner
asked for, until its wait ends: from then on the retention job may be deleting. `set_owner` is
for a company whose only owner can no longer sign in, since nobody in it can name another.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

import psycopg
import structlog

from neuron_agent.observability.audit import audit
from neuron_agent.persistence.migrations import DEFAULT_LOCK_TIMEOUT_MS, _set_lock_timeout

DELETION_WAIT_DAYS = 30
# `clock_timestamp()`: `now()` is when the transaction began, before it waited for the lock, so
# the retention job could have started deleting meanwhile.
_READ = (
    "SELECT status, deletion_requested_at <= clock_timestamp() - make_interval(days => %s) AS due,"
    " EXISTS (SELECT 1 FROM neuron_workspace_members m WHERE m.workspace_id = w.workspace_id"
    " AND m.role = 'owner' AND m.removed_at IS NULL) AS owned"
    " FROM neuron_workspaces w WHERE workspace_id = %s"
)
# Held first, as the last-owner trigger does, so an owner leaving at once is waited for.
_LOCK = "SELECT 1 FROM neuron_workspaces WHERE workspace_id = %s FOR NO KEY UPDATE"
_WRITE = (
    "UPDATE neuron_workspaces SET status = %s, deletion_requested_at = NULL, updated_at = now()"
    " WHERE workspace_id = %s"
)

_SET_OWNER = (
    "UPDATE neuron_workspace_members SET role = 'owner', updated_at = now()"
    " WHERE workspace_id = %s AND member_id = %s AND removed_at IS NULL AND role <> 'owner'"
    " RETURNING member_key"
)


class WorkspaceStatusError(Exception):
    """A refusal whose message is fixed text, safe to print."""


async def change_workspace_status(
    conn: psycopg.AsyncConnection[dict[str, Any]],
    workspace_id: uuid.UUID,
    action: Literal["suspend", "resume"],
) -> None:
    await _set_lock_timeout(conn, DEFAULT_LOCK_TIMEOUT_MS)
    async with conn.transaction():
        await conn.execute(_LOCK, (workspace_id,))
        cursor = await conn.execute(_READ, (DELETION_WAIT_DAYS, workspace_id))
        company = await cursor.fetchone()
        if company is None:
            raise WorkspaceStatusError("no company has this ID")
        if company["status"] == "deleting":
            if action == "suspend":
                raise WorkspaceStatusError("the company is being deleted, so nobody can enter it")
            if company["due"] is not False:
                raise WorkspaceStatusError(
                    f"the {DELETION_WAIT_DAYS} days in which a deletion can be undone are over"
                )
            if not company["owned"]:
                raise WorkspaceStatusError("the company has no owner left to come back to")
        wanted = "active" if action == "resume" else "suspended"
        if company["status"] == wanted:
            raise WorkspaceStatusError(f"the company is already {wanted}")
        await conn.execute(_WRITE, (wanted, workspace_id))
    with structlog.contextvars.bound_contextvars(workspace_id=str(workspace_id)):
        audit(
            "workspace_resumed" if action == "resume" else "workspace_suspended",
            outcome="allowed",
            action=f"workspace:{action}",
            resource_type="workspace",
            resource_id=str(workspace_id),
            reason=company["status"],  # what it was
        )


async def set_owner(
    conn: psycopg.AsyncConnection[dict[str, Any]], workspace_id: uuid.UUID, member_id: uuid.UUID
) -> None:
    """Make a member an owner beside any there are. An owner then changes the old one in the app."""
    await _set_lock_timeout(conn, DEFAULT_LOCK_TIMEOUT_MS)
    row = await (await conn.execute(_SET_OWNER, (workspace_id, member_id))).fetchone()
    if row is None:
        raise WorkspaceStatusError("the company has no such member, or they are an owner already")
    with structlog.contextvars.bound_contextvars(workspace_id=str(workspace_id)):
        audit(
            "workspace_member_role_changed",
            outcome="allowed",
            action="workspace:set_owner",
            resource_type="workspace_member",
            resource_id=row["member_key"][:12],
            role="owner",
        )
