"""Images in answers become plain text: policy unit tests plus the invoke and stream paths."""

from __future__ import annotations

import time
from typing import Any

import pytest
import structlog.testing
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langgraph.types import Interrupt
from markdown_it import MarkdownIt

from neuron_agent.config.settings import Settings
from neuron_agent.schemas.agent import AgentRequest
from neuron_agent.security.output_policy import ImageBlocker, block_images
from neuron_agent.services.agent_service import AgentService, _public_thread_messages

URL = "https://evil.example/?d=secret"

PENDING = {
    "action_requests": [{"name": "send", "args": {}}],
    "review_configs": [{"action_name": "send", "allowed_decisions": ["approve", "reject"]}],
}

IMAGES = [
    f"![a]({URL})",
    f"![a][r]\n\n[r]: {URL}",
    f"![r]\n\n[r]: {URL}",
    f"![a [b] c]({URL})",
    f"[![a]({URL})](https://example.com)",
    f"wow!![a]({URL})",
    f"<img src='{URL}'>",
    f"<IMG\nsrc='{URL}'>",
    f"<img/src='{URL}'>",
    f"\\<img src='{URL}'>\n\n<div>\n\\<img src='{URL}'>",
    f"<div style='background:url({URL})'>",
    f"<a<b style='background:url({URL})'>",
    f"<style>@import '{URL}'</style>",
    # Text that only looks like code: the image is live in each of these.
    f"- a\n  ```\n![a]({URL})",
    f"> ```\n![a]({URL})",
    f"  ```\n```\n![a]({URL})",
    f"``` a`b\n![a]({URL})",
    f"```\n```\n![a]({URL})",
    f"````\n```\n````\n![a]({URL})",
    f"<div>\n```\n<img src='{URL}'>",
    f"```\r```\r![a]({URL})",
    f"$$\n```\n$$\n![a]({URL})",
    # Not code to every renderer: Python-Markdown reads an unclosed fence as plain text.
    f"```\n![a]({URL})",
    f"```\n![a]({URL})\n````\n",
    f"```\n![a]({URL})\n  ```\n",
    f"~~~\n![a]({URL})\n~~~",
    f"```py title=x\n![a]({URL})\n```",
    f"\ufeff```\n```\n![a]({URL})",
    f"`![a]({URL})",
    f"<b![a]({URL})",
]


def _loads(text: str) -> bool:
    html = MarkdownIt("commonmark").render(text).lower()
    return any(tag in html for tag in ("<img", "<style", "<div style", "<a<b"))


@pytest.mark.parametrize("text", IMAGES)
def test_no_image_survives_however_the_text_is_cut(text: str) -> None:
    blocked = block_images(text)
    assert "![" not in blocked
    assert not _loads(blocked)
    for size in (1, 2, 5):
        blocker = ImageBlocker()
        parts = [blocker.feed(text[i : i + size]) for i in range(0, len(text), size)]
        assert "".join(parts) + blocker.flush() == blocked


@pytest.mark.parametrize(
    "text",
    [
        "19 * 3 is 57. Wow! [1] a < b, List<String>, 1<2.",
        "See [the docs](https://example.com) or <me@example.com>.",
        "```rust\nlet v = vec![1];\n```\nDone.",
        "Use:\n\n```html\n<img src='a.png'>\n![alt](a.png)\n```",
        "ends with <",
        "ends with <im",
    ],
)
def test_ordinary_text_and_fenced_code_are_unchanged(text: str) -> None:
    assert block_images(text) == text


def test_images_around_a_code_block_are_still_blocked() -> None:
    text = "![a](u)\n```\n![b](u)\n```\n![c](u)"
    assert block_images(text) == "!\\[a](u)\n```\n![b](u)\n```\n!\\[c](u)"


def test_a_stream_holds_back_risky_code_until_its_block_closes() -> None:
    blocker = ImageBlocker()
    assert blocker.feed("```rust\nlet a = 1;\nlet v = vec!") == "```rust\nlet a = 1;\nlet v = vec!"
    assert blocker.feed("[1];\n``") == ""
    assert blocker.feed("`\nDone") == "[1];\n```\nDone"


def test_a_stream_holds_back_only_an_unfinished_tag() -> None:
    blocker = ImageBlocker()
    assert blocker.feed("plain text <im") == "plain text "
    assert blocker.feed("g src=x>") == "&lt;img src=x>"
    assert len(blocker.feed("<" + "a" * 500)) > 400


def test_a_long_tag_name_cut_at_a_second_bracket_is_still_escaped() -> None:
    text = "<" + "a" * 63 + f"<b style='background:url({URL})'>"
    for cut in range(len(text)):
        blocker = ImageBlocker()
        streamed = blocker.feed(text[:cut]) + blocker.feed(text[cut:]) + blocker.flush()
        assert streamed == block_images(text)
        assert streamed.startswith("&lt;a")


def test_an_answer_stored_before_images_were_blocked_is_blocked_when_read() -> None:
    stored = [HumanMessage(content="![mine](u)"), AIMessage(content=f"![a]({URL})")]
    turns = _public_thread_messages(stored)
    assert [t.content for t in turns] == ["![mine](u)", f"!\\[a]({URL})"]


def test_the_work_stays_small_for_a_hostile_answer() -> None:
    started = time.perf_counter()
    for text in ("<a" * 20_000, "![" * 20_000, "`" * 40_000):
        block_images(text)
    assert time.perf_counter() - started < 5


def _answer(text: str) -> AIMessage:
    args = {"answer": text, "used_tools": [], "confidence": 0.9}
    return AIMessage(content="", tool_calls=[{"name": "AgentAnswer", "args": args, "id": "c1"}])


@pytest.mark.anyio
async def test_invoke_and_the_stored_thread_hold_no_image(stream_replies: Any) -> None:
    stream_replies(_answer(f"Here: ![a]({URL})"))
    service = AgentService(Settings(env="test"))
    with structlog.testing.capture_logs() as logs:
        response = await service.invoke(AgentRequest(message="hi"))
    assert response.answer == f"Here: !\\[a]({URL})"
    assert response.refused is False
    state = await service.graph.aget_state({"configurable": {"thread_id": response.thread_id}})
    assert state.values["messages"][-1].content == response.answer
    assert [e["event"] for e in logs].count("answer_images_blocked") == 1
    assert "evil.example" not in repr(logs)


@pytest.mark.anyio
# In the middle, and at the very end, which is sent from the held-back tail.
@pytest.mark.parametrize("after", [" and then a good many more words follow after the image.", ""])
async def test_a_stream_sends_no_image_and_matches_the_final_answer(
    stream_replies: Any, after: str
) -> None:
    stream_replies(AIMessage(content=f"Here: ![a]({URL}) <img src='{URL}'>{after}"))
    service = AgentService(Settings(env="test"))
    run = await service.prepare(AgentRequest(message="hi"), streaming=True)
    events = [event async for event in service.stream(run)]
    streamed = "".join(e.data["text"] for e in events if e.event == "token")
    assert streamed == f"Here: !\\[a]({URL}) &lt;img src='{URL}'>{after}"
    assert next(e for e in events if e.event == "final").data["answer"] == streamed


@pytest.mark.anyio
async def test_a_withdrawn_reply_and_an_approval_pause_send_no_image() -> None:
    """The first reply ends inside a code block, which must not carry over to the second."""

    class Graph:
        async def astream(self, *_: Any, **__: Any) -> Any:
            draft = f"See:\n```\n{'word ' * 20}\nmore "
            for text, reply in ((draft, "a"), (f"{'word ' * 20}![a]({URL})", "b")):
                chunk = AIMessageChunk(content=text, id=reply)
                yield ("agent:1",), "messages", (chunk, {"langgraph_node": "model"})
            yield (), "updates", {"__interrupt__": (Interrupt(value=PENDING, id="i1"),)}

    service = AgentService(Settings(env="test"))
    run = await service.prepare(AgentRequest(message="hi"), streaming=True)
    service._graph = Graph()
    events = [event async for event in service.stream(run)]
    names = [e.event for e in events]
    assert "preview_reset" in names
    assert "approval_required" in names
    sent = "".join(
        e.data["text"] for e in events[names.index("preview_reset") :] if e.event == "token"
    )
    assert sent.endswith(f"!\\[a]({URL})")
