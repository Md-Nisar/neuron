"""A tool whose further calls this run cannot help is no longer offered (DG-02.21)."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

import pytest
import structlog.testing
from langchain.agents.middleware import ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from neuron_agent.config.settings import Settings
from neuron_agent.models.factory import agent_middleware, spent_tools_middleware
from neuron_agent.tools.registry import builtin_registry

pytestmark = pytest.mark.anyio

_ALL = (
    "list_knowledge_bases",
    "search_knowledge",
    "get_document_excerpt",
    "data_list_sources",
    "data_search_semantics",
    "data_ask",
)


@dataclass
class _Request:
    messages: list[Any]
    tools: list[Any] = field(default_factory=lambda: [{"name": n} for n in _ALL])

    def override(self, **changes: Any) -> _Request:
        return replace(self, **changes)


def _result(name: str, status: str = "success") -> ToolMessage:
    return ToolMessage("result", tool_call_id=f"{name}-{status}", name=name, status=status)


async def _offered(*messages: Any) -> list[str]:
    seen: list[_Request] = []

    async def handler(request: _Request) -> ModelResponse:
        seen.append(request)
        return ModelResponse(result=[AIMessage("ok")])

    await spent_tools_middleware().awrap_model_call(_Request(list(messages)), handler)
    return [tool["name"] for tool in seen[0].tools]


_ASK = HumanMessage("Did the Birch desk stay within its late-reply allowance in 2025?")


async def test_every_tool_is_offered_before_any_has_answered() -> None:
    assert await _offered(_ASK) == list(_ALL)


@pytest.mark.parametrize("listing", ["list_knowledge_bases", "data_list_sources"])
async def test_a_listing_that_answered_this_run_is_not_offered_again(listing: str) -> None:
    offered = await _offered(_ASK, _result(listing))
    assert listing not in offered
    assert len(offered) == len(_ALL) - 1


async def test_a_failed_listing_is_offered_again() -> None:
    assert "data_list_sources" in await _offered(_ASK, _result("data_list_sources", "error"))


@pytest.mark.parametrize(
    ("results", "offered"),
    [
        # DG-02.19's N10: five refused repeats of one search before the data was queried.
        ([_result("search_knowledge"), _result("search_knowledge", "error")], False),
        ([_result("search_knowledge")], True),  # a second, different search may help
        ([_result("search_knowledge"), _result("search_knowledge")], True),
        # A search that failed before any succeeded can be retried: nothing was found yet.
        ([_result("search_knowledge", "error")], True),
    ],
)
async def test_search_is_not_offered_once_one_failed_after_one_succeeded(
    results: list[ToolMessage], offered: bool
) -> None:
    assert ("search_knowledge" in await _offered(_ASK, *results)) is offered


async def test_only_this_runs_results_count() -> None:
    earlier = [
        HumanMessage("Which bases do I have?"),
        _result("list_knowledge_bases"),
        _result("search_knowledge"),
        _result("search_knowledge", "error"),
        AIMessage("You have two."),
    ]
    assert await _offered(*earlier, _ASK) == list(_ALL)


async def test_withheld_tools_are_logged_by_name_only() -> None:
    with structlog.testing.capture_logs() as logs:
        await _offered(_ASK, _result("data_list_sources"), _result("list_knowledge_bases"))
    (event,) = [e for e in logs if e["event"] == "tools_withheld"]
    assert event["tools"] == ["data_list_sources", "list_knowledge_bases"]


def test_the_agent_runs_it_after_the_first_search_and_before_the_data_rules() -> None:
    names = [type(m).__name__ for m in agent_middleware(Settings(env="test"), builtin_registry())]
    spent = names.index("_SpentToolsMiddleware")
    assert names.index("_ToolAuthorizationMiddleware") < spent
    assert (
        names.index("_KnowledgeFirstMiddleware") < spent < names.index("_DataAfterSearchMiddleware")
    )
