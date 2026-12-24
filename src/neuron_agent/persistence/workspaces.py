# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Who belongs to which company (ADR 0023; migration 40).

`membership` runs on every request that names a company and nothing is cached, so removing a
member or suspending a company counts from the next request. A database failure is a
`PersistenceError`: the request is refused, never treated as personal.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import structlog
from psycopg_pool import AsyncConnectionPool

from neuron_agent.errors.base import PersistenceError
from neuron_agent.security.workspaces import WorkspaceMembership

logger = structlog.get_logger(__name__)

_TIMEOUT_SECONDS = 5.0
_MEMBERSHIP = (
    "SELECT m.role, m.member_key FROM neuron_workspace_members m"
    " JOIN neuron_workspaces w USING (workspace_id)"
    " WHERE m.workspace_id = %s AND m.owner_key = %s"
    " AND m.removed_at IS NULL AND w.status = 'active'"
)


class PostgresWorkspaces:
    def __init__(self, pool: Callable[[], AsyncConnectionPool[Any] | None]) -> None:
        self._pool = pool

    async def membership(
        self, workspace_id: uuid.UUID, owner_key: str
    ) -> WorkspaceMembership | None:
        """The person's place in an active company, or None: unknown, suspended or not theirs."""
        try:
            pool = self._pool()
            if pool is None:
                raise RuntimeError("no database pool")
            async with asyncio.timeout(_TIMEOUT_SECONDS), pool.connection() as conn:
                cursor = await conn.execute(_MEMBERSHIP, (workspace_id, owner_key))
                row = await cursor.fetchone()
        except Exception as exc:  # noqa: BLE001 - psycopg, OS and timeout failures fail closed
            logger.warning("workspace_db_unavailable", error_type=type(exc).__name__)
            raise PersistenceError("workspace membership unavailable") from exc
        if row is None:
            return None
        return WorkspaceMembership(workspace_id, row["role"], row["member_key"])
