"""An owner's export of the company's people and shared knowledge (ADR 0023; WS-04.04)."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
import structlog.testing
from test_postgres_knowledge_api import api  # noqa: F401
from test_postgres_knowledge_quotas import _pdf
from test_postgres_roles import RoleDatabase, role_db, roles  # noqa: F401
from test_postgres_workspace_knowledge import _create, _in, client  # noqa: F401
from test_postgres_workspace_quotas import _send
from test_postgres_workspace_sharing import _put, acme  # noqa: F401
from tests.conftest import ACME, GLOBEX, JwtApi

from neuron_agent.api import main as api_main

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

_PATH = "/v1/workspace/export"
_KNOWLEDGE = "knowledge:read knowledge:write knowledge:admin"


async def test_an_owner_exports_people_and_shared_knowledge_and_nothing_private(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
    make_token: Callable[..., str],
) -> None:
    http, _ = acme

    def person(who: str, place: uuid.UUID | None = ACME, **claims: object) -> dict[str, str]:
        return _in(place, make_token(who, scopes=f"{_KNOWLEDGE} workspaces:read", **claims))

    bob, owner = person("bob"), person("dan")
    shared, by_role, private = (_create(http, bob)["kb_id"] for _ in range(3))
    for kb in (shared, by_role, private):
        assert _send(http, bob, kb, 1) == (202, None)
    assert _put(http, bob, shared, workspace="read").status_code == 200
    grants = [{"role": "finance", "access": "read"}]
    assert _put(http, bob, by_role, grants=grants).status_code == 200
    own = _create(http, owner)["kb_id"]  # the exporter's own unshared one stays out too
    elsewhere = _create(http, person("alice", GLOBEX))["kb_id"]
    _create(http, person("dan", None))

    with structlog.testing.capture_logs() as logs:
        response = http.client.get(_PATH, headers=owner)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["workspace_id"] == str(ACME)
    assert {m["display_name"]: m["role"] for m in body["members"]} == {
        "alice": "owner",
        "dan": "owner",
        "erin": "owner",
        "adam": "admin",
        "bob": "member",
    }
    [base] = body["knowledge_bases"]
    assert (base["kb_id"], base["access"]) == (shared, "admin")
    assert [d["size_bytes"] for d in base["documents"]] == [len(_pdf(1))]
    assert body["knowledge_bases_not_included"] == 1
    for hidden in (by_role, private, own, elsewhere):
        assert hidden not in response.text
    [event] = [line for line in logs if line["event"] == "workspace_exported"]
    assert (event["resource_id"], event["count"]) == (str(ACME), 1)

    # With the role, the owner may read that base, so it is exported too.
    with_role = http.client.get(_PATH, headers=person("dan", roles=["finance"])).json()
    assert {b["kb_id"] for b in with_role["knowledge_bases"]} == {shared, by_role}
    assert with_role["knowledge_bases_not_included"] == 0


@pytest.mark.parametrize(
    ("who", "place", "scopes", "status", "code"),
    [
        ("adam", ACME, f"{_KNOWLEDGE} workspaces:read", 403, "workspace_role_insufficient"),
        ("bob", ACME, f"{_KNOWLEDGE} workspaces:read", 403, "workspace_role_insufficient"),
        ("carol", ACME, f"{_KNOWLEDGE} workspaces:read", 404, "workspace_not_found"),
        ("dan", None, f"{_KNOWLEDGE} workspaces:read", 400, "workspace_required"),
        ("dan", ACME, _KNOWLEDGE, 403, "authorization_error"),
        ("dan", ACME, "workspaces:read", 403, "authorization_error"),
    ],
)
async def test_nobody_else_can(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
    make_token: Callable[..., str],
    who: str,
    place: uuid.UUID | None,
    scopes: str,
    status: int,
    code: str,
) -> None:
    with structlog.testing.capture_logs() as logs:
        refused = acme[0].client.get(_PATH, headers=_in(place, make_token(who, scopes=scopes)))
    assert (refused.status_code, refused.json()["detail"]) == (status, code)
    assert status != 403 or "authorization_denied" in [line["event"] for line in logs]


async def test_it_does_not_look_complete_while_knowledge_is_off(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    off = api_main.settings.model_copy(update={"knowledge_enabled": False})
    monkeypatch.setattr(api_main, "settings", off)
    headers = _in(ACME, make_token("dan", scopes="workspaces:read"))
    body = acme[0].client.get(_PATH, headers=headers).json()
    assert len(body["members"]) == 5
    assert (body["knowledge_bases"], body["knowledge_bases_not_included"]) == (None, None)
