"""Sharing a knowledge base with everyone in its company (WS-03.04, ADR 0023 decision 8)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import httpx
import psycopg
import pytest
import structlog.testing
from test_postgres_knowledge_api import api  # noqa: F401
from test_postgres_knowledge_search_api import _seed
from test_postgres_knowledge_tables import _superuser
from test_postgres_roles import RoleDatabase, _rows, _settings, role_db, roles  # noqa: F401
from test_postgres_workspace_knowledge import (
    _SCOPES,
    _bases,
    _create,
    _found,
    _in,
    _key,
    _remove,
    _staff,
    _upload,
    client,  # noqa: F401
)
from tests.conftest import ACME, GLOBEX, JwtApi

from neuron_agent.api import main as api_main
from neuron_agent.persistence import cli
from neuron_agent.persistence.migrations import MIGRATIONS

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

type Headers = Callable[..., dict[str, str]]


@pytest.fixture
async def acme(
    client: tuple[JwtApi, RoleDatabase],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[JwtApi, RoleDatabase]:
    monkeypatch.setattr(api_main, "workspaces", await _staff(client[1]))
    return client


@pytest.fixture
def signed_in(make_token: Callable[..., str]) -> Headers:
    """No token role: what they reach comes from the company alone."""

    def headers(who: str, place: uuid.UUID | None = ACME) -> dict[str, str]:
        return _in(place, make_token(who, scopes=_SCOPES))

    return headers


def _put(http: JwtApi, headers: dict[str, str], kb: str, **body: Any) -> httpx.Response:
    path = f"/v1/knowledge/bases/{kb}/grants"
    return http.client.put(path, json={"grants": [], **body}, headers=headers)


def _access(http: JwtApi, headers: dict[str, str]) -> dict[str, str]:
    response = http.client.get("/v1/knowledge/bases", headers=headers)
    return {base["kb_id"]: base["access"] for base in response.json()["bases"]}


@pytest.mark.parametrize("rls", [True, False])
@pytest.mark.parametrize("level", ["read", "write"])
async def test_everyone_in_the_company_and_nobody_else_gets_a_shared_base(
    acme: tuple[JwtApi, RoleDatabase], signed_in: Headers, level: str, rls: bool
) -> None:
    http, db = acme
    if not rls:  # the queries' own filter must be enough
        await _superuser(db, "ALTER TABLE knowledge.bases DISABLE ROW LEVEL SECURITY")
    bob, dan = signed_in("bob"), signed_in("dan")
    kb = _create(http, bob)["kb_id"]
    [chunk] = await _seed(db, kb, ["quarterly budget"])
    assert (_bases(http, dan), _found(http, dan)) == ([], [])  # only Bob, until he shares it
    with structlog.testing.capture_logs() as logs:
        shared = _put(http, bob, kb, workspace=level)
    assert shared.json() == {"grants": [], "workspace": level, "roles_active": True}
    [event] = [e for e in logs if e["event"] == "knowledge_workspace_access_changed"]
    assert (event["resource_id"], event["access"]) == (kb, level)

    # Owners and admins administer it (decision 6); a member gets the level chosen.
    await _rows(
        db.migrator_dsn,
        "UPDATE neuron_workspace_members SET role = 'member' WHERE member_key = %s RETURNING 1",
        (_key("erin", ACME),),
    )
    for who, access in (("bob", "owner"), ("dan", "admin"), ("adam", "admin"), ("erin", level)):
        assert _access(http, signed_in(who)) == {kb: access}
        assert _found(http, signed_in(who)) == [chunk]
    outside = (("carol", GLOBEX), ("alice", GLOBEX), ("dan", None), ("bob", None), ("carol", None))
    for who, place in outside:
        headers = signed_in(who, place)
        assert (_bases(http, headers), _found(http, headers)) == ([], [])

    erin = signed_in("erin")
    assert _put(http, erin, kb, workspace=None).status_code == 403
    path = f"/v1/knowledge/bases/{kb}"
    [(doc,)] = await _rows(db.migrator_dsn, "SELECT doc_id FROM knowledge.documents")
    deleted = http.client.delete(f"/v1/knowledge/documents/{doc}", headers=erin)
    assert deleted.status_code == (403 if level == "read" else 202)
    for who in ("dan", "erin"):  # only the owner deletes
        assert http.client.delete(path, headers=signed_in(who)).status_code == 403

    assert _put(http, dan, kb, workspace=None).json() == {
        "grants": [],
        "workspace": None,
        "roles_active": True,
    }
    assert (_bases(http, erin), _bases(http, dan), _bases(http, bob)) == ([], [], [kb])


async def test_the_list_says_which_bases_are_shared(
    acme: tuple[JwtApi, RoleDatabase], signed_in: Headers
) -> None:
    http, db = acme

    def shared(place: uuid.UUID | None) -> dict[str, bool]:
        listed = http.client.get("/v1/knowledge/bases", headers=signed_in("bob", place)).json()
        return {base["kb_id"]: base["shared"] for base in listed["bases"]}

    bob = signed_in("bob")
    private, everyone, role = (_create(http, bob)["kb_id"] for _ in range(3))
    _put(http, bob, everyone, workspace="read")
    _put(http, bob, role, grants=[{"role": "finance", "access": "read"}])
    assert shared(ACME) == {private: False, everyone: True, role: True}
    _put(http, bob, everyone, workspace=None)
    _put(http, bob, role)
    assert shared(ACME) == {private: False, everyone: False, role: False}

    # A role on a personal base gives nobody access while there are companies.
    own = _create(http, signed_in("bob", None))["kb_id"]
    await _rows(
        db.migrator_dsn,
        "INSERT INTO knowledge.grants (kb_id, subject_type, subject, access, granted_by)"
        " SELECT kb_id, 'role', 'finance', 'read', owner_key FROM knowledge.bases"
        " WHERE kb_id = %s RETURNING 1",
        (own,),
    )
    assert shared(None) == {own: False}


async def test_a_client_that_does_not_know_it_leaves_it_as_it_is(
    acme: tuple[JwtApi, RoleDatabase], signed_in: Headers
) -> None:
    http, _ = acme
    bob = signed_in("bob")
    kb = _create(http, bob)["kb_id"]
    _put(http, bob, kb, workspace="read")
    grants = [{"role": "finance", "access": "read"}]
    with structlog.testing.capture_logs() as logs:
        assert _put(http, bob, kb, grants=grants).json() == {
            "grants": grants,
            "workspace": "read",
            "roles_active": True,
        }
    assert "knowledge_workspace_access_changed" not in {e["event"] for e in logs}
    path = f"/v1/knowledge/bases/{kb}/grants"
    assert http.client.get(path, headers=bob).json() == {
        "grants": grants,
        "workspace": "read",
        "roles_active": True,
    }
    assert _put(http, bob, kb, workspace="admin").status_code == 422


async def test_a_personal_base_cannot_be_shared_with_a_company(
    acme: tuple[JwtApi, RoleDatabase], signed_in: Headers
) -> None:
    http, db = acme
    home = signed_in("bob", None)
    kb = _create(http, home)["kb_id"]
    answer = _put(http, home, kb, workspace="read")
    assert (answer.status_code, answer.json()["detail"]) == (400, "workspace_required")
    assert _put(http, home, kb, workspace=None).status_code == 200
    with pytest.raises(psycopg.errors.CheckViolation):
        await _superuser(db, "UPDATE knowledge.bases SET workspace_access = 'read'")


async def test_the_migration_takes_bases_that_already_exist(
    acme: tuple[JwtApi, RoleDatabase], signed_in: Headers
) -> None:
    http, db = acme
    for place in (None, ACME):
        _create(http, signed_in("bob", place))
    [migration] = [m for m in MIGRATIONS if m.name == "bases_workspace_access"]
    await _superuser(db, "ALTER TABLE knowledge.bases DROP COLUMN workspace_access")
    await _superuser(db, str(migration.sql))
    query = "SELECT workspace_access FROM knowledge.bases"
    assert await _rows(db.migrator_dsn, query) == [(None,), (None,)]


async def test_a_removed_member_loses_shared_bases_and_theirs_pass_on(
    acme: tuple[JwtApi, RoleDatabase], signed_in: Headers
) -> None:
    http, db = acme
    alices, bobs = (_create(http, signed_in(who))["kb_id"] for who in ("alice", "bob"))
    for who, kb in (("alice", alices), ("bob", bobs)):
        assert _put(http, signed_in(who), kb, workspace="read").status_code == 200
    assert set(_bases(http, signed_in("bob"))) == {alices, bobs}
    await _remove(api_main.workspaces, "erin", "bob", db)
    assert http.client.get("/v1/knowledge/bases", headers=signed_in("bob")).status_code == 404
    assert _access(http, signed_in("erin")) == {alices: "admin", bobs: "owner"}
    assert _access(http, signed_in("dan")) == {alices: "admin", bobs: "admin"}


async def test_erase_and_clean_up_keep_what_everyone_uses(
    acme: tuple[JwtApi, RoleDatabase], signed_in: Headers, monkeypatch: pytest.MonkeyPatch
) -> None:
    http, db = acme
    bob = _key("bob", ACME)
    kb = _create(http, signed_in("bob"))["kb_id"]
    assert _put(http, signed_in("bob"), kb, workspace="read").status_code == 200
    await _upload(db, uuid.UUID(kb), bob)
    result = await api_main.knowledge.erase(bob)
    assert (result.erased_base_count, result.erased_document_count) == (0, 0)
    # As if the hand-over had missed it.
    await _rows(
        db.migrator_dsn,
        "UPDATE neuron_workspace_members SET removed_at = now() - interval '31 days'"
        " WHERE member_key = %s RETURNING 1",
        (bob,),
    )
    settings = _settings(db)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    await cli._prune(3650)
    live = "SELECT kb_id::text FROM knowledge.bases WHERE deleted_at IS NULL"
    assert await _rows(db.migrator_dsn, live) == [(kb,)]


async def test_members_can_go_when_knowledge_was_off_since_before_companies(
    acme: tuple[JwtApi, RoleDatabase], signed_in: Headers, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Setup then skips the knowledge migrations, so its old tables lack the company columns."""
    _, db = acme
    for column in ("workspace_access", "workspace_id"):
        await _superuser(db, f"ALTER TABLE knowledge.bases DROP COLUMN {column} CASCADE")
    await _remove(api_main.workspaces, "erin", "bob", db)
    await _rows(
        db.migrator_dsn,
        "UPDATE neuron_workspace_members SET removed_at = now() - interval '31 days'"
        " WHERE member_key = %s RETURNING 1",
        (_key("bob", ACME),),
    )
    settings = _settings(db)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    await cli._prune(3650)  # raises if anyone's data was left
