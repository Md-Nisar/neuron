# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The operator's command that creates a company with its first owner (ADR 0023 decision 9).

It runs as the migration role: the app role cannot write these tables. It holds `setup`'s advisory
lock, so the identity key cannot be rotated meanwhile, and checks that key against the database: a
company made under another key would have an owner who can never enter it. The first company ends
role sharing between personal bases (decision 8), so that needs the operator's confirmation, and
the grants that stop are listed either way.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import psycopg
import structlog

from neuron_agent.observability.audit import audit
from neuron_agent.persistence.migrations import (
    _IDENTITY_META_KEY,
    DEFAULT_LOCK_TIMEOUT_MS,
    LOCK_WAIT_SECONDS,
    _acquire_lock,
    _set_lock_timeout,
    identity_check_value,
)
from neuron_agent.schemas.workspaces import clean_name
from neuron_agent.security.auth import Principal, member_key, principal_owner_key

_FIRST = "SELECT NOT EXISTS (SELECT 1 FROM neuron_workspaces) AS first"
_KNOWLEDGE = "SELECT to_regclass('knowledge.grants') IS NOT NULL AS installed"
# With no company yet, every base is personal.
_ENDING = (
    "SELECT g.kb_id::text AS kb_id, g.subject AS role FROM knowledge.grants g"
    " JOIN knowledge.bases b USING (kb_id) WHERE g.subject_type = 'role'"
    " AND b.deleted_at IS NULL ORDER BY 1, 2"
)


class CreateWorkspaceError(Exception):
    """A refusal whose message holds only fixed text, IDs and role names, safe to print."""


async def create_workspace(
    conn: psycopg.AsyncConnection[dict[str, Any]],
    *,
    name: str,
    issuer: str,
    subject: str,
    display_name: str,
    identity_hash_key: str,
    confirmed: bool = False,
) -> tuple[uuid.UUID, list[str]]:
    """Create an active company whose owner is the person `issuer` signs in as `subject`.

    Returns its ID and the role grants on personal bases that stopped working, one line each.
    """
    name = _clean("company name", name)
    display_name = _clean("owner's name", display_name)
    if not subject or subject != subject.strip():
        raise CreateWorkspaceError("the owner's subject is empty or has spaces around it")
    owner = Principal(issuer, subject, frozenset(), None, datetime.now(UTC))
    workspace_id = uuid.uuid4()
    await _acquire_lock(conn, LOCK_WAIT_SECONDS)
    await _set_lock_timeout(conn, DEFAULT_LOCK_TIMEOUT_MS)
    async with conn.transaction():
        await _check_identity_key(conn, identity_hash_key)
        ending = await _ending_grants(conn) if (await _one(conn, _FIRST))["first"] else []
        if ending and not confirmed:
            raise CreateWorkspaceError(
                "nothing was created. Sharing personal knowledge bases by role stops once the first"
                " company exists. These grants would stop working:\n" + "\n".join(ending) + "\n"
                "Tell the people who use them, then run this again with --confirm"
            )
        owner_member_key = member_key(owner, workspace_id, identity_hash_key)
        await conn.execute(
            "INSERT INTO neuron_workspaces (workspace_id, name) VALUES (%s, %s)",
            (workspace_id, name),
        )
        await conn.execute(
            "INSERT INTO neuron_workspace_members"
            " (workspace_id, owner_key, member_key, role, display_name)"
            " VALUES (%s, %s, %s, 'owner', %s)",
            (
                workspace_id,
                principal_owner_key(owner, identity_hash_key),
                owner_member_key,
                display_name,
            ),
        )
    with structlog.contextvars.bound_contextvars(workspace_id=str(workspace_id)):
        audit(
            "workspace_created",
            outcome="allowed",
            action="workspace:create",
            resource_type="workspace",
            resource_id=str(workspace_id),
            count=len(ending),  # role grants that stopped working
        )
        audit(
            "workspace_member_added",
            outcome="allowed",
            action="workspace:add_member",
            resource_type="workspace_member",
            resource_id=owner_member_key[:12],  # the `actor` of what they do in the company
            reason="first_owner",
        )
    return workspace_id, ending


def _clean(label: str, value: str) -> str:
    try:
        return clean_name(value)
    except ValueError as exc:
        raise CreateWorkspaceError(f"{label}: {exc}") from None


async def _one(conn: psycopg.AsyncConnection[dict[str, Any]], query: str) -> dict[str, Any]:
    row = await (await conn.execute(query)).fetchone()
    assert row is not None  # nosec B101 - a SELECT without FROM returns one row
    return row


async def _check_identity_key(
    conn: psycopg.AsyncConnection[dict[str, Any]], identity_hash_key: str
) -> None:
    cursor = await conn.execute(
        "SELECT value FROM neuron_meta WHERE key = %s", (_IDENTITY_META_KEY,)
    )
    row = await cursor.fetchone()
    if row is None:
        raise CreateWorkspaceError("the database holds no identity key check: run `setup` first")
    if row["value"] != identity_check_value(identity_hash_key):
        raise CreateWorkspaceError("APP_IDENTITY_HASH_KEY is not the key this database uses")


async def _ending_grants(conn: psycopg.AsyncConnection[dict[str, Any]]) -> list[str]:
    if not (await _one(conn, _KNOWLEDGE))["installed"]:
        return []
    # Until the company is committed, so no grant is added that the list does not show.
    await conn.execute("LOCK TABLE knowledge.grants IN SHARE MODE")
    rows = await (await conn.execute(_ENDING)).fetchall()
    return [f"  base {row['kb_id']}  role {row['role']}" for row in rows]
