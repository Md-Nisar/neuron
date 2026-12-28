"""What a removed member kept private goes after 30 days (WS-03.02, ADR 0023 decision 9)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import psycopg
import pytest
import structlog.testing
from pg_harness import until_blocked
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from test_postgres_knowledge_api import api  # noqa: F401
from test_postgres_knowledge_search_api import _seed
from test_postgres_knowledge_tables import _superuser
from test_postgres_roles import RoleDatabase, _rows, _settings, _setup, role_db, roles  # noqa: F401
from test_postgres_workspace_knowledge import _key, _staff, client  # noqa: F401
from tests.conftest import ACME, GLOBEX, JwtApi

from neuron_agent.api import main as api_main
from neuron_agent.errors.base import PersistenceError
from neuron_agent.knowledge.reconcile import reconcile
from neuron_agent.persistence import cli
from neuron_agent.schemas.knowledge import KnowledgeGrant

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]


async def _left(db: RoleDatabase, who: str, days: int) -> None:  # noqa: F811
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "UPDATE neuron_workspace_members SET removed_at = now() - make_interval(days => %s)"
            " WHERE member_key = %s",
            (days, _key(who, ACME)),
        )


async def _keep(db: RoleDatabase, key: str) -> uuid.UUID:  # noqa: F811
    """A chat with a title, a rating, instructions, a memory and an unshared base, for `key`."""
    thread = str(uuid.uuid4())
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, checkpoint,"
            " metadata) VALUES (%s, '', '1', jsonb_build_object('ts', now()::text), %s)",
            (thread, Jsonb({"owner": key})),
        )
        await conn.execute(
            "INSERT INTO neuron_thread_meta (owner_key, thread_id, title) VALUES (%s, %s, 't')",
            (key, thread),
        )
        await conn.execute(
            "INSERT INTO neuron_feedback (owner_key, thread_id, run_id, score)"
            " VALUES (%s, %s, %s, 1)",
            (key, thread, thread),
        )
        await conn.execute(
            "INSERT INTO neuron_user_instructions (owner_key, text, enabled)"
            " VALUES (%s, 'Answer in French.', true)",
            (key,),
        )
        await conn.execute(
            "INSERT INTO store (prefix, key, value) VALUES (%s, 'm', '{}')", (f"memories.{key}",)
        )
    return (await api_main.knowledge.create(key, "diary", "self_hosted")).kb_id


async def _kept(db: RoleDatabase) -> dict[str, set[str]]:  # noqa: F811
    """The keys that still have something, by where it is stored."""
    queries = {
        "chats": "SELECT metadata->>'owner' FROM checkpoints",
        "titles": "SELECT owner_key FROM neuron_thread_meta",
        "ratings": "SELECT owner_key FROM neuron_feedback",
        "instructions": "SELECT owner_key FROM neuron_user_instructions",
        "memories": "SELECT split_part(prefix, '.', 2) FROM store",
        "bases": "SELECT owner_key FROM knowledge.bases WHERE deleted_at IS NULL",
    }
    return {
        name: {row[0] for row in await _rows(db.migrator_dsn, query)}
        for name, query in queries.items()
    }


@pytest.fixture
async def left(
    client: tuple[JwtApi, RoleDatabase],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> RoleDatabase:
    """Acme with its staff, and an operator's job that has memory switched off."""
    _, db = client
    await _staff(db)
    await _setup(db, knowledge=True, memory_store=True)
    settings = _settings(db)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    return db


async def test_what_a_leaver_kept_private_goes_after_30_days(left: RoleDatabase) -> None:
    """Not after 29, and nothing of colleagues, of the same person elsewhere or still shared."""
    bob, *others = keys = [_key("bob", ACME), _key("erin", ACME), _key("dan", ACME)]
    others += [_key("bob", None), _key("alice", GLOBEX)]
    diaries = {key: await _keep(left, key) for key in [*keys, *others[2:]]}
    await _seed(left, str(diaries[bob]), ["dear diary"])
    # A base still shared (its hand-over would have moved it) is never deleted here.
    shared = (await api_main.knowledge.create(bob, "plans", "self_hosted")).kb_id
    await api_main.knowledge.set_grants(bob, shared, [KnowledgeGrant(role="r", access="read")])
    await _left(left, "bob", 31)
    await _left(left, "erin", 29)
    with structlog.testing.capture_logs() as logs:
        structlog.contextvars.clear_contextvars()
        await cli._prune(3650)
    rest = set(others)
    assert await _kept(left) == {
        "chats": rest,
        "titles": rest,
        "ratings": rest,
        "instructions": rest,
        "memories": rest,
        "bases": rest | {bob},
    }
    query = "SELECT member_key FROM neuron_workspace_members WHERE display_name = 'former member'"
    assert await _rows(left.migrator_dsn, query) == [(bob,)]
    query = "SELECT kb_id FROM knowledge.documents WHERE status = 'deleting'"
    assert await _rows(left.migrator_dsn, query) == [(diaries[bob],)]
    query = "SELECT kb_id FROM knowledge.bases WHERE deleted_at IS NOT NULL"
    assert await _rows(left.migrator_dsn, query) == [(diaries[bob],)]
    deleted = [e for e in logs if e["event"] == "removed_member_data_deleted"]
    assert {(e["resource_type"], e["count"], e["resource_id"]) for e in deleted} == {
        (kind, 1, bob[:12]) for kind in ("thread", "instructions", "memory", "knowledge_base")
    }
    assert {e["workspace_id"] for e in deleted} == {str(ACME)}

    # The worker then queues the purge of the base's files and rows.
    async def connect() -> psycopg.AsyncConnection[dict[str, Any]]:
        return await psycopg.AsyncConnection.connect(
            left.migrator_dsn, autocommit=True, row_factory=dict_row
        )

    assert (await reconcile(connect, 0))["purge_requeued"] == 1

    with structlog.testing.capture_logs() as logs:
        await cli._prune(3650)  # nothing is left to do or to record
    assert not [e for e in logs if e["event"] == "removed_member_data_deleted"]


async def test_a_failure_deletes_nothing_of_that_person_and_is_reported(
    left: RoleDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    bob, erin = _key("bob", ACME), _key("erin", ACME)
    for who, days in (("bob", 40), ("erin", 31)):
        await _keep(left, _key(who, ACME))
        await _left(left, who, days)
    await _superuser(
        left,
        "CREATE FUNCTION public.fail() RETURNS trigger LANGUAGE plpgsql AS"
        f" $$BEGIN IF OLD.owner_key = '{bob}' THEN RAISE 'secret'; END IF; RETURN NEW; END$$",
    )
    await _superuser(
        left,
        "CREATE TRIGGER fail BEFORE UPDATE ON knowledge.bases"
        " FOR EACH ROW EXECUTE FUNCTION public.fail()",
    )
    with structlog.testing.capture_logs() as logs, pytest.raises(PersistenceError):
        await cli._prune(3650)
    assert all(keys == {bob} for keys in (await _kept(left)).values())
    assert "secret" not in str(logs)
    assert {e["resource_id"] for e in logs if e["event"] == "removed_member_data_deleted"} == {
        erin[:12]
    }
    await _superuser(left, "DROP TRIGGER fail ON knowledge.bases")
    await cli._prune(3650)  # the next run finishes it
    assert not any((await _kept(left)).values())


async def test_a_failure_of_the_chat_clean_up_does_not_stop_it(
    left: RoleDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _keep(left, _key("bob", ACME))
    await _left(left, "bob", 31)

    async def broken(*args: object, **kwargs: object) -> None:
        raise PersistenceError("one chat could not be deleted")

    monkeypatch.setattr(cli, "prune_threads", broken)
    with pytest.raises(PersistenceError, match="one chat"):
        await cli._prune(3650)
    assert not any((await _kept(left)).values())


async def test_someone_coming_back_during_the_run_keeps_everything(left: RoleDatabase) -> None:
    bob = _key("bob", ACME)
    await _keep(left, bob)
    await _left(left, "bob", 31)
    async with await psycopg.AsyncConnection.connect(left.migrator_dsn) as conn:
        await conn.execute(
            "UPDATE neuron_workspace_members SET removed_at = NULL WHERE member_key = %s", (bob,)
        )
        run = asyncio.create_task(cli._prune(3650))
        # Still due in the list it read, so it waits for their row.
        await until_blocked(left.migrator_dsn, run)
        await conn.commit()
    await run
    assert all(keys == {bob} for keys in (await _kept(left)).values())
