"""One person's private data stays in the workspace it was made in (ADR 0023; WS-02.01).

Alice has a personal workspace and belongs to two companies. Everything here is her own data, so
only the workspace can keep it apart.
"""

from __future__ import annotations

import asyncio
import functools
import uuid
from collections.abc import Callable
from typing import Any

import pytest
import structlog
import structlog.testing
from langchain_core.messages import AIMessage, ToolMessage
from tests.conftest import (
    ACME,
    GLOBEX,
    FakeWorkspaces,
    HistoryEchoAgent,
    JwtApi,
    enable_workspaces,
    workspace_key,
)
from tests.conftest import in_workspace as _in
from tests.security.test_mcp_abuse import _call, _model
from tests.security.test_multi_user_isolation import _route_requests

from neuron_agent.observability.audit import recording

KEY = "h" * 32
_MARKER = "acme-secret-91d2"
_PLACES = (None, ACME, GLOBEX)
_PAIRS = [(home, place) for home in _PLACES for place in _PLACES if home != place]


@pytest.fixture
def jwt_api(jwt_api_factory: Callable[..., JwtApi], echo_agent: HistoryEchoAgent) -> JwtApi:
    return jwt_api_factory(memory_enabled=True, instructions_enabled=True)


@pytest.fixture
def alice(make_token: Callable[..., str]) -> str:
    return make_token("alice")


def _key(place: uuid.UUID | None) -> str:
    return workspace_key("alice", place)


def _fill(api: JwtApi, headers: dict[str, str], place: uuid.UUID | None) -> tuple[str, str, str]:
    """A thread, its answer's run, a memory and instructions, each holding the marker."""
    body = {"message": f"remember {_MARKER}"}
    thread = api.client.post("/v1/agent/invoke", json=body, headers=headers).json()["thread_id"]
    history = api.client.get(f"/v1/threads/{thread}/messages", headers=headers).json()
    memory = api.service._memory
    assert memory is not None
    item = asyncio.run(memory.remember(_key(place), _MARKER))
    saved = {"text": _MARKER, "enabled": True}
    api.client.put("/v1/me/instructions", json=saved, headers=headers).raise_for_status()
    return thread, history["messages"][-1]["run_id"], item.id


@pytest.mark.parametrize(("home", "place"), _PAIRS)
def test_no_route_reaches_data_from_another_workspace(
    jwt_api: JwtApi,
    members: FakeWorkspaces,
    alice: str,
    home: uuid.UUID | None,
    place: uuid.UUID | None,
) -> None:
    at_home, elsewhere = _in(home, alice), _in(place, alice)
    thread, run, memory = _fill(jwt_api, at_home, home)

    for method, path, body in _route_requests(thread, memory_id=memory, run_id=run):
        response = jwt_api.client.request(method, path, json=body, headers=elsewhere)
        assert _MARKER not in response.text, (method, path)
        named = thread in path or memory in path or (body or {}).get("thread_id") == thread
        assert response.status_code == (404 if named else 200), (method, path, response.text)
        assert named or thread not in response.text, (method, path)

    # The deletes and erases sent from elsewhere removed nothing, and no rating or title landed.
    export = jwt_api.client.get("/v1/me/export", headers=at_home).text
    assert _MARKER in export and thread in export and "taken over" not in export
    memories = jwt_api.client.get("/v1/me/memories", headers=at_home).json()
    assert [m["id"] for m in memories["memories"]] == [memory]
    instructions = jwt_api.client.get("/v1/me/instructions", headers=at_home).json()
    assert instructions["text"] == _MARKER
    assert jwt_api.service._persistence.feedback._rows == {}  # type: ignore[attr-defined]


def test_erasing_a_workspace_removes_only_what_is_in_it(
    jwt_api: JwtApi, members: FakeWorkspaces, alice: str
) -> None:
    for place in _PLACES:
        _fill(jwt_api, _in(place, alice), place)
    erased = jwt_api.client.delete("/v1/me/threads", headers=_in(ACME, alice)).json()
    assert (erased["erased_count"], erased["erased_memory_count"]) == (1, 1)
    left = {
        place: jwt_api.client.get("/v1/me/export", headers=_in(place, alice)).text.count(_MARKER)
        for place in _PLACES
    }
    assert left[ACME] == 0
    assert left[None] == left[GLOBEX] > 0


def test_titles_and_ratings_are_filed_under_the_member_key(
    jwt_api: JwtApi, members: FakeWorkspaces, alice: str
) -> None:
    headers = _in(ACME, alice)
    thread, run, _ = _fill(jwt_api, headers, ACME)
    rated = jwt_api.client.post(
        f"/v1/threads/{thread}/runs/{run}/feedback", json={"score": 1}, headers=headers
    )
    assert rated.status_code in {200, 201}
    assert set(jwt_api.service._persistence.feedback._rows) == {(_key(ACME), run)}  # type: ignore[attr-defined]
    titles = jwt_api.service._persistence.thread_titles
    assert asyncio.run(titles.titles(_key(ACME), [thread]))
    assert not asyncio.run(titles.titles(_key(None), [thread]))


def _spy_on_limits(monkeypatch: pytest.MonkeyPatch, api: JwtApi) -> list[tuple[str, Any]]:
    """The keys that token reservations and run claims are made under from now on."""
    budget, guard = api.service._token_budget, api.service._run_guard
    reserve, claim = budget.reserve, guard.claim
    seen: list[tuple[str, Any]] = []

    async def reserving(key: str, tokens: int) -> Any:
        seen.append(("tokens", key))
        return await reserve(key, tokens)

    async def claiming(**kwargs: Any) -> Any:
        seen.append(("runs", kwargs["owner_key"]))
        return await claim(**kwargs)

    monkeypatch.setattr(budget, "reserve", reserving)
    monkeypatch.setattr(guard, "claim", claiming)
    return seen


def test_runs_and_tokens_are_counted_per_workspace(
    jwt_api: JwtApi, members: FakeWorkspaces, alice: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _spy_on_limits(monkeypatch, jwt_api)
    for place in _PLACES:
        seen.clear()
        jwt_api.client.post("/v1/agent/invoke", json={"message": "x"}, headers=_in(place, alice))
        assert set(seen) == {("tokens", _key(place)), ("runs", _key(place))}


def test_the_memory_tools_use_the_workspace_the_run_is_in(
    jwt_api_factory: Callable[..., JwtApi],
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real agent: `remember` after an approval in Acme, then `recall` in each workspace."""
    model = _model(
        monkeypatch,
        _call("remember", text=_MARKER),
        AIMessage(content="Noted."),
        *(reply for _ in _PLACES for reply in (_call("recall"), AIMessage(content="Done."))),
    )
    api = jwt_api_factory(memory_enabled=True)
    enable_workspaces(monkeypatch, api.settings)
    token = make_token(
        "alice", scopes="agent:invoke agent:approve tools:remember tools:recall memories:read"
    )
    ask = functools.partial(api.client.post, "/v1/agent/invoke")
    paused = ask(json={"message": f"Please remember: {_MARKER}"}, headers=_in(ACME, token)).json()

    seen = _spy_on_limits(monkeypatch, api)
    decided = api.client.post(
        f"/v1/threads/{paused['thread_id']}/approvals/{paused['approval']['approval_id']}",
        json={"decision": "approve"},
        headers=_in(ACME, token),
    )
    assert decided.json()["status"] == "completed"
    assert set(seen) == {("tokens", _key(ACME)), ("runs", _key(ACME))}

    for place in _PLACES:
        answer = ask(json={"message": "What do you remember?"}, headers=_in(place, token)).json()
        assert answer["used_tools"] == ["recall"]
        [recalled] = [m for m in model.seen[-1] if isinstance(m, ToolMessage)]
        assert (_MARKER in str(recalled.content)) is (place == ACME)
        listed = api.client.get("/v1/me/memories", headers=_in(place, token)).json()
        assert listed["total"] == (1 if place == ACME else 0)


@pytest.mark.parametrize("lookup_fails", [False, True])
@pytest.mark.parametrize("tool", ["recall", "remember", "forget"])
def test_a_memory_tool_refuses_once_the_member_is_removed_mid_run(
    jwt_api_factory: Callable[..., JwtApi],
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    lookup_fails: bool,
) -> None:
    """The request finds Alice in Acme; by the time the tool runs she is out, or it cannot tell."""
    text = f"Please remember: {_MARKER}"
    api = jwt_api_factory(memory_enabled=True)
    assert api.service._memory is not None
    note = api.service._memory.memory_id(_key(ACME), _MARKER)
    args = {"recall": {}, "remember": {"text": text}, "forget": {"note_id": note}}[tool]
    model = _model(monkeypatch, _call(tool, **args), AIMessage(content="Done."))
    api = jwt_api_factory(memory_enabled=True)  # the agent captures the model when it is built
    fake = enable_workspaces(monkeypatch, api.settings)
    memory = api.service._memory
    assert memory is not None
    asyncio.run(memory.remember(_key(ACME), _MARKER))
    headers = _in(ACME, make_token("alice", scopes=f"agent:invoke agent:approve tools:{tool}"))

    still_in = fake.membership

    async def then_out(*asked: Any) -> Any:
        found = await still_in(*asked)
        fake.rows.clear()
        fake.down = lookup_fails
        return found

    path, body = "/v1/agent/invoke", {"message": text}
    if tool != "recall":  # approved in a second request: she is out after that one's check
        paused = api.client.post(path, json=body, headers=headers).json()
        path = f"/v1/threads/{paused['thread_id']}/approvals/{paused['approval']['approval_id']}"
        body = {"decision": "approve"}
    monkeypatch.setattr(fake, "membership", then_out)
    assert api.client.post(path, json=body, headers=headers).json()["status"] == "completed"

    [refused] = [m for m in model.seen[-1] if isinstance(m, ToolMessage)]
    assert refused.content == "Error: notes are not available."
    assert [m.text for m in asyncio.run(memory.list(_key(ACME)))] == [_MARKER]


def test_logs_and_audit_events_name_only_the_verified_workspace(
    jwt_api: JwtApi, make_token: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = enable_workspaces(monkeypatch, jwt_api.settings)
    token = make_token("alice", scopes="agent:invoke threads:read")  # none to delete with
    requests = (
        ("POST", "/v1/agent/invoke", {"message": _MARKER}, 200),
        ("POST", "/v1/agent/stream", {"message": _MARKER}, 200),
        ("DELETE", f"/v1/threads/{uuid.uuid4()}", None, 403),
    )

    def logged(place: uuid.UUID | None, status: int | None = None) -> set[Any]:
        """Each log line, and each event as the audit table gets it, with its company."""
        events: list[Any] = []
        merge = [structlog.contextvars.merge_contextvars]
        with structlog.testing.capture_logs(processors=merge) as logs, recording(events.append):
            for method, path, body, expected in requests:
                response = jwt_api.client.request(
                    method, path, json=body, headers=_in(place, token)
                )
                assert response.status_code == (status or expected)
        assert _MARKER not in f"{logs}{events}"
        return {(line["event"], line.get("workspace_id")) for line in logs} | {
            (f"audit table: {event['event']}", event["workspace_id"]) for event in events
        }

    for place in (ACME, None, GLOBEX, None):
        lines = logged(place)
        assert {event for event, _ in lines} >= {
            "agent_request_completed",
            "audit table: authorization_denied",
        }
        assert {company for _, company in lines} == {str(place) if place else None}
    fake.rows.clear()  # now it is only asked for, never verified
    assert {company for _, company in logged(ACME, 404)} == {None}
