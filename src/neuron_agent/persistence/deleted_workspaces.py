# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Delete a company 30 days after an owner asked for it (ADR 0023; WS-04.03).

Each member's private data goes as a removed member's does, then every knowledge base is marked
deleted. The worker removes those with their files, so a later run finishes: the invitations, the
members and the company's name go only when no base is left and, where the company may have had a
data source, the Data Gateway has deleted its sources (ADR 0024 decision 11). The company's row
stays, without a name: once a company has existed, sharing by role between personal bases must not
come back.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import psycopg
import structlog

from neuron_agent.errors.base import PersistenceError
from neuron_agent.observability.audit import audit
from neuron_agent.observability.logging import bind_workspace
from neuron_agent.persistence.checkpointer import Persistence
from neuron_agent.persistence.removed_members import delete_private_data
from neuron_agent.persistence.workspace_status import DELETION_WAIT_DAYS
from neuron_agent.security.workspaces import ENTER_WORKSPACE

logger = structlog.get_logger(__name__)

_TABLES = (
    "SELECT to_regclass('store') IS NOT NULL AS memories,"
    " to_regclass('neuron_workspace_source_passwords') IS NOT NULL AS sources,"
    " EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('neuron_workspaces')"
    " AND attname = 'deleted_at' AND NOT attisdropped) AS companies,"
    " EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('knowledge.bases')"
    " AND attname = 'workspace_id' AND NOT attisdropped) AS bases"
)
_DUE = (
    "SELECT workspace_id FROM neuron_workspaces WHERE status = 'deleting' AND deleted_at IS NULL"
    " AND deletion_requested_at <= now() - make_interval(days => %s) ORDER BY deletion_requested_at"
)
# An operator may have resumed it since the list was read; the lock makes one of them wait.
_STILL_DUE = _DUE.replace(
    "ORDER BY deletion_requested_at", "AND workspace_id = %s FOR NO KEY UPDATE"
)
_MEMBERS = "SELECT member_key FROM neuron_workspace_members WHERE workspace_id = %s"
# The worker's reconcile job queues the purge of every tombstoned base that has none.
_BASES = (
    "UPDATE knowledge.bases SET deleted_at = now() WHERE workspace_id = %s AND deleted_at IS NULL"
)
_DOCUMENTS = (
    "UPDATE knowledge.documents d SET deleted_at = now(), status = 'deleting', updated_at = now()"
    " FROM knowledge.bases b WHERE b.kb_id = d.kb_id AND b.workspace_id = %s"
    " AND d.deleted_at IS NULL"
)
_LEFT = "SELECT count(*) AS n FROM knowledge.bases WHERE workspace_id = %s"
_HAD_SOURCES = "SELECT 1 FROM neuron_workspace_source_passwords WHERE workspace_id = %s LIMIT 1"
_FORGET_SOURCES = "DELETE FROM neuron_workspace_source_passwords WHERE workspace_id = %s"
_FINISH = (
    "DELETE FROM neuron_workspace_invitations WHERE workspace_id = %s",
    "DELETE FROM neuron_workspace_members WHERE workspace_id = %s",
    "UPDATE neuron_workspaces SET name = 'deleted', deleted_at = now(), updated_at = now()"
    " WHERE workspace_id = %s",
)


# Has the Data Gateway delete a company's data sources; raises unless it says that it did.
DeleteSources = Callable[[uuid.UUID], Awaitable[None]]


async def delete_due_workspaces(
    persistence: Persistence, delete_sources: DeleteSources | None = None
) -> None:
    """One company's failure does not stop the others; it is raised at the end. Without
    `delete_sources`, a company that may have had a data source is such a failure."""
    pool = persistence.pool
    if pool is None:
        return
    async with pool.connection() as conn:
        tables = await (await conn.execute(_TABLES)).fetchone()
        if tables is None or not tables["companies"]:
            return
        due = await (await conn.execute(_DUE, (DELETION_WAIT_DAYS,))).fetchall()
    failed = 0
    for row in due:
        bind_workspace(row["workspace_id"])
        try:
            await _delete(persistence, row["workspace_id"], tables, delete_sources)
        except Exception as exc:  # noqa: BLE001 - its text can carry data, so only its type is logged
            logger.warning("workspace_deletion_failed", error_type=type(exc).__name__)
            failed += 1
    bind_workspace(None)
    if failed:
        raise PersistenceError("a company's data was not deleted")


async def _delete(
    persistence: Persistence,
    workspace_id: uuid.UUID,
    tables: dict[str, bool],
    delete_sources: DeleteSources | None,
) -> None:
    """Nobody has been able to enter for 30 days, so no run is using any of it."""
    pool, company = persistence.pool, (workspace_id,)
    assert pool is not None  # nosec B101 - checked by the caller
    async with pool.connection() as conn:
        members = await (await conn.execute(_MEMBERS, company)).fetchall()
    for member in members:
        async with pool.connection() as conn, conn.transaction():
            if not await _still_due(conn, workspace_id):
                return
            await delete_private_data(conn, member["member_key"], tables["memories"])
    if tables["sources"]:
        async with pool.connection() as conn, conn.transaction():
            had = await (await conn.execute(_HAD_SOURCES, company)).fetchone() is not None
            if not await _still_due(conn, workspace_id):
                return
        if delete_sources is not None:
            # Also without a row: a database restored from a backup may have lost it.
            await delete_sources(workspace_id)
        elif had:
            raise PersistenceError("the Data Gateway is not configured for this job")
    async with pool.connection() as conn, conn.transaction():
        if not await _still_due(conn, workspace_id):
            return
        if tables["bases"]:
            await conn.execute(ENTER_WORKSPACE, (str(workspace_id),))
            await conn.execute(_DOCUMENTS, company)
            await conn.execute(_BASES, company)
            left = await (await conn.execute(_LEFT, company)).fetchone()
            if left is None or left["n"]:
                logger.info("workspace_deletion_waits_for_the_worker", bases=left and left["n"])
                return
        if tables["sources"]:
            await conn.execute(_FORGET_SOURCES, company)  # they point at the members
        for statement in _FINISH:
            await conn.execute(statement, company)
    audit(
        "workspace_deleted",
        outcome="allowed",
        action="workspaces:prune",
        resource_type="workspace",
        resource_id=str(workspace_id),
        count=len(members),
    )


async def _still_due(conn: psycopg.AsyncConnection[Any], workspace_id: uuid.UUID) -> bool:
    cursor = await conn.execute(_STILL_DUE, (DELETION_WAIT_DAYS, workspace_id))
    return await cursor.fetchone() is not None
