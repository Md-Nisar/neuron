"""After a knowledge search, the data is queried before the run answers (DG-02.09, DG-02.18)."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any

import pytest
import structlog.testing
from langchain.agents.middleware import ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from neuron_agent.config.settings import Settings
from neuron_agent.models.factory import agent_middleware, data_after_search_middleware
from neuron_agent.security.authorization import AuthorizationContext, TokenUsageAccumulator
from neuron_agent.tools.registry import builtin_registry

pytestmark = pytest.mark.anyio

_USAGE = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
_TOOLS = [
    {"name": "search_knowledge"},
    {"name": "data_search_semantics"},
    {"name": "data_ask"},
    {"name": "data_query_metric"},
]


@dataclass
class _Request:
    messages: list[Any]
    tools: list[Any] = field(default_factory=lambda: list(_TOOLS))
    runtime: Any = field(default_factory=lambda: SimpleNamespace(context=None))
    tool_choice: Any = None
    response_format: Any = "AgentAnswer"

    def override(self, **changes: Any) -> _Request:
        return replace(self, **changes)


def _tool(name: str, status: str = "success") -> ToolMessage:
    return ToolMessage("result", tool_call_id=name, name=name, status=status)


def _answer(text: str) -> ModelResponse:
    reply = AIMessage(content=text, usage_metadata=_USAGE)  # type: ignore[arg-type]
    return ModelResponse(result=[reply], structured_response={"answer": text})


def _calls(name: str) -> ModelResponse:
    return ModelResponse(result=[AIMessage("", tool_calls=[{"name": name, "args": {}, "id": "c"}])])


_MAX_CALLS = 8


async def _run(request: _Request, *replies: ModelResponse) -> tuple[Any, list[_Request]]:
    seen: list[_Request] = []
    queue = list(replies)

    async def handler(r: _Request) -> ModelResponse:
        seen.append(r)
        return queue.pop(0)

    middleware = data_after_search_middleware(_MAX_CALLS)
    return await middleware.awrap_model_call(request, handler), seen


_QUESTION = HumanMessage("Which companies were put on notice for 2025?")
_LACKS = "The handbook defines the rule but does not list the companies."


def _lacks(text: str = _LACKS, *, lacks: bool = True) -> ModelResponse:
    reply = AIMessage(content=text, usage_metadata=_USAGE)  # type: ignore[arg-type]
    return ModelResponse(
        result=[reply], structured_response={"answer": text, "not_in_documents": lacks}
    )


def _forced(seen: _Request) -> None:
    assert seen.tools == [{"name": "data_ask"}, {"name": "data_query_metric"}]
    assert (seen.tool_choice, seen.response_format) == ("any", None)
    assert "data_ask or data_query_metric" in seen.messages[-1].content


@pytest.mark.parametrize("tool", ["data_ask", "data_query_metric"])
@pytest.mark.parametrize(
    "earlier",
    [
        [],  # answered straight after the search, as in 7 of DG-02.07's 8 misses
        [_tool("data_search_semantics")],  # looked up the terms, never queried (C07)
        # DG-02.13: a wrong source_id, then "I need to query the data", unasked (H03, H04, H06)
        [_tool("data_ask", "error")],
        [_tool("data_query_metric", "error")],
    ],
)
@pytest.mark.parametrize(
    "answer",
    [
        _answer(_LACKS),
        # DG-02.18's diagnosis (L01, L06): the model cited the rule with the flag false.
        _lacks(lacks=False),
        _lacks(),
    ],
)
async def test_an_answer_without_a_query_is_made_again_and_must_query(
    tool: str, earlier: list[Any], answer: ModelResponse
) -> None:
    usage = TokenUsageAccumulator()
    context = AuthorizationContext(frozenset(), usage=usage)
    request = _Request(
        [_QUESTION, _tool("search_knowledge"), *earlier], runtime=SimpleNamespace(context=context)
    )
    query = _calls(tool)

    with structlog.testing.capture_logs() as logs:
        response, seen = await _run(request, answer, query)

    assert response is query
    assert len(seen) == 2
    _forced(seen[1])
    assert request.messages == seen[0].messages  # the note is not kept in the thread
    assert usage.total_tokens == _USAGE["total_tokens"]  # the set-aside answer is charged
    assert [log["event"] for log in logs if log["event"].startswith("data_query")] == [
        "data_query_required"
    ]


async def test_a_provider_ignoring_the_required_call_keeps_the_first_answer() -> None:
    usage = TokenUsageAccumulator()
    context = AuthorizationContext(frozenset(), usage=usage)
    request = _Request(
        [_QUESTION, _tool("search_knowledge")], runtime=SimpleNamespace(context=context)
    )

    with structlog.testing.capture_logs() as logs:
        response, seen = await _run(request, _answer("First."), _answer("Ignored."))

    assert response.structured_response["answer"] == "First."
    assert len(seen) == 2
    assert usage.total_tokens == _USAGE["total_tokens"]  # the ignored reply is charged
    assert any(log["event"] == "data_query_skipped" for log in logs)


def _replies(count: int) -> list[Any]:
    """`count` model calls this run, each a listing call and its result, as in DG-02.18's L06."""
    pairs: list[Any] = []
    for i in range(count):
        call = {"name": "data_list_sources", "args": {}, "id": f"c{i}"}
        pairs += [AIMessage("", tool_calls=[call]), _tool("data_list_sources")]
    return pairs


async def test_the_last_call_with_tools_must_query_before_the_model_replies() -> None:
    # DG-02.18's diagnosis (L06): six calls repeating listings and searches, then the last
    # call, with no tools, answered without the data.
    messages = [_QUESTION, _tool("search_knowledge"), *_replies(_MAX_CALLS - 2)]
    request = _Request(messages)
    query = _calls("data_ask")

    with structlog.testing.capture_logs() as logs:
        response, seen = await _run(request, query)

    assert response is query
    assert len(seen) == 1
    _forced(seen[0])
    assert any(log.get("at") == "last_tool_call" for log in logs)


async def test_before_the_last_call_with_tools_the_model_is_not_forced() -> None:
    request = _Request([_QUESTION, _tool("search_knowledge"), *_replies(_MAX_CALLS - 3)])
    call = _calls("data_list_sources")

    response, seen = await _run(request, call)

    assert response is call
    assert seen[0].tool_choice is None


async def test_ignored_on_the_last_call_with_tools_the_call_is_made_as_asked() -> None:
    usage = TokenUsageAccumulator()
    context = AuthorizationContext(frozenset(), usage=usage)
    messages = [_QUESTION, _tool("search_knowledge"), *_replies(_MAX_CALLS - 2)]
    request = _Request(messages, runtime=SimpleNamespace(context=context))

    with structlog.testing.capture_logs() as logs:
        response, seen = await _run(request, _answer("Ignored."), _answer("Answered."))

    assert response.structured_response == {"answer": "Answered."}
    assert seen[1] == request
    assert usage.total_tokens == _USAGE["total_tokens"]
    assert any(log["event"] == "data_query_skipped" for log in logs)


@pytest.mark.parametrize(
    "request_",
    [
        _Request([_QUESTION, _tool("search_knowledge"), _tool("data_ask")]),  # queried
        _Request([_QUESTION, _tool("search_knowledge"), _tool("data_query_metric")]),
        _Request(  # two failed calls: the model has tried, e.g. the service is down
            [
                _QUESTION,
                _tool("search_knowledge"),
                _tool("data_ask", "error"),
                _tool("data_ask", "error"),
            ]
        ),
        _Request(  # answered after a failed call: the gateway's answer counts
            [_QUESTION, _tool("search_knowledge"), _tool("data_ask", "error"), _tool("data_ask")]
        ),
        _Request([_QUESTION, _tool("search_knowledge", "error")]),  # the search failed
        _Request([_QUESTION]),  # no search
        _Request([_tool("search_knowledge"), _QUESTION]),  # searched in an earlier turn
        _Request([_QUESTION, _tool("search_knowledge")], tools=[]),  # the run's last call
        _Request(  # a caller who may not query the data
            [_QUESTION, _tool("search_knowledge")],
            tools=[{"name": "search_knowledge"}, {"name": "data_search_semantics"}],
        ),
    ],
)
async def test_the_answer_stands_otherwise(request_: _Request) -> None:
    response, seen = await _run(request_, _answer("Done."))

    assert response.structured_response == {"answer": "Done."}
    assert len(seen) == 1


async def test_a_tool_call_is_never_asked_again() -> None:
    request = _Request([_QUESTION, _tool("search_knowledge")])
    call = _calls("get_document_excerpt")

    response, seen = await _run(request, call)

    assert response is call
    assert len(seen) == 1


def test_it_sits_inside_tool_authorization_and_the_final_answer_step() -> None:
    kinds = [type(m).__name__ for m in agent_middleware(Settings(env="test"), builtin_registry())]
    middle = kinds.index("_DataAfterSearchMiddleware")
    assert kinds.index("_ToolAuthorizationMiddleware") < middle
    assert kinds.index("_FinalAnswerMiddleware") < middle


async def test_a_failed_required_call_keeps_the_first_answer() -> None:
    # e.g. a provider refusing `tool_choice` with no response format (security review)
    request = _Request([_QUESTION, _tool("search_knowledge")])
    calls = 0

    async def handler(_: _Request) -> ModelResponse:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("provider refused")
        return _answer("First.")

    middleware = data_after_search_middleware(_MAX_CALLS)
    response = await middleware.awrap_model_call(request, handler)

    assert response.structured_response["answer"] == "First."
    assert calls == 2


async def test_only_the_data_calls_of_a_required_reply_are_kept() -> None:
    # A provider that ignores `tools` (security review).
    request = _Request([_QUESTION, _tool("search_knowledge")])
    calls = [
        {"name": "data_ask", "args": {}, "id": "a"},
        {"name": "get_document_excerpt", "args": {}, "id": "b"},
    ]
    mixed = ModelResponse(result=[AIMessage("", tool_calls=calls)])

    response, _ = await _run(request, _answer("First."), mixed)

    assert [c["name"] for c in response.result[0].tool_calls] == ["data_ask"]


async def test_a_failed_call_on_the_last_call_with_tools_is_made_as_asked() -> None:
    messages = [_QUESTION, _tool("search_knowledge"), *_replies(_MAX_CALLS - 2)]
    request = _Request(messages)
    seen: list[_Request] = []

    async def handler(r: _Request) -> ModelResponse:
        seen.append(r)
        if len(seen) == 1:
            raise RuntimeError("provider refused")
        return _answer("Answered.")

    middleware = data_after_search_middleware(_MAX_CALLS)
    response = await middleware.awrap_model_call(request, handler)

    assert response.structured_response == {"answer": "Answered."}
    assert seen[1] == request
