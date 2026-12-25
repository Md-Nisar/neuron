"""Links that let someone join a company (WS-03.03, ADR 0023 decision 9)."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from typing import Any

import httpx
import psycopg
import pytest
import structlog.testing
from pg_harness import until_blocked
from test_postgres_roles import RoleDatabase, _denied, _rows, role_db, roles  # noqa: F401
from test_postgres_workspace_knowledge import _in, _key
from test_postgres_workspace_members import Ask, _id, ask  # noqa: F401
from tests.conftest import ACME, GLOBEX, JwtApi

from neuron_agent.api import main as api_main

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

_INVITATIONS = "/v1/workspace/invitations"
type Call = Callable[..., httpx.Response]


@pytest.fixture
def call(ask: Ask, jwt_api: JwtApi, make_token: Callable[..., str]) -> Call:  # noqa: F811
    def send(who: str, method: str, path: str = "", **options: Any) -> httpx.Response:
        scopes = options.pop("scopes", "workspaces:read workspaces:manage")
        headers = _in(options.pop("place", ACME), make_token(sub=who, scopes=scopes))
        return jwt_api.client.request(method, _INVITATIONS + path, headers=headers, **options)

    return send


def _open(call: Call, who: str = "olga", **options: Any) -> list[str]:
    response = call(who, "GET", **options)
    assert response.status_code == 200, response.text
    return [invitation["invitation_id"] for invitation in response.json()["invitations"]]


async def test_a_link_is_shown_once_and_only_its_hash_is_stored(
    call: Call,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    with structlog.testing.capture_logs() as logs:
        made = call("adam", "POST", json={"role": "admin"})
    assert made.status_code == 201
    body = made.json()
    token = body["token"]
    assert len(token) == 43  # 256 random bits
    assert call("adam", "POST", json={}).json()["token"] != token
    listed = call("olga", "GET")
    first, second = listed.json()["invitations"]
    assert (first["invitation_id"], first["role"], first["invited_by"]) == (
        body["invitation_id"],
        "admin",
        "adam",
    )
    assert second["role"] == "member"
    assert token not in listed.text
    stored = await _rows(
        role_db.migrator_dsn,
        "SELECT i::text, token_hash, expires_at - created_at = interval '24 hours'"
        " FROM neuron_workspace_invitations i WHERE role = 'admin'",
    )
    [(row, token_hash, a_day)] = stored
    assert token not in row
    assert (token_hash, a_day) == (hashlib.sha256(token.encode()).hexdigest(), True)
    assert token not in str(logs)
    [event] = [e for e in logs if e["event"] == "workspace_invitation_created"]
    assert (event["actor"], event["role"]) == (_key("adam", ACME)[:12], "admin")
    assert event["issuer_id"] == "idp"


async def test_only_owners_and_admins_of_that_company_manage_links(call: Call) -> None:
    link = f"/{call('olga', 'POST', json={}).json()['invitation_id']}"
    for method, path in (("GET", ""), ("POST", ""), ("DELETE", link)):
        body = {} if method == "POST" else None
        refused = call("mia", method, path, json=body)
        assert (refused.status_code, refused.json()["detail"]) == (
            403,
            "workspace_role_insufficient",
        )
        assert call("olga", method, path, json=body, scopes="threads:read").status_code == 403
        assert call("olga", method, path, json=body, place=GLOBEX).status_code == 404
        assert call("olga", method, path, json=body, place=None).status_code == 400
    assert _open(call, "gus", place=GLOBEX) == []
    foreign = call("gus", "DELETE", link, place=GLOBEX)
    assert (foreign.status_code, foreign.json()["detail"]) == (
        404,
        "workspace_invitation_not_found",
    )
    assert len(_open(call)) == 1


async def test_a_company_has_at_most_100_open_links(
    call: Call,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO neuron_workspace_invitations"
            " (invitation_id, workspace_id, token_hash, role, sent_by)"
            " SELECT gen_random_uuid(), %s, md5(n::text) || md5(n::text), 'member', %s"
            " FROM generate_series(1, 99) n",
            (ACME, _key("olga", ACME)),
        )
    last = call("adam", "POST", json={})
    assert last.status_code == 201
    full = call("olga", "POST", json={})
    assert (full.status_code, full.json()["detail"]) == (409, "workspace_too_many_invitations")
    assert call("gus", "POST", json={}, place=GLOBEX).status_code == 201
    assert call("adam", "DELETE", f"/{last.json()['invitation_id']}").status_code == 204
    assert call("olga", "POST", json={}).status_code == 201


async def test_a_company_makes_at_most_500_links_a_day_whatever_became_of_them(
    call: Call,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO neuron_workspace_invitations"
            " (invitation_id, workspace_id, token_hash, role, sent_by, created_at, revoked_at)"
            " SELECT gen_random_uuid(), %s, md5(n::text) || md5(n::text), 'member', %s,"
            " now() - CASE WHEN n = 1 THEN interval '25 hours' ELSE interval '1 hour' END, now()"
            " FROM generate_series(1, 500) n",
            (ACME, _key("olga", ACME)),
        )
    assert call("adam", "POST", json={}).status_code == 201
    full = call("olga", "POST", json={})
    assert (full.status_code, full.json()["detail"]) == (409, "workspace_too_many_invitations")


@pytest.mark.parametrize("role", ["owner", "", None])
async def test_a_link_never_makes_an_owner(
    call: Call,
    role_db: RoleDatabase,  # noqa: F811
    role: str | None,
) -> None:
    assert call("olga", "POST", json={"role": role}).status_code == 422
    async with await psycopg.AsyncConnection.connect(role_db.app_dsn) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            await conn.execute(
                "INSERT INTO neuron_workspace_invitations"
                " (invitation_id, workspace_id, token_hash, role, sent_by)"
                " VALUES (gen_random_uuid(), %s, %s, 'owner', %s)",
                (ACME, "a" * 64, _key("olga", ACME)),
            )


async def test_a_revoked_or_expired_link_is_no_longer_open(
    call: Call,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    first, second = (call("olga", "POST", json={}).json()["invitation_id"] for _ in range(2))
    assert call("adam", "DELETE", f"/{first}").status_code == 204  # also a colleague's
    assert call("adam", "DELETE", f"/{first}").status_code == 404
    assert _open(call) == [second]
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn) as conn:
        await conn.execute("UPDATE neuron_workspace_invitations SET expires_at = now()")
    assert _open(call) == []
    assert call("adam", "DELETE", f"/{second}").status_code == 404


@pytest.mark.parametrize(
    ("change", "kept"),
    [
        (("olga", "adam", "gone"), False),
        (("adam", "me", "gone"), False),
        (("olga", "adam", "member"), False),
        (("olga", "adam", "owner"), True),
        (("olga", "ana", "gone"), True),
    ],
)
async def test_links_end_with_their_senders_role(
    ask: Ask,  # noqa: F811
    call: Call,
    change: tuple[str, str, str],
    kept: bool,
) -> None:
    link = call("adam", "POST", json={}).json()["invitation_id"]
    other = call("olga", "POST", json={}).json()["invitation_id"]
    assert ask(*change).status_code == 204
    assert _open(call) == ([link, other] if kept else [other])


async def test_a_link_made_during_its_senders_demotion_is_refused(
    ask: Ask,  # noqa: F811
    call: Call,
    role_db: RoleDatabase,  # noqa: F811
) -> None:
    store = api_main.workspaces
    place = await store.membership(ACME, _key("adam", None))
    assert place is not None
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn) as other:
        await other.execute(
            "UPDATE neuron_workspace_members SET role = 'member' WHERE member_id = %s",
            (_id("adam"),),
        )
        late = asyncio.create_task(store.invite(place, "admin"))
        await until_blocked(role_db.migrator_dsn, late)
        await other.commit()
        with pytest.raises(Exception, match="role does not allow"):
            await late
    assert _open(call) == []


@pytest.mark.parametrize(
    "change",
    [
        *(
            f"UPDATE neuron_workspace_invitations SET {column} = {column}"  # noqa: S608
            for column in ("token_hash", "role", "sent_by", "workspace_id", "expires_at")
        ),
        "DELETE FROM neuron_workspace_invitations",
        "INSERT INTO neuron_workspace_invitations (expires_at) VALUES ('infinity')",
    ],
)
async def test_the_app_role_cannot_rewrite_a_link(
    ask: Ask,  # noqa: F811
    role_db: RoleDatabase,  # noqa: F811
    change: str,
) -> None:
    async with await psycopg.AsyncConnection.connect(role_db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO neuron_workspace_invitations"
            " (invitation_id, workspace_id, token_hash, role, sent_by)"
            " VALUES (gen_random_uuid(), %s, repeat('a', 64), 'member', %s)",
            (ACME, _key("olga", ACME)),
        )
    assert "permission denied" in await _denied(role_db.app_dsn, change)
