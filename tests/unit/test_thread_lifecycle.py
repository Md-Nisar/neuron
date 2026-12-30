from __future__ import annotations

import asyncio
import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
import structlog
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from tests.conftest import StreamingFakeModel

from neuron_agent.api import main as api_main
from neuron_agent.api.main import app
from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import (
    ApprovalNotFoundError,
    ExportTooLargeError,
    PersistenceError,
    ThreadBusyError,
    ThreadNotFoundError,
)
from neuron_agent.models import factory
from neuron_agent.persistence import cli
from neuron_agent.persistence.checkpointer import build_persistence
from neuron_agent.persistence.retention import prune_threads
from neuron_agent.schemas.agent import AgentRequest, UserDataErasureResponse
from neuron_agent.schemas.knowledge import KnowledgeErasureResponse
from neuron_agent.security.rate_limiter import InMemoryTokenBucketRateLimiter
from neuron_agent.security.run_guard import RunClaimDenied
from neuron_agent.services import agent_service
from neuron_agent.services.agent_service import AgentService
from neuron_agent.tools.registry import ToolRegistry, ToolSpec, builtin_registry

pytestmark = pytest.mark.anyio


def _service(checkpointer: str = "memory") -> AgentService:
    return AgentService(Settings(env="test", checkpointer=checkpointer))


async def _thread(service: AgentService, *messages: str, user_id: str | None = None) -> str:
    thread_id = (await service.invoke(AgentRequest(message=messages[0], user_id=user_id))).thread_id
    for message in messages[1:]:
        await service.invoke(AgentRequest(message=message, thread_id=thread_id, user_id=user_id))
    return thread_id


async def _checkpoint_count(service: AgentService, thread_id: str) -> int:
    checkpointer = service._persistence.checkpointer
    assert checkpointer is not None
    config = {"configurable": {"thread_id": thread_id}}
    return len([c async for c in checkpointer.alist(config)])


async def test_each_turn_stores_the_history_once() -> None:
    """The run input must not rewrite `messages`: each version is a full copy of the history."""
    service = _service()
    thread_id = await _thread(service, "one", "two", "three")
    checkpointer = service._persistence.checkpointer
    assert isinstance(checkpointer, InMemorySaver)
    stored = [key for key in checkpointer.blobs if key[0] == thread_id and key[2] == "messages"]

    assert len(stored) == 3


# --- history ----------------------------------------------------------------------


@pytest.mark.usefixtures("echo_model")
async def test_history_returns_turns_in_order_with_pagination() -> None:
    service = _service()
    thread_id = await _thread(service, "one", "two", "three", user_id="alice")

    page = await service.get_history(thread_id, "alice", limit=2, offset=1)
    assert page.total == 6
    assert (page.limit, page.offset) == (2, 1)
    assert [(m.role, m.content) for m in page.messages] == [
        ("assistant", "one"),
        ("user", "two"),
    ]
    everything = await service.get_history(thread_id, "alice", limit=100, offset=0)
    assert [m.role for m in everything.messages] == ["user", "assistant"] * 3


@pytest.mark.usefixtures("echo_model")
async def test_a_history_page_builds_only_its_own_turns(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service()
    thread_id = await _thread(service, "one", "two", "three", user_id="alice")
    built: list[Any] = []
    stamp = agent_service._stamped_citations

    def counted(message: Any) -> Any:
        built.append(message)
        return stamp(message)

    monkeypatch.setattr(agent_service, "_stamped_citations", counted)
    page = await service.get_history(thread_id, "alice", limit=2, offset=1)

    assert (page.total, [m.content for m in page.messages]) == (6, ["one", "two"])
    assert len(built) == 2


@pytest.mark.usefixtures("echo_model")
async def test_history_hides_system_and_tool_messages() -> None:
    service = _service()
    thread_id = await _thread(service, "hi")
    tool_call = {"name": "calculator", "args": {"expression": "1+1"}, "id": "c1"}
    await service.graph.aupdate_state(
        {"configurable": {"thread_id": thread_id}},
        {
            "messages": [
                SystemMessage(content="internal prompt"),
                AIMessage(content="", tool_calls=[tool_call]),
                ToolMessage(content="raw tool output", tool_call_id="c1"),
            ]
        },
    )
    page = await service.get_history(thread_id, None, limit=100, offset=0)
    assert [m.content for m in page.messages] == ["hi", "hi", ""]
    record = page.messages[2].tool_calls[0]
    assert (record.name, record.summary, record.status) == (
        "calculator",
        "expression=1+1",
        "completed",
    )
    assert "raw tool output" not in page.model_dump_json()
    assert "internal prompt" not in page.model_dump_json()


def _tool_turn(result: ToolMessage | None, **args: Any) -> list[Any]:
    call = {"name": "remember", "args": args, "id": "c1"}
    return [AIMessage(content="", tool_calls=[call]), *([result] if result else [])]


def test_tool_call_records_cover_every_outcome() -> None:
    project = agent_service._public_thread_messages
    done = ToolMessage(content="ok", tool_call_id="c1", status="success")
    failed = ToolMessage(content="boom", tool_call_id="c1", status="error")
    rejected = ToolMessage(
        content="User rejected the tool call for `remember` with id c1.",
        tool_call_id="c1",
        status="error",
    )
    for result, waiting, expected in [
        (done, False, "completed"),
        (failed, False, "failed"),
        (rejected, False, "rejected"),
        (None, True, "pending"),
        (None, False, "failed"),
    ]:
        turns = project(_tool_turn(result, text="x"), with_tools=True, awaiting_decision=waiting)
        assert [c.status for c in turns[0].tool_calls] == [expected]
    # Text-only projection (list counts, export) is unchanged.
    assert project(_tool_turn(done, text="x")) == []


def test_tool_call_summary_is_bounded_and_single_line() -> None:
    turns = agent_service._public_thread_messages(
        _tool_turn(None, text="a\n\nb " + "z" * 500, other="y" * 500, third="w" * 500),
        with_tools=True,
    )
    summary = turns[0].tool_calls[0].summary
    assert len(summary) <= 200
    assert "\n" not in summary
    assert summary.startswith("text=a b zzz")


@pytest.mark.usefixtures("echo_model")
async def test_history_is_not_readable_by_others() -> None:
    service = _service()
    owned = await _thread(service, "secret", user_id="alice")
    for thread_id, user_id in [(owned, "mallory"), (owned, None), (str(uuid.uuid4()), "alice")]:
        with pytest.raises(ThreadNotFoundError):
            await service.get_history(thread_id, user_id, limit=10, offset=0)


@pytest.mark.usefixtures("echo_model")
async def test_bola_denial_is_audited_once_without_identity_or_network_data() -> None:
    service = _service()
    thread_id = await _thread(service, "private", user_id="victim@example.test")

    with structlog.testing.capture_logs() as logs:
        with pytest.raises(ThreadNotFoundError):
            await service.get_history(thread_id, "attacker@example.test", limit=10, offset=0)

    rendered = json.dumps(logs)
    assert "victim@example.test" not in rendered
    assert "attacker@example.test" not in rendered
    assert not re.search(r"\bsub\b", rendered)
    assert not re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", rendered)
    assert not re.search(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", rendered)
    assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", rendered)
    denials = [entry for entry in logs if entry.get("event") == "authorization_denied"]
    assert len(denials) == 1
    assert denials[0]["reason"] == "thread_not_found"


async def test_history_without_persistence_is_not_found() -> None:
    service, thread_id = _service("none"), str(uuid.uuid4())
    with pytest.raises(ThreadNotFoundError):
        await service.get_history(thread_id, None, limit=10, offset=0)


# --- delete -----------------------------------------------------------------------


@pytest.mark.usefixtures("echo_model")
async def test_delete_removes_every_checkpoint() -> None:
    service = _service()
    thread_id = await _thread(service, "one", "two", user_id="alice")
    assert await _checkpoint_count(service, thread_id) > 0

    await service.delete_thread(thread_id, "alice")

    assert await _checkpoint_count(service, thread_id) == 0
    with pytest.raises(ThreadNotFoundError):
        await service.get_history(thread_id, "alice", limit=10, offset=0)
    with pytest.raises(ThreadNotFoundError):
        await service.invoke(AgentRequest(message="x", thread_id=thread_id, user_id="alice"))


@pytest.mark.usefixtures("echo_model")
async def test_delete_by_non_owner_is_not_found_and_keeps_thread() -> None:
    service = _service()
    thread_id = await _thread(service, "keep", user_id="alice")
    with pytest.raises(ThreadNotFoundError):
        await service.delete_thread(thread_id, "mallory")
    assert (await service.get_history(thread_id, "alice", limit=10, offset=0)).total == 2


@pytest.mark.usefixtures("echo_model")
async def test_delete_is_rejected_while_a_run_is_in_flight() -> None:
    service = _service()
    thread_id = await _thread(service, "hi")
    service._run_guard._active_threads.add(thread_id)
    with pytest.raises(ThreadBusyError):
        await service.delete_thread(thread_id, None)
    assert await _checkpoint_count(service, thread_id) > 0


@pytest.mark.usefixtures("echo_model")
async def test_list_user_threads_is_owner_scoped_and_paginated() -> None:
    service = _service()
    alice_old = await _thread(service, "old", user_id="alice")
    await asyncio.sleep(0.01)
    alice_new = await _thread(service, "new", user_id="alice")
    bob_thread = await _thread(service, "private", user_id="bob")

    page = await service.list_user_threads("alice", limit=1, offset=0)
    next_page = await service.list_user_threads("alice", limit=1, offset=1)

    assert page.total == 2
    assert [item.thread_id for item in page.threads] == [alice_new]
    assert page.threads[0].message_count == 2
    assert [item.thread_id for item in next_page.threads] == [alice_old]
    assert bob_thread not in {item.thread_id for item in [*page.threads, *next_page.threads]}
    checkpointer = service._persistence.checkpointer
    assert checkpointer is not None
    owner = hashlib.sha256(b"alice").hexdigest()
    indexed = [
        item
        async for item in checkpointer.alist(None, filter={"owner": owner})
        if item.config["configurable"].get("checkpoint_ns", "") == ""
    ]
    assert indexed
    assert all(item.metadata["owner"] == owner for item in indexed)


@pytest.mark.usefixtures("echo_model")
async def test_user_export_contains_only_public_messages_and_paginates() -> None:
    service = _service()
    alice_thread = await _thread(service, "alice prompt", user_id="alice")
    await _thread(service, "bob private prompt", user_id="bob")

    first_page = await service.export_user_data(
        "alice", limit=10, offset=0, message_limit=1, message_offset=0
    )
    second_page = await service.export_user_data(
        "alice", limit=10, offset=0, message_limit=1, message_offset=1
    )

    assert first_page.total_threads == 1
    assert first_page.threads[0].thread_id == alice_thread
    assert first_page.threads[0].message_total == 2
    assert first_page.threads[0].messages[0].content == "alice prompt"
    assert first_page.has_more_messages is True
    assert second_page.threads[0].messages[0].content == "alice prompt"
    contents = [message.content for message in second_page.threads[0].messages]
    assert "bob private prompt" not in contents
    assert not any("system" in content or "tool" in content for content in contents)


@pytest.mark.usefixtures("echo_model")
async def test_erase_all_is_owner_scoped_busy_aware_and_idempotent() -> None:
    service = _service()
    alice_busy = await _thread(service, "busy", user_id="alice")
    alice_delete = await _thread(service, "delete", user_id="alice")
    bob_thread = await _thread(service, "keep", user_id="bob")
    service._run_guard._active_threads.add(alice_busy)
    service._run_guard._active_thread_owners[alice_busy] = hashlib.sha256(b"alice").hexdigest()

    first = await service.erase_user_data("alice")
    second = await service.erase_user_data("alice")

    assert first.erased_count == 1
    assert first.skipped_busy_count == 1
    assert first.complete is False  # a skipped thread means the erasure is incomplete
    assert second.erased_count == 0
    assert second.skipped_busy_count == 1
    assert second.complete is False
    assert first.model_dump()["complete"] is False  # it is in the JSON the caller sees
    with pytest.raises(ThreadNotFoundError):
        await service.get_history(alice_delete, "alice", limit=10, offset=0)
    assert (await service.get_history(bob_thread, "bob", limit=10, offset=0)).total == 2


@pytest.mark.usefixtures("echo_model")
async def test_export_page_honors_configured_size_cap() -> None:
    service = _service()
    service._settings.user_data_export_max_bytes = 65_536
    for index in range(4):
        await _thread(service, f"{index}:" + "x" * 10_000, user_id="alice")

    with pytest.raises(ExportTooLargeError):
        await service.export_user_data(
            "alice", limit=10, offset=0, message_limit=100, message_offset=0
        )


def _count_state_loads(service: AgentService) -> list[str]:
    """Record the thread ID of every checkpoint state load (`aget_tuple`)."""
    checkpointer = service._persistence.checkpointer
    assert checkpointer is not None
    loaded: list[str] = []
    original = checkpointer.aget_tuple

    async def counting(config: Any) -> Any:
        loaded.append(config["configurable"]["thread_id"])
        return await original(config)

    checkpointer.aget_tuple = counting  # type: ignore[method-assign]
    return loaded


@pytest.mark.usefixtures("echo_model")
async def test_user_data_endpoints_load_state_only_for_returned_threads() -> None:
    """#76: work tracks the page, not the caller's whole checkpoint history."""
    service = _service()
    threads = [await _thread(service, f"{i}a", f"{i}b", f"{i}c", user_id="alice") for i in range(8)]
    await _thread(service, "bob", user_id="bob")
    loaded = _count_state_loads(service)

    page = await service.list_user_threads("alice", limit=3, offset=2)
    assert page.total == 8
    assert [item.thread_id for item in page.threads] == threads[::-1][2:5]
    assert loaded == [item.thread_id for item in page.threads]
    assert all(item.message_count == 6 for item in page.threads)
    assert all(item.created_at < item.updated_at for item in page.threads)

    loaded.clear()
    past_the_end = await service.list_user_threads("alice", limit=3, offset=8)
    assert (past_the_end.total, past_the_end.threads, loaded) == (8, [], [])

    export = await service.export_user_data(
        "alice", limit=2, offset=0, message_limit=1, message_offset=0
    )
    assert export.total_threads == 8
    assert loaded == [item.thread_id for item in export.threads] == threads[::-1][:2]

    loaded.clear()
    erased = await service.erase_user_data("alice")
    assert erased.erased_count == 8
    assert loaded == []


@pytest.mark.usefixtures("echo_model")
async def test_export_stops_reading_once_the_size_cap_is_exceeded() -> None:
    service = _service()
    service._settings.user_data_export_max_bytes = 65_536
    for index in range(10):
        await _thread(service, f"{index}:" + "x" * 10_000, user_id="alice")
    loaded = _count_state_loads(service)

    with pytest.raises(ExportTooLargeError):
        await service.export_user_data(
            "alice", limit=10, offset=0, message_limit=100, message_offset=0
        )

    # Each thread exports about 20 KB, so the cap is crossed on the fourth.
    assert len(loaded) == 4


@pytest.mark.usefixtures("echo_model")
async def test_state_is_owner_checked_even_if_the_index_returns_a_foreign_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    bob_thread = await _thread(service, "bob secret", user_id="bob")
    bob_index = await service._owned_threads(hashlib.sha256(b"bob").hexdigest(), limit=None)

    async def wrong_index(*args: Any, **kwargs: Any) -> Any:
        return bob_index

    monkeypatch.setattr(agent_service, "owned_threads", wrong_index)
    listed = await service.list_user_threads("alice", limit=10, offset=0)
    exported = await service.export_user_data(
        "alice", limit=10, offset=0, message_limit=10, message_offset=0
    )

    assert bob_thread not in [item.thread_id for item in listed.threads]
    assert exported.threads == []


@pytest.mark.usefixtures("echo_model")
async def test_thread_deleted_after_indexing_is_left_out_of_the_page() -> None:
    service = _service()
    kept = await _thread(service, "kept", user_id="alice")
    deleted = await _thread(service, "deleted", user_id="alice")
    checkpointer = service._persistence.checkpointer
    assert checkpointer is not None
    original = checkpointer.aget_tuple

    async def deleted_meanwhile(config: Any) -> Any:
        if config["configurable"]["thread_id"] == deleted:
            await checkpointer.adelete_thread(deleted)
        return await original(config)

    checkpointer.aget_tuple = deleted_meanwhile  # type: ignore[method-assign]
    page = await service.list_user_threads("alice", limit=10, offset=0)

    assert [item.thread_id for item in page.threads] == [kept]


# --- retention --------------------------------------------------------------------


async def _last_activity(service: AgentService, thread_id: str) -> datetime:
    checkpointer = service._persistence.checkpointer
    assert checkpointer is not None
    latest = await checkpointer.aget_tuple({"configurable": {"thread_id": thread_id}})
    assert latest is not None
    return datetime.fromisoformat(latest.checkpoint["ts"])


@pytest.mark.usefixtures("echo_model")
async def test_prune_deletes_only_stale_threads_and_is_idempotent() -> None:
    service = _service()
    old = await _thread(service, "old")
    await asyncio.sleep(0.01)
    recent = await _thread(service, "recent")
    old_ts, recent_ts = await _last_activity(service, old), await _last_activity(service, recent)
    cutoff = old_ts + (recent_ts - old_ts) / 2

    with structlog.testing.capture_logs() as logs:
        pruned = await prune_threads(service._persistence, older_than=timedelta(0), now=cutoff)
        assert await prune_threads(service._persistence, older_than=timedelta(0), now=cutoff) == 0
    assert pruned == 1
    prune_events = [
        entry
        for entry in logs
        if entry.get("audit") is True and entry.get("event") == "threads_pruned"
    ]
    assert len(prune_events) == 2
    assert [entry["count"] for entry in prune_events] == [1, 0]
    assert await _checkpoint_count(service, old) == 0
    assert await _checkpoint_count(service, recent) > 0


@pytest.mark.usefixtures("echo_model")
async def test_thread_lifecycle_emits_each_audit_event_once() -> None:
    service = _service()
    with structlog.testing.capture_logs() as logs:
        thread_id = await _thread(service, "hello", user_id="alice")
        await service.get_history(thread_id, "alice", limit=10, offset=0)
        await service.delete_thread(thread_id, "alice")

    events = [entry["event"] for entry in logs if entry.get("audit") is True]
    assert events.count("thread_created") == 1
    assert events.count("thread_read") == 1
    assert events.count("thread_deleted") == 1


async def test_prune_skips_active_threads_with_run_guard() -> None:
    service = _service()
    old = await _thread(service, "old")
    cutoff = await _last_activity(service, old) + timedelta(seconds=1)

    # Claim an active lease on the thread
    lease = await service._run_guard.hold_thread(thread_id=old, owner_key="test_user")
    try:
        with structlog.testing.capture_logs() as logs:
            pruned = await prune_threads(
                service._persistence,
                older_than=timedelta(0),
                now=cutoff,
                run_guard=service._run_guard,
            )
        assert pruned == 0
        assert await _checkpoint_count(service, old) > 0
        skipped_events = [
            entry for entry in logs if entry.get("event") == "retention_prune_skipped_busy"
        ]
        assert len(skipped_events) == 1
        assert skipped_events[0]["thread_id"] == old
    finally:
        await lease.release()

    # Now that the lease is released, pruning succeeds
    pruned_after = await prune_threads(
        service._persistence,
        older_than=timedelta(0),
        now=cutoff,
        run_guard=service._run_guard,
    )
    assert pruned_after == 1
    assert await _checkpoint_count(service, old) == 0


async def test_prune_without_persistence_is_a_no_op() -> None:
    persistence = build_persistence(Settings(env="test", checkpointer="none"))
    assert await prune_threads(persistence, older_than=timedelta(days=1)) == 0


def test_prune_cli_rejects_non_positive_retention() -> None:
    with pytest.raises(SystemExit):
        cli.main(["prune", "--older-than-days", "0"])


# --- HTTP -------------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, echo_model: Any) -> TestClient:
    monkeypatch.setattr(api_main, "service", _service())
    return TestClient(app)


def test_get_messages_endpoint(client: TestClient) -> None:
    thread_id = client.post("/v1/agent/invoke", json={"message": "hi", "user_id": "alice"}).json()[
        "thread_id"
    ]
    response = client.get(
        f"/v1/threads/{thread_id}/messages", params={"limit": 1}, headers={"X-User-Id": "alice"}
    )
    assert response.status_code == 200
    assert response.json() == {
        "thread_id": thread_id,
        "messages": [
            {
                "citations": None,
                "data_citations": None,
                "numbers_checked": None,
                "numbers_unmatched": None,
                "citation_schema_version": None,
                "grounded": None,
                "plain_links": None,
                "role": "user",
                "content": "hi",
                "pasted_text": None,
                "tool_calls": [],
                "run_id": None,
            }
        ],
        "total": 2,
        "limit": 1,
        "offset": 0,
    }


def test_thread_endpoints_do_not_reveal_existence(client: TestClient) -> None:
    thread_id = client.post("/v1/agent/invoke", json={"message": "hi", "user_id": "alice"}).json()[
        "thread_id"
    ]
    unknown = str(uuid.uuid4())
    responses = [
        client.get(f"/v1/threads/{thread_id}/messages", headers={"X-User-Id": "bob"}),
        client.get(f"/v1/threads/{unknown}/messages", headers={"X-User-Id": "bob"}),
        client.delete(f"/v1/threads/{thread_id}", headers={"X-User-Id": "bob"}),
        client.delete(f"/v1/threads/{unknown}", headers={"X-User-Id": "bob"}),
    ]
    assert {(r.status_code, r.text) for r in responses} == {(404, '{"detail":"thread_not_found"}')}


def test_delete_endpoint_then_thread_is_gone(client: TestClient) -> None:
    thread_id = client.post("/v1/agent/invoke", json={"message": "hi"}).json()["thread_id"]
    assert client.delete(f"/v1/threads/{thread_id}").status_code == 204
    assert client.get(f"/v1/threads/{thread_id}/messages").status_code == 404


def test_user_data_rights_endpoints_are_scoped_paginated_and_idempotent(
    client: TestClient,
) -> None:
    alice_headers = {"X-User-Id": "alice"}
    alice_thread_ids = [
        client.post(
            "/v1/agent/invoke",
            json={"message": f"alice-{i}", "user_id": "alice"},
            headers=alice_headers,
        ).json()["thread_id"]
        for i in range(2)
    ]
    bob_thread_id = client.post(
        "/v1/agent/invoke", json={"message": "bob-secret", "user_id": "bob"}
    ).json()["thread_id"]

    first = client.get("/v1/me/threads", params={"limit": 1}, headers=alice_headers)
    second = client.get("/v1/me/threads", params={"limit": 1, "offset": 1}, headers=alice_headers)
    listed_ids = {
        first.json()["threads"][0]["thread_id"],
        second.json()["threads"][0]["thread_id"],
    }
    assert first.json()["total"] == 2
    assert listed_ids == set(alice_thread_ids)
    assert bob_thread_id not in listed_ids
    assert "messages" not in first.json()["threads"][0]

    exported = client.get(
        "/v1/me/export",
        params={"limit": 1, "message_limit": 1},
        headers=alice_headers,
    )
    assert exported.status_code == 200
    assert exported.json()["total_threads"] == 2
    assert exported.json()["threads"][0]["thread_id"] in set(alice_thread_ids)
    assert exported.json()["threads"][0]["messages"][0]["content"].startswith("alice-")
    assert "bob-secret" not in exported.text

    erased = client.delete("/v1/me/threads", headers=alice_headers)
    assert erased.status_code == 200
    assert erased.json() == {
        "erased_count": 2,
        "skipped_busy_count": 0,
        "erased_memory_count": 0,
        "knowledge": None,
        "data_sources_erased": None,
        "complete": True,
    }
    repeated = client.delete("/v1/me/threads", headers=alice_headers)
    assert repeated.json() == {
        "erased_count": 0,
        "skipped_busy_count": 0,
        "erased_memory_count": 0,
        "knowledge": None,
        "data_sources_erased": None,
        "complete": True,
    }
    assert (
        client.get(
            f"/v1/threads/{bob_thread_id}/messages", headers={"X-User-Id": "bob"}
        ).status_code
        == 200
    )


@pytest.mark.parametrize(
    "path",
    [
        "/v1/threads/not-a-uuid/messages",
        f"/v1/threads/{uuid.uuid4()}/messages?limit=101",
        f"/v1/threads/{uuid.uuid4()}/messages?offset=-1",
    ],
)
def test_thread_endpoints_validate_input(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 422
    assert response.json() == {"detail": "validation_error"}


def test_thread_endpoints_are_rate_limited(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        api_main,
        "ip_rate_limiter",
        InMemoryTokenBucketRateLimiter(capacity=1, requests_per_window=1, window_seconds=60),
    )
    path = f"/v1/threads/{uuid.uuid4()}/messages"
    assert client.get(path).status_code == 404
    assert client.get(path).status_code == 429


def test_a_stored_run_stamp_is_not_sent_to_the_model_provider() -> None:
    from langchain_core.messages import AIMessage
    from langchain_openai.chat_models.base import _convert_message_to_dict

    stamped = AIMessage(content="x", additional_kwargs={"run_id": "5a7f2c10"})

    assert _convert_message_to_dict(stamped) == {"content": "x", "role": "assistant"}


def test_only_a_stamped_answer_counts_as_a_run_of_the_thread() -> None:
    from langchain_core.messages import AIMessage, HumanMessage

    from neuron_agent.services.agent_service import _thread_has_answer

    messages = [
        HumanMessage(content="q", additional_kwargs={"run_id": "r1"}),  # a user turn never counts
        AIMessage(content="a"),  # a thread stored before the stamp existed
        AIMessage(content="b", additional_kwargs={"run_id": "r2"}),
    ]

    assert [_thread_has_answer(messages, run) for run in ("r1", "r2", "r3")] == [False, True, False]


# --- approval rollback & busy-thread erasure (#378) -------------------------------


@tool
def _mutating_sample(text: str) -> str:
    """Sample mutating tool requiring approval."""
    return f"mutated: {text}"


async def _paused_approval_thread(
    service: AgentService, user_id: str, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, str]:
    call = {"name": "_mutating_sample", "args": {"text": "hello"}, "id": "call-1"}
    model = StreamingFakeModel(messages=iter([AIMessage(content="", tool_calls=[call])]))
    monkeypatch.setattr(factory, "create_chat_model", lambda s: model)
    service.use_registry(
        ToolRegistry(
            [*builtin_registry(), ToolSpec(_mutating_sample, "tools:_mutating_sample", "mutating")]
        )
    )
    await service.startup()
    response = await service.invoke(AgentRequest(message="test action", user_id=user_id))
    assert response.status == "approval_required"
    assert response.approval is not None
    return response.thread_id, response.approval.approval_id


async def test_a_thread_waiting_for_a_decision_shows_the_waiting_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A turn is stored only with its answer, so a reopened conversation was empty and its
    # approval could not be reached.
    service = _service()
    thread_id, approval_id = await _paused_approval_thread(service, "alice", monkeypatch)

    page = await service.get_history(thread_id, "alice", limit=100, offset=0)
    assert [(m.role, m.content) for m in page.messages] == [
        ("user", "test action"),
        ("assistant", ""),
    ]
    assert page.total == 2
    [call] = page.messages[1].tool_calls
    assert (call.name, call.summary, call.status) == ("_mutating_sample", "text=hello", "pending")
    last = await service.get_history(thread_id, "alice", limit=1, offset=1)
    assert [m.role for m in last.messages] == ["assistant"]

    # The list and the export hold finished turns only (ADR 0009 decision 6).
    listed = await service.list_user_threads("alice", limit=10, offset=0)
    assert [t.message_count for t in listed.threads] == [0]
    exported = await service.export_user_data(
        "alice", limit=10, offset=0, message_limit=10, message_offset=0
    )
    assert exported.threads[0].messages == []
    with pytest.raises(ThreadNotFoundError):
        await service.get_history(thread_id, "mallory", limit=100, offset=0)

    # Once decided, a run that is cut off leaves no turn, like any failed run (ADR 0005).
    run = await service.prepare_decision(thread_id, approval_id, "approve", user_id="alice")
    await run.lease.release()
    assert (await service.get_history(thread_id, "alice", limit=100, offset=0)).total == 0


async def test_an_approval_whose_run_was_cut_off_cannot_send_the_call_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    sent: list[str] = []
    called = asyncio.Event()

    @tool
    async def _mutating_sample(text: str) -> str:
        """Send a message and wait for a reply that never comes."""
        sent.append(text)
        called.set()
        await asyncio.Event().wait()
        return "sent"

    monkeypatch.setitem(globals(), "_mutating_sample", _mutating_sample)
    thread_id, approval_id = await _paused_approval_thread(service, "alice", monkeypatch)
    run = asyncio.create_task(
        service.decide_approval(thread_id, approval_id, "approve", user_id="alice")
    )
    await asyncio.wait_for(called.wait(), 5)
    run.cancel()  # the client went away
    with pytest.raises(asyncio.CancelledError):
        await run

    for decision in ("approve", "reject"):
        with pytest.raises(ApprovalNotFoundError):
            await service.decide_approval(thread_id, approval_id, decision, user_id="alice")
    with pytest.raises(ApprovalNotFoundError):
        await service.get_pending_approval(thread_id, user_id="alice")
    assert sent == ["hello"]
    # The thread does not wait for a decision any more: it goes on with a new message.
    model = StreamingFakeModel(messages=iter([AIMessage(content="Hello.")]))
    monkeypatch.setattr(factory, "create_chat_model", lambda s: model)
    await service.startup()
    again = await service.invoke(AgentRequest(message="hi", thread_id=thread_id, user_id="alice"))
    assert again.status == "completed"


async def test_prepare_decision_rolls_back_token_budget_when_claim_is_denied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    thread_id, approval_id = await _paused_approval_thread(service, "alice", monkeypatch)

    owner_key = service._owner_key("alice", None)
    budget_key = owner_key or "anonymous"
    tokens_before = sum(e.tokens for e in service._token_budget._events.get(budget_key, []))  # type: ignore[attr-defined]
    assert tokens_before > 0

    hold = await service._run_guard.hold_thread(
        thread_id=thread_id, owner_key=owner_key or "anonymous"
    )
    try:
        with pytest.raises(ThreadBusyError):
            await service.prepare_decision(thread_id, approval_id, "approve", user_id="alice")
    finally:
        await hold.release()

    tokens_after = sum(e.tokens for e in service._token_budget._events.get(budget_key, []))  # type: ignore[attr-defined]
    assert tokens_after == tokens_before


async def test_prepare_decision_rolls_back_lease_and_budget_when_interrupt_disappears(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    thread_id, approval_id = await _paused_approval_thread(service, "alice", monkeypatch)

    owner_key = service._owner_key("alice", None)
    budget_key = owner_key or "anonymous"
    tokens_before = sum(e.tokens for e in service._token_budget._events.get(budget_key, []))  # type: ignore[attr-defined]

    calls = 0
    real_matching_interrupt = service._matching_interrupt

    async def disappearing_interrupt(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ApprovalNotFoundError("approval disappeared")
        return await real_matching_interrupt(*args, **kwargs)

    monkeypatch.setattr(service, "_matching_interrupt", disappearing_interrupt)

    with pytest.raises(ApprovalNotFoundError):
        await service.prepare_decision(thread_id, approval_id, "approve", user_id="alice")

    assert await service._run_guard.is_thread_active(thread_id) is False
    assert service._in_flight == 0
    tokens_after = sum(e.tokens for e in service._token_budget._events.get(budget_key, []))  # type: ignore[attr-defined]
    assert tokens_after == tokens_before


@pytest.mark.usefixtures("echo_agent")
async def test_erase_user_data_skips_busy_threads_idempotently() -> None:
    service = _service()
    t1 = await _thread(service, "msg1", user_id="alice")
    t2 = await _thread(service, "msg2", user_id="alice")

    owner_key = service._owner_key("alice", None)
    hold = await service._run_guard.hold_thread(thread_id=t1, owner_key=owner_key or "anonymous")
    try:
        erased = await service.erase_user_data("alice")
        assert erased.erased_count == 1
        assert erased.skipped_busy_count == 1
        assert erased.complete is False

        # t1 remains untouched with history
        history = await service.get_history(t1, "alice", limit=100, offset=0)
        assert len(history.messages) == 2
        assert history.messages[0].content == "msg1"

        # t2 was deleted
        with pytest.raises(ThreadNotFoundError):
            await service.get_history(t2, "alice", limit=100, offset=0)
    finally:
        await hold.release()

    # Re-running erasure after release deletes t1 completely
    erased_again = await service.erase_user_data("alice")
    assert erased_again.erased_count == 1
    assert erased_again.skipped_busy_count == 0
    assert erased_again.complete is True

    with pytest.raises(ThreadNotFoundError):
        await service.get_history(t1, "alice", limit=100, offset=0)


@pytest.mark.usefixtures("echo_agent")
async def test_erase_user_data_handles_concurrent_hold_thread_denial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    t1 = await _thread(service, "msg1", user_id="bob")

    real_hold = service._run_guard.hold_thread

    async def fail_hold(*, thread_id: str, owner_key: str) -> Any:
        if thread_id == t1:
            raise RunClaimDenied("thread_busy")
        return await real_hold(thread_id=thread_id, owner_key=owner_key)

    monkeypatch.setattr(service._run_guard, "hold_thread", fail_hold)

    erased = await service.erase_user_data("bob")
    assert erased.erased_count == 0
    assert erased.skipped_busy_count == 1
    assert erased.complete is False

    history = await service.get_history(t1, "bob", limit=100, offset=0)
    assert len(history.messages) == 2


async def test_a_decision_carries_the_requested_knowledge_bases_into_the_continued_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RAG-04.04: the narrowing is not stored with the thread; the decision request repeats it,
    and a decision without it continues unnarrowed."""
    service = _service()
    thread_id, approval_id = await _paused_approval_thread(service, "alice", monkeypatch)
    kb = uuid.uuid4()

    run = await service.prepare_decision(
        thread_id, approval_id, "approve", user_id="alice", knowledge_base_ids=[kb]
    )
    await run.lease.release()
    assert run.authorization.knowledge_base_ids == frozenset({kb})
    thread_id, approval_id = await _paused_approval_thread(service, "alice", monkeypatch)
    run = await service.prepare_decision(thread_id, approval_id, "approve", user_id="alice")
    await run.lease.release()
    assert run.authorization.knowledge_base_ids is None


@pytest.mark.parametrize(
    ("skipped", "pending", "complete"),
    [(0, None, True), (0, False, True), (0, True, False), (1, False, False)],
)
def test_erase_everything_is_complete_only_once_the_knowledge_purge_is_done(
    skipped: int, pending: bool | None, complete: bool
) -> None:
    """RAG-07.01 AC2: a knowledge purge still running keeps `complete` false."""
    knowledge = (
        None
        if pending is None
        else KnowledgeErasureResponse(
            erased_base_count=1, erased_document_count=2, purge_pending=pending
        )
    )
    erased = UserDataErasureResponse(
        erased_count=0, skipped_busy_count=skipped, knowledge=knowledge
    )
    assert erased.model_dump()["complete"] is complete
    if knowledge is not None:
        assert knowledge.model_dump()["complete"] is not pending


@pytest.mark.usefixtures("echo_model")
async def test_a_title_stored_while_its_thread_is_deleted_goes_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    thread_id = await _thread(service, "one", user_id="alice")
    titles = service._persistence.thread_titles
    rename = titles.rename

    async def after_the_delete(*args: str) -> None:
        await service.delete_thread(thread_id, "alice")
        await rename(*args)

    monkeypatch.setattr(titles, "rename", after_the_delete)
    with pytest.raises(ThreadNotFoundError):
        await service.rename_thread(thread_id, "private", "alice")
    assert titles._titles == {}  # type: ignore[attr-defined]


@pytest.mark.usefixtures("echo_model")
async def test_a_rating_stored_while_its_thread_is_deleted_goes_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    answer = await service.invoke(AgentRequest(message="one", user_id="alice"))
    thread_id = answer.thread_id
    history = await service.get_history(thread_id, "alice", limit=10, offset=0)
    run_id = history.messages[-1].run_id
    assert run_id is not None
    feedback = service._persistence.feedback
    record = feedback.record

    async def after_the_delete(*args: Any) -> Any:
        await service.delete_thread(thread_id, "alice")
        return await record(*args)

    monkeypatch.setattr(feedback, "record", after_the_delete)
    with pytest.raises(ThreadNotFoundError):
        await service.submit_feedback(thread_id, run_id, 1, None, "alice")
    assert feedback._rows == {}  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("readable", "offered"), [(True, True), (False, False), (PersistenceError("down"), True)]
)
async def test_knowledge_tools_are_offered_only_with_a_base_to_read(
    monkeypatch: pytest.MonkeyPatch, readable: bool | Exception, offered: bool
) -> None:
    # Offered, they force a search first, and the answer is then that the documents lack it.
    service = _service()
    any_readable = AsyncMock(
        side_effect=readable if isinstance(readable, Exception) else None, return_value=readable
    )
    monkeypatch.setattr(service._knowledge, "any_readable", any_readable)
    monkeypatch.setattr(service._settings, "knowledge_enabled", True)
    monkeypatch.setattr(
        agent_service, "DEV_PERMISSIONS", frozenset({"tools:calculator", "tools:search_knowledge"})
    )

    run = await service.prepare(AgentRequest(message="18% of 2,450?", user_id="alice"))

    await run.lease.release()
    assert ("tools:search_knowledge" in run.authorization.permissions) is offered
    assert "tools:calculator" in run.authorization.permissions
