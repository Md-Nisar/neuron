from __future__ import annotations

import pytest
from langchain_core.messages import ToolMessage

from neuron_agent.errors.base import ToolExecutionError
from neuron_agent.models.factory import tool_failure_isolation_middleware

pytestmark = pytest.mark.anyio


class _FakeRequest:
    def __init__(self, name: str) -> None:
        self.tool_call = {"name": name, "args": {}, "id": "call-1"}


async def test_tool_failure_isolation_middleware_allows_success() -> None:
    middleware = tool_failure_isolation_middleware()

    async def ok_handler(request: object) -> ToolMessage:
        return ToolMessage(content="ok", tool_call_id="call-1")

    result = await middleware.awrap_tool_call(_FakeRequest("calculator"), ok_handler)
    assert result.content == "ok"


async def test_tool_failure_isolation_middleware_passes_through_app_errors() -> None:
    middleware = tool_failure_isolation_middleware()

    async def denied_handler(request: object) -> ToolMessage:
        raise ToolExecutionError("tool 'calculator' exceeded 1s timeout")

    fake_request = _FakeRequest("calculator")
    with pytest.raises(ToolExecutionError):
        await middleware.awrap_tool_call(fake_request, denied_handler)


async def test_tool_failure_isolation_middleware_wraps_unexpected_exceptions() -> None:
    middleware = tool_failure_isolation_middleware()

    async def broken_handler(request: object) -> ToolMessage:
        raise RuntimeError("boom")

    fake_request = _FakeRequest("calculator")
    with pytest.raises(ToolExecutionError):
        await middleware.awrap_tool_call(fake_request, broken_handler)
