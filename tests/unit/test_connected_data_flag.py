"""`GET /v1/me/workspaces` says whether the caller may ask about connected data (#1020, U1)."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from tests.conftest import JwtApi, bearer

from neuron_agent.api import main as api_main


@pytest.mark.parametrize(
    ("url", "scopes", "connected"),
    [
        ("http://127.0.0.1:8100", "workspaces:read tools:data_ask", True),
        ("http://127.0.0.1:8100", "workspaces:read", False),
        (None, "workspaces:read tools:data_ask", False),
    ],
)
def test_connected_data_needs_a_gateway_and_the_permission(
    jwt_api: JwtApi,
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
    url: str | None,
    scopes: str,
    connected: bool,
) -> None:
    async def mine(_: str) -> list[object]:
        return []

    changed = {"workspaces_enabled": True, "data_gateway_url": url}
    monkeypatch.setattr(api_main, "settings", jwt_api.settings.model_copy(update=changed))
    monkeypatch.setattr(api_main.workspaces, "mine", mine)
    reply = jwt_api.client.get(
        "/v1/me/workspaces", headers=bearer(make_token("alice", scopes=scopes))
    )
    assert reply.json() == {"workspaces": [], "connected_data": connected}
