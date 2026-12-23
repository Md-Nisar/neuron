"""`APP_PROVIDER_FREE_TOOL_CHOICE`: no forced tool call when the answer is one of the tools."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
import structlog.testing
from fastapi.testclient import TestClient
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import SecretStr

from neuron_agent.api import main as api_main
from neuron_agent.api.main import app
from neuron_agent.config.settings import Settings
from neuron_agent.models import factory
from neuron_agent.schemas.agent import AgentAnswer
from neuron_agent.services.agent_service import AgentService
from neuron_agent.tools.registry import builtin_registry

_USAGE = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}


def _search(query: str) -> str:
    """Search."""
    return query


def _forced(tools: list[Any], *, free: bool, provider: str = "nvidia") -> Any:
    settings = Settings(
        env="test",
        default_model=f"{provider}:example/model",
        nvidia_api_key=SecretStr("test"),
        openai_api_key=SecretStr("test"),
        openai_compatible_base_url="http://127.0.0.1:9/v1",
        provider_free_tool_choice=free,
    )
    model = factory.create_chat_model(settings)
    bound: Any = model.bind_tools(tools, tool_choice="any")
    return bound.kwargs.get("tool_choice")


@pytest.mark.parametrize("provider", ["nvidia", "openai", "openai_compatible"])
def test_only_a_call_that_offers_the_answer_stops_being_forced(provider: str) -> None:
    assert not Settings(env="test").provider_free_tool_choice
    for tools in ([_search, AgentAnswer], [AgentAnswer]):
        assert _forced(tools, free=False, provider=provider) == "required"
        assert _forced(tools, free=True, provider=provider) is None
    # A step that requires a search or a query offers no answer, and still forces the call.
    assert _forced([_search], free=True, provider=provider) == "required"


def test_the_second_request_exists_only_with_the_setting_and_sits_inside_the_data_step() -> None:
    def kinds(**settings: Any) -> list[str]:
        made = factory.agent_middleware(Settings(env="test", **settings), builtin_registry())
        return [type(m).__name__ for m in made]

    assert "_AnswerAsToolMiddleware" not in kinds()
    on = kinds(provider_free_tool_choice=True)
    assert on.index("_DataAfterSearchMiddleware") < on.index("_AnswerAsToolMiddleware")
    assert on.index("_ToolAuthorizationMiddleware") < on.index("_AnswerAsToolMiddleware")


def _text(text: str) -> AIMessage:
    return AIMessage(content=text, usage_metadata=_USAGE)  # type: ignore[arg-type]


def _answer(text: str, **args: Any) -> AIMessage:
    call = {
        "name": "AgentAnswer",
        "args": {"answer": text, "confidence": 0.9, **args},
        "id": "a1",
    }
    return AIMessage(content="", tool_calls=[call], usage_metadata=_USAGE)  # type: ignore[arg-type]


def _post(monkeypatch: pytest.MonkeyPatch, **settings: Any) -> tuple[Any, list[Any]]:
    monkeypatch.setattr(api_main, "service", AgentService(Settings(env="test", **settings)))
    with structlog.testing.capture_logs() as logs:
        response = TestClient(app).post("/v1/agent/invoke", json={"message": "hello"})
    return response, logs


def _tokens(logs: list[Any]) -> int:
    [usage] = [log for log in logs if log["event"] == "model_token_usage"]
    return int(usage["provider_tokens"])


def test_a_plain_text_reply_is_asked_for_once_more_and_both_are_charged(
    stream_replies: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    stream_replies(_text("I cannot do that."), _answer("I cannot do that.", refused=True))

    response, logs = _post(monkeypatch, provider_free_tool_choice=True)

    assert response.status_code == 200
    # The flag plain text cannot carry.
    assert (response.json()["answer"], response.json()["refused"]) == ("I cannot do that.", True)
    assert _tokens(logs) == 2 * _USAGE["total_tokens"]


def test_a_second_plain_text_reply_leaves_the_first_as_the_answer(
    stream_replies: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    model = stream_replies(_text("Paris."), _text("As I said."), _answer("never reached"))

    response, logs = _post(monkeypatch, provider_free_tool_choice=True)

    assert (response.status_code, response.json()["answer"]) == (200, "Paris.")
    assert len(list(model.messages)) == 1
    assert _tokens(logs) == 2 * _USAGE["total_tokens"]


def test_without_the_setting_a_plain_text_reply_is_not_asked_again(
    stream_replies: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    model = stream_replies(_text("Paris."), _answer("never reached"))

    response, _ = _post(monkeypatch)

    assert response.json()["answer"] == "Paris."
    assert len(list(model.messages)) == 1


def _request() -> Any:
    from types import SimpleNamespace

    return ModelRequest(
        model=None,  # type: ignore[arg-type]
        messages=[HumanMessage("hi")],
        tools=[{"name": "x"}],
        response_format=AgentAnswer,  # type: ignore[arg-type]
        runtime=SimpleNamespace(context=None),  # type: ignore[arg-type]
    )


@pytest.mark.anyio
async def test_the_second_request_offers_no_other_tool_and_leaves_the_first_request_alone() -> None:
    request, seen = _request(), []
    broken: Any = {"name": "data_ask", "args": "{", "id": "b", "error": None}

    async def handler(asked: Any) -> Any:
        seen.append(asked)
        if len(seen) == 1:
            first = AIMessage("Paris.", invalid_tool_calls=[broken])
            return ModelResponse(result=[first])
        return ModelResponse(
            result=[_answer("Paris.")],
            structured_response=AgentAnswer(answer="Paris.", confidence=0.9),
        )

    middleware = factory.answer_as_tool_middleware()
    response = await middleware.awrap_model_call(request, handler)

    assert response.structured_response.confidence == 0.9  # type: ignore[union-attr]
    assert [len(r.tools) for r in seen] == [1, 0]
    assert [m.text for m in seen[1].messages[:2]] == ["hi", "Paris."]
    # No tool message answers a broken call, so it is not sent back.
    assert not seen[1].messages[1].invalid_tool_calls
    assert len(request.messages) == 1

    # A step that forces a search offers no answer: its reply is that step's to judge.
    seen.clear()
    await middleware.awrap_model_call(request.override(response_format=None), handler)
    assert len(seen) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("fails", [True, False])
async def test_plain_text_twice_or_a_failed_second_request_still_counts_as_an_answer(
    fails: bool,
) -> None:
    # The steps that require a data or table query act only on an answer.
    calls = 0

    async def handler(_: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2 and fails:
            raise TimeoutError
        return ModelResponse(result=[_text("I'll query the table.")])

    response: Any = await factory.answer_as_tool_middleware().awrap_model_call(_request(), handler)

    assert response.structured_response.answer == "I'll query the table."
    assert calls == 2


def test_a_failed_second_request_keeps_the_first_reply_and_charges_it(
    stream_replies: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    stream_replies(_text("Paris."))  # a second call finds no reply and raises

    response, logs = _post(monkeypatch, provider_free_tool_choice=True)

    assert (response.status_code, response.json()["answer"]) == (200, "Paris.")
    assert any(log["event"] == "structured_answer_request_failed" for log in logs)
    assert _tokens(logs) == _USAGE["total_tokens"]


def _call(text: str = "") -> AIMessage:
    call: Any = {"name": "x", "args": {}, "id": "c1"}
    return AIMessage(text, tool_calls=[call])


@pytest.mark.anyio
async def test_a_call_on_the_last_step_is_asked_again_and_never_run() -> None:
    # The last step offers no tools; unforced, a live model called one anyway and the run had
    # no answer.
    last = _request().override(tools=[])
    structured = ModelResponse(
        result=[_answer("Unknown.")],
        structured_response=AgentAnswer(answer="Unknown.", confidence=0.9),
    )
    for replies, expected in (
        ([ModelResponse(result=[_call()]), structured], "Unknown."),
        ([ModelResponse(result=[_call()]), ModelResponse(result=[_text("No.")])], "No."),
        ([ModelResponse(result=[_call("So far.")]), ModelResponse(result=[_call()])], "So far."),
        # Text beside the stray call is often only a plan.
        (
            [ModelResponse(result=[_call("Let me see.")]), ModelResponse(result=[_text("No.")])],
            "No.",
        ),
    ):
        left = iter(replies)

        async def handler(_: Any, left: Any = left) -> Any:
            return next(left)

        response: Any = await factory.answer_as_tool_middleware().awrap_model_call(last, handler)

        assert response.structured_response.answer == expected
        assert not any(c["name"] == "x" for c in response.result[0].tool_calls)


@pytest.mark.anyio
async def test_a_call_to_an_offered_tool_is_left_alone() -> None:
    calls = 0

    async def handler(_: Any) -> Any:
        nonlocal calls
        calls += 1
        return ModelResponse(result=[_call("Let me check.")])

    response: Any = await factory.answer_as_tool_middleware().awrap_model_call(_request(), handler)

    assert (calls, len(response.result[0].tool_calls)) == (1, 1)


@pytest.mark.anyio
async def test_no_unoffered_call_is_run_beside_the_answer_or_without_one() -> None:
    last = _request().override(tools=[])
    both = _answer("Unknown.")
    both.tool_calls.append(_call().tool_calls[0])
    structured = AgentAnswer(answer="Unknown.", confidence=0.9)

    async def run(*replies: Any) -> Any:
        left = iter(replies)

        async def handler(_: Any) -> Any:
            return next(left)

        return await factory.answer_as_tool_middleware().awrap_model_call(last, handler)

    stray = ModelResponse(result=[_call()])
    answered = await run(stray, ModelResponse(result=[both], structured_response=structured))
    assert [c["name"] for c in answered.result[0].tool_calls] == ["AgentAnswer"]
    assert answered.structured_response == structured
    # Two replies with no text: an empty reply, which the empty-reply retry asks for again.
    neither = await run(stray, stray)
    assert (neither.result[0].tool_calls, neither.structured_response) == ([], None)


@pytest.mark.anyio
async def test_a_second_reply_that_does_not_parse_is_charged() -> None:
    from types import SimpleNamespace

    from langchain.agents.structured_output import StructuredOutputValidationError

    from neuron_agent.security.authorization import AuthorizationContext, TokenUsageAccumulator

    usage = TokenUsageAccumulator()
    context = AuthorizationContext(frozenset(), usage=usage)
    request = _request().override(runtime=SimpleNamespace(context=context))
    calls = 0

    async def handler(_: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise StructuredOutputValidationError("AgentAnswer", ValueError("bad"), _text("{"))
        return ModelResponse(result=[_text("Paris.")])

    response: Any = await factory.answer_as_tool_middleware().awrap_model_call(request, handler)

    assert response.structured_response.answer == "Paris."
    # The reply that is kept is charged by the layer outside, once.
    assert usage.total_tokens == _USAGE["total_tokens"]
