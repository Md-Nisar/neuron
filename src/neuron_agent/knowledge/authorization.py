# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The knowledge bases a caller may read, write and administer (ADR 0014 K5; RAG-03.01, RAG-09.03).

A base's owner holds an `admin` grant, written with the base. Role grants (RAG-09.03) give the
holders of a verified token role `read`, `write` or `admin` access. Callers ask `allowed_kbs` in
the same transaction as the statement it guards, and never trust a KB id they were given until it
is in the answer, so a revoked grant counts from the next request. Nothing is cached.

With company workspaces on (ADR 0023), `enter_workspace` runs first in each of those transactions.
A person's key in a company is their member key there, which no other company or person has, so
the company is read from the key itself: no caller passes it, and none can forget to.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import psycopg

from neuron_agent.errors.base import KnowledgeBaseNotFoundError
from neuron_agent.security.workspaces import ENTER_WORKSPACE

_MEMBER = (
    "SELECT m.workspace_id, m.removed_at IS NULL AND w.status = 'active' AS active"
    " FROM neuron_workspace_members m JOIN neuron_workspaces w USING (workspace_id)"
    " WHERE m.member_key = %s"
)
_HOLD_MEMBER = "SELECT 1 FROM neuron_workspace_members WHERE member_key = %s FOR SHARE"
# Only bases of the workspace the transaction is in, though RLS alone would add the personal ones.
# An owner grant counts only on a base that owner owns; a role grant on any live base there. A
# personal base's role grants stop once a company exists, as companies' role names could clash.
_ALLOWED = (
    "SELECT g.kb_id, g.access, g.subject_type FROM knowledge.grants g"
    " JOIN knowledge.bases b USING (kb_id) WHERE b.deleted_at IS NULL"
    " AND b.workspace_id IS NOT DISTINCT FROM"
    " nullif(current_setting('neuron.workspace_id', true), '')::uuid AND ("
    "(g.subject_type = 'owner' AND g.subject = %(owner)s AND b.owner_key = %(owner)s)"
    " OR (g.subject_type = 'role' AND g.subject = ANY(%(roles)s::text[])"
    " AND (b.workspace_id IS NOT NULL OR NOT EXISTS (SELECT 1 FROM neuron_workspaces))))"
    # Shared with everyone in the company, which its owners and admins also administer.
    " UNION ALL SELECT b.kb_id, CASE WHEN m.role = 'member' THEN b.workspace_access"
    " ELSE 'admin' END, 'workspace' FROM knowledge.bases b"
    " JOIN neuron_workspace_members m USING (workspace_id)"
    " WHERE b.deleted_at IS NULL AND b.workspace_access IS NOT NULL"
    " AND b.workspace_id = nullif(current_setting('neuron.workspace_id', true), '')::uuid"
    " AND m.member_key = %(owner)s AND m.removed_at IS NULL"
)
_WRITE = frozenset({"write", "admin"})


@dataclass(frozen=True)
class AllowedKbs:
    read: frozenset[uuid.UUID]
    write: frozenset[uuid.UUID]
    admin: frozenset[uuid.UUID] = frozenset()
    # The caller's own bases (the owner grant); only these may be deleted, exported or erased.
    owned: frozenset[uuid.UUID] = frozenset()


async def enter_workspace(conn: psycopg.AsyncConnection[Any], owner_key: str) -> None:
    """Put the rest of the transaction in the company `owner_key` is a member key of, if any.

    A removed member, or one of a company that is not active, is refused: a run in progress loses
    the company's bases at its next call.
    """
    row = await (await conn.execute(_MEMBER, (owner_key,))).fetchone()
    if row is None:
        return  # a personal key
    if not row["active"]:
        raise KnowledgeBaseNotFoundError("the caller is no longer in this workspace")
    await conn.execute(ENTER_WORKSPACE, (str(row["workspace_id"]),))


async def hold_membership(conn: psycopg.AsyncConnection[Any], owner_key: str) -> None:
    """Enter the workspace again with the membership held to the end of the transaction, so that a
    removal comes wholly before or after it. Call it before locking a base, as a removal locks
    the member and then their bases."""
    await conn.execute(_HOLD_MEMBER, (owner_key,))
    await enter_workspace(conn, owner_key)


class KnowledgeAuthorization:
    @staticmethod
    async def allowed_kbs(
        conn: psycopg.AsyncConnection[Any],
        owner_key: str | None,
        roles: frozenset[str] = frozenset(),
    ) -> AllowedKbs:
        """The live bases the caller may read, write and administer. None without an owner key:
        roles alone never grant access."""
        if owner_key is None:
            return AllowedKbs(frozenset(), frozenset())
        cursor = await conn.execute(_ALLOWED, {"owner": owner_key, "roles": sorted(roles)})
        rows = [
            (row["kb_id"], row["access"], row["subject_type"]) for row in await cursor.fetchall()
        ]
        return AllowedKbs(
            read=frozenset(kb for kb, _, _ in rows),
            write=frozenset(kb for kb, access, _ in rows if access in _WRITE),
            admin=frozenset(kb for kb, access, _ in rows if access == "admin"),
            owned=frozenset(kb for kb, _, subject in rows if subject == "owner"),
        )
