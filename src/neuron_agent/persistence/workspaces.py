# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Who belongs to which company, and what each may do there (ADR 0023; migration 40).

`membership` runs on every request that names a company and nothing is cached, so removing a
member or suspending a company counts from the next request. A database failure is a
`PersistenceError`: the request is refused, never treated as personal.
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any

import psycopg
import structlog
from psycopg_pool import AsyncConnectionPool

from neuron_agent.errors.base import (
    AppError,
    PersistenceError,
    WorkspaceAlreadyMemberError,
    WorkspaceInvitationNotFoundError,
    WorkspaceLastOwnerError,
    WorkspaceMemberNotFoundError,
    WorkspaceNameMismatchError,
    WorkspaceRoleError,
    WorkspaceTooManyInvitationsError,
)
from neuron_agent.observability.audit import audit
from neuron_agent.observability.logging import bind_workspace
from neuron_agent.persistence.workspace_status import DELETION_WAIT_DAYS
from neuron_agent.schemas.workspaces import (
    InvitedRole,
    Workspace,
    WorkspaceInvitation,
    WorkspaceInvitationCreated,
    WorkspaceJoined,
    WorkspaceMember,
)
from neuron_agent.security.workspaces import WorkspaceMembership, WorkspaceRole

logger = structlog.get_logger(__name__)

_TIMEOUT_SECONDS = 5.0
_MEMBERSHIP = (
    "SELECT m.role, m.member_key FROM neuron_workspace_members m"
    " JOIN neuron_workspaces w USING (workspace_id)"
    " WHERE m.workspace_id = %s AND m.owner_key = %s"
    " AND m.removed_at IS NULL AND w.status = 'active'"
)
_MINE = (
    "SELECT w.workspace_id, w.name, m.role FROM neuron_workspace_members m"
    " JOIN neuron_workspaces w USING (workspace_id)"
    " WHERE m.owner_key = %s AND m.removed_at IS NULL AND w.status = 'active'"
    " ORDER BY lower(w.name), w.workspace_id"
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
# Also every owner, one of whom takes over what the member shared, longest-serving first.
_LEAVING = (
    "SELECT m.member_id, m.member_key, m.role, m.joined_at FROM neuron_workspace_members m"
    " JOIN neuron_workspaces w USING (workspace_id)"
    " WHERE m.workspace_id = %s AND w.status = 'active' AND m.removed_at IS NULL"
    " AND (m.member_key = %s OR m.member_id = %s OR m.role = 'owner')"
    " ORDER BY m.member_key FOR UPDATE OF m"
)
# The time of the change, not of the transaction's start, which can wait for a row: a link made
# during that wait must count as made before.
_REMOVE = (
    "UPDATE neuron_workspace_members SET removed_at = clock_timestamp(), updated_at = now()"
    " WHERE workspace_id = %s AND member_id = %s"
)
_SET_ROLE = (
    "UPDATE neuron_workspace_members SET role = %s, updated_at = now()"
    " WHERE workspace_id = %s AND member_id = %s"
)
# The caller's row, held: a removal or demotion waits, and then revokes what this adds.
_SENDER = (
    "SELECT m.role FROM neuron_workspace_members m JOIN neuron_workspaces w USING (workspace_id)"
    " WHERE m.member_key = %s AND m.removed_at IS NULL AND w.status = 'active' FOR SHARE OF m"
)
_INVITE = (
    "INSERT INTO neuron_workspace_invitations"
    " (invitation_id, workspace_id, token_hash, role, sent_by) VALUES (%s, %s, %s, %s, %s)"
    " RETURNING expires_at"
)
_INVITATIONS = (
    "SELECT i.invitation_id, i.role, m.display_name AS invited_by, i.created_at, i.expires_at"
    " FROM neuron_workspace_invitations i JOIN neuron_workspace_members m"
    " ON m.member_key = i.sent_by WHERE i.workspace_id = %s"
    " AND i.used_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now()"
    " ORDER BY i.created_at, i.invitation_id"
)
_REVOKE = (
    "UPDATE neuron_workspace_invitations SET revoked_at = now()"
    " WHERE workspace_id = %s AND invitation_id = %s"
    " AND used_at IS NULL AND revoked_at IS NULL AND expires_at > now() RETURNING 1"
)
_INVITED = (
    "SELECT i.invitation_id, i.workspace_id, i.role, i.sent_by, i.created_at, w.name"
    " FROM neuron_workspace_invitations i JOIN neuron_workspaces w USING (workspace_id)"
    " WHERE i.token_hash = %s"
)
_USE = (
    "UPDATE neuron_workspace_invitations SET used_at = now() WHERE invitation_id = %s"
    " AND used_at IS NULL AND revoked_at IS NULL AND expires_at > now() RETURNING 1"
)
_JOINED = (
    "SELECT removed_at FROM neuron_workspace_members WHERE workspace_id = %s AND owner_key = %s"
)
# Someone who left before the link was made comes back to their row, whose key finds what they
# kept; an active member's row is never touched.
_JOIN = (
    "INSERT INTO neuron_workspace_members AS m"
    " (workspace_id, owner_key, member_key, role, display_name) VALUES (%s, %s, %s, %s, %s)"
    " ON CONFLICT (workspace_id, owner_key) DO UPDATE SET role = excluded.role,"
    " display_name = excluded.display_name, joined_at = now(), updated_at = now(),"
    " removed_at = NULL WHERE m.removed_at < %s RETURNING 1"
)
# An invitation is only as good as its sender (ADR 0023 decision 9).
_REVOKE_SENT = (
    "UPDATE neuron_workspace_invitations SET revoked_at = now()"
    " WHERE sent_by = %s AND used_at IS NULL AND revoked_at IS NULL"
)
# So that a script cannot fill the list, or the table by revoking each link it makes: rows of ended
# links stay. A link lasts 24 hours, so an open one always counts for both.
_MAX_OPEN_INVITATIONS = 100
_MAX_INVITATIONS_A_DAY = 500
_LINKS = (
    "SELECT count(*) AS day, count(*) FILTER (WHERE used_at IS NULL AND revoked_at IS NULL"
    " AND expires_at > now()) AS open FROM neuron_workspace_invitations"
    " WHERE workspace_id = %s AND created_at > now() - interval '24 hours'"
)
# One company's links are made one at a time, until the commit, so none can pass a limit together.
_INVITING = "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))"
# After the caller's row, the order in which the last-owner trigger takes them too.
_NAMED = (
    "SELECT name FROM neuron_workspaces WHERE workspace_id = %s AND status = 'active'"
    " FOR NO KEY UPDATE"
)
_DELETE = (
    "UPDATE neuron_workspaces SET status = 'deleting', deletion_requested_at = now(),"
    " updated_at = now() WHERE workspace_id = %s"
    " RETURNING deletion_requested_at + make_interval(days => %s) AS deletes_after"
)
_TYPING = (
    "INSERT INTO neuron_workspace_source_passwords (entry_id, workspace_id, member_key)"
    " VALUES (%s, %s, %s)"
)
_TYPED = "UPDATE neuron_workspace_source_passwords SET source_id = %s WHERE entry_id = %s"
# Someone who typed it stopped managing sources after it was last typed.
_TO_CHANGE = (
    "SELECT p.source_id FROM neuron_workspace_source_passwords p"
    " JOIN neuron_workspace_members m USING (member_key)"
    " WHERE p.workspace_id = %s AND p.source_id IS NOT NULL GROUP BY p.source_id"
    " HAVING max(coalesce(m.removed_at, m.updated_at))"
    " FILTER (WHERE m.removed_at IS NOT NULL OR m.role = 'member') > max(p.typed_at)"
)
_OWN = (
    "INSERT INTO neuron_personal_sources (entry_id, owner_key, open_until)"
    " VALUES (%s, %s, clock_timestamp() + %s)"
)
_OWN_KEPT = (
    "UPDATE neuron_personal_sources SET source_id = %s, open_until = clock_timestamp()"
    " WHERE entry_id = %s"
)
_OWN_REFUSED = "DELETE FROM neuron_personal_sources WHERE entry_id = %s"
_OWN_DELETED = "DELETE FROM neuron_personal_sources WHERE owner_key = %s AND source_id = %s"
_HAS_OWN = "SELECT clock_timestamp() AS now FROM neuron_personal_sources WHERE owner_key = %s"
_NONE_LEFT = "DELETE FROM neuron_personal_sources WHERE owner_key = %s AND open_until < %s"
# Passes a leaver's shared knowledge bases to an heir, by member key, and returns their IDs.
HandOver = Callable[[psycopg.AsyncConnection[Any], uuid.UUID, str, str], Awaitable[list[uuid.UUID]]]
_RANK: dict[WorkspaceRole, int] = {"member": 0, "admin": 1, "owner": 2}


class PostgresWorkspaces:
    def __init__(self, pool: Callable[[], AsyncConnectionPool[Any] | None], issuer_id: str) -> None:
        self._pool = pool
        self._issuer_id = issuer_id  # the identity provider's name in audit events

    async def membership(
        self, workspace_id: uuid.UUID, owner_key: str
    ) -> WorkspaceMembership | None:
        """The person's place in an active company, or None: unknown, suspended or not theirs."""
        async with self._connection() as conn:
            row = await (await conn.execute(_MEMBERSHIP, (workspace_id, owner_key))).fetchone()
        if row is None:
            return None
        return WorkspaceMembership(workspace_id, row["role"], row["member_key"])

    async def mine(self, owner_key: str) -> list[Workspace]:
        """The active companies a person is in."""
        async with self._connection() as conn:
            cursor = await conn.execute(_MINE, (owner_key,))
            return [Workspace(**row) for row in await cursor.fetchall()]

    def require_admin(self, place: WorkspaceMembership, action: str) -> None:
        if _RANK[place.role] < _RANK["admin"]:
            raise self._denied(place, action)

    def require_owner(self, place: WorkspaceMembership, action: str) -> None:
        if place.role != "owner":
            raise self._denied(place, action)

    async def members(self, place: WorkspaceMembership) -> list[WorkspaceMember]:
        """The company's active members, for its owners and admins."""
        self.require_admin(place, "workspaces:list_members")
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
                raise self._denied(place, action)
            if target is None:
                raise WorkspaceMemberNotFoundError("no such member")
            if _RANK[mine["role"]] < max(_RANK[target["role"]], _RANK[role]):
                raise self._denied(place, action, target["member_key"])
            if target["role"] == role:
                return
            await conn.execute(_SET_ROLE, (role, place.workspace_id, member_id))
            if _RANK[role] < _RANK[target["role"]]:
                await conn.execute(_REVOKE_SENT, (target["member_key"],))
        audit(
            "workspace_member_role_changed",
            outcome="allowed",
            actor=place.member_key[:12],
            issuer_id=self._issuer_id,
            action=action,
            resource_type="workspace_member",
            resource_id=target["member_key"][:12],
            role=role,
        )

    async def remove(
        self, place: WorkspaceMembership, member_id: uuid.UUID | None, hand_over: HandOver
    ) -> None:
        """End a membership: the caller's own with None, else someone's whose role is not above
        the caller's. Their row stays: it holds the only key to their private data (ADR 0023)."""
        action = "workspaces:remove_member" if member_id else "workspaces:leave"
        async with self._connection() as conn, conn.transaction():
            cursor = await conn.execute(_LEAVING, (place.workspace_id, place.member_key, member_id))
            rows = await cursor.fetchall()
            mine = next((row for row in rows if row["member_key"] == place.member_key), None)
            if mine is None:
                raise self._denied(place, action)
            if member_id is None:
                target = mine
            else:
                if _RANK[mine["role"]] < _RANK["admin"]:
                    raise self._denied(place, action)
                found = next((row for row in rows if row["member_id"] == member_id), None)
                if found is None:
                    raise WorkspaceMemberNotFoundError("no such member")
                target = found
            if _RANK[mine["role"]] < _RANK[target["role"]]:
                raise self._denied(place, action, target["member_key"])
            owners = [row for row in rows if row["role"] == "owner" and row is not target]
            if not owners:
                raise WorkspaceLastOwnerError("a company must keep an owner")
            heir = mine if mine in owners else min(owners, key=lambda row: row["joined_at"])
            await conn.execute(_REMOVE, (place.workspace_id, target["member_id"]))
            await conn.execute(_REVOKE_SENT, (target["member_key"],))
            bases = await hand_over(
                conn, place.workspace_id, target["member_key"], heir["member_key"]
            )
        audit(
            "workspace_member_removed",
            outcome="allowed",
            actor=place.member_key[:12],
            issuer_id=self._issuer_id,
            action=action,
            resource_type="workspace_member",
            resource_id=target["member_key"][:12],
            count=len(bases),  # shared bases passed to an owner, one event each below
        )
        for kb_id in bases:
            audit(
                "knowledge_base_handed_over",
                outcome="allowed",
                actor=place.member_key[:12],
                issuer_id=self._issuer_id,
                action=action,
                resource_type="knowledge_base",
                resource_id=str(kb_id),
                reason=f"new_owner:{heir['member_key'][:12]}",
            )

    async def request_deletion(self, place: WorkspaceMembership, name: str) -> datetime:
        """Close the company to everyone and start the wait before its data is deleted. Only an
        operator can undo it (`workspace resume`), so an owner types its name first."""
        action = "workspaces:delete"
        async with self._connection() as conn, conn.transaction():
            sender = await (await conn.execute(_SENDER, (place.member_key,))).fetchone()
            if sender is None or sender["role"] != "owner":
                raise self._denied(place, action)
            company = await (await conn.execute(_NAMED, (place.workspace_id,))).fetchone()
            if company is None:
                raise self._denied(place, action)
            # A browser shows several spaces as one, and older names were stored as typed.
            if name.split() != company["name"].split():
                raise WorkspaceNameMismatchError("the typed name is not the company's")
            cursor = await conn.execute(_DELETE, (place.workspace_id, DELETION_WAIT_DAYS))
            row = await cursor.fetchone()
            assert row is not None  # nosec B101 - the row is locked above
        audit(
            "workspace_deletion_requested",
            outcome="allowed",
            actor=place.member_key[:12],
            issuer_id=self._issuer_id,
            action=action,
            resource_type="workspace",
            resource_id=str(place.workspace_id),
        )
        deletes_after: datetime = row["deletes_after"]
        return deletes_after

    async def typing_password(self, place: WorkspaceMembership) -> uuid.UUID:
        """Before a password for the company's data source is sent on: from now on the company's
        deletion waits for the Data Gateway (ADR 0024 decision 11)."""
        entry = uuid.uuid4()
        async with self._connection() as conn:
            await conn.execute(_TYPING, (entry, place.workspace_id, place.member_key))
        return entry

    async def typed_password(self, entry: uuid.UUID, source_id: str) -> None:
        """The source that password is for, once it was accepted."""
        async with self._connection() as conn:
            await conn.execute(_TYPED, (source_id, entry))

    async def passwords_to_change(self, place: WorkspaceMembership) -> frozenset[str]:
        """The company's sources whose password someone knows who no longer manages them."""
        async with self._connection() as conn:
            rows = await (await conn.execute(_TO_CHANGE, (place.workspace_id,))).fetchall()
        return frozenset(row["source_id"] for row in rows)

    async def connecting_own(self, owner_key: str, at_most: timedelta) -> uuid.UUID:
        """Before a person's own data source is sent to the gateway, which answers or gives up
        within `at_most`: from now on it may hold one."""
        entry = uuid.uuid4()
        async with self._connection() as conn:
            await conn.execute(_OWN, (entry, owner_key, at_most))
        return entry

    async def connected_own(self, entry: uuid.UUID, source_id: str | None) -> None:
        """The source that was made, or None when the gateway refused and holds nothing."""
        async with self._connection() as conn:
            if source_id is None:
                await conn.execute(_OWN_REFUSED, (entry,))
            else:
                await conn.execute(_OWN_KEPT, (source_id, entry))

    async def deleted_own(self, owner_key: str, source_id: str) -> None:
        async with self._connection() as conn:
            await conn.execute(_OWN_DELETED, (owner_key, source_id))

    async def has_own(self, owner_key: str) -> datetime | None:
        """The time now, if the gateway may hold a data source of this person's."""
        if self._pool() is None:
            return None  # and then none can be connected
        async with self._connection() as conn:
            row = await (await conn.execute(_HAS_OWN, (owner_key,))).fetchone()
        return row["now"] if row else None

    async def deleted_all_own(self, owner_key: str, since: datetime) -> bool:
        """After the gateway deleted all it held at `since`: whether none can be left. One that was
        still being connected then may have been stored afterwards."""
        async with self._connection() as conn:
            await conn.execute(_NONE_LEFT, (owner_key, since))
            row = await (await conn.execute(_HAS_OWN, (owner_key,))).fetchone()
        return row is None

    async def invite(
        self, place: WorkspaceMembership, role: InvitedRole
    ) -> WorkspaceInvitationCreated:
        """Make a link's token, valid once and for 24 hours. It is returned here and never again:
        only its hash is stored."""
        action = "workspaces:invite"
        invitation_id, token = uuid.uuid4(), secrets.token_urlsafe(32)
        async with self._connection() as conn, conn.transaction():
            await self._manage(conn, place, action)
            await conn.execute(_INVITING, (f"neuron.invitations:{place.workspace_id}",))
            [links] = await (await conn.execute(_LINKS, (place.workspace_id,))).fetchall()
            if links["open"] >= _MAX_OPEN_INVITATIONS or links["day"] >= _MAX_INVITATIONS_A_DAY:
                raise WorkspaceTooManyInvitationsError("too many open invitations")
            cursor = await conn.execute(
                _INVITE,
                (invitation_id, place.workspace_id, _hash(token), role, place.member_key),
            )
            [row] = await cursor.fetchall()
        self._audit_invitation("created", place, action, invitation_id, role=role)
        return WorkspaceInvitationCreated(
            invitation_id=invitation_id, token=token, role=role, expires_at=row["expires_at"]
        )

    async def invitations(self, place: WorkspaceMembership) -> list[WorkspaceInvitation]:
        """The company's links that can still be used, for its owners and admins."""
        self.require_admin(place, "workspaces:list_invitations")
        async with self._connection() as conn:
            cursor = await conn.execute(_INVITATIONS, (place.workspace_id,))
            return [WorkspaceInvitation(**row) for row in await cursor.fetchall()]

    async def revoke_invitation(self, place: WorkspaceMembership, invitation_id: uuid.UUID) -> None:
        action = "workspaces:revoke_invitation"
        async with self._connection() as conn, conn.transaction():
            await self._manage(conn, place, action)
            cursor = await conn.execute(_REVOKE, (place.workspace_id, invitation_id))
            if await cursor.fetchone() is None:
                raise WorkspaceInvitationNotFoundError("no such open invitation")
        self._audit_invitation("revoked", place, action, invitation_id)

    async def join(
        self, token: str, owner_key: str, key_in: Callable[[uuid.UUID], str], display_name: str
    ) -> WorkspaceJoined:
        """Use a link, once. `key_in` gives the person's member key in the company it names."""
        async with self._connection() as conn, conn.transaction():
            link = await (await conn.execute(_INVITED, (_hash(token),))).fetchone()
            # The link's company, whatever the header named, also for a refusal.
            bind_workspace(link["workspace_id"] if link else None)
            joined = None
            if link is not None:
                # Read first: `_JOIN` would lock an active member's row, which can deadlock.
                cursor = await conn.execute(_JOINED, (link["workspace_id"], owner_key))
                joined = await cursor.fetchone()
            removed_at = joined["removed_at"] if joined else None
            if (
                link is None
                # Whoever was removed needs a new link: one from before is not leave to return.
                or (removed_at is not None and removed_at >= link["created_at"])
                or not await self._use(conn, link["invitation_id"], link["sent_by"])
            ):
                audit(
                    "workspace_invitation_refused",
                    outcome="denied",
                    actor=owner_key[:12],
                    issuer_id=self._issuer_id,
                    action="workspaces:join",
                    resource_type="workspace_invitation",
                    resource_id=str(link["invitation_id"]) if link else None,
                    reason="workspace_invitation_not_found",
                )
                raise WorkspaceInvitationNotFoundError("no usable invitation")
            workspace_id, role = link["workspace_id"], link["role"]
            member = key_in(workspace_id)
            added = None
            if joined is None or removed_at is not None:
                values = (workspace_id, owner_key, member, role, display_name, link["created_at"])
                added = await (await conn.execute(_JOIN, values)).fetchone()
            if added is None:
                raise WorkspaceAlreadyMemberError("already a member")  # the link stays unused
        self._audit_invitation(
            "used",
            WorkspaceMembership(workspace_id, role, member),
            "workspaces:join",
            link["invitation_id"],
            role=role,
        )
        return WorkspaceJoined(workspace_id=workspace_id, name=link["name"], role=role)

    @staticmethod
    async def _use(
        conn: psycopg.AsyncConnection[Any], invitation_id: uuid.UUID, sent_by: str
    ) -> bool:
        """Whether the link was still good, and its sender still an owner or admin."""
        sender = await (await conn.execute(_SENDER, (sent_by,))).fetchone()
        if sender is None or _RANK[sender["role"]] < _RANK["admin"]:
            return False
        return await (await conn.execute(_USE, (invitation_id,))).fetchone() is not None

    async def _manage(
        self, conn: psycopg.AsyncConnection[Any], place: WorkspaceMembership, action: str
    ) -> None:
        """Refuse a caller who is no longer an owner or admin, and hold their role."""
        row = await (await conn.execute(_SENDER, (place.member_key,))).fetchone()
        if row is None or _RANK[row["role"]] < _RANK["admin"]:
            raise self._denied(place, action)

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

    def _audit_invitation(
        self,
        what: str,
        place: WorkspaceMembership,
        action: str,
        invitation_id: uuid.UUID,
        role: str | None = None,
    ) -> None:
        audit(
            f"workspace_invitation_{what}",
            outcome="allowed",
            actor=place.member_key[:12],
            issuer_id=self._issuer_id,
            action=action,
            resource_type="workspace_invitation",
            resource_id=str(invitation_id),
            role=role,
        )

    def _denied(
        self, place: WorkspaceMembership, action: str, target: str | None = None
    ) -> AppError:
        audit(
            "authorization_denied",
            outcome="denied",
            actor=place.member_key[:12],
            issuer_id=self._issuer_id,
            action=action,
            resource_type="workspace_member" if target else "workspace",
            resource_id=target[:12] if target else str(place.workspace_id),
            reason="workspace_role_insufficient",
        )
        return WorkspaceRoleError("the caller's role does not allow this")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
