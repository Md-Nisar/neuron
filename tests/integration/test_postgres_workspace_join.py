"""Joining a company with a link (WS-03.03, ADR 0023 decision 9)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import psycopg
import pytest
import structlog.testing
from pg_harness import until_blocked
from test_postgres_roles import RoleDatabase, _rows, role_db, roles  # noqa: F401
from test_postgres_workspace_invitations import Call, _open, call  # noqa: F401
from test_postgres_workspace_knowledge import _key
from test_postgres_workspace_members import Ask, _id, ask  # noqa: F401
from tests.conftest import ACME, GLOBEX, JwtApi, bearer

from neuron_agent.api import main as api_main
from neuron_agent.errors.base import WorkspaceAlreadyMemberError, WorkspaceInvitationNotFoundError

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

type Join = Callable[..., httpx.Response]
_GONE = (404, "workspace_invitation_not_found")


@pytest.fixture
def join(call: Call, jwt_api: JwtApi, make_token: Callable[..., str]) -> Join:  # noqa: F811
    def send(
        who: str, token: str, name: str = "New", scopes: str = "workspaces:manage"
    ) -> httpx.Response:
        return jwt_api.client.post(
            "/v1/workspace/invitations/accept",
            json={"token": token, "display_name": name},
            headers=bearer(make_token(sub=who, scopes=scopes)),
        )

    return send


def _link(call: Call, who: str = "olga", role: str = "member", **options: Any) -> str:  # noqa: F811
    return str(call(who, "POST", json={"role": role}, **options).json()["token"])


def _answer(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["detail"]


async def _people(db: RoleDatabase) -> list[tuple[Any, ...]]:  # noqa: F811
    query = "SELECT * FROM neuron_workspace_members ORDER BY member_key"
    return await _rows(db.migrator_dsn, query)


@pytest.mark.parametrize("role", ["admin", "member"])
async def test_a_link_lets_one_person_in_once(
    ask: Ask,  # noqa: F811
    call: Call,  # noqa: F811
    join: Join,
    role: str,
) -> None:
    token = _link(call, role=role)
    with structlog.testing.capture_logs() as logs:
        joined = join("nia", token, "  Nia   K ")
    assert (joined.status_code, joined.json()) == (
        200,
        {"workspace_id": str(ACME), "name": "c", "role": role},
    )
    place = await api_main.workspaces.membership(ACME, _key("nia", None))
    assert place is not None
    assert (place.role, place.member_key) == (role, _key("nia", ACME))
    assert await api_main.workspaces.membership(GLOBEX, _key("nia", None)) is None
    assert "Nia K" in {member["display_name"] for member in ask("olga").json()["members"]}
    [event] = [e for e in logs if e["event"] == "workspace_invitation_used"]
    assert (event["actor"], event["role"], event["workspace_id"]) == (
        _key("nia", ACME)[:12],
        role,
        str(ACME),
    )
    assert token not in str(logs)
    assert _answer(join("zoe", token)) == _GONE
    assert _open(call) == []


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE neuron_workspace_invitations SET expires_at = now()",
        "UPDATE neuron_workspace_invitations SET revoked_at = now()",
        "UPDATE neuron_workspaces SET status = 'suspended'",
        "UPDATE neuron_workspaces SET status = 'deleting'",
        # Behind the app's back, so only the check when a link is used can notice.
        "UPDATE neuron_workspace_members SET role = 'member' WHERE display_name = 'adam'",
        "UPDATE neuron_workspace_members SET removed_at = now() WHERE display_name = 'adam'",
    ],
)
async def test_a_link_that_is_no_longer_good_lets_nobody_in(
    call: Call,  # noqa: F811
    join: Join,
    role_db: RoleDatabase,  # noqa: F811
    change: str,
) -> None:
    token = _link(call, "adam")
    await _rows(role_db.migrator_dsn, change + " RETURNING 1")
    before = await _people(role_db)
    with structlog.testing.capture_logs() as logs:
        assert _answer(join("nia", token)) == _GONE
        assert _answer(join("nia", "wrong")) == _GONE  # looks the same
    assert await _people(role_db) == before
    refused = [e for e in logs if e["event"] == "workspace_invitation_refused"]
    assert [e["actor"] for e in refused] == [_key("nia", None)[:12]] * 2
    assert [e["workspace_id"] for e in refused] == [str(ACME), None]


async def test_a_link_never_changes_a_member_and_stays_usable(
    call: Call,  # noqa: F811
    join: Join,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    token = _link(call, role="admin")
    before = await _people(role_db)
    for who in ("mia", "olga"):
        assert _answer(join(who, token)) == (409, "workspace_already_member")
    assert await _people(role_db) == before
    assert join("nia", token).status_code == 200


async def test_someone_who_left_comes_back_to_their_own_data_with_the_links_role(
    ask: Ask,  # noqa: F811
    call: Call,  # noqa: F811
    join: Join,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    own = _link(call, "adam", "admin")
    assert ask("olga", "adam", "gone").status_code == 204
    await _rows(
        role_db.migrator_dsn,
        "UPDATE neuron_workspace_members SET joined_at = '2020-01-01' WHERE member_id = %s"
        " RETURNING 1",
        (_id("adam"),),
    )
    assert _answer(join("adam", own)) == _GONE  # not with a link they made themselves
    assert join("adam", _link(call), "Adam").status_code == 200
    query = (
        "SELECT member_key, role, display_name, removed_at, joined_at > now() - interval '1 minute'"
        " FROM neuron_workspace_members WHERE member_id = %s"
    )
    assert await _rows(role_db.migrator_dsn, query, (_id("adam"),)) == [
        (_key("adam", ACME), "member", "Adam", None, True)
    ]


async def test_a_removed_member_cannot_come_back_with_a_link_from_before(
    ask: Ask,  # noqa: F811
    call: Call,  # noqa: F811
    join: Join,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    kept = _link(call)  # a colleague's link, which stays open
    assert ask("olga", "mia", "gone").status_code == 204
    before = await _people(role_db)
    with structlog.testing.capture_logs() as logs:
        assert _answer(join("mia", kept)) == _GONE
    assert await _people(role_db) == before
    assert "workspace_invitation_refused" in [e["event"] for e in logs]
    assert join("nia", kept).status_code == 200  # it was not used up
    assert join("mia", _link(call)).status_code == 200


async def test_a_link_made_while_a_removal_waits_does_not_undo_it(
    ask: Ask,  # noqa: F811
    call: Call,  # noqa: F811
    join: Join,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn) as conn:
        await conn.execute("SELECT 1 FROM neuron_workspace_members WHERE role = 'owner' FOR SHARE")
        removal = asyncio.create_task(asyncio.to_thread(ask, "olga", "mia", "gone"))
        await until_blocked(role_db.migrator_dsn, removal)
        token = _link(call, "adam")
        await conn.commit()
    assert (await removal).status_code == 204
    assert _answer(join("mia", token)) == _GONE


async def test_two_people_cannot_use_one_link_at_the_same_moment(
    call: Call,  # noqa: F811
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    token, store = _link(call), api_main.workspaces
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn) as conn:
        await conn.execute("SELECT 1 FROM neuron_workspace_invitations FOR UPDATE")
        both = [
            asyncio.create_task(
                store.join(token, _key(who, None), lambda _, who=who: _key(who, ACME), who)
            )
            for who in ("nia", "zoe")
        ]
        await until_blocked(role_db.migrator_dsn, *both)
        await conn.commit()
    ends = await asyncio.gather(*both, return_exceptions=True)
    assert sum(isinstance(end, WorkspaceInvitationNotFoundError) for end in ends) == 1
    assert len(await _people(role_db)) == 7


async def test_joining_needs_a_login_the_scope_and_the_feature(
    call: Call,  # noqa: F811
    join: Join,
    jwt_api: JwtApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = _link(call)
    body = {"token": token, "display_name": "Nia"}
    assert jwt_api.client.post("/v1/workspace/invitations/accept", json=body).status_code == 401
    assert join("nia", token, scopes="workspaces:read").status_code == 403
    for name in ("", "  ", "a" * 101, "Ol\u202ega", "Ol\u200bga", "\u3164", "\u2800", "..."):
        assert join("nia", token, name).status_code == 422
    with monkeypatch.context() as off:
        settings = api_main.settings.model_copy(update={"workspaces_enabled": False})
        off.setattr(api_main, "settings", settings)
        assert _answer(join("nia", token)) == _GONE
    assert join("nia", token).status_code == 200


async def test_guessing_is_rate_limited(
    call: Call,  # noqa: F811
    join: Join,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    on = {"rate_limit_enabled": True}
    monkeypatch.setattr(api_main, "settings", api_main.settings.model_copy(update=on))
    answers = [join("nia", f"guess-{n}").status_code for n in range(40)]
    assert answers[0] == 404
    assert answers[-1] == 429


async def test_one_person_with_two_links_uses_only_one(
    call: Call,  # noqa: F811
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    store, key = api_main.workspaces, _key("nia", None)
    links = [_link(call), _link(call)]
    ends = await asyncio.gather(
        *(store.join(link, key, lambda _: _key("nia", ACME), "Nia") for link in links),
        return_exceptions=True,
    )
    assert sum(isinstance(end, WorkspaceAlreadyMemberError) for end in ends) == 1
    assert len(_open(call)) == 1


async def test_a_member_who_uses_a_link_never_waits_for_a_change_to_their_own_row(
    call: Call,  # noqa: F811
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    token = _link(call)
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn) as conn:
        await conn.execute(
            "SELECT 1 FROM neuron_workspace_members WHERE member_id = %s FOR UPDATE", (_id("adam"),)
        )
        late = api_main.workspaces.join(
            token, _key("adam", None), lambda _: _key("adam", ACME), "Adam"
        )
        with pytest.raises(WorkspaceAlreadyMemberError):
            await asyncio.wait_for(late, 2)


async def test_the_link_not_the_header_names_the_company(
    call: Call,  # noqa: F811
    jwt_api: JwtApi,
    make_token: Callable[..., str],
) -> None:
    def send(who: str, token: str, header: str) -> httpx.Response:
        return jwt_api.client.post(
            "/v1/workspace/invitations/accept",
            json={"token": token, "display_name": "New"},
            headers={
                **bearer(make_token(sub=who, scopes="workspaces:manage")),
                "X-Workspace-Id": header,
            },
        )

    with structlog.testing.capture_logs() as logs:
        assert _answer(send("mia", "wrong", str(ACME))) == _GONE
    [event] = [e for e in logs if e["event"] == "workspace_invitation_refused"]
    assert event["workspace_id"] is None
    token = _link(call)
    assert _answer(send("nia", token, str(ACME))) == (404, "workspace_not_found")
    assert len(_open(call)) == 1  # not used up
