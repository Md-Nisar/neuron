"""A user's standing instructions on Postgres, as the app role (ADR 0024)."""

from __future__ import annotations

import psycopg
import pytest
from test_postgres_roles import RoleDatabase, _settings, _setup, role_db, roles  # noqa: F401

from neuron_agent.persistence.checkpointer import build_persistence
from neuron_agent.persistence.instructions import USER_INSTRUCTIONS_MAX_CHARS

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]


async def test_a_text_survives_a_restart_and_owners_stay_apart(role_db: RoleDatabase) -> None:  # noqa: F811
    await _setup(role_db)
    longest = "é" * USER_INSTRUCTIONS_MAX_CHARS
    first = build_persistence(_settings(role_db))
    await first.open()
    try:
        await first.instructions.save("alice", "old", enabled=True)
        saved = await first.instructions.save("alice", longest, enabled=False)
        await first.instructions.save("bob", "Be brief.", enabled=True)
        with pytest.raises(psycopg.errors.CheckViolation):
            await first.instructions.save("alice", longest + "x", enabled=True)
    finally:
        await first.close()

    second = build_persistence(_settings(role_db))
    await second.open()
    try:
        assert await second.instructions.get("alice") == saved
        assert (saved.text, saved.enabled) == (longest, False)
        assert await second.instructions.forget_owner("alice") is True
        assert await second.instructions.forget_owner("alice") is False
        assert await second.instructions.get("alice") is None
        assert await second.instructions.get("bob") is not None
    finally:
        await second.close()
