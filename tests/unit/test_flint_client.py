from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest
import structlog.testing
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError
from tests.unit.test_mcp_client import serve
from tests.unit.test_settings import _production

from neuron_agent.config.settings import Settings
from neuron_agent.tools import flint
from neuron_agent.tools.flint import FlintClient, FlintUnavailableError, flint_client
from neuron_agent.tools.mcp.client import fetch_definitions
from neuron_agent.tools.mcp.pins import FetchedTool, tool_pin


def _from(settings: Settings) -> FlintClient | None:
    return flint_client(
        settings.flint_endpoint,
        settings.flint_url,
        env=settings.env,
        timeout=settings.flint_timeout_seconds,
    )


_FIXTURES = Path(__file__).parents[1] / "fixtures" / "flint"
_SPEC = {"chartType": "Bar Chart", "encodings": {"x": {"field": "region"}, "y": {"field": "total"}}}
_CHART = {"chart_spec": _SPEC}
_ROWS = [{"region": "North", "total": 3}, {"region": "South", "total": 5}]


# --- settings ---------------------------------------------------------------------------------


def test_flint_is_off_by_default() -> None:
    settings = Settings(env="test")
    assert settings.flint_endpoint == "off"
    assert _from(settings) is None


def test_hosted_is_allowed_in_development() -> None:
    assert Settings(env="development", flint_endpoint="hosted").flint_endpoint == "hosted"


@pytest.mark.parametrize("env", ["staging", "production"])
def test_hosted_is_refused_in_staging_and_production(env: str) -> None:
    with pytest.raises(ValidationError, match="third party"):
        _production(env=env, flint_endpoint="hosted")


def test_self_needs_a_url() -> None:
    with pytest.raises(ValidationError, match="needs APP_FLINT_URL"):
        Settings(env="test", flint_endpoint="self")


@pytest.mark.parametrize(
    "url",
    [
        "ftp://flint:8090/mcp",
        "http://user:pass@flint:8090/mcp",
        "http://flint:8090/mcp?x=1",
        "http://flint:8090/mcp#x",
        "http://169.254.169.254/mcp",
        "http:///mcp",
    ],
)
def test_a_bad_sidecar_url_is_refused(url: str) -> None:
    with pytest.raises(ValidationError, match="APP_FLINT_URL"):
        Settings(env="test", flint_endpoint="self", flint_url=url)


def test_the_sidecar_needs_https_in_production() -> None:
    with pytest.raises(ValidationError, match="https in production"):
        _production(flint_endpoint="self", flint_url="http://flint:8090/mcp")
    assert _production(flint_endpoint="self", flint_url="https://flint:8090/mcp").flint_url


# --- pins and factory -------------------------------------------------------------------------


@pytest.mark.parametrize("endpoint", ["self", "hosted"])
def test_pins_match_the_recorded_definitions(endpoint: str) -> None:
    recorded = json.loads((_FIXTURES / f"validate_chart-{endpoint}.json").read_text("utf-8"))
    assert flint.PINS[endpoint] == tool_pin(FetchedTool(**recorded))


def test_hosted_uses_the_fixed_url_and_warns() -> None:
    with structlog.testing.capture_logs() as logs:
        client = _from(Settings(env="development", flint_endpoint="hosted"))

    assert client is not None
    assert client.url == "https://flint.data-formulator.ai/mcp"
    assert client.pin == flint.PINS["hosted"]
    assert [log["event"] for log in logs] == ["flint_hosted_endpoint"]


def test_self_uses_the_configured_url() -> None:
    settings = Settings(env="test", flint_endpoint="self", flint_url="http://flint:8090/mcp")
    client = _from(settings)

    assert client is not None
    assert (client.endpoint, client.url, client.pin) == (
        "self",
        "http://flint:8090/mcp",
        flint.PINS["self"],
    )


# --- the client against a fake Flint ----------------------------------------------------------


def _fake_flint(received: list[dict[str, Any]]) -> MCPServer:
    server = MCPServer("flint")

    @server.tool()
    def validate_chart(chart_spec: dict[str, Any], data: dict[str, Any], backend: str) -> list[str]:
        """Validate a chart (Flint's top-level arguments, as flint-chart-mcp 1.2.2 has them)."""
        received.append({"chart_spec": chart_spec, "data": data, "backend": backend})
        if chart_spec["chartType"] == "Pie":
            return [json.dumps({"valid": False}), "✗ Pie is not a chart type"]
        if chart_spec["chartType"] == "Boom":
            raise ToolError("unknown chartType")
        if chart_spec["chartType"] == "Huge":
            return ["x" * 70_000]
        return [json.dumps({"valid": True}), "Nothing to fix"]

    return server


async def _client(url: str) -> FlintClient:
    [definition] = await fetch_definitions(url, token=None, env="test", timeout=5)
    return FlintClient(endpoint="self", url=url, env="test", timeout=5, pin=tool_pin(definition))


@pytest.mark.anyio
async def test_a_chart_that_draws_is_valid_and_rows_replace_its_data() -> None:
    received: list[dict[str, Any]] = []
    with serve(_fake_flint(received).streamable_http_app()) as url:
        client = await _client(url)
        verdict = await client.validate(
            {**_CHART, "data": {"url": "file:///etc/passwd"}, "backend": "echarts"}, _ROWS
        )

    assert verdict.valid
    assert "Nothing to fix" in verdict.report
    assert received[-1]["data"] == {"values": _ROWS}
    assert received[-1]["backend"] == "vegalite"


@pytest.mark.anyio
async def test_an_invalid_chart_and_an_error_reply_return_the_report() -> None:
    with serve(_fake_flint([]).streamable_http_app()) as url:
        client = await _client(url)
        invalid = await client.validate({"chart_spec": {**_SPEC, "chartType": "Pie"}}, _ROWS)
        failed = await client.validate({"chart_spec": {**_SPEC, "chartType": "Boom"}}, _ROWS)

    assert not invalid.valid
    assert "Pie is not a chart type" in invalid.report
    assert not failed.valid
    assert "unknown chartType" in failed.report


@pytest.mark.anyio
async def test_a_changed_definition_is_not_called() -> None:
    received: list[dict[str, Any]] = []
    with serve(_fake_flint(received).streamable_http_app()) as url:
        client = FlintClient(
            endpoint="self", url=url, env="test", timeout=5, pin=flint.PINS["self"]
        )
        with structlog.testing.capture_logs() as logs, pytest.raises(FlintUnavailableError):
            await client.validate(_CHART, _ROWS)

    assert received == []
    events = [log["event"] for log in logs]
    assert "mcp_tool_rejected" in events
    assert "flint_unavailable" in events


@pytest.mark.anyio
async def test_an_unreachable_server_is_unavailable() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    client = FlintClient(
        endpoint="self",
        url=f"http://127.0.0.1:{port}/mcp",
        env="test",
        timeout=2,
        pin=flint.PINS["self"],
    )
    with pytest.raises(FlintUnavailableError):
        await client.validate(_CHART, _ROWS)


@pytest.mark.anyio
async def test_a_reply_over_the_cap_is_unavailable() -> None:
    with serve(_fake_flint([]).streamable_http_app()) as url:
        client = await _client(url)
        with pytest.raises(FlintUnavailableError, match="larger than allowed"):
            await client.validate({"chart_spec": {**_SPEC, "chartType": "Huge"}}, _ROWS)


@pytest.mark.anyio
async def test_a_redirect_is_not_followed() -> None:
    """A sidecar may use a private address; a redirect must not move the call anywhere else."""

    async def redirect(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        headers = [(b"location", b"http://169.254.169.254/latest/meta-data/")]
        await send({"type": "http.response.start", "status": 302, "headers": headers})
        await send({"type": "http.response.body", "body": b""})

    with serve(redirect) as url:
        client = FlintClient(
            endpoint="self", url=url, env="test", timeout=5, pin=flint.PINS["self"]
        )
        with pytest.raises(FlintUnavailableError):
            await client.validate(_CHART, _ROWS)
