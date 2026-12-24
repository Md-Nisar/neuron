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
            logger.warning("workspace_db_unavailable", error_type=type(exc).__name__)
            raise PersistenceError("workspace database unavailable") from exc


def _denied(place: WorkspaceMembership, action: str) -> AppError:
    audit(
        "authorization_denied",
        outcome="denied",
        actor=place.member_key[:12],
        action=action,
        resource_type="workspace",
        resource_id=str(place.workspace_id),
        reason="workspace_role_insufficient",
    )
    return WorkspaceRoleError("the caller's role does not allow this")
