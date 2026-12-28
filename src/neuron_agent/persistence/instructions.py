# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""A user's standing instructions, one text per owner key (ADR 0024).

The text is content the user wrote: it never appears in a log or an audit event. On Postgres it
lives in `neuron_user_instructions` (migration 52); without a database, in process memory.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from psycopg_pool import AsyncConnectionPool

# Also the table's CHECK (migration 52).
USER_INSTRUCTIONS_MAX_CHARS = 1500


@dataclass(frozen=True)
class StoredInstructions:
    text: str = field(repr=False)  # so that no log or trace shows it
    enabled: bool
    updated_at: datetime


class UserInstructions(Protocol):
    async def get(self, owner_key: str) -> StoredInstructions | None: ...

    async def save(self, owner_key: str, text: str, *, enabled: bool) -> StoredInstructions: ...

    async def forget_owner(self, owner_key: str) -> bool:
        """Delete the owner's text; whether there was one."""
        ...


class InMemoryUserInstructions:
    def __init__(self) -> None:
        self._rows: dict[str, StoredInstructions] = {}

    async def get(self, owner_key: str) -> StoredInstructions | None:
        return self._rows.get(owner_key)

    async def save(self, owner_key: str, text: str, *, enabled: bool) -> StoredInstructions:
        stored = self._rows[owner_key] = StoredInstructions(text, enabled, datetime.now(UTC))
        return stored

    async def forget_owner(self, owner_key: str) -> bool:
        return self._rows.pop(owner_key, None) is not None


class PostgresUserInstructions:
    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self._pool = pool

    async def get(self, owner_key: str) -> StoredInstructions | None:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT text, enabled, updated_at FROM neuron_user_instructions "
                "WHERE owner_key = %s",
                (owner_key,),
            )
            row = await cursor.fetchone()
        return None if row is None else StoredInstructions(**row)

    async def save(self, owner_key: str, text: str, *, enabled: bool) -> StoredInstructions:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "INSERT INTO neuron_user_instructions (owner_key, text, enabled) "
                "VALUES (%s, %s, %s) ON CONFLICT (owner_key) DO UPDATE "
                "SET text = EXCLUDED.text, enabled = EXCLUDED.enabled, updated_at = now() "
                "RETURNING text, enabled, updated_at",
                (owner_key, text, enabled),
            )
            row = await cursor.fetchone()
        assert row is not None  # nosec B101 - an upsert always returns its row
        return StoredInstructions(**row)

    async def forget_owner(self, owner_key: str) -> bool:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "DELETE FROM neuron_user_instructions WHERE owner_key = %s", (owner_key,)
            )
            return bool(cursor.rowcount)
