from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import anyio
import httpx
import pytest
import structlog.testing
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langgraph.errors import GraphRecursionError
from tests.conftest import StreamingFakeModel

from neuron_agent.api import main as api_main
from neuron_agent.api.main import app
from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import RateLimitError
from neuron_agent.graphs import main_graph
from neuron_agent.models import factory
from neuron_agent.schemas.agent import AgentAnswer, AgentRequest
from neuron_agent.security.output_policy import UNCONFIRMED_FIGURES
from neuron_agent.security.rate_limiter import InMemoryTokenBucketRateLimiter
from neuron_agent.services.agent_service import AgentService
from neuron_agent.services.streaming import AnswerTokenExtractor, StreamEvent, tool_call_names

pytestmark = pytest.mark.anyio

_ANSWER_JSON = '{"answer": "Hello there world", "used_tools": [], "confidence": 0.9}'


async def _collect(service: AgentService, request: AgentRequest) -> list[StreamEvent]:
    run = await service.prepare(request)
    return [event async for event in service.stream(run)]


def _names(events: list[StreamEvent]) -> list[str]:
    return [event.event for event in events]


def _text(events: list[StreamEvent]) -> str:
    return "".join(event.data["text"] for event in events if event.event == "token")


# --- token extraction -------------------------------------------------------------


def _chunks(text: str, size: int = 3, message_id: str = "m1") -> Iterator[AIMessageChunk]:
    for i in range(0, len(text), size):
        yield AIMessageChunk(content=text[i : i + size], id=message_id)


def test_extractor_emits_only_the_growth_of_the_json_answer_field() -> None:
    extractor = AnswerTokenExtractor()
    deltas = [extractor.feed(chunk) for chunk in _chunks(_ANSWER_JSON)]
    assert "".join(deltas) == "Hello there world"
    assert all("{" not in delta and "confidence" not in delta for delta in deltas)


@pytest.mark.parametrize("fence", ["```json\n", "```\n", "\n```json\n"])
def test_extractor_strips_a_markdown_fence_around_the_json_answer(fence: str) -> None:
    extractor = AnswerTokenExtractor()
    deltas = [extractor.feed(chunk) for chunk in _chunks(fence + _ANSWER_JSON + "\n```")]
    assert "".join(deltas) == "Hello there world"
    assert all("`" not in delta and "{" not in delta for delta in deltas)


def test_extractor_decodes_escapes_split_across_chunks() -> None:
    text = 'Say \\"hi\\"\\n caf\\u00e9 \\ud83d\\ude00 \\\\ done'
    document = '{"confidence": 0.9, "answer": "' + text + '", "used_tools": []}'
    for size in (1, 2, 5):
        extractor = AnswerTokenExtractor()
        deltas = [extractor.feed(chunk) for chunk in _chunks(document, size=size)]
        assert "".join(deltas) == json.loads(document)["answer"], size


def test_extractor_work_does_not_grow_with_the_document(monkeypatch: pytest.MonkeyPatch) -> None:
    """Malformed output after the answer must not be re-read on every chunk (CWE-407)."""
    decoded: list[int] = []
    real_loads = json.loads

    def counting_loads(text: str, **kwargs: Any) -> Any:
        decoded.append(len(text))
        return real_loads(text, **kwargs)

    monkeypatch.setattr("neuron_agent.services.streaming.json.loads", counting_loads)
    document = '{"answer": "Hello", "confidence": ' + "]" * 20_000
    extractor = AnswerTokenExtractor()
    deltas = [extractor.feed(chunk) for chunk in _chunks(document, size=4)]

    assert "".join(deltas) == "Hello"
    assert sum(decoded) < 100


def test_extractor_passes_plain_text_through() -> None:
    extractor = AnswerTokenExtractor()
    assert "".join(extractor.feed(c) for c in _chunks("plain answer")) == "plain answer"


def test_extractor_reads_structured_output_tool_arguments_only() -> None:
    extractor = AnswerTokenExtractor()
    calculator = AIMessageChunk(
        content="",
        id="m1",
        tool_call_chunks=[{"name": "calculator", "args": '{"expr', "id": "c1", "index": 0}],
    )
    calculator_more = AIMessageChunk(
        content="",
        id="m1",
        tool_call_chunks=[{"name": None, "args": 'ession": "2+2"}', "id": None, "index": 0}],
    )
    answer = AIMessageChunk(
        content="",
        id="m2",
        tool_call_chunks=[
            {"name": "AgentAnswer", "args": '{"answer": "4"', "id": "c2", "index": 0}
        ],
    )
    assert extractor.feed(calculator) == ""
    assert extractor.feed(calculator_more) == ""
    assert extractor.feed(answer) == "4"


def test_tool_call_names_exclude_structured_output_and_continuations() -> None:
    chunk = AIMessageChunk(
        content="",
        tool_call_chunks=[
            {"name": "calculator", "args": "", "id": "c1", "index": 0},
            {"name": "AgentAnswer", "args": "", "id": "c2", "index": 1},
            {"name": None, "args": "{}", "id": None, "index": 0},
        ],
    )
    assert tool_call_names(chunk) == ["calculator"]


# --- service event sequence -------------------------------------------------------


async def test_stream_emits_run_started_tokens_final_done(stream_replies: Any) -> None:
    stream_replies(
        AIMessage(content="a plain streamed answer that is long enough to stream before the end")
    )
    service = AgentService(Settings(env="test"))
    events = await _collect(service, AgentRequest(message="hi"))

    names = _names(events)
    assert names[0] == "run_started"
    assert names[-2:] == ["final", "done"]
    assert set(names[1:-2]) == {"token"}
    assert len(names) > 4  # streamed incrementally, not as one block
    final = events[-2].data
    assert (
        _text(events)
        == final["answer"]
        == "a plain streamed answer that is long enough to stream before the end"
    )
    assert final["thread_id"] == events[0].data["thread_id"]
    assert final["request_id"] == events[0].data["request_id"]
    assert final["run_id"] == events[0].data["run_id"]
    assert uuid.UUID(final["run_id"]).version == 4


async def test_stream_structured_output_tool_call_yields_answer_tokens(
    stream_replies: Any,
) -> None:
    tool_call = {"name": "AgentAnswer", "args": json.loads(_ANSWER_JSON), "id": "c1"}
    stream_replies(AIMessage(content="", tool_calls=[tool_call]))
    events = await _collect(AgentService(Settings(env="test")), AgentRequest(message="hi"))

    final = events[-2]
    assert final.event == "final"
    assert final.data["answer"] == "Hello there world"
    assert final.data["confidence"] == 0.9
    assert _text(events) == "Hello there world"
    assert "tool_call" not in _names(events)


async def test_stream_reports_tool_calls_by_name_only(stream_replies: Any) -> None:
    calculator = {"name": "calculator", "args": {"expression": "6*7"}, "id": "c1"}
    stream_replies(
        AIMessage(content="", tool_calls=[calculator]),
        AIMessage(content="It is 42"),
    )
    events = await _collect(AgentService(Settings(env="test")), AgentRequest(message="6*7?"))

    tool_events = [event for event in events if event.event == "tool_call"]
    assert [event.data for event in tool_events] == [{"name": "calculator"}]
    assert "6*7" not in json.dumps([event.data for event in events if event.event != "final"])
    assert events[-2].data["answer"] == "It is 42"


_DRAFT = "You may work abroad for up to 30 working days a year with approval in advance."
_ANSWER = "You may work from another country for up to 30 working days per calendar year."


class _ScriptedGraph:
    """Yields scripted model chunks, then the agent node's answer, as `graph.astream` does."""

    final = _ANSWER

    def __init__(self, *chunks: AIMessageChunk) -> None:
        self._chunks = chunks

    async def astream(self, *args: Any, **kwargs: Any) -> Any:
        for chunk in self._chunks:
            yield ("agent:1",), "messages", (chunk, {"langgraph_node": "model"})
        answer = AgentAnswer(answer=self.final, confidence=0.9)
        yield (), "updates", {"agent": {"answer": answer, "messages": [AIMessage(self.final)]}}


def _words(text: str, message_id: str) -> list[AIMessageChunk]:
    return [AIMessageChunk(content=f"{w} ", id=message_id) for w in text.split(" ")]


async def _scripted(*chunks: AIMessageChunk) -> list[StreamEvent]:
    service = AgentService(Settings(env="test"))
    run = await service.prepare(AgentRequest(message="Can I work abroad?"))
    service._graph = _ScriptedGraph(*chunks)
    return [event async for event in service.stream(run)]


async def test_a_set_aside_answer_is_withdrawn_before_the_next_reply() -> None:
    # The video's run: an answer the forced data query set aside (DG-02.18), the forced
    # `data_ask` in a new reply, then the answer that stands.
    data_ask = AIMessageChunk(
        content="", id="b", tool_call_chunks=[{"name": "data_ask", "args": "{}", "index": 0}]
    )
    events = await _scripted(*_words(_DRAFT, "a"), data_ask, *_words(_ANSWER, "c"))

    names = _names(events)
    reset = names.index("preview_reset")
    assert names.count("preview_reset") == 1
    assert names[reset + 1] == "tool_call"
    before, after = events[:reset], events[reset + 1 :]
    assert _text(before)  # the set-aside answer had reached the client
    assert _DRAFT.startswith(_text(before).strip())
    # Only the answer that stands is shown after the reset: none of the draft's held words.
    assert _text(after).strip() == _ANSWER
    assert events[-2].data["answer"] == _ANSWER


async def test_made_up_figures_are_withdrawn_when_the_answer_is_withheld(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_ScriptedGraph, "final", UNCONFIRMED_FIGURES)
    events = await _scripted(*_words(_ANSWER, "a"))
    names = _names(events)
    assert not _text(events[names.index("preview_reset") :])  # nor is the held tail sent
    assert events[-2].data["answer"] == UNCONFIRMED_FIGURES


async def test_text_and_a_tool_call_in_one_reply_are_not_withdrawn() -> None:
    # The approval case: the model's words and its tool call come in the same reply.
    call = AIMessageChunk(
        content="", id="a", tool_call_chunks=[{"name": "calculator", "args": "{}", "index": 0}]
    )
    events = await _scripted(*_words(_ANSWER, "a"), call)

    assert "preview_reset" not in _names(events)
    assert _text(events).strip() == _ANSWER


async def test_stream_failure_after_start_emits_single_error_then_done(echo_agent: Any) -> None:
    echo_agent.fail_next = True
    with structlog.testing.capture_logs():
        events = await _collect(AgentService(Settings(env="test")), AgentRequest(message="hi"))

    assert _names(events) == ["run_started", "error", "done"]
    assert events[1].data == {"code": "internal_server_error", "retryable": True}


async def test_stream_user_visible_error_keeps_its_code(monkeypatch: pytest.MonkeyPatch) -> None:
    class RateLimitedAgent:
        async def ainvoke(
            self, inputs: dict[str, Any], *, config: dict[str, Any], context: Any = None
        ) -> None:
            raise RateLimitError("slow down")

    monkeypatch.setattr(main_graph, "build_agent", lambda settings: RateLimitedAgent())
    events = await _collect(AgentService(Settings(env="test")), AgentRequest(message="hi"))
    assert events[1] == StreamEvent("error", {"code": "rate_limit_error", "retryable": True})


async def test_stream_step_limit_is_a_classified_error_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class LoopingAgent:
        async def ainvoke(
            self, inputs: dict[str, Any], *, config: dict[str, Any], context: Any = None
        ) -> None:
            raise GraphRecursionError("Recursion limit of 16 reached")

    monkeypatch.setattr(main_graph, "build_agent", lambda settings: LoopingAgent())
    events = await _collect(AgentService(Settings(env="test")), AgentRequest(message="hi"))
    assert events[1] == StreamEvent(
        "error", {"code": "agent_step_limit_exceeded", "retryable": False}
    )


async def test_stream_unexpected_exception_is_not_leaked(monkeypatch: pytest.MonkeyPatch) -> None:
    service = AgentService(Settings(env="test"))

    async def explode(*_: object, **__: object) -> Any:
        raise RuntimeError("internal detail /etc/secret")
        yield  # pragma: no cover

    monkeypatch.setattr(service.graph, "astream", explode)
    with structlog.testing.capture_logs():
        events = await _collect(service, AgentRequest(message="hi"))
    assert _names(events) == ["run_started", "error", "done"]
    assert "secret" not in json.dumps([event.data for event in events])


async def test_streamed_turn_is_persisted_to_the_thread(stream_replies: Any) -> None:
    stream_replies(AIMessage(content="first answer"), AIMessage(content="second"))
    service = AgentService(Settings(env="test"))
    first = await _collect(service, AgentRequest(message="one"))
    thread_id = first[0].data["thread_id"]

    second = await service.invoke(AgentRequest(message="two", thread_id=thread_id))
    state = await service.graph.aget_state({"configurable": {"thread_id": thread_id}})
    assert second.thread_id == thread_id
    assert [m.content for m in state.values["messages"]] == ["one", "first answer", "two", "second"]


# --- HTTP / SSE -------------------------------------------------------------------


def _parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in body.replace("\r\n", "\n").strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"])))
    return events


def test_stream_endpoint_returns_event_stream(
    monkeypatch: pytest.MonkeyPatch, stream_replies: Any
) -> None:
    stream_replies(AIMessage(content="sse answer"))
    monkeypatch.setattr(api_main, "service", AgentService(Settings(env="test")))
    client = TestClient(app)
    response = client.post("/v1/agent/stream", json={"message": "hi"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-accel-buffering"] == "no"
    events = _parse_sse(response.text)
    assert events[0][0] == "run_started"
    assert [name for name, _ in events[-2:]] == ["final", "done"]
    assert "".join(data["text"] for name, data in events if name == "token") == "sse answer"


@pytest.mark.parametrize(
    ("payload", "status", "detail"),
    [
        ({"message": "hi", "thread_id": "not-a-uuid"}, 422, "validation_error"),
        (
            {"message": "hi", "thread_id": "00000000-0000-4000-8000-000000000000"},
            404,
            "thread_not_found",
        ),
        ({"message": "x" * 12_001}, 400, "validation_error"),
    ],
)
def test_stream_endpoint_rejects_before_streaming(
    payload: dict[str, Any], status: int, detail: str
) -> None:
    response = TestClient(app).post("/v1/agent/stream", json=payload)
    assert response.status_code == status
    assert response.json() == {"detail": detail}


def test_stream_endpoint_is_rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        api_main,
        "ip_rate_limiter",
        InMemoryTokenBucketRateLimiter(capacity=1, requests_per_window=1, window_seconds=60),
    )
    client = TestClient(app)
    assert client.post("/v1/agent/stream", json={"message": "hi"}).status_code == 200
    limited = client.post("/v1/agent/stream", json={"message": "hi"})
    assert limited.status_code == 429
    assert limited.json() == {"detail": "rate_limited"}


def test_stream_endpoint_enforces_body_size_limit() -> None:
    oversized = api_main.settings.max_request_body_bytes + 1
    response = TestClient(app).post(
        "/v1/agent/stream", content=b"x" * oversized, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413


async def test_stream_client_disconnect_releases_thread_lease(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    started = threading.Event()
    paused = threading.Event()

    class _PausableStreamingModel(StreamingFakeModel):
        """A fake model that pauses mid-generation in its worker thread."""

        def _stream(
            self,
            messages: list[Any],
            stop: list[str] | None = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> Any:
            next(self.messages)
            message_id = f"run-{uuid.uuid4()}"
            words = (
                "one two three four five six seven eight nine ten eleven twelve thirteen".split()
            )
            for i, word in enumerate(words):
                chunk = ChatGenerationChunk(
                    message=AIMessageChunk(content=word + " ", id=message_id)
                )
                if run_manager:
                    run_manager.on_llm_new_token(word + " ", chunk=chunk)
                yield chunk
                if i == 9:
                    started.set()
                    paused.wait(timeout=2.0)

    model = _PausableStreamingModel(
        messages=iter(
            [
                AIMessage(content="initial setup turn"),
                AIMessage(content="placeholder"),
            ]
        )
    )
    monkeypatch.setattr(factory, "create_chat_model", lambda settings: model)
    service = AgentService(Settings(env="test"))
    monkeypatch.setattr(api_main, "service", service)

    # Establish an existing thread
    thread_id = (await service.invoke(AgentRequest(message="setup"))).thread_id
    token_seen = False

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        async with client.stream(
            "POST",
            "/v1/agent/stream",
            json={"message": "stream", "thread_id": thread_id},
        ) as response:
            assert response.status_code == 200
            async for line in response.aiter_lines():
                if line.startswith("event: token"):
                    token_seen = True
                    # Disconnect client abruptly while stream is active
                    break

    assert token_seen is True

    # Assert that service._run_guard.is_thread_active(thread_id) returns False within 500ms
    freed = False
    with anyio.move_on_after(0.5):
        while not freed:
            if not await service._run_guard.is_thread_active(thread_id):
                freed = True
                break
            await anyio.sleep(0.01)

    assert freed is True
    assert await service._run_guard.is_thread_active(thread_id) is False
    assert getattr(service._run_guard, "_open_streams", 0) == 0

    paused.set()


async def test_stream_send_timeout_releases_thread_lease(
    monkeypatch: pytest.MonkeyPatch, stream_replies: Any
) -> None:
    stream_replies(
        AIMessage(content="setup answer"),
        AIMessage(content="word1 word2 word3 word4 word5 word6 word7 word8 word9 word10 word11"),
    )
    service = AgentService(Settings(env="test"))
    monkeypatch.setattr(api_main, "service", service)
    monkeypatch.setattr(api_main, "_STREAM_SEND_TIMEOUT_SECONDS", 0.05)

    thread_id = (await service.invoke(AgentRequest(message="setup"))).thread_id
    req = AgentRequest(message="stream", thread_id=thread_id)
    response = await api_main.stream_agent(req)

    assert await service._run_guard.is_thread_active(thread_id) is True

    async def slow_send(message: dict[str, Any]) -> None:
        if message.get("type") == "http.response.body" and message.get("body"):
            await anyio.sleep(0.15)

    async def dummy_receive() -> dict[str, Any]:
        await anyio.sleep(5)
        return {"type": "http.disconnect"}

    scope = {"type": "http", "method": "POST", "path": "/v1/agent/stream", "headers": []}
    with pytest.raises(BaseException):  # noqa: B017 - sse-starlette wraps it in a task group
        await response(scope, dummy_receive, slow_send)

    freed = False
    with anyio.move_on_after(0.5):
        while not freed:
            if not await service._run_guard.is_thread_active(thread_id):
                freed = True
                break
            await anyio.sleep(0.01)

    assert freed is True
    assert await service._run_guard.is_thread_active(thread_id) is False
    assert getattr(service._run_guard, "_open_streams", 0) == 0
