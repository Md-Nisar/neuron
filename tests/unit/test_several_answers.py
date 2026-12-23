"""A reply that holds several answers still answers (#850)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
import structlog.testing
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from neuron_agent.api import main as api_main
from neuron_agent.api.main import app
from neuron_agent.config.settings import Settings
from neuron_agent.services.agent_service import AgentService


def _answer(text: str, call_id: str, confidence: float = 0.9) -> dict[str, Any]:
    args = {"answer": text, "used_tools": [], "confidence": confidence}
    return {"name": "AgentAnswer", "args": args, "id": call_id}


def _sum(expression: str, call_id: str) -> dict[str, Any]:
    return {"name": "calculator", "args": {"expression": expression}, "id": call_id}


def _reply(*calls: dict[str, Any]) -> AIMessage:
    return AIMessage(content="", tool_calls=list(calls))


@pytest.fixture
def ask(monkeypatch: pytest.MonkeyPatch) -> Callable[[], tuple[Any, list[Any]]]:
    def post() -> tuple[Any, list[Any]]:
        monkeypatch.setattr(api_main, "service", AgentService(Settings(env="test")))
        with structlog.testing.capture_logs() as logs:
            response = TestClient(app).post("/v1/agent/invoke", json={"message": "hello"})
        return response, logs

    return post


def _ran(logs: list[Any]) -> int:
    return sum(log["event"] == "tool_call_succeeded" for log in logs)


def test_the_first_of_many_answers_in_one_reply_is_the_answer(
    stream_replies: Callable[..., Any], ask: Callable[[], tuple[Any, list[Any]]]
) -> None:
    model = stream_replies(
        _reply(_answer("Tokyo.", "a0"), *(_answer("Tokyo!", f"a{n}") for n in range(1, 31))),
        _reply(_answer("never reached", "x")),
    )

    response, logs = ask()

    assert response.status_code == 200
    assert response.json()["answer"] == "Tokyo."
    assert len(list(model.messages)) == 1  # no second call was needed
    assert [log["dropped"] for log in logs if log["event"] == "extra_answers_dropped"] == [30]


def test_repeated_answers_beside_a_tool_call_still_wait_for_its_result(
    stream_replies: Callable[..., Any], ask: Callable[[], tuple[Any, list[Any]]]
) -> None:
    stream_replies(
        _reply(_sum("1+1", "t"), *(_answer("Too early.", f"a{n}") for n in range(5))),
        _reply(_answer("2.", "b")),
    )

    response, logs = ask()

    assert response.json()["answer"] == "2."
    assert _ran(logs) == 1


def test_a_reply_of_many_invalid_answers_is_one_failed_attempt(
    stream_replies: Callable[..., Any], ask: Callable[[], tuple[Any, list[Any]]]
) -> None:
    stream_replies(
        _reply(*(_answer("bad", f"a{n}", confidence=7.0) for n in range(31))),
        _reply(_answer("Tokyo.", "b")),
    )

    response, _ = ask()

    assert response.status_code == 200
    assert response.json()["answer"] == "Tokyo."
