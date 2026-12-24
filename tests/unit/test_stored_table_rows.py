"""Rows stored with an answer from an uploaded table are shown only while the caller may still
read its document (ADR 0018 amendment "uploaded tables"), in thread history and in the export."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from tests.conftest import JwtApi, bearer
from tests.security.test_approval_api import _OWNER, _ask, _call, _decide, _final
from tests.security.test_approval_api import api as approval_api  # noqa: F401
from tests.security.test_multi_user_isolation import _parse_sse

from neuron_agent.errors.base import PersistenceError
from neuron_agent.services import agent_service
from neuron_agent.services.agent_service import AgentService

pytestmark = pytest.mark.anyio

RESULT = {
    "columns": [{"name": "region", "type": "string", "masked": False}],
    "rows": [["North"]],
    "truncated": False,
}


def table_answer(*docs: uuid.UUID) -> AIMessage:
    """A stored answer citing a table of each of `docs`, with its rows."""
    base = {"chunk_id": None, "title": "Orders", "headings": [], "table": "Q1", "result": RESULT}
    base["sql"] = "SELECT region FROM data"
    cited = [
        {"cite_id": f"c{n}", "doc_id": str(doc), "page_start": None, "page_end": None, **base}
        for n, doc in enumerate(docs)
    ]
    stamp = {"citations": cited, "citation_schema_version": 1, "grounded": True}
    return AIMessage(content="North leads.", additional_kwargs=stamp)


async def add_answer(service: AgentService, thread_id: str, answer: AIMessage) -> None:
    config: Any = {"configurable": {"thread_id": thread_id}}
    owner = (await service.graph.aget_state(config)).metadata["owner"]
    config = {**config, "metadata": {"owner": owner}}
    await service.graph.aupdate_state(config, {"messages": [answer]}, as_node="agent")


class _Readable:
    """The knowledge bases' answer to which documents may be read, and what was asked."""

    def __init__(self, *docs: uuid.UUID, fails: bool = False) -> None:
        self.docs, self.fails = frozenset(docs), fails
        self.calls: list[tuple[str, frozenset[uuid.UUID], frozenset[str]]] = []

    async def readable_documents(
        self, owner_key: str, doc_ids: Collection[uuid.UUID], roles: frozenset[str]
    ) -> frozenset[uuid.UUID]:
        self.calls.append((owner_key, frozenset(doc_ids), roles))
        if self.fails:
            raise PersistenceError("knowledge persistence failed")
        return self.docs & frozenset(doc_ids)

    async def export(self, owner_key: str) -> list[Any]:
        return []


_KEPT, _LOST = uuid.uuid4(), uuid.uuid4()
_SCOPES = "agent:invoke threads:read knowledge:read"


async def _rows_shown(
    api: JwtApi, make_token: Any, readable: _Readable, scopes: str = _SCOPES
) -> tuple[list[bool], list[bool]]:
    """Whether each of two cited tables' rows are shown, in history and in the export."""
    api.service._knowledge = readable  # type: ignore[assignment]
    token = make_token("alice", scopes=scopes, roles=["finance"])
    sent = api.client.post("/v1/agent/invoke", json={"message": "hi"}, headers=bearer(token))
    thread_id = sent.json()["thread_id"]
    await add_answer(api.service, thread_id, table_answer(_KEPT, _LOST))
    history = api.client.get(f"/v1/threads/{thread_id}/messages", headers=bearer(token)).json()
    export = api.client.get("/v1/me/export", headers=bearer(token)).json()
    [exported] = [t for t in export["threads"] if t["thread_id"] == thread_id]
    last = [history["messages"][-1], exported["messages"][-1]]
    assert [m["content"] for m in last] == ["North leads."] * 2
    assert [[c["table"] for c in m["citations"]] for m in last] == [["Q1", "Q1"]] * 2
    for cited in (c for m in last for c in m["citations"]):
        assert (cited["sql"] is None) == (cited["result"] is None)  # the query goes with the rows
    in_history, in_export = ([c["result"] is not None for c in m["citations"]] for m in last)
    return in_history, in_export


@pytest.mark.usefixtures("echo_agent")
async def test_rows_are_shown_only_for_documents_the_caller_may_still_read(
    jwt_api_factory: Any, make_token: Any
) -> None:
    readable = _Readable(_KEPT)
    api = jwt_api_factory(knowledge_sharing_roles=["finance"])

    assert await _rows_shown(api, make_token, readable) == ([True, False], [True, False])
    # One check for the page, as the verified caller with their current roles.
    assert [(docs, roles) for _, docs, roles in readable.calls] == [
        (frozenset({_KEPT, _LOST}), frozenset({"finance"}))
    ] * 2


async def test_rows_are_hidden_when_the_check_fails_or_the_scope_is_missing(
    jwt_api: JwtApi, make_token: Any
) -> None:
    hidden = ([False, False], [False, False])

    assert await _rows_shown(jwt_api, make_token, _Readable(_KEPT, _LOST, fails=True)) == hidden
    unscoped = _Readable(_KEPT, _LOST)
    scopes = "agent:invoke threads:read"
    assert await _rows_shown(jwt_api, make_token, unscoped, scopes) == hidden
    assert unscoped.calls == []


async def test_a_thread_without_stored_rows_asks_nothing(jwt_api: JwtApi, make_token: Any) -> None:
    readable = _Readable()
    jwt_api.service._knowledge = readable  # type: ignore[assignment]
    token = make_token("alice", scopes=_SCOPES)
    sent = jwt_api.client.post("/v1/agent/invoke", json={"message": "hi"}, headers=bearer(token))
    path = f"/v1/threads/{sent.json()['thread_id']}/messages"

    assert jwt_api.client.get(path, headers=bearer(token)).status_code == 200
    assert readable.calls == []


@pytest.mark.parametrize("streamed", [False, True], ids=["invoke", "stream"])
def test_a_run_resumed_after_access_ended_does_not_send_the_rows(
    approval_api: Any,  # noqa: F811
    make_token: Any,
    monkeypatch: pytest.MonkeyPatch,
    streamed: bool,
) -> None:
    """The rows were read before the pause; the document was deleted before the approval."""
    api = approval_api(_call(), _final("North leads."))
    api.service._knowledge = _Readable(_KEPT)
    token = make_token("alice", scopes=f"{_OWNER} knowledge:read")
    paused = _ask(api, token).json()
    answer = table_answer(_KEPT, _LOST)
    monkeypatch.setattr(agent_service, "_answer_message", lambda _: answer)
    thread, approval = paused["thread_id"], paused["approval"]["approval_id"]

    if streamed:
        path = f"/v1/threads/{thread}/approvals/{approval}/stream"
        sent = api.client.post(path, json={"decision": "approve"}, headers=bearer(token))
        [body] = [data for name, data in _parse_sse(sent.text) if name == "final"]
    else:
        body = _decide(api, token, thread, approval, "approve").json()

    assert [c["result"] is not None for c in body["citations"]] == [True, False]
    assert [c["sql"] is not None for c in body["citations"]] == [True, False]
