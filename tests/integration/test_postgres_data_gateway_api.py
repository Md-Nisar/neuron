"""Neuron's routes and the real Data Gateway together (ADR 0024; DG-05.09)."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import Any

import pytest
from tests.conftest import GLOBEX, JwtApi, enable_workspaces
from tests.integration.test_postgres_data_gateway_manage import WRONG
from tests.integration.test_postgres_data_gateway_onboard import _PASSWORD, Shop
from tests.integration.test_postgres_data_gateway_onboard import shop as shop  # the fixtures
from tests.integration.test_postgres_data_gateway_shared_login import plain as plain
from tests.integration.test_postgres_data_gateway_store import database as database
from tests.integration.test_postgres_data_gateway_workspaces import HOST, Gateway
from tests.integration.test_postgres_data_gateway_workspaces import gateway as gateway
from tests.integration.test_postgres_data_gateway_workspaces import server as server
from tests.security.test_workspace_data_sources_api import OPTIONS, ROOT, Company

import neuron_agent.api.main as api_main
from neuron_agent.services.data_sources import DataSources

pytestmark = [
    pytest.mark.integration,
    pytest.mark.postgres,
    pytest.mark.skipif(sys.platform != "linux", reason="the child is confined by Linux"),
]


class _Wire:
    """Neuron's client, with the gateway's app at the other end."""

    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway

    async def post(
        self, path: str, body: dict[str, Any], *, headers: dict[str, str]
    ) -> tuple[int, bytes]:
        reply = self.gateway.client.post(path, json=body, headers=headers)
        return reply.status_code, reply.content

    async def aclose(self) -> None:
        pass


def test_an_admin_sets_up_a_source_and_another_company_never_sees_it(
    gateway: Gateway,
    plain: Shop,
    server: tuple[int, str],
    jwt_api_factory: Callable[..., JwtApi],
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = jwt_api_factory(**OPTIONS)
    people = enable_workspaces(monkeypatch, api.settings)
    sources = DataSources(api.settings, lambda: people)
    monkeypatch.setattr(sources, "_client", _Wire(gateway))
    monkeypatch.setattr(api_main, "data_sources", sources)
    acme = Company(api, people, None, make_token)  # type: ignore[arg-type]
    acme.role("admin")
    place = {"host": HOST, "dbname": plain.database, "username": plain.login, "ca_pem": server[1]}
    body = {"title": "Orders", "place": place, "password": _PASSWORD}

    refused = acme("POST", ROOT, {**body, "password": WRONG})
    assert (refused.status_code, refused.json()["detail"]) == (422, "data_source_wrong_login")
    assert acme("GET", ROOT).json()["sources"] == []
    made = acme("POST", ROOT, body)
    assert made.status_code == 201, made.text
    ours = f"{ROOT}/{made.json()['source_id']}"
    listed = acme("GET", f"{ours}/tables").json()["tables"]["public.orders"]
    chosen = {"public.orders": {"id": {"type": listed["id"]["type"], "show": "shown"}}}
    saved = acme("PUT", f"{ours}/tables", {"version": 1, "tables": chosen})
    assert saved.json()["version"] == 2
    assert acme("PUT", f"{ours}/state", {"version": 2, "on": True}).status_code == 200
    late = acme("PATCH", ours, {"version": 1, "title": "Late"})
    assert (late.status_code, late.json()["detail"]) == (409, "data_source_changed_meanwhile")

    acme.role("member")
    (seen,) = acme("GET", ROOT).json()["sources"]
    assert (seen["title"], seen["state"], seen["details"]) == ("Orders", "on", None)
    acme.role("admin")

    # Alice owns Globex too: its owner still gets the answer an unknown source gets.
    people.roles = dict.fromkeys(people.rows.values(), "owner")
    scopes = "workspaces:read threads:read data:connect"
    sent = {
        "Authorization": f"Bearer {make_token('alice', scopes=scopes)}",
        "X-Workspace-Id": str(GLOBEX),
    }
    for method, path, change in (
        ("GET", f"{ours}/tables", None),
        ("PATCH", ours, {"version": 3, "title": "Mine"}),
        ("PUT", f"{ours}/tables", {"version": 3, "tables": {}}),
        ("PUT", f"{ours}/state", {"version": 3, "on": False}),
        ("DELETE", ours, None),
    ):
        unknown = path.replace(ours, f"{ROOT}/ws_{'0' * 32}")
        replies = [
            api.client.request(method, at, json=change, headers=sent) for at in (path, unknown)
        ]
        assert [r.status_code for r in replies] == [404, 404]
        assert replies[0].json() == replies[1].json()
    assert json.loads(api.client.get(ROOT, headers=sent).text)["sources"] == []
    assert acme("DELETE", ours).status_code == 204
    assert acme("GET", ROOT).json()["sources"] == []
