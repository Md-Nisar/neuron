from __future__ import annotations

from typing import Any, cast

import httpx2
import openai
import pytest
import structlog.testing
from langchain.agents.structured_output import StructuredOutputValidationError
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError

from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import (
    AgentExecutionError,
    AgentStepLimitError,
    ConfigurationError,
    ProviderError,
    ProviderTimeoutError,
    RateLimitError,
)
from neuron_agent.errors.base import StructuredOutputError as AppStructuredOutputError
from neuron_agent.graphs.main_graph import build_graph, call_agent, graph
from neuron_agent.schemas.agent import AgentAnswer
from neuron_agent.state.main import MainGraphState

pytestmark = pytest.mark.anyio

_REQUEST = httpx2.Request("POST", "https://api.openai.com/v1/chat/completions")


class FakeAgent:
    async def ainvoke(
        self, _: dict[str, object], *, config: dict[str, object]
    ) -> dict[str, object]:
        assert config["recursion_limit"] == 16
        assert str(config["run_id"]) == "12345678-1234-5678-1234-567812345678"
        return {
            "messages": [
                *_state()["messages"],
                AIMessage(content="", tool_calls=[_call("calculator", "call-1")]),
                ToolMessage(content="4", tool_call_id="call-1"),
                AIMessage(content="4"),
            ],
            "structured_response": AgentAnswer(
                answer="4", used_tools=["calculator"], confidence=1.0
            ),
        }


def _call(name: str, call_id: str) -> dict[str, Any]:
    return {"name": name, "args": {}, "id": call_id}


class ScriptedAgent:
    def __init__(self, result: dict[str, object]) -> None:
        self._result = result

    async def ainvoke(
        self, inputs: dict[str, Any], *, config: dict[str, object]
    ) -> dict[str, object]:
        return {
            **self._result,
            "messages": [*inputs["messages"], *cast("list[Any]", self._result["messages"])],
        }


class RawTextAgent:
    async def ainvoke(
        self, _: dict[str, object], *, config: dict[str, object]
    ) -> dict[str, object]:
        return {"messages": [AIMessage(content="raw text answer")]}


class FailingAgent:
    def __init__(self, error: Exception) -> None:
        self._error = error

    async def ainvoke(
        self, _: dict[str, object], *, config: dict[str, object]
    ) -> dict[str, object]:
        raise self._error


def _state() -> MainGraphState:
    return {
        "messages": [HumanMessage(content="2+2")],
        "request_id": "request-1",
        "thread_id": "thread-1",
        "run_id": "12345678-1234-5678-1234-567812345678",
    }


async def test_call_agent_uses_structured_response() -> None:
    result = await call_agent(_state(), agent=FakeAgent())
    assert result["answer"].answer == "4"
    assert result["answer"].used_tools == ["calculator"]


async def test_call_agent_falls_back_to_raw_text_when_structured_response_missing() -> None:
    result = await call_agent(_state(), agent=RawTextAgent())
    assert result["answer"].answer == "raw text answer"
    assert result["answer"].used_tools == []
    assert result["answer"].confidence == 0.5


async def test_refusal_and_clarification_flags_survive_and_default_to_false() -> None:
    flagged = AgentAnswer(
        answer="No.", confidence=0.4, refused=True, clarification_needed=True, used_tools=["x"]
    )
    agent = ScriptedAgent({"messages": [AIMessage(content="No.")], "structured_response": flagged})
    answer = (await call_agent(_state(), agent=agent))["answer"]
    assert (answer.refused, answer.clarification_needed, answer.used_tools) == (True, True, [])

    # A model that omits the flags, or raw text without structured output, means "not set".
    assert AgentAnswer.model_validate({"answer": "a", "confidence": 0.5}).refused is False
    raw = (await call_agent(_state(), agent=RawTextAgent()))["answer"]
    assert (raw.refused, raw.clarification_needed) == (False, False)


@pytest.mark.parametrize("content", ["", "   "])
async def test_call_agent_rejects_an_empty_raw_text_answer(content: str) -> None:
    agent = ScriptedAgent({"messages": [AIMessage(content=content)]})
    state = _state()
    with pytest.raises(AppStructuredOutputError):
        await call_agent(state, agent=agent)


async def test_used_tools_come_from_the_tool_calls_that_ran_not_the_model() -> None:
    agent = ScriptedAgent(
        {
            "messages": [
                AIMessage(
                    content="",
                    tool_calls=[_call("calculator", "c1"), _call("utc_now", "c2")],
                ),
                ToolMessage(content="4", tool_call_id="c1"),
                ToolMessage(content="denied", tool_call_id="c2", status="error"),
                AIMessage(content="", tool_calls=[_call("calculator", "c3")]),
                ToolMessage(content="9", tool_call_id="c3"),
                AIMessage(content="", tool_calls=[_call("AgentAnswer", "c4")]),
                ToolMessage(content="Returning structured response", tool_call_id="c4"),
            ],
            "structured_response": AgentAnswer(
                answer="4", used_tools=["AgentAnswer", "utc_now"], confidence=1.0
            ),
        }
    )
    result = await call_agent(_state(), agent=agent)
    assert result["answer"].used_tools == ["calculator"]


async def test_used_tools_ignore_tool_calls_from_earlier_turns() -> None:
    state = _state()
    state["messages"] = [
        HumanMessage(content="first"),
        AIMessage(content="", tool_calls=[_call("calculator", "old")]),
        ToolMessage(content="2", tool_call_id="old"),
        AIMessage(content="2"),
        HumanMessage(content="thanks"),
    ]
    agent = ScriptedAgent({"messages": [AIMessage(content="You're welcome.")]})
    result = await call_agent(state, agent=agent)
    assert result["answer"].used_tools == []


async def test_call_agent_wraps_rate_limit_error() -> None:
    response = httpx2.Response(status_code=429, request=_REQUEST)
    error = openai.RateLimitError("rate limited", response=response, body=None)
    state = _state()
    agent = FailingAgent(error)
    with pytest.raises(RateLimitError):
        await call_agent(state, agent=agent)


async def test_call_agent_wraps_timeout_error() -> None:
    error = openai.APITimeoutError(request=_REQUEST)
    state = _state()
    agent = FailingAgent(error)
    with pytest.raises(ProviderTimeoutError):
        await call_agent(state, agent=agent)


async def test_call_agent_wraps_authentication_error() -> None:
    response = httpx2.Response(status_code=401, request=_REQUEST)
    error = openai.AuthenticationError("bad key", response=response, body=None)
    state = _state()
    agent = FailingAgent(error)
    with pytest.raises(ConfigurationError):
        await call_agent(state, agent=agent)


async def test_call_agent_wraps_generic_provider_error() -> None:
    error = openai.APIConnectionError(request=_REQUEST)
    state = _state()
    agent = FailingAgent(error)
    with pytest.raises(ProviderError):
        await call_agent(state, agent=agent)


async def test_call_agent_wraps_recursion_limit_error() -> None:
    error = GraphRecursionError("Recursion limit of 5 reached")
    state = _state()
    agent = FailingAgent(error)
    with pytest.raises(AgentStepLimitError):
        await call_agent(state, agent=agent)


async def test_call_agent_wraps_structured_output_error() -> None:
    error = StructuredOutputValidationError(
        tool_name="AgentAnswer",
        source=ValueError("bad structured output"),
        ai_message=AIMessage(content="not structured"),
    )
    state = _state()
    agent = FailingAgent(error)
    with pytest.raises(AppStructuredOutputError):
        await call_agent(state, agent=agent)


async def test_call_agent_logs_correlation_ids_model_and_latency_on_success() -> None:
    with structlog.testing.capture_logs() as logs:
        await call_agent(_state(), agent=FakeAgent())

    completed = next(log for log in logs if log["event"] == "agent_execution_completed")
    assert completed["request_id"] == "request-1"
    assert completed["thread_id"] == "thread-1"
    assert completed["run_id"] == "12345678-1234-5678-1234-567812345678"
    assert completed["model"]
    assert completed["retry_count"] == 0
    assert completed["duration_ms"] >= 0


async def test_call_agent_logs_correlation_ids_error_type_and_retry_count_on_failure() -> None:
    with structlog.testing.capture_logs() as logs:
        state = _state()
        agent = FailingAgent(RuntimeError("boom"))
        with pytest.raises(AgentExecutionError):
            await call_agent(state, agent=agent)

    failed = next(log for log in logs if log["event"] == "agent_execution_failed")
    assert failed["request_id"] == "request-1"
    assert failed["thread_id"] == "thread-1"
    assert failed["run_id"] == "12345678-1234-5678-1234-567812345678"
    assert failed["model"]
    assert failed["error_type"] == "RuntimeError"
    assert failed["retry_count"] == 0
    assert failed["duration_ms"] >= 0


async def test_call_agent_wraps_unexpected_error() -> None:
    state = _state()
    agent = FailingAgent(RuntimeError("boom"))
    with pytest.raises(AgentExecutionError):
        await call_agent(state, agent=agent)


def test_exported_agent_server_graph_has_no_checkpointer() -> None:
    assert graph.checkpointer is None


async def test_build_graph_with_checkpointer_persists_state() -> None:
    saver = InMemorySaver()
    compiled = build_graph(Settings(env="test", openai_api_key=None), checkpointer=saver)
    config = {"configurable": {"thread_id": "thread-1"}}
    await compiled.ainvoke(_state(), config=config)
    snapshot = await compiled.aget_state(config)
    assert snapshot.values["answer"].answer
    assert len(snapshot.values["messages"]) == 2


async def test_user_message_and_answer_are_committed_together(echo_agent: Any) -> None:
    compiled = build_graph(Settings(env="test"), checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "thread-1"}}
    turn = {**_state(), "messages": [], "user_message": "hello"}
    result = await compiled.ainvoke(turn, config=config)

    assert [type(m) for m in result["messages"]] == [HumanMessage, AIMessage]
    assert result["user_message"] is None
    # The agent saw the new user turn even though it was not yet in persisted history.
    assert [m.content for m in echo_agent.calls[0]] == ["hello"]


async def test_failed_run_does_not_commit_user_message(echo_agent: Any) -> None:
    compiled = build_graph(Settings(env="test"), checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "thread-1"}}
    echo_agent.fail_next = True
    state = {**_state(), "messages": [], "user_message": "lost"}
    with pytest.raises(AgentExecutionError):
        await compiled.ainvoke(state, config=config)

    snapshot = await compiled.aget_state(config)
    assert snapshot.values["messages"] == []


async def test_messages_input_without_user_message_still_supported(echo_agent: Any) -> None:
    # Agent Server / LangGraph Studio send the user turn inside `messages`.
    compiled = build_graph(Settings(env="test"))
    result = await compiled.ainvoke(_state())

    assert [type(m) for m in result["messages"]] == [HumanMessage, AIMessage]
    assert result["answer"].answer == "2+2"


async def test_agent_server_input_without_correlation_ids_runs(echo_agent: Any) -> None:
    # Regression: Agent Server / LangGraph Studio send only `messages`. A missing run_id
    # crashed agent_invocation_config (uuid.UUID(None)), failing every Agent Server run.
    compiled = build_graph(Settings(env="test"))
    result = await compiled.ainvoke({"messages": [HumanMessage(content="hi")]})
    assert result["answer"].answer == "hi"
