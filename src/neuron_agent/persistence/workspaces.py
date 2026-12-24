# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Who belongs to which company, and what each may do there (ADR 0023; migration 40).

`membership` runs on every request that names a company and nothing is cached, so removing a
member or suspending a company counts from the next request. A database failure is a
`PersistenceError`: the request is refused, never treated as personal.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import psycopg
import structlog
from psycopg_pool import AsyncConnectionPool

from neuron_agent.errors.base import (
    AppError,
    PersistenceError,
    WorkspaceLastOwnerError,
    WorkspaceMemberNotFoundError,
    WorkspaceRoleError,
)
from neuron_agent.observability.audit import audit
from neuron_agent.schemas.workspaces import WorkspaceMember
from neuron_agent.security.workspaces import WorkspaceMembership, WorkspaceRole

logger = structlog.get_logger(__name__)

_TIMEOUT_SECONDS = 5.0
_MEMBERSHIP = (
    "SELECT m.role, m.member_key FROM neuron_workspace_members m"
    " JOIN neuron_workspaces w USING (workspace_id)"
    " WHERE m.workspace_id = %s AND m.owner_key = %s"
    " AND m.removed_at IS NULL AND w.status = 'active'"
)
_MEMBERS = (
    "SELECT member_id, display_name, role, joined_at, member_key = %s AS you"
    " FROM neuron_workspace_members WHERE workspace_id = %s AND removed_at IS NULL"
    " ORDER BY joined_at, member_id"
)
# The caller's row and the target's, locked in one order: neither role changes before the commit.
_PAIR = (
    "SELECT m.member_id, m.member_key, m.role FROM neuron_workspace_members m"
    " JOIN neuron_workspaces w USING (workspace_id)"
    " WHERE m.workspace_id = %s AND w.status = 'active' AND m.removed_at IS NULL"
    " AND (m.member_key = %s OR m.member_id = %s)"
    " ORDER BY m.member_key FOR UPDATE OF m"
)
_SET_ROLE = (
    "UPDATE neuron_workspace_members SET role = %s, updated_at = now()"
    " WHERE workspace_id = %s AND member_id = %s"
)
_RANK: dict[WorkspaceRole, int] = {"member": 0, "admin": 1, "owner": 2}


class PostgresWorkspaces:
    def __init__(self, pool: Callable[[], AsyncConnectionPool[Any] | None]) -> None:
        self._pool = pool

    async def membership(
        self, workspace_id: uuid.UUID, owner_key: str
    ) -> WorkspaceMembership | None:
        """The person's place in an active company, or None: unknown, suspended or not theirs."""
        async with self._connection() as conn:
            row = await (await conn.execute(_MEMBERSHIP, (workspace_id, owner_key))).fetchone()
        if row is None:
            return None
        return WorkspaceMembership(workspace_id, row["role"], row["member_key"])

    async def members(self, place: WorkspaceMembership) -> list[WorkspaceMember]:
        """The company's active members, for its owners and admins."""
        if _RANK[place.role] < _RANK["admin"]:
            raise _denied(place, "workspaces:list_members")
        async with self._connection() as conn:
            cursor = await conn.execute(_MEMBERS, (place.member_key, place.workspace_id))
            return [WorkspaceMember(**row) for row in await cursor.fetchall()]

    async def set_role(
        self, place: WorkspaceMembership, member_id: uuid.UUID, role: WorkspaceRole
    ) -> None:
        """Change a member's role. An admin changes admins and members, never an owner, and nobody
        grants a role above their own. The caller's role is read again here, under a lock."""
        action = "workspaces:change_role"
        async with self._connection() as conn, conn.transaction():
            cursor = await conn.execute(_PAIR, (place.workspace_id, place.member_key, member_id))
            rows = await cursor.fetchall()
            mine = next((row for row in rows if row["member_key"] == place.member_key), None)
            target = next((row for row in rows if row["member_id"] == member_id), None)
            if mine is None or _RANK[mine["role"]] < _RANK["admin"]:
                raise _denied(place, action)
            if target is None:
                raise WorkspaceMemberNotFoundError("no such member")
            if _RANK[mine["role"]] < max(_RANK[target["role"]], _RANK[role]):
                raise _denied(place, action, target["member_key"])
            if target["role"] == role:
                return
            await conn.execute(_SET_ROLE, (role, place.workspace_id, member_id))
        audit(
            "workspace_member_role_changed",
            outcome="allowed",
            actor=place.member_key[:12],
            action=action,
            resource_type="workspace_member",
            resource_id=target["member_key"][:12],
            role=role,
        )

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[psycopg.AsyncConnection[Any]]:
        try:
            pool = self._pool()
            if pool is None:
                raise RuntimeError("no database pool")
            async with asyncio.timeout(_TIMEOUT_SECONDS), pool.connection() as conn:
                yield conn
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001 - psycopg, OS and timeout failures fail closed
            if (
                isinstance(exc, psycopg.errors.CheckViolation)
                and exc.diag.constraint_name == "neuron_workspace_last_owner"
            ):
                raise WorkspaceLastOwnerError("a company must keep an owner") from exc
            logger.warning("workspace_db_unavailable", error_type=type(exc).__name__)
            raise PersistenceError("workspace database unavailable") from exc


def _denied(place: WorkspaceMembership, action: str, target: str | None = None) -> AppError:
    audit(
        "authorization_denied",
        outcome="denied",
        actor=place.member_key[:12],
        action=action,
        resource_type="workspace_member" if target else "workspace",
        resource_id=target[:12] if target else str(place.workspace_id),
        reason="workspace_role_insufficient",
    )
    return WorkspaceRoleError("the caller's role does not allow this")
