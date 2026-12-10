from __future__ import annotations

import asyncio

import pytest
from langchain_core.messages import ToolMessage

from neuron_agent.errors.base import ToolExecutionError
from neuron_agent.models.factory import tool_timeout_middleware

pytestmark = pytest.mark.anyio


class _FakeRequest:
    def __init__(self, name: str) -> None:
        self.tool_call = {"name": name, "args": {}, "id": "call-1"}


async def test_tool_timeout_middleware_allows_fast_tool() -> None:
    middleware = tool_timeout_middleware(timeout_seconds=0.2)

    async def fast_handler(request: object) -> ToolMessage:
        return ToolMessage(content="ok", tool_call_id="call-1")

    result = await middleware.awrap_tool_call(_FakeRequest("fast_tool"), fast_handler)
    assert result.content == "ok"


async def test_tool_timeout_middleware_raises_on_slow_tool() -> None:
    middleware = tool_timeout_middleware(timeout_seconds=0.05)

    async def slow_handler(request: object) -> ToolMessage:
        await asyncio.sleep(1)
        return ToolMessage(content="too late", tool_call_id="call-1")

    fake_request = _FakeRequest("slow_tool")
    with pytest.raises(ToolExecutionError):
        await middleware.awrap_tool_call(fake_request, slow_handler)


async def test_a_tool_with_its_own_bound_outlasts_the_default() -> None:
    middleware = tool_timeout_middleware(timeout_seconds=0.05, per_tool={"data_ask": 1.0})

    async def slower_handler(request: object) -> ToolMessage:
        await asyncio.sleep(0.2)
        return ToolMessage(content="answered", tool_call_id="call-1")

    result = await middleware.awrap_tool_call(_FakeRequest("data_ask"), slower_handler)
    assert result.content == "answered"
    with pytest.raises(ToolExecutionError):
        await middleware.awrap_tool_call(_FakeRequest("other_tool"), slower_handler)


async def test_data_tools_outlast_the_tool_timeout_up_to_their_own() -> None:
    """A data call ends on its own timeout as "unavailable" and the run goes on; the generic
    tool timeout must not end the run first (DG-02.06)."""
    from tests.data_gateway_support import ISSUER, KEY_PEM, SERVICE_TOKEN

    from neuron_agent.config.settings import Settings
    from neuron_agent.models.factory import agent_middleware
    from neuron_agent.tools.registry import builtin_registry

    settings = Settings(
        env="test",
        tool_timeout_seconds=1,
        data_gateway_url="http://127.0.0.1:9",
        data_gateway_service_token=SERVICE_TOKEN,
        identity_assertion_key=KEY_PEM,
        identity_assertion_issuer=ISSUER,
        data_gateway_timeout_seconds=0.5,
    )
    (timeout,) = [m for m in agent_middleware(settings, builtin_registry()) if "timeout" in m.name]

    async def handler(request: object) -> ToolMessage:
        await asyncio.sleep(1.2)
        return ToolMessage(content="answered", tool_call_id="call-1")

    for name in ("data_list_sources", "data_search_semantics", "data_ask", "data_query_metric"):
        result = await timeout.awrap_tool_call(_FakeRequest(name), handler)
        assert result.content == "answered"
    with pytest.raises(ToolExecutionError):
        await timeout.awrap_tool_call(_FakeRequest("calculator"), handler)
