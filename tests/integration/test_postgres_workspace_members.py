"""Seeing a company's members (WS-03.02, ADR 0023 decision 6)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import httpx
import psycopg
import pytest
from test_postgres_knowledge_api import _Connections
from test_postgres_roles import RoleDatabase, _denied, _rows, _setup, role_db, roles  # noqa: F401
from test_postgres_workspace_knowledge import _in, _key
from tests.conftest import ACME, GLOBEX, JwtApi

from neuron_agent.api import main as api_main
from neuron_agent.errors.base import PersistenceError
from neuron_agent.persistence.workspaces import PostgresWorkspaces

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

_MEMBERS = "/v1/workspace/members"
_PEOPLE = {
    "olga": (ACME, "owner"),
    "adam": (ACME, "admin"),
    "ana": (ACME, "admin"),
    "mia": (ACME, "member"),
    "gus": (GLOBEX, "owner"),
    "rex": (ACME, "member"),
}
type Ask = Callable[..., httpx.Response]


@pytest.fixture
async def ask(
    role_db: RoleDatabase,  # noqa: F811
    jwt_api: JwtApi,
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> Ask:
    """Calls the API as someone in Acme, on the real tables as the app role."""
    await _setup(role_db)
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn, autocommit=True) as conn:
        for company in (ACME, GLOBEX):
            await conn.execute(
                "INSERT INTO neuron_workspaces (workspace_id, name) VALUES (%s, 'c')", (company,)
            )
        for number, (who, (company, role)) in enumerate(_PEOPLE.items(), 1):
            await conn.execute(
                "INSERT INTO neuron_workspace_members (workspace_id, owner_key, member_key, role,"
                " display_name, member_id) VALUES (%s, %s, %s, %s, %s, %s)",
                (company, _key(who, None), _key(who, company), role, who, uuid.UUID(int=number)),
            )
        await conn.execute(
            "UPDATE neuron_workspace_members SET removed_at = now() WHERE display_name = 'rex'"
        )
    connections: Any = _Connections(role_db.app_dsn)
    monkeypatch.setattr(api_main, "workspaces", PostgresWorkspaces(lambda: connections))
    on = jwt_api.settings.model_copy(update={"workspaces_enabled": True})
    monkeypatch.setattr(api_main, "settings", on)

    def call(who: str, **options: Any) -> httpx.Response:
        token = make_token(sub=who, scopes=options.get("scopes", "workspaces:read"))
        return jwt_api.client.get(_MEMBERS, headers=_in(options.get("place", ACME), token))

    return call


async def test_owners_and_admins_see_their_own_companys_people_and_no_keys(
    ask: Ask,
) -> None:
    for who in ("olga", "adam"):
        response = ask(who)
        assert response.status_code == 200
        listed = response.json()["members"]
        assert {(m["display_name"], m["role"], m["you"]) for m in listed} == {
            (name, _PEOPLE[name][1], name == who) for name in ("olga", "adam", "ana", "mia")
        }
        assert set(listed[0]) == {"member_id", "display_name", "role", "joined_at", "you"}
        for person in _PEOPLE:
            assert _key(person, None)[:12] not in response.text
            assert _key(person, ACME)[:12] not in response.text
    refused = ask("mia")
    assert (refused.status_code, refused.json()["detail"]) == (403, "workspace_role_insufficient")


async def test_the_role_and_the_tokens_permission_must_both_allow_it(ask: Ask) -> None:
    assert ask("olga", scopes="threads:read").status_code == 403


async def test_a_personal_workspace_has_no_members(ask: Ask) -> None:
    response = ask("olga", place=None)
    assert (response.status_code, response.json()["detail"]) == (400, "workspace_required")


async def test_another_companys_members_cannot_be_seen(ask: Ask) -> None:
    response = ask("olga", place=GLOBEX)
    assert (response.status_code, response.json()["detail"]) == (404, "workspace_not_found")


async def test_without_the_table_the_route_answers_503(
    ask: Ask,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    store = api_main.workspaces
    place = await store.membership(ACME, _key("olga", None))
    assert place is not None
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn, autocommit=True) as conn:
        await conn.execute("DROP TABLE neuron_workspace_members")
    assert ask("olga").status_code == 503
    with pytest.raises(PersistenceError):
        await store.members(place)
