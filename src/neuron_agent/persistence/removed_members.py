# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Delete what a removed company member left, 30 days after they left (ADR 0023 decision 9).

Private chats, memories and unshared knowledge bases go; shared bases passed to an owner when the
member was removed. Each person's data goes in one transaction that holds their row, so someone
coming back waits for it, and a failure deletes nothing of theirs. The row stays without their
name, so every run looks again at everyone who left. What is stored decides, not which features
are switched on.
"""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import structlog
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from neuron_agent.errors.base import PersistenceError
from neuron_agent.observability.audit import audit
from neuron_agent.observability.logging import bind_workspace
from neuron_agent.persistence.checkpointer import Persistence
from neuron_agent.security.workspaces import ENTER_WORKSPACE

logger = structlog.get_logger(__name__)

KEPT_DAYS = 30
_TABLES = (
    "SELECT to_regclass('neuron_workspace_members') IS NOT NULL AS members,"
    " to_regclass('store') IS NOT NULL AS memories,"
    # Older tables, whose migrations wait while knowledge is off, hold no company's base
    # (an unreleased build's do, and wait until knowledge is on again).
    " EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('knowledge.bases')"
    " AND attname = 'workspace_access' AND NOT attisdropped) AS bases"
)
_DUE = (
    "SELECT workspace_id, member_key FROM neuron_workspace_members"
    " WHERE removed_at < now() - make_interval(days => %s) ORDER BY removed_at"
)
# Someone may have come back since the list was read.
_STILL_DUE = _DUE.replace("ORDER BY removed_at", "AND member_key = %s FOR UPDATE")
_CHATS = (
    "SELECT DISTINCT thread_id FROM checkpoints"
    " WHERE checkpoint_ns = '' AND metadata->>'owner' = %s"
)
# An invitation they sent points at the row, and its key is how someone coming back is known.
_FORGET_NAME = (
    "UPDATE neuron_workspace_members SET display_name = 'former member', updated_at = now()"
    " WHERE member_key = %s AND display_name <> 'former member'"
)
# The worker's reconcile job queues the purge of every tombstoned base that has none.
_BASES = (
    "UPDATE knowledge.bases b SET deleted_at = now()"
    " WHERE b.workspace_id = %s AND b.owner_key = %s AND b.deleted_at IS NULL"
    " AND b.workspace_access IS NULL AND NOT EXISTS"
    " (SELECT 1 FROM knowledge.grants g WHERE g.kb_id = b.kb_id AND g.subject_type = 'role')"
    " RETURNING b.kb_id"
)
_DOCUMENTS = (
    "UPDATE knowledge.documents SET deleted_at = now(), status = 'deleting', updated_at = now()"
    " WHERE kb_id = ANY(%s) AND deleted_at IS NULL"
)


async def delete_removed_members_data(persistence: Persistence) -> None:
    """One person's failure does not stop the others; it is raised at the end."""
    pool = persistence.pool
    if pool is None:
        return
    async with pool.connection() as conn:
        tables = await (await conn.execute(_TABLES)).fetchone()
        if tables is None or not tables["members"]:
            return
        due = await (await conn.execute(_DUE, (KEPT_DAYS,))).fetchall()
    failed = 0
    for row in due:
        key = row["member_key"]
        bind_workspace(row["workspace_id"])
        try:
            async with pool.connection() as conn, conn.transaction():
                deleted = await _delete(conn, row["workspace_id"], key, tables)
        except Exception as exc:  # noqa: BLE001 - its text can carry data, so only its type is logged
            logger.warning("removed_member_cleanup_failed", error_type=type(exc).__name__)
            failed += 1
            continue
        for resource, count in deleted.items():
            if count:
                audit(
                    "removed_member_data_deleted",
                    outcome="allowed",
                    action="workspaces:prune",
                    resource_type=resource,
                    resource_id=key[:12],
                    count=count,
                )
    bind_workspace(None)
    if failed:
        raise PersistenceError("a removed member's data was not deleted")


async def _delete(
    conn: psycopg.AsyncConnection[Any], workspace_id: uuid.UUID, key: str, tables: dict[str, bool]
) -> dict[str, int]:
    """Delete one person's private data; how much of each kind."""
    if await (await conn.execute(_STILL_DUE, (KEPT_DAYS, key))).fetchone() is None:
        return {}
    deleted = await delete_private_data(conn, key, tables["memories"])
    if tables["bases"]:
        await conn.execute(ENTER_WORKSPACE, (str(workspace_id),))
        bases = await (await conn.execute(_BASES, (workspace_id, key))).fetchall()
        await conn.execute(_DOCUMENTS, ([row["kb_id"] for row in bases],))
        deleted["knowledge_base"] = len(bases)
    await conn.execute(_FORGET_NAME, (key,))
    return deleted


async def delete_private_data(
    conn: psycopg.AsyncConnection[Any], key: str, memories: bool
) -> dict[str, int]:
    """Delete one member's chats, titles, ratings, instructions and memories.

    Returns how many chats, instructions and memories.
    """
    # No run can be using their chats: their access ended 30 days ago.
    chats = await (await conn.execute(_CHATS, (key,))).fetchall()
    saver = AsyncPostgresSaver(conn)
    for chat in chats:
        await saver.adelete_thread(chat["thread_id"])
    await conn.execute("DELETE FROM neuron_thread_meta WHERE owner_key = %s", (key,))
    await conn.execute("DELETE FROM neuron_feedback WHERE owner_key = %s", (key,))
    cursor = await conn.execute("DELETE FROM neuron_user_instructions WHERE owner_key = %s", (key,))
    deleted = {"thread": len(chats), "instructions": cursor.rowcount}
    if memories:
        # LangGraph's row for the `("memories", key)` namespace of `memory/store.py`.
        cursor = await conn.execute("DELETE FROM store WHERE prefix = %s", (f"memories.{key}",))
        deleted["memory"] = cursor.rowcount
    return deleted
