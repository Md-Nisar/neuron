"""The workspace check on every `/v1` request (ADR 0023 decisions 3 and 4; WS-01.03)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
import structlog
from fastapi.routing import APIRoute
from tests.conftest import JWT_ISSUER, JwtApi, bearer

import neuron_agent.api.main as api_main
from neuron_agent.errors.base import DownloadBusyError, PersistenceError
from neuron_agent.security.auth import Principal, member_key, principal_owner_key
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.security.rate_limiter import InMemoryTokenBucketRateLimiter
from neuron_agent.security.workspaces import WorkspaceMembership

ACME = uuid.UUID("0a000000-0000-4000-8000-00000000000a")
GLOBEX = uuid.UUID("0b000000-0000-4000-8000-00000000000b")
KEY = "h" * 32
V1_ROUTES = [
    (method, re.sub(r"\{[^}]+\}", str(uuid.UUID(int=1)), route.path))
    for route in api_main.app.routes
    if isinstance(route, APIRoute) and route.path.startswith("/v1/")
    for method in sorted(route.methods)
]


def _person(subject: str) -> Principal:
    return Principal(
        issuer=JWT_ISSUER,
        subject=subject,
        scopes=frozenset(),
        token_id=None,
        expires_at=datetime.now(UTC),
    )


class FakeWorkspaces:
    """Alice belongs to Acme and Globex. `rows` can change between requests."""

    def __init__(self) -> None:
        self.rows = {
            (workspace, principal_owner_key(_person("alice"), KEY)): member_key(
                _person("alice"), workspace, KEY
            )
            for workspace in (ACME, GLOBEX)
        }
        self.down = False
        self.reads = 0

    async def membership(
        self, workspace_id: uuid.UUID, owner_key: str
    ) -> WorkspaceMembership | None:
        self.reads += 1
        if self.down:
            raise PersistenceError("down")
        key = self.rows.get((workspace_id, owner_key))
        return WorkspaceMembership(workspace_id, "member", key) if key else None


@pytest.fixture
def members(jwt_api: JwtApi, monkeypatch: pytest.MonkeyPatch) -> FakeWorkspaces:
    """Workspaces on, over the in-memory service."""
    fake = FakeWorkspaces()
    monkeypatch.setattr(api_main, "workspaces", fake)
    monkeypatch.setattr(
        api_main, "settings", jwt_api.settings.model_copy(update={"workspaces_enabled": True})
    )
    return fake


def _headers(token: str, workspace: object = None) -> dict[str, str]:
    return bearer(token) | ({} if workspace is None else {"X-Workspace-Id": str(workspace)})


def _ask(api: JwtApi, headers: dict[str, str]) -> Any:
    return api.client.post("/v1/agent/invoke", json={"message": "hello"}, headers=headers)


@pytest.mark.parametrize(("method", "path"), V1_ROUTES)
def test_every_route_refuses_a_workspace_the_caller_may_not_use(
    jwt_api: JwtApi,
    members: FakeWorkspaces,
    make_token: Callable[..., str],
    method: str,
    path: str,
) -> None:
    response = jwt_api.client.request(method, path, headers=_headers(make_token(), uuid.uuid4()))
    assert (response.status_code, response.json()) == (404, {"detail": "workspace_not_found"})


@pytest.mark.parametrize(
    "value",
    [
        "",
        "acme",
        "null",
        str(ACME).upper(),
        ACME.hex,
        f"{{{ACME}}}",
        f"{ACME},{GLOBEX}",
        f"{ACME}x",
    ],
)
def test_a_malformed_id_gets_the_same_404_and_is_not_logged(
    jwt_api: JwtApi, members: FakeWorkspaces, make_token: Callable[..., str], value: str
) -> None:
    with structlog.testing.capture_logs() as logs:
        response = _ask(jwt_api, _headers(make_token(), value))
    assert (response.status_code, response.json()) == (404, {"detail": "workspace_not_found"})
    (denied,) = [e for e in logs if e.get("action") == "workspaces:enter"]
    assert denied["resource_id"] is None


def test_two_headers_are_refused(
    jwt_api: JwtApi, members: FakeWorkspaces, make_token: Callable[..., str]
) -> None:
    response = jwt_api.client.post(
        "/v1/agent/invoke",
        json={"message": "hello"},
        headers=[
            ("Authorization", f"Bearer {make_token()}"),
            ("X-Workspace-Id", str(ACME)),
            ("X-Workspace-Id", str(GLOBEX)),
        ],
    )
    assert response.status_code == 404


def test_a_workspace_is_never_ignored_while_the_feature_is_off(
    jwt_api: JwtApi, make_token: Callable[..., str]
) -> None:
    """Ignoring it would save a company's chat as personal."""
    assert _ask(jwt_api, _headers(make_token(), ACME)).status_code == 404
    assert _ask(jwt_api, _headers(make_token())).status_code == 200


def test_a_chat_is_found_only_in_the_workspace_it_was_made_in(
    jwt_api: JwtApi, members: FakeWorkspaces, make_token: Callable[..., str]
) -> None:
    token = make_token("alice")
    for home in (None, ACME, GLOBEX):
        thread = _ask(jwt_api, _headers(token, home)).json()["thread_id"]
        for place in (None, ACME, GLOBEX):
            url = f"/v1/threads/{thread}/messages"
            seen = jwt_api.client.get(url, headers=_headers(token, place)).status_code
            assert seen == (200 if place == home else 404)


def test_removal_counts_from_the_next_request(
    jwt_api: JwtApi, members: FakeWorkspaces, make_token: Callable[..., str]
) -> None:
    headers = _headers(make_token("alice"), ACME)
    assert _ask(jwt_api, headers).status_code == 200
    members.rows.clear()
    assert _ask(jwt_api, headers).status_code == 404


def test_another_person_cannot_name_the_company(
    jwt_api: JwtApi, members: FakeWorkspaces, make_token: Callable[..., str]
) -> None:
    assert _ask(jwt_api, _headers(make_token("mallory"), ACME)).status_code == 404


def test_a_member_key_that_is_not_the_callers_is_refused(
    jwt_api: JwtApi, members: FakeWorkspaces, make_token: Callable[..., str]
) -> None:
    """A wrong row must not open somebody else's data."""
    owner = principal_owner_key(_person("alice"), KEY)
    members.rows[ACME, owner] = member_key(_person("bob"), ACME, KEY)
    assert _ask(jwt_api, _headers(make_token("alice"), ACME)).status_code == 404


def test_a_database_failure_refuses_the_request(
    jwt_api: JwtApi, members: FakeWorkspaces, make_token: Callable[..., str]
) -> None:
    members.down = True
    with structlog.testing.capture_logs() as logs:
        assert _ask(jwt_api, _headers(make_token(), ACME)).status_code == 503
    assert "workspace_check_unavailable" in [e["event"] for e in logs]
    assert _ask(jwt_api, _headers(make_token())).status_code == 200


def test_a_run_carries_the_verified_workspace_and_hides_its_key() -> None:
    membership = WorkspaceMembership(ACME, "admin", "c" * 64)
    principal = replace(_person("alice"), workspace=membership)
    assert AuthorizationContext(frozenset(), principal).workspace == membership
    assert AuthorizationContext(frozenset(), _person("alice")).workspace is None
    assert "c" * 64 not in repr(principal)


def test_a_browser_may_send_the_workspace(jwt_api_factory: Callable[..., JwtApi]) -> None:
    api = jwt_api_factory(cors_allowed_origins=["https://app.example.test"])
    response = api.client.options(
        "/v1/agent/invoke",
        headers={
            "Origin": "https://app.example.test",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,x-workspace-id",
        },
    )
    assert response.status_code == 200


def test_a_workspace_is_refused_without_a_login(
    members: FakeWorkspaces, jwt_api: JwtApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        api_main, "settings", jwt_api.settings.model_copy(update={"auth_mode": "none"})
    )
    assert _ask(jwt_api, {"X-Workspace-Id": str(ACME)}).json() == {"detail": "workspace_not_found"}


def test_the_request_limit_is_per_person_and_comes_before_the_membership_read(
    jwt_api: JwtApi,
    members: FakeWorkspaces,
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        api_main, "settings", api_main.settings.model_copy(update={"rate_limit_enabled": True})
    )
    limiter = InMemoryTokenBucketRateLimiter(capacity=3, requests_per_window=1, window_seconds=3600)
    monkeypatch.setattr(api_main, "principal_rate_limiter", limiter)
    token = make_token("alice")
    places = [ACME, GLOBEX, uuid.uuid4(), ACME, uuid.uuid4(), None]
    seen = [_ask(jwt_api, _headers(token, place)).status_code for place in places]
    assert seen == [200, 200, 404, 429, 429, 429]
    assert members.reads == 3


def test_transfer_slots_are_per_person_in_every_workspace(
    jwt_api: JwtApi,
    members: FakeWorkspaces,
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held: list[str] = []

    class Full:
        def acquire(self, key: str) -> None:
            held.append(key)
            raise DownloadBusyError("busy")

        take = acquire

    async def no_replay(*args: object) -> None:
        return None

    monkeypatch.setattr(api_main, "_download_slots", Full())
    monkeypatch.setattr(api_main, "_upload_slots", Full())
    monkeypatch.setattr(api_main.knowledge, "check_upload", no_replay)
    item = uuid.uuid4()
    token = make_token("alice", scopes="knowledge:read knowledge:write")
    for place in (None, ACME, GLOBEX):
        headers = _headers(token, place)
        jwt_api.client.get(f"/v1/knowledge/documents/{item}/file", headers=headers)
        jwt_api.client.post(f"/v1/knowledge/bases/{item}/documents", headers=headers)
    assert held == [principal_owner_key(_person("alice"), KEY)] * 6
