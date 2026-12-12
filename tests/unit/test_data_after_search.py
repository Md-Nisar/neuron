"""An answer after a knowledge search with no data query is asked once more (DG-02.09, #783)."""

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


async def _run(request: _Request, *replies: ModelResponse) -> tuple[Any, list[_Request]]:
    seen: list[_Request] = []
    queue = list(replies)

    async def handler(r: _Request) -> ModelResponse:
        seen.append(r)
        return queue.pop(0)

    return await data_after_search_middleware().awrap_model_call(request, handler), seen


_QUESTION = HumanMessage("Which companies were put on notice for 2025?")
_LACKS = "The handbook defines the rule but does not list the companies."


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
async def test_an_answer_without_a_query_is_asked_again_and_a_query_kept(
    tool: str, earlier: list[Any]
) -> None:
    usage = TokenUsageAccumulator()
    context = AuthorizationContext(frozenset(), usage=usage)
    request = _Request(
        [_QUESTION, _tool("search_knowledge"), *earlier], runtime=SimpleNamespace(context=context)
    )
    query = _calls(tool)

    with structlog.testing.capture_logs() as logs:
        response, seen = await _run(request, _answer(_LACKS), query)

    assert response is query
    assert len(seen) == 2
    assert seen[1].tools == [{"name": "data_ask"}, {"name": "data_query_metric"}]
    assert seen[1].response_format == "AgentAnswer"  # the model may still answer
    assert seen[1].tool_choice is None
    assert "data_ask or data_query_metric" in seen[1].messages[-1].content
    assert request.messages == seen[0].messages  # the note is not kept in the thread
    assert usage.total_tokens == _USAGE["total_tokens"]  # the set-aside answer is charged
    assert any(log["event"] == "data_query_suggested" for log in logs)


async def test_an_answer_given_again_keeps_the_first_and_charges_the_second() -> None:
    usage = TokenUsageAccumulator()
    context = AuthorizationContext(frozenset(), usage=usage)
    request = _Request(
        [_QUESTION, _tool("search_knowledge")], runtime=SimpleNamespace(context=context)
    )

    with structlog.testing.capture_logs() as logs:
        response, seen = await _run(request, _answer("Policy text."), _answer("Again."))

    assert response.structured_response == {"answer": "Policy text."}
    assert len(seen) == 2
    assert usage.total_tokens == _USAGE["total_tokens"]
    assert any(log["event"] == "data_query_declined" for log in logs)


def _lacks(text: str = _LACKS) -> ModelResponse:
    reply = AIMessage(content=text, usage_metadata=_USAGE)  # type: ignore[arg-type]
    return ModelResponse(
        result=[reply], structured_response={"answer": text, "not_in_documents": True}
    )


async def test_declined_saying_the_documents_lack_it_the_data_must_be_asked() -> None:
    # DG-02.13's diagnosis (H02, H09): asked to query, the model said the documents lacked a
    # count the data held. It is then offered the data tools alone, and must call one.
    usage = TokenUsageAccumulator()
    context = AuthorizationContext(frozenset(), usage=usage)
    request = _Request(
        [_QUESTION, _tool("search_knowledge")], runtime=SimpleNamespace(context=context)
    )
    query = _calls("data_ask")

    with structlog.testing.capture_logs() as logs:
        response, seen = await _run(request, _lacks(), _lacks("Still not there."), query)

    assert response is query
    assert len(seen) == 3
    assert seen[2].tools == [{"name": "data_ask"}, {"name": "data_query_metric"}]
    assert (seen[2].tool_choice, seen[2].response_format) == ("any", None)
    assert "do not have this" in seen[2].messages[-1].content
    assert request.messages == seen[0].messages  # no note is kept in the thread
    assert usage.total_tokens == 2 * _USAGE["total_tokens"]  # both set-aside answers charged
    assert [log["event"] for log in logs if log["event"].startswith("data_query")] == [
        "data_query_suggested",
        "data_query_declined",
        "data_query_required",
    ]


async def test_a_provider_ignoring_the_required_call_keeps_the_first_answer() -> None:
    request = _Request([_QUESTION, _tool("search_knowledge")])

    with structlog.testing.capture_logs() as logs:
        response, seen = await _run(request, _lacks("First."), _lacks(), _answer("Ignored."))

    assert response.structured_response["answer"] == "First."
    assert len(seen) == 3
    assert any(log["event"] == "data_query_skipped" for log in logs)


async def test_declined_from_the_documents_alone_is_not_forced() -> None:
    # The second answer says the documents answer it: the data is not asked.
    request = _Request([_QUESTION, _tool("search_knowledge")])

    response, seen = await _run(request, _lacks(), _answer("The handbook answers it."))

    assert response.structured_response == {"answer": _LACKS, "not_in_documents": True}
    assert len(seen) == 2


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


@pytest.mark.parametrize("fails_on", [1, 2])
async def test_a_failed_extra_call_keeps_the_first_answer(fails_on: int) -> None:
    # e.g. a provider refusing `tool_choice` with no response format (security review)
    request = _Request([_QUESTION, _tool("search_knowledge")])
    replies: list[Any] = [_lacks("First."), _lacks()]
    calls = 0

    async def handler(_: _Request) -> ModelResponse:
        nonlocal calls
        calls += 1
        if calls == fails_on + 1:
            raise RuntimeError("provider refused")
        return replies.pop(0)

    response = await data_after_search_middleware().awrap_model_call(request, handler)

    assert response.structured_response["answer"] == "First."
    assert calls == fails_on + 1
