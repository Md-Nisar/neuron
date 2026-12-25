"""Seeing a company's members and changing their roles (WS-03.02, ADR 0023 decision 6)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import psycopg
import pytest
import structlog.testing
from pg_harness import until_blocked
from test_postgres_knowledge_api import _Connections
from test_postgres_roles import RoleDatabase, _denied, _rows, _setup, role_db, roles  # noqa: F401
from test_postgres_workspace_knowledge import _in, _key
from tests.conftest import ACME, GLOBEX, JwtApi

from neuron_agent.api import main as api_main
from neuron_agent.errors.base import PersistenceError, WorkspaceRoleError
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
    monkeypatch.setattr(api_main, "workspaces", PostgresWorkspaces(lambda: connections, "idp"))
    on = jwt_api.settings.model_copy(update={"workspaces_enabled": True})
    monkeypatch.setattr(api_main, "settings", on)

    def call(who: str, target: str | None = None, role: str = "", **options: Any) -> httpx.Response:
        token = make_token(
            sub=who, scopes=options.get("scopes", "workspaces:read workspaces:manage")
        )
        headers = _in(options.get("place", ACME), token)
        if target is None:
            return jwt_api.client.get(_MEMBERS, headers=headers)
        path = f"{_MEMBERS}/{'me' if target == 'me' else _id(target)}"
        if role == "gone":
            return jwt_api.client.delete(path, headers=headers)
        return jwt_api.client.patch(path, headers=headers, json={"role": role})

    return call


def _id(who: str) -> uuid.UUID:
    return uuid.UUID(int=[*_PEOPLE, "nobody"].index(who) + 1)


async def _role(db: RoleDatabase, who: str) -> str:  # noqa: F811
    query = "SELECT role FROM neuron_workspace_members WHERE member_id = %s"
    return str((await _rows(db.migrator_dsn, query, (_id(who),)))[0][0])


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


@pytest.mark.parametrize(
    ("who", "target", "role", "status"),
    [
        ("olga", "mia", "owner", 204),
        ("olga", "adam", "member", 204),
        ("adam", "mia", "admin", 204),
        ("adam", "ana", "member", 204),
        ("adam", "adam", "member", 204),
        ("adam", "mia", "owner", 403),
        ("adam", "adam", "owner", 403),
        ("adam", "olga", "member", 403),
        ("mia", "mia", "admin", 403),
        ("mia", "adam", "member", 403),
        ("olga", "olga", "admin", 409),  # the last owner
        ("olga", "gus", "member", 404),  # another company's member
        ("olga", "nobody", "member", 404),
        ("olga", "rex", "admin", 404),  # removed from Acme
        ("olga", "mia", "superuser", 422),
    ],
)
async def test_who_may_give_which_role(
    ask: Ask,
    role_db: RoleDatabase,  # noqa: F811
    who: str,
    target: str,
    role: str,
    status: int,
) -> None:
    before = await _role(role_db, target) if target != "nobody" else None
    with structlog.testing.capture_logs() as logs:
        assert ask(who, target, role).status_code == status
    if before is not None:
        assert await _role(role_db, target) == (role if status == 204 else before)
    changed = [e for e in logs if e["event"] == "workspace_member_role_changed"]
    denied = [e for e in logs if e["event"] == "authorization_denied"]
    assert (len(changed), len(denied)) == (status == 204, status == 403)
    for event in changed + denied:
        assert (event["actor"], event["workspace_id"]) == (_key(who, ACME)[:12], str(ACME))
        assert event["resource_id"] in (_key(target, ACME)[:12], str(ACME))


async def test_a_role_counts_from_the_next_request(ask: Ask) -> None:
    assert ask("adam").status_code == 200
    assert ask("olga", "adam", "member").status_code == 204
    assert ask("adam").status_code == 403
    assert ask("adam", "mia", "admin").status_code == 403


@pytest.mark.parametrize(
    ("who", "target", "status"),
    [
        ("olga", "adam", 204),
        ("adam", "mia", 204),
        ("adam", "ana", 204),
        ("mia", "me", 204),
        ("adam", "me", 204),
        ("adam", "olga", 403),
        ("mia", "ana", 403),
        ("mia", "mia", 403),  # with an ID it is managing, also for oneself
        ("olga", "me", 409),
        ("olga", "olga", 409),
        ("olga", "gus", 404),
        ("olga", "rex", 404),
    ],
)
async def test_who_may_remove_whom(
    ask: Ask,
    role_db: RoleDatabase,  # noqa: F811
    who: str,
    target: str,
    status: int,
) -> None:
    person = who if target == "me" else target
    query = "SELECT removed_at IS NULL, member_key FROM neuron_workspace_members WHERE member_id=%s"
    before = await _rows(role_db.migrator_dsn, query, (_id(person),))
    with structlog.testing.capture_logs() as logs:
        assert ask(who, target, "gone").status_code == status
    after = await _rows(role_db.migrator_dsn, query, (_id(person),))
    # The row stays: its key is the only way to find what they leave behind.
    assert after == ([(False, before[0][1])] if status == 204 else before)
    assert ask(person).status_code == 404 or status != 204  # from their next request
    removed = [e for e in logs if e["event"] == "workspace_member_removed"]
    assert len(removed) == (status == 204)
    for event in removed:
        assert event["actor"] == _key(who, ACME)[:12]
        assert event["resource_id"] == _key(person, ACME)[:12]
        assert event["action"] == f"workspaces:{'leave' if target == 'me' else 'remove_member'}"


async def test_two_owners_leaving_at_once_leave_one_behind(
    ask: Ask,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    assert ask("olga", "adam", "owner").status_code == 204
    store = api_main.workspaces
    places = [await store.membership(ACME, _key(who, None)) for who in ("olga", "adam")]
    ends = await asyncio.gather(
        *(store.remove(place, None, api_main.knowledge.hand_over) for place in places if place),
        return_exceptions=True,
    )
    assert sorted(type(end).__name__ for end in ends) == ["NoneType", "WorkspaceLastOwnerError"]


async def test_the_role_and_the_tokens_permission_must_both_allow_it(ask: Ask) -> None:
    assert ask("olga", scopes="workspaces:manage").status_code == 403
    assert ask("olga", "mia", "admin", scopes="workspaces:read").status_code == 403
    assert ask("olga", "mia", "gone", scopes="workspaces:read").status_code == 403
    assert ask("mia", "me", "gone", scopes="workspaces:read").status_code == 403


async def test_a_personal_workspace_has_no_members(ask: Ask) -> None:
    for response in (ask("olga", place=None), ask("olga", "mia", "admin", place=None)):
        assert (response.status_code, response.json()["detail"]) == (400, "workspace_required")


async def test_another_companys_members_can_be_neither_seen_nor_changed(ask: Ask) -> None:
    for response in (ask("olga", place=GLOBEX), ask("olga", "gus", "member", place=GLOBEX)):
        assert (response.status_code, response.json()["detail"]) == (404, "workspace_not_found")


_DEMOTED = "UPDATE neuron_workspace_members SET role = 'member' WHERE display_name = 'adam'"


@pytest.mark.parametrize(
    "change",
    [
        _DEMOTED,
        "UPDATE neuron_workspace_members SET removed_at = now() WHERE display_name = 'adam'",
        "UPDATE neuron_workspaces SET status = 'suspended'",
    ],
)
async def test_a_change_after_the_requests_first_check_still_counts(
    ask: Ask,
    role_db: RoleDatabase,  # noqa: F811
    change: str,
) -> None:
    """Demoted, removed or suspended while the role change was on its way."""
    store = api_main.workspaces
    place = await store.membership(ACME, _key("adam", None))
    assert place is not None
    await _rows(role_db.migrator_dsn, change + " RETURNING 1")
    with pytest.raises(WorkspaceRoleError):
        await store.set_role(place, _id("mia"), "admin")
    assert await _role(role_db, "mia") == "member"


async def test_a_role_change_waits_for_one_that_is_under_way(
    ask: Ask,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    store = api_main.workspaces
    place = await store.membership(ACME, _key("adam", None))
    assert place is not None
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn) as other:
        await other.execute(_DEMOTED)
        late = asyncio.create_task(store.set_role(place, _id("mia"), "admin"))
        await until_blocked(role_db.migrator_dsn, late)
        await other.commit()
        with pytest.raises(WorkspaceRoleError):
            await late
    assert await _role(role_db, "mia") == "member"


async def test_without_the_table_both_routes_answer_503(
    ask: Ask,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    store = api_main.workspaces
    place = await store.membership(ACME, _key("olga", None))
    assert place is not None
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn, autocommit=True) as conn:
        await conn.execute("DROP TABLE neuron_workspace_members CASCADE")
    for response in (ask("olga"), ask("olga", "mia", "admin")):
        assert response.status_code == 503
    with pytest.raises(PersistenceError):
        await store.members(place)
    with pytest.raises(PersistenceError):
        await store.set_role(place, _id("mia"), "admin")


@pytest.mark.parametrize(
    "change",
    [
        *(
            f"UPDATE neuron_workspace_members SET {column} = {column}"  # noqa: S608
            for column in ("member_key", "owner_key", "workspace_id", "member_id")
        ),
        "INSERT INTO neuron_workspace_members (member_id) VALUES (gen_random_uuid())",
        "DELETE FROM neuron_workspace_members",
        "UPDATE neuron_workspaces SET status = 'active'",
    ],
)
async def test_the_app_role_may_change_nothing_else(
    ask: Ask,
    role_db: RoleDatabase,  # noqa: F811
    change: str,
) -> None:
    assert "permission denied" in await _denied(role_db.app_dsn, change)


async def test_a_person_sees_only_the_active_companies_they_are_in(
    ask: Ask,
    role_db: RoleDatabase,  # noqa: F811
    jwt_api: JwtApi,
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def mine(who: str, place: uuid.UUID | None = None, scopes: str = "workspaces:read") -> Any:
        headers = _in(place, make_token(sub=who, scopes=scopes))
        response = jwt_api.client.get("/v1/me/workspaces", headers=headers)
        return response.json()["workspaces"] if response.status_code == 200 else response

    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO neuron_workspace_members"
            " (workspace_id, owner_key, member_key, role, display_name)"
            " VALUES (%s, %s, %s, 'member', 'olga')",
            (GLOBEX, _key("olga", None), _key("olga", GLOBEX)),
        )
        await conn.execute(
            "UPDATE neuron_workspaces SET name = 'Zeta' WHERE workspace_id = %s", (ACME,)
        )
        globex = {"workspace_id": str(GLOBEX), "name": "c", "role": "member"}
        acme = {"workspace_id": str(ACME), "name": "Zeta", "role": "owner"}
        assert mine("olga") == mine("olga", ACME) == [globex, acme]
        assert mine("gus") == [globex | {"role": "owner"}]
        assert mine("rex") == mine("nobody") == []  # removed, and never a member
        assert mine("olga", scopes="threads:read").status_code == 403
        await conn.execute(
            "UPDATE neuron_workspaces SET status = 'suspended' WHERE workspace_id = %s", (GLOBEX,)
        )
        assert mine("olga") == [acme]
    monkeypatch.setattr(api_main, "settings", jwt_api.settings)
    assert mine("olga") == []
