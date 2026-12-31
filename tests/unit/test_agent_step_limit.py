"""Agent loop bound (#102): `APP_MAX_AGENT_ITERATIONS` counts model calls, not graph steps."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError
from tests.conftest import StreamingFakeModel

from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import AgentStepLimitError
from neuron_agent.graphs.main_graph import build_graph
from neuron_agent.models import factory
from neuron_agent.models.factory import agent_invocation_config, classify_agent_error
from neuron_agent.schemas.agent import AgentAnswer
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.tools.registry import ToolRegistry, ToolSpec, builtin_registry

pytestmark = pytest.mark.anyio

_ALLOWED = AuthorizationContext(frozenset({"tools:calculator"}))


def _calculator_call(n: int) -> AIMessage:
    call = {"name": "calculator", "args": {"expression": "6*7"}, "id": f"call-{n}"}
    return AIMessage(content="", tool_calls=[call])


class _Script:
    """Scripted model replies that count how many the model asked for."""

    def __init__(self, replies: Iterator[AIMessage]) -> None:
        self._replies = replies
        self.calls = 0

    def __iter__(self) -> Iterator[AIMessage]:
        return self

    def __next__(self) -> AIMessage:
        self.calls += 1
        return next(self._replies)


def _graph(monkeypatch: pytest.MonkeyPatch, script: _Script, **settings: int) -> object:
    monkeypatch.setattr(factory, "create_chat_model", lambda _: StreamingFakeModel(messages=script))
    return build_graph(Settings(env="test", **settings))


def test_recursion_limit_allows_one_tool_round_per_model_call() -> None:
    """Each model call and each tool call is a LangGraph step: N model calls need 2N steps."""
    settings = Settings(env="test", max_agent_iterations=8)
    assert agent_invocation_config(settings, run_id=None)["recursion_limit"] == 16


def test_default_iterations_allow_multi_step_tool_use() -> None:
    assert Settings(env="test").max_agent_iterations == 8


def test_recursion_error_is_a_classified_user_visible_step_limit_error() -> None:
    error = classify_agent_error(GraphRecursionError("Recursion limit of 16 reached"))
    assert isinstance(error, AgentStepLimitError)
    assert error.context.code == "agent_step_limit_exceeded"
    assert error.context.user_visible is True
    assert error.context.http_status == 422


async def test_four_sequential_tool_rounds_finish_within_the_default_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Five model calls and four tool calls is 9 steps: over the old limit of 5 steps."""
    replies = [*(_calculator_call(n) for n in range(4)), AIMessage(content="84")]
    script = _Script(iter(replies))
    graph = _graph(monkeypatch, script)

    result = await graph.ainvoke({"messages": [HumanMessage(content="hi")]}, context=_ALLOWED)  # type: ignore[attr-defined]

    assert script.calls == 5
    assert result["answer"].answer == "84"
    assert result["answer"].used_tools == ["calculator"]


async def test_a_looping_model_stops_at_the_iteration_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looping = (_calculator_call(n) for n in itertools.count())
    script = _Script(looping)
    graph = _graph(monkeypatch, script, max_agent_iterations=3)

    # The last call is offered no tools; a model that calls one anyway still ends at the limit.
    state = {"messages": [HumanMessage(content="hi")]}
    with pytest.raises(AgentStepLimitError):
        await graph.ainvoke(state, context=_ALLOWED)  # type: ignore[attr-defined]

    assert script.calls == 5  # the last call is made again twice


@pytest.mark.parametrize(
    "stray",
    [
        _calculator_call(9),  # a tool it was not offered
        AIMessage("", tool_calls=[{"name": "AgentAnswer", "args": {"answer": 1}, "id": "bad"}]),
    ],
    ids=["tool-call", "invalid-answer"],
)
async def test_a_last_call_that_does_not_answer_is_made_again(
    monkeypatch: pytest.MonkeyPatch, stray: AIMessage
) -> None:
    """Two questions answered on one try ended in the step-limit error on the next (#1020, A7)."""
    script = _Script(iter([_calculator_call(0), stray, AIMessage(content="42")]))
    graph = _graph(monkeypatch, script, max_agent_iterations=2)

    result = await graph.ainvoke({"messages": [HumanMessage(content="hi")]}, context=_ALLOWED)  # type: ignore[attr-defined]

    assert script.calls == 3
    assert result["answer"].answer == "42"


async def test_the_last_allowed_model_call_is_offered_no_tools_so_it_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    offered: list[list[str]] = []

    class _Recording(StreamingFakeModel):
        def bind_tools(self, tools: Any, **kwargs: Any) -> Any:  # type: ignore[override]
            offered.append(sorted(str(factory._tool_name(tool)) for tool in tools))
            return self

    replies = [_calculator_call(0), _calculator_call(1), AIMessage(content="84")]
    monkeypatch.setattr(factory, "create_chat_model", lambda _: _Recording(messages=iter(replies)))
    graph = build_graph(Settings(env="test", max_agent_iterations=3))

    result = await graph.ainvoke({"messages": [HumanMessage(content="hi")]}, context=_ALLOWED)  # type: ignore[attr-defined]

    assert result["answer"].answer == "84"
    assert len(offered) == 3
    assert all("calculator" in names for names in offered[:2])
    assert "calculator" not in offered[2]
    assert offered[2]  # the structured answer is still offered


async def test_with_one_model_call_allowed_it_is_offered_no_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A tool result would have no model call left to answer it, so the single call answers.
    offered: list[list[str]] = []

    class _Recording(StreamingFakeModel):
        def bind_tools(self, tools: Any, **kwargs: Any) -> Any:  # type: ignore[override]
            offered.append(sorted(str(factory._tool_name(tool)) for tool in tools))
            return self

    replies = iter([AIMessage(content="84")])
    monkeypatch.setattr(factory, "create_chat_model", lambda _: _Recording(messages=replies))
    graph = build_graph(Settings(env="test", max_agent_iterations=1))

    result = await graph.ainvoke({"messages": [HumanMessage(content="hi")]}, context=_ALLOWED)  # type: ignore[attr-defined]

    assert result["answer"].answer == "84"
    assert len(offered) == 1
    assert "calculator" not in offered[0]


async def test_with_approval_tools_the_last_allowed_call_still_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A mutating tool adds an approval step after every model call (nightly eval, 2026-11):
    the budget must still reach the last allowed call, which is offered no tools and answers.
    """

    @tool
    def note_taker(text: str) -> str:
        """Save a note. This changes data outside the conversation."""
        return "saved"

    registry = ToolRegistry(
        [*builtin_registry(), ToolSpec(note_taker, "tools:note_taker", "mutating")]
    )
    replies = [*(_calculator_call(n) for n in range(7)), AIMessage(content="84")]
    script = _Script(iter(replies))
    monkeypatch.setattr(factory, "create_chat_model", lambda _: StreamingFakeModel(messages=script))
    graph = build_graph(Settings(env="test"), checkpointer=InMemorySaver(), registry=registry)
    config = {"configurable": {"thread_id": "t"}}

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="hi")]}, config, context=_ALLOWED
    )  # type: ignore[attr-defined]

    assert script.calls == 8
    assert result["answer"].answer == "84"


@dataclass
class _LastCallRequest:
    messages: list[Any]
    system_message: SystemMessage | None = field(default_factory=lambda: SystemMessage("prompt"))
    tools: list[Any] = field(default_factory=lambda: [{"name": "calculator"}])

    def override(self, **changes: Any) -> _LastCallRequest:
        return replace(self, **changes)


async def _offered(request: _LastCallRequest, limit: int = 3) -> _LastCallRequest:
    seen: list[_LastCallRequest] = []

    async def handler(r: _LastCallRequest) -> str:
        seen.append(r)
        return "reply"

    await factory.final_answer_middleware(limit).awrap_model_call(request, handler)
    return seen[0]


async def test_after_tool_calls_the_last_call_is_told_to_answer_or_say_it_could_not() -> None:
    # EVAL-03: runs ended on a plan ("Let me check the data sources") with no tools left.
    run = [HumanMessage("hi"), _calculator_call(0), ToolMessage("0", tool_call_id="c0")]
    last = await _offered(_LastCallRequest([*run, _calculator_call(1)]))
    assert last.tools == []
    assert last.system_message is not None
    assert last.system_message.text == f"prompt\n\n{factory._LAST_CALL}"
    assert "say plainly that it was not answered" in factory._LAST_CALL
    # Earlier calls, and a run whose only call is the last, are left as they are.
    earlier = await _offered(_LastCallRequest(run))
    assert earlier.tools and earlier.system_message == SystemMessage("prompt")
    only = await _offered(_LastCallRequest([HumanMessage("hi")]), limit=1)
    assert only.tools == [] and only.system_message == SystemMessage("prompt")
    bare = await _offered(_LastCallRequest([*run, _calculator_call(1)], system_message=None))
    assert bare.system_message == SystemMessage(factory._LAST_CALL)


def test_the_answer_field_says_it_is_never_a_plan() -> None:
    described = AgentAnswer.model_json_schema()["properties"]["answer"]["description"]
    assert "Never a plan or a next step" in described
