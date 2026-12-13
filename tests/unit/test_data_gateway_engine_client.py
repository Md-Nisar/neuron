"""The engine's model client (DG-01.09): retries stay inside the one timeout of a call."""

from __future__ import annotations

from typing import Any

import httpx
import openai
import pytest

from neuron_agent.data_gateway.engine import (
    EngineTimeout,
    OpenAICompatible,
    abandon_budget,
    one_budget,
)

_REQUEST = httpx.Request("POST", "https://models.test/v1/chat/completions")


def _error(kind: type[openai.APIStatusError], code: int) -> openai.APIStatusError:
    return kind("refused", response=httpx.Response(code, request=_REQUEST), body=None)


class _Reply:
    def __init__(self, text: str) -> None:
        message = type("M", (), {"content": text})
        self.choices = [type("C", (), {"message": message})]


class _Client:
    """Stands in for `OpenAI`: each call takes the next outcome and records its timeout."""

    def __init__(self, outcomes: list[Any], clock: list[float]) -> None:
        self.outcomes, self.timeouts, self.clock = outcomes, [], clock
        self.extra: list[Any] = []
        self.chat = type("Chat", (), {"completions": self})()

    def with_options(self, *, timeout: float) -> _Client:
        self.timeouts.append(timeout)
        return self

    def create(self, **kwargs: Any) -> _Reply:
        self.extra.append(kwargs.get("extra_body"))
        self.clock[0] += 1.0  # every attempt takes a second
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _Reply(outcome)


def _engine(
    outcomes: list[Any], timeout: float = 30.0, reasoning_off: bool = False
) -> tuple[OpenAICompatible, _Client, list[float]]:
    now, pauses = [0.0], []

    def sleep(seconds: float) -> None:
        pauses.append(seconds)
        now[0] += seconds

    engine = OpenAICompatible(
        base_url="https://models.test/v1",
        model="m",
        api_key="k",
        timeout=timeout,
        reasoning_off=reasoning_off,
        sleep=sleep,
        clock=lambda: now[0],
    )
    client = _Client(outcomes, now)
    engine._client = client  # type: ignore[assignment]
    return engine, client, pauses


def test_a_rate_limit_is_retried_and_the_answer_returned() -> None:
    engine, client, pauses = _engine([_error(openai.RateLimitError, 429), "SELECT 1"])

    assert engine("q") == "SELECT 1"
    assert pauses == [1.0]
    # The second attempt gets only what is left of the call's one timeout.
    assert client.timeouts == [30.0, 28.0]


def test_reasoning_off_asks_every_attempt_not_to_think() -> None:
    engine, client, _ = _engine([_error(openai.RateLimitError, 429), "ok"], reasoning_off=True)

    assert engine("q") == "ok"
    assert client.extra == [{"chat_template_kwargs": {"enable_thinking": False}}] * 2


def test_by_default_nothing_extra_is_sent() -> None:
    engine, client, _ = _engine(["ok"])

    assert engine("q") == "ok"
    assert client.extra == [None]


def test_server_errors_and_lost_connections_are_retried() -> None:
    lost = openai.APIConnectionError(request=_REQUEST)
    engine, _, pauses = _engine([_error(openai.InternalServerError, 503), lost, "ok"])

    assert engine("q") == "ok"
    assert pauses == [1.0, 2.0]


def test_retries_stop_before_the_deadline_and_the_error_is_raised() -> None:
    engine, client, pauses = _engine([_error(openai.RateLimitError, 429)] * 10, timeout=30.0)

    with pytest.raises(openai.RateLimitError):
        engine("q")
    # 1 s per attempt plus 1, 2, 4 and 8 s of waiting; a fifth wait would leave under 5 s.
    assert pauses == [1.0, 2.0, 4.0, 8.0]
    assert client.clock[0] <= 30.0
    assert all(t > 0 for t in client.timeouts)


@pytest.mark.parametrize(
    ("kind", "code"),
    [(openai.BadRequestError, 400), (openai.AuthenticationError, 401), (openai.NotFoundError, 404)],
)
def test_other_errors_fail_at_once(kind: type[openai.APIStatusError], code: int) -> None:
    engine, _, pauses = _engine([_error(kind, code), "never"])

    with pytest.raises(kind):
        engine("q")
    assert pauses == []


def test_one_requests_model_calls_share_one_timeout() -> None:
    """DG-02.12: `ask` checks the user's own words, then proposes. Each call had its own 30 s,
    so a rate-limited request outlasted the agent's 60 s wait and was reported unavailable."""
    engine, client, _ = _engine(["first", "second"], timeout=30.0)

    with one_budget():
        assert engine("q") == "first"
        client.clock[0] += 20.0  # e.g. the value check's lookups
        assert engine("q") == "second"
    # The second call gets what is left of the request's 30 s, not 30 s of its own.
    assert client.timeouts == [30.0, 9.0]


def test_a_spent_budget_refuses_the_next_call_as_a_timeout_unsent() -> None:
    engine, client, _ = _engine(["first", "never"], timeout=30.0)

    with one_budget():
        engine("q")
        client.clock[0] += 29.0  # the request's 30 s are spent
        with pytest.raises(EngineTimeout):
            engine("q")
    assert client.outcomes == ["never"]


def test_an_attempt_timing_out_at_the_deadline_is_a_timeout() -> None:
    timed_out = openai.APITimeoutError(request=_REQUEST)
    engine, _, _ = _engine([timed_out] * 10, timeout=30.0)

    with pytest.raises(EngineTimeout):
        engine("q")


def test_without_a_budget_each_call_keeps_its_own_timeout() -> None:
    engine, client, _ = _engine(["first", "second"], timeout=30.0)

    engine("q")
    client.clock[0] += 20.0
    engine("q")
    assert client.timeouts == [30.0, 30.0]


def test_a_short_timeout_still_lets_a_second_call_use_what_is_left() -> None:
    # A timeout under the 5 s a retry needs must not refuse every request's second call.
    engine, client, _ = _engine(["first", "second"], timeout=3.0)

    with one_budget():
        engine("q")
        assert engine("q") == "second"
    assert client.timeouts == [3.0, 2.0]


def test_an_abandoned_call_makes_no_further_attempt() -> None:
    """DG-02.13: once `ask` has refused on the user's words, the proposal running beside it is
    never read, so a rate-limited attempt is not retried and no new call is sent."""
    engine, client, pauses = _engine([_error(openai.RateLimitError, 429), "never"], timeout=30.0)

    def abandon_while_waiting(seconds: float) -> None:
        pauses.append(seconds)
        abandon_budget()

    engine._sleep = abandon_while_waiting
    with one_budget():
        with pytest.raises(EngineTimeout):
            engine("q")
        with pytest.raises(EngineTimeout):
            engine("q")
    assert client.outcomes == ["never"]
    assert pauses == [1.0]


def test_the_callers_wait_caps_the_requests_model_calls() -> None:
    """DG-10: no model call outlives the agent's wait for the reply."""
    engine, client, _ = _engine(["first", "never"], timeout=45.0)

    with one_budget(limit_seconds=10.0):
        assert engine("q") == "first"
        client.clock[0] += 9.0  # 10 s spent: the caller has stopped waiting
        with pytest.raises(EngineTimeout):
            engine("q")
    assert client.timeouts == [10.0]
    assert client.outcomes == ["never"]


def test_a_longer_wait_leaves_the_engines_own_timeout() -> None:
    engine, client, _ = _engine(["first"], timeout=30.0)
    with one_budget(limit_seconds=58.0):
        engine("q")
    assert client.timeouts == [30.0]


@pytest.mark.parametrize(
    ("header", "limit"),
    [
        (None, None),
        ("60000", 58.0),
        ("1500", 1.0),  # a short wait still allows one second
        ("9999999", 598.0),  # capped at 600 s, less the margin
        ("-5", None),
        ("1e3", None),
        ("1234567890", None),
        ("6\u00b2", None),  # a digit `int` cannot read
        ("\u0661\u0662", None),  # Arabic-Indic digits
    ],
)
def test_the_deadline_header_is_read_strictly(header: str | None, limit: float | None) -> None:
    from neuron_agent.data_gateway.app import _limit

    assert _limit(header) == limit
