"""The store of a user's standing instructions (ADR 0024)."""

from __future__ import annotations

import pytest

from neuron_agent.persistence.instructions import (
    USER_INSTRUCTIONS_MAX_CHARS,
    InMemoryUserInstructions,
)
from neuron_agent.persistence.migrations import MIGRATIONS

pytestmark = pytest.mark.anyio


async def test_each_owner_has_one_text_which_a_save_replaces() -> None:
    store = InMemoryUserInstructions()
    await store.save("alice", "Answer in French.", enabled=True)
    await store.save("bob", "Be brief.", enabled=True)

    saved = await store.save("alice", "Answer in Spanish.", enabled=False)

    assert (saved.text, saved.enabled) == ("Answer in Spanish.", False)
    assert await store.get("alice") == saved
    assert "Spanish" not in repr(saved)
    assert await store.forget_owner("alice") is True
    assert await store.forget_owner("alice") is False  # nothing left is not an error
    assert await store.get("alice") is None
    assert (await store.get("bob")).text == "Be brief."  # type: ignore[union-attr]


def test_the_table_and_the_service_share_one_limit() -> None:
    [migration] = [m for m in MIGRATIONS if m.name == "user_instructions"]
    assert f"BETWEEN 1 AND {USER_INSTRUCTIONS_MAX_CHARS})" in str(migration.sql)
