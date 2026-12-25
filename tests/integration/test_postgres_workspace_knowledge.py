"""Knowledge bases stay in their workspace, on Postgres as the app and worker roles (WS-02.02).

ADR 0023 decision 5: every query filters on the workspace, and RLS repeats it. Each is also tested
without the other: RLS in `test_postgres_workspace_bases.py`, the filter here with RLS off.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
import structlog
import structlog.testing
import test_postgres_knowledge_purge as purge
import test_postgres_knowledge_reconcile as reconcile
import test_postgres_knowledge_reindex as reindex
from pg_harness import until_blocked
from pydantic import SecretStr
from test_postgres_knowledge_api import _Connections, _document, _requests, _send, api  # noqa: F401
from test_postgres_knowledge_ingest import _document as _queued
from test_postgres_knowledge_ingest import setup  # noqa: F401
from test_postgres_knowledge_profiles import _new_profile, _Other
from test_postgres_knowledge_search_api import _ids, _runtime, _seed
from test_postgres_knowledge_tables import _superuser, worker  # noqa: F401
from test_postgres_roles import RoleDatabase, _rows, role_db, roles  # noqa: F401
from tests.conftest import ACME, GLOBEX, JwtApi, enable_workspaces
from tests.conftest import in_workspace as _in
from tests.conftest import workspace_key as _key

from neuron_agent.api import main as api_main
from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import KnowledgeBaseNotFoundError
from neuron_agent.knowledge import tools as knowledge_tools
from neuron_agent.knowledge import worker as neuron_worker
from neuron_agent.knowledge.ingest import Ingestor
from neuron_agent.persistence.workspaces import PostgresWorkspaces
from neuron_agent.schemas.knowledge import KnowledgeGrant

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

_PLACES = (None, ACME, GLOBEX)
_PAIRS = [(home, place) for home in _PLACES for place in _PLACES if home != place]
_MEMBERS = (("alice", ACME), ("alice", GLOBEX), ("bob", ACME), ("carol", GLOBEX))
_SCOPES = "knowledge:read knowledge:write knowledge:admin"


async def _companies(db: RoleDatabase) -> None:
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        for company in (ACME, GLOBEX):
            await conn.execute(
                "INSERT INTO neuron_workspaces (workspace_id, name) VALUES (%s, 'c')", (company,)
            )
        for subject, company in _MEMBERS:
            await conn.execute(
                "INSERT INTO neuron_workspace_members"
                " (workspace_id, owner_key, member_key, role, display_name)"
                " VALUES (%s, %s, %s, 'member', %s)",
                (company, _key(subject, None), _key(subject, company), subject),
            )


@pytest.fixture
def client(
    api: tuple[JwtApi, RoleDatabase],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[JwtApi, RoleDatabase]:
    """The API with workspaces on; no company exists until `_companies`."""
    fake = enable_workspaces(monkeypatch, api_main.settings)
    fake.rows = {(place, _key(who, None)): _key(who, place) for who, place in _MEMBERS}
    for service in (api_main.knowledge, api_main.retriever()):
        monkeypatch.setattr(service, "_settings", api_main.settings)
    return api


def _create(api: JwtApi, headers: dict[str, str]) -> dict[str, Any]:  # noqa: F811
    response = api.client.post(
        "/v1/knowledge/bases", json={"name": "secret plans"}, headers=headers
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


def _bases(api: JwtApi, headers: dict[str, str]) -> list[str]:  # noqa: F811
    response = api.client.get("/v1/knowledge/bases", headers=headers)
    assert response.status_code == 200, response.text
    return [base["kb_id"] for base in response.json()["bases"]]


def _share(api: JwtApi, headers: dict[str, str], kb: str) -> None:  # noqa: F811
    body = {"grants": [{"role": "finance", "access": "admin"}]}
    path = f"/v1/knowledge/bases/{kb}/grants"
    assert api.client.put(path, json=body, headers=headers).status_code == 200


def _found(api: JwtApi, headers: dict[str, str]) -> list[str]:  # noqa: F811
    response = api.client.post(
        "/v1/knowledge/search", json={"query": "quarterly budget"}, headers=headers
    )
    assert response.status_code == 200, response.text
    return _ids(response.json())


@pytest.mark.parametrize(("home", "place"), _PAIRS)
async def test_a_base_is_an_unknown_id_in_its_owners_other_workspaces(
    client: tuple[JwtApi, RoleDatabase],
    make_token: Callable[..., str],
    home: uuid.UUID | None,
    place: uuid.UUID | None,
) -> None:
    http, db = client
    if home is not None:
        await _companies(db)
    # The role is granted too, so neither kind of grant reaches across.
    alice = make_token("alice", scopes=_SCOPES, roles=["finance"])
    kb = _create(http, _in(home, alice))["kb_id"]
    _share(http, _in(home, alice), kb)
    if home is None:  # a personal base gets a role only before the first company
        await _companies(db)
    [chunk] = await _seed(db, kb, ["quarterly budget"])
    doc = await _document(db, kb)
    stored = "SELECT workspace_id, owner_key FROM knowledge.bases WHERE kb_id = %s"
    assert await _rows(db.migrator_dsn, stored, (kb,)) == [(home, _key("alice", home))]

    assert _bases(http, _in(place, alice)) == []
    assert _found(http, _in(place, alice)) == []
    for method, path, body in _requests(kb, doc, chunk):
        response = _send(http, method, path, body, _in(place, alice))
        for secret in ("secret plans", "tax return", "quarterly", kb):
            assert secret not in response.text, (method, path)
        if kb in path or doc in path:
            assert response.status_code == 404, (method, path)
    # Nothing above changed it.
    assert _bases(http, _in(home, alice)) == [kb]
    assert _found(http, _in(home, alice)) == [chunk]


@pytest.mark.parametrize("rls", [True, False])
async def test_a_role_shares_only_inside_the_bases_own_company(
    client: tuple[JwtApi, RoleDatabase], make_token: Callable[..., str], rls: bool
) -> None:
    http, db = client
    await _companies(db)
    if not rls:  # the queries' own filter must be enough
        await _superuser(db, "ALTER TABLE knowledge.bases DISABLE ROW LEVEL SECURITY")
    alice = _in(ACME, make_token("alice", scopes=_SCOPES))
    kb = _create(http, alice)["kb_id"]
    _share(http, alice, kb)
    [chunk] = await _seed(db, kb, ["quarterly budget"])
    bob = make_token("bob", scopes=_SCOPES, roles=["finance"])
    carol = make_token("carol", scopes=_SCOPES, roles=["finance"])

    assert (_bases(http, _in(ACME, bob)), _found(http, _in(ACME, bob))) == ([kb], [chunk])
    for headers in (_in(GLOBEX, carol), _in(None, carol), _in(None, bob)):
        assert (_bases(http, headers), _found(http, headers)) == ([], [])


async def test_a_personal_base_is_shared_by_role_until_the_first_company_exists(
    client: tuple[JwtApi, RoleDatabase],
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http, db = client
    alice = _in(None, make_token("alice", scopes=_SCOPES))
    kb = _create(http, alice)["kb_id"]
    _share(http, alice, kb)
    chunks = await _seed(db, kb, ["quarterly budget"])
    bob = _in(None, make_token("bob", scopes=_SCOPES, roles=["finance"]))
    assert (_bases(http, bob), _found(http, bob)) == ([kb], chunks)
    await _companies(db)
    assert _bases(http, bob) == []
    assert _bases(http, alice) == [kb]  # still its owner's
    for service in (api_main.knowledge, api_main.retriever()):  # turning companies off again
        monkeypatch.setattr(
            service, "_settings", service._settings.model_copy(update={"workspaces_enabled": False})
        )
    assert (_bases(http, bob), _found(http, bob)) == ([], [])
    assert _bases(http, alice) == [kb]
    # A role is no longer added, as it would give nobody access; the old one can be taken off.
    grants = f"/v1/knowledge/bases/{kb}/grants"
    assert http.client.get(grants, headers=alice).json()["roles_active"] is False
    refused = http.client.put(
        grants, headers=alice, json={"grants": [{"role": "finance", "access": "write"}]}
    )
    assert (refused.status_code, refused.json()) == (
        422,
        {"detail": "knowledge_personal_role_sharing_off"},
    )
    assert http.client.put(grants, headers=alice, json={"grants": []}).status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE neuron_workspace_members SET removed_at = now()",
        "UPDATE neuron_workspaces SET status = 'suspended'",
    ],
)
async def test_a_run_in_progress_loses_the_company_at_its_next_call(
    client: tuple[JwtApi, RoleDatabase], change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chat tools use the key the run began with; no request checks it again."""
    _, db = client
    await _companies(db)
    key = _key("alice", ACME)
    base = await api_main.knowledge.create(key, "plans", "self_hosted")
    await _seed(db, str(base.kb_id), ["quarterly budget"])
    route = api_main.retriever()
    monkeypatch.setattr(knowledge_tools, "create_embedding_provider", lambda _: route._embeddings)
    specs = {s.name: s.tool for s in knowledge_tools.knowledge_specs(route._settings, route._pool)}

    async def call(name: str, **args: Any) -> str:
        args["runtime"] = _runtime(key, {str(base.kb_id)})
        message = await specs[name].ainvoke(
            {"name": name, "args": args, "id": "call-1", "type": "tool_call"}
        )
        return f"{message.status} {message.content}"

    calls = (("list_knowledge_bases", {}, "plans"),)
    calls += (("search_knowledge", {"query": "quarterly budget"}, "quarterly budget"),)
    for name, args, secret in calls:
        found = await call(name, **args)
        assert found.startswith("success")
        assert secret in found
    await _superuser(db, change)
    for name, args, secret in calls:
        refused = await call(name, **args)
        assert refused.startswith("error")
        assert secret not in refused
    with pytest.raises(KnowledgeBaseNotFoundError):
        await api_main.knowledge.list(key)
    with pytest.raises(KnowledgeBaseNotFoundError):
        await api_main.retriever().search(key, "quarterly budget", k=1)


async def test_export_and_erase_cover_only_the_workspace_they_run_in(
    client: tuple[JwtApi, RoleDatabase],
) -> None:
    _, db = client
    await _companies(db)
    keys = [_key("alice", place) for place in _PLACES]
    made = [await api_main.knowledge.create(key, "plans", "self_hosted") for key in keys]
    for key, base in zip(keys, made, strict=True):
        assert [b.kb_id for b in await api_main.knowledge.export(key)] == [base.kb_id]
    assert (await api_main.knowledge.erase(keys[1])).erased_base_count == 1
    left = [[b.kb_id for b in await api_main.knowledge.list(key)] for key in keys]
    assert left == [[made[0].kb_id], [], [made[2].kb_id]]


async def _upload(db: RoleDatabase, kb: uuid.UUID, uploader: str) -> uuid.UUID:
    doc = await _document(db, str(kb))
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "UPDATE knowledge.documents SET uploaded_by = %s WHERE doc_id = %s", (uploader, doc)
        )
    return uuid.UUID(doc)


@pytest.mark.parametrize("place", [None, ACME])
async def test_only_a_companys_erase_keeps_what_the_caller_shared(
    client: tuple[JwtApi, RoleDatabase], place: uuid.UUID | None
) -> None:
    """ADR 0023 decision 10: in a company, shared bases and uploads to colleagues' bases stay."""
    _, db = client
    if place is not None:
        await _companies(db)
    alice, bob = _key("alice", place), _key("bob", place)
    service = api_main.knowledge
    shared, private = [(await service.create(alice, n, "self_hosted")).kb_id for n in "sp"]
    bobs = (await service.create(bob, "bob's", "self_hosted")).kb_id
    await service.set_grants(alice, shared, [KnowledgeGrant(role="finance", access="write")])
    if place is None:  # a personal base gets a role only before the first company
        await _companies(db)
    docs = {
        name: await _upload(db, kb, uploader)
        for name, kb, uploader in (
            ("alice's in shared", shared, alice),
            ("bob's in shared", shared, bob),
            ("alice's in private", private, alice),
            ("alice's in bob's", bobs, alice),
        )
    }
    result = await service.erase(alice)

    live = {
        row[0]
        for table, key in (("bases", "kb_id"), ("documents", "doc_id"))
        for row in await _rows(
            db.migrator_dsn,
            f"SELECT {key} FROM knowledge.{table} WHERE deleted_at IS NULL",  # noqa: S608
        )
    }
    if place is None:
        assert live == {bobs}
        assert (result.erased_base_count, result.erased_document_count) == (2, 4)
        return
    assert live == {shared, bobs, *docs.values()} - {docs["alice's in private"]}
    assert (result.erased_base_count, result.erased_document_count) == (1, 1)
    assert not result.complete  # the private base is still to purge
    await _superuser(db, f"DELETE FROM knowledge.bases WHERE kb_id = '{private}'")  # noqa: S608
    assert (await service.erase(alice)).complete  # what is kept is not waited for
    # An upload she deleted herself from the base that stays is, until its purge has run.
    deleted = docs["alice's in shared"]
    await service.delete_document(alice, deleted)
    assert not (await service.erase(alice)).complete
    await _superuser(db, f"DELETE FROM knowledge.documents WHERE doc_id = '{deleted}'")  # noqa: S608
    assert (await service.erase(alice)).complete


async def test_an_erase_waits_for_a_grant_change_and_sees_its_result(
    client: tuple[JwtApi, RoleDatabase],
) -> None:
    """Else a base unshared meanwhile would stay, private and live, in a `complete` erase."""
    _, db = client
    await _companies(db)
    alice, service = _key("alice", ACME), api_main.knowledge
    kb = (await service.create(alice, "plans", "self_hosted")).kb_id
    await service.set_grants(alice, kb, [KnowledgeGrant(role="finance", access="read")])
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn) as conn:
        # What `set_grants` does, held open before its commit.
        await conn.execute(
            "SELECT 1 FROM knowledge.bases WHERE kb_id = %s FOR NO KEY UPDATE", (kb,)
        )
        await conn.execute("DELETE FROM knowledge.grants WHERE subject_type = 'role'")
        erase = asyncio.create_task(service.erase(alice))
        await until_blocked(db.migrator_dsn, erase)
        await conn.commit()
    assert (await erase).erased_base_count == 1


async def _staff(db: RoleDatabase) -> PostgresWorkspaces:  # noqa: F811
    """Acme with three owners: Alice joined first, then Dan, then Erin. Adam is an admin and
    joined before them; Bob is a member."""
    await _companies(db)
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        for who, role, day in (("dan", "owner", 2), ("erin", "owner", 3), ("adam", "admin", 1)):
            await conn.execute(
                "INSERT INTO neuron_workspace_members"
                " (workspace_id, owner_key, member_key, role, display_name, joined_at)"
                " VALUES (%s, %s, %s, %s, %s, make_timestamptz(2020, 1, %s, 0, 0, 0))",
                (ACME, _key(who, None), _key(who, ACME), role, who, day),
            )
        await conn.execute(
            "UPDATE neuron_workspace_members SET role = 'owner', joined_at = '2020-01-01 12:00Z'"
            " WHERE display_name = 'alice' AND workspace_id = %s",
            (ACME,),
        )
    connections: Any = _Connections(db.app_dsn)
    return PostgresWorkspaces(lambda: connections, "idp")


async def _remove(
    store: PostgresWorkspaces, who: str, target: str | None, db: RoleDatabase
) -> None:  # noqa: F811
    place = await store.membership(ACME, _key(who, None))
    assert place is not None
    member_id = None
    if target is not None:
        query = "SELECT member_id FROM neuron_workspace_members WHERE member_key = %s"
        [(member_id,)] = await _rows(db.migrator_dsn, query, (_key(target, ACME),))
    await store.remove(place, member_id, api_main.knowledge.hand_over)


@pytest.mark.parametrize(
    ("remover", "leaver", "heir"),
    [
        ("erin", "bob", "erin"),
        ("adam", "bob", "alice"),
        ("bob", "bob", "alice"),
        ("alice", "alice", "dan"),
    ],
)
async def test_what_a_leaver_shared_passes_to_an_owner(
    client: tuple[JwtApi, RoleDatabase], remover: str, leaver: str, heir: str
) -> None:
    """To the owner who removes them, else to the longest-serving one."""
    _, db = client
    store, service, key = await _staff(db), api_main.knowledge, _key(leaver, ACME)
    deleted = (await service.create(key, "gone", "self_hosted")).kb_id
    await service.set_grants(key, deleted, [KnowledgeGrant(role="finance", access="read")])
    await service.delete(key, deleted)
    shared = (await service.create(key, "plans", "self_hosted")).kb_id
    private = (await service.create(key, "diary", "self_hosted")).kb_id
    personal = (await service.create(_key(leaver, None), "home", "self_hosted")).kb_id
    await service.set_grants(key, shared, [KnowledgeGrant(role="finance", access="read")])
    await service.set_grants(key, private, [KnowledgeGrant(role="finance", access="read")])
    await service.set_grants(key, private, [])
    with structlog.testing.capture_logs() as logs:
        await _remove(store, remover, None if remover == leaver else leaver, db)
    owned = {base.kb_id: base.access for base in await service.list(_key(heir, ACME))}
    assert owned == {shared: "owner"}
    [colleague] = await service.list(
        _key("dan" if heir == "erin" else "erin", ACME), frozenset({"finance"})
    )
    assert (colleague.kb_id, colleague.access) == (shared, "read")
    # The rest is still filed under the leaver, for the clean-up.
    owner = "SELECT owner_key FROM knowledge.bases WHERE kb_id = %s"
    for kb in (private, deleted):
        assert await _rows(db.migrator_dsn, owner, (kb,)) == [(key,)]
    assert await _rows(db.migrator_dsn, owner, (personal,)) == [(_key(leaver, None),)]
    grants = "SELECT subject FROM knowledge.grants WHERE kb_id = %s AND subject_type = 'owner'"
    assert await _rows(db.migrator_dsn, grants, (shared,)) == [(_key(heir, ACME),)]
    passed = [e["resource_id"] for e in logs if e["event"] == "knowledge_base_handed_over"]
    assert passed == [str(shared)]
    [event] = [e for e in logs if e["event"] == "knowledge_base_handed_over"]
    assert event["reason"] == f"new_owner:{_key(heir, ACME)[:12]}"


async def test_removal_waits_for_a_share_under_way_and_passes_the_base_on(
    client: tuple[JwtApi, RoleDatabase],
) -> None:
    _, db = client
    store, service, bob = await _staff(db), api_main.knowledge, _key("bob", ACME)
    kb = (await service.create(bob, "plans", "self_hosted")).kb_id
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn) as conn:
        await conn.execute(
            "SELECT 1 FROM knowledge.bases WHERE kb_id = %s FOR NO KEY UPDATE", (kb,)
        )
        await conn.execute(
            "INSERT INTO knowledge.grants (kb_id, subject_type, subject, access, granted_by)"
            " VALUES (%s, 'role', 'finance', 'read', %s)",
            (kb, bob),
        )
        removal = asyncio.create_task(_remove(store, "erin", "bob", db))
        await until_blocked(db.migrator_dsn, removal)
        await conn.commit()
    await removal
    assert [base.kb_id for base in await service.list(_key("erin", ACME))] == [kb]


@pytest.mark.parametrize("boss", ["adam", "alice"])
async def test_an_admin_cannot_reach_a_members_unshared_base(
    client: tuple[JwtApi, RoleDatabase],
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
    boss: str,
) -> None:
    """Whatever their role in the company (ADR 0023 decision 7)."""
    http, db = client
    monkeypatch.setattr(api_main, "workspaces", await _staff(db))
    kb = (await api_main.knowledge.create(_key("bob", ACME), "diary", "self_hosted")).kb_id
    [chunk] = await _seed(db, str(kb), ["quarterly budget"])
    headers = _in(ACME, make_token(boss, scopes=_SCOPES, roles=["finance"]))
    [(doc,)] = await _rows(db.migrator_dsn, "SELECT doc_id FROM knowledge.documents")
    assert (_bases(http, headers), _found(http, headers)) == ([], [])
    for method, path, body in _requests(str(kb), str(doc), chunk):
        if str(kb) in path or str(doc) in path:
            assert _send(http, method, path, body, headers).status_code == 404, (method, path)


async def test_nothing_passes_to_an_owner_who_is_leaving(
    client: tuple[JwtApi, RoleDatabase],
) -> None:
    _, db = client
    store, service, bob = await _staff(db), api_main.knowledge, _key("bob", ACME)
    kb = (await service.create(bob, "plans", "self_hosted")).kb_id
    await service.set_grants(bob, kb, [KnowledgeGrant(role="finance", access="read")])
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn) as conn:
        await conn.execute(
            "UPDATE neuron_workspace_members SET removed_at = now() WHERE member_key = %s",
            (_key("alice", ACME),),
        )
        leaving = asyncio.create_task(_remove(store, "bob", None, db))
        await until_blocked(db.migrator_dsn, leaving)
        await conn.commit()
    await leaving
    assert [base.kb_id for base in await service.list(_key("dan", ACME))] == [kb]


async def test_shared_bases_pass_on_while_knowledge_is_switched_off(
    client: tuple[JwtApi, RoleDatabase],
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Else they would still be the leaver's when it is switched on again, and be deleted."""
    http, db = client
    monkeypatch.setattr(api_main, "workspaces", await _staff(db))
    service, bob = api_main.knowledge, _key("bob", ACME)
    kb = (await service.create(bob, "plans", "self_hosted")).kb_id
    await service.set_grants(bob, kb, [KnowledgeGrant(role="finance", access="read")])
    headers = _in(ACME, make_token("bob", scopes="workspaces:manage"))
    with monkeypatch.context() as off:
        off.setattr(api_main.settings, "knowledge_enabled", False)
        off.setattr(service._settings, "knowledge_enabled", False)
        gone = http.client.delete("/v1/workspace/members/me", headers=headers)
    assert gone.status_code == 204
    assert [base.kb_id for base in await service.list(_key("alice", ACME))] == [kb]


async def test_a_share_that_waited_for_a_removal_is_refused(
    client: tuple[JwtApi, RoleDatabase],
) -> None:
    """Else a shared base would stay with someone who left, and go in their clean-up."""
    _, db = client
    await _staff(db)
    service, bob = api_main.knowledge, _key("bob", ACME)
    kb = (await service.create(bob, "plans", "self_hosted")).kb_id
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn) as conn:
        await conn.execute(
            "UPDATE neuron_workspace_members SET removed_at = now() WHERE member_key = %s", (bob,)
        )
        share = asyncio.create_task(
            service.set_grants(bob, kb, [KnowledgeGrant(role="finance", access="read")])
        )
        await until_blocked(db.migrator_dsn, share)
        await conn.commit()
    with pytest.raises(KnowledgeBaseNotFoundError):
        await share


@pytest.fixture
async def company_setup(
    setup: tuple[RoleDatabase, Ingestor],  # noqa: F811
) -> tuple[RoleDatabase, Ingestor]:
    """The worker tests' database, where every base they make belongs to a company."""
    db, _ = setup
    await _companies(db)
    await _superuser(
        db,
        "CREATE FUNCTION public.in_acme() RETURNS trigger LANGUAGE plpgsql AS"
        f" $$BEGIN NEW.workspace_id = '{ACME}'; RETURN NEW; END$$",
    )
    await _superuser(
        db,
        "CREATE TRIGGER in_acme BEFORE INSERT ON knowledge.bases"
        " FOR EACH ROW EXECUTE FUNCTION public.in_acme()",
    )
    return setup


@pytest.mark.parametrize(
    "job",
    [
        purge.test_only_a_tombstoned_document_is_purged,
        reconcile.test_a_stuck_document_is_requeued_then_failed_as_stalled,
        reconcile.test_an_unfinished_purge_is_queued_again_once,
        reconcile.test_only_old_blobs_no_row_names_are_deleted,
        reconcile.test_check_blobs_reports_orphans_and_flags_live_documents_without_a_file,
        reindex.test_each_base_is_embedded_once_and_the_last_one_swaps,
    ],
)
async def test_the_workers_jobs_do_the_same_for_a_companys_bases(
    company_setup: tuple[RoleDatabase, Ingestor],
    job: Callable[..., Any],
    request: pytest.FixtureRequest,
) -> None:
    """Each test here passes for personal bases in its own file; the same one must for these."""
    names = job.__code__.co_varnames[: job.__code__.co_argcount]
    values = {n: request.getfixturevalue(n) for n in names if n != "setup"}
    await job(setup=company_setup, **values)
    places = "SELECT DISTINCT workspace_id FROM knowledge.bases"
    assert await _rows(company_setup[0].migrator_dsn, places) in ([(ACME,)], [])


async def test_the_workers_job_logs_name_the_company(
    company_setup: tuple[RoleDatabase, Ingestor],
) -> None:
    db, ingestor = company_setup
    settings = Settings(env="test", postgres_worker_dsn=SecretStr("postgresql://w@h/d"))
    tasks = neuron_worker.build_app(settings, ingestor).tasks
    doc = await _queued(db, ingestor)
    [(kb,)] = await _rows(db.migrator_dsn, "SELECT kb_id FROM knowledge.documents")
    first_try = SimpleNamespace(job=SimpleNamespace(attempts=0))
    merge = [structlog.contextvars.merge_contextvars]
    with structlog.testing.capture_logs(processors=merge) as logs:
        await tasks["ingest_document"].func(first_try, str(doc))
        await tasks["reindex_kb"].func(first_try, str(kb))
        await _superuser(db, "UPDATE knowledge.documents SET deleted_at = now()")
        await tasks["purge_document"].func(str(doc))
        await _superuser(db, "UPDATE knowledge.bases SET deleted_at = now()")
        await tasks["purge_knowledge_base"].func(str(kb))
        await tasks["purge_knowledge_base"].func(str(kb))  # gone: no company to name
    assert [(line["event"], line.get("workspace_id")) for line in logs] == [
        ("knowledge.ingest.ready", str(ACME)),
        ("knowledge.reindex.base_done", str(ACME)),
        ("knowledge.purge.done", str(ACME)),
        ("knowledge.purge.done", str(ACME)),
        ("knowledge.purge.done", None),
    ]


@pytest.mark.parametrize(
    ("locality", "platform_event"),
    [("self_hosted", "knowledge_reindex_swapped"), ("hosted", "knowledge_reindex_failed")],
)
async def test_an_event_about_every_company_names_none(
    company_setup: tuple[RoleDatabase, Ingestor], locality: str, platform_event: str
) -> None:
    # The last base's job also swaps, or fails, the re-index of the whole platform.
    db, ingestor = company_setup
    kb = await reindex._ready_base(db, ingestor)
    await _new_profile(db)
    settings = Settings(env="test", postgres_worker_dsn=SecretStr("postgresql://w@h/d"))
    reindexer = reindex._reindexer(ingestor, _Other(1024), locality)
    job = neuron_worker.build_app(settings, ingestor, reindexer).tasks["reindex_kb"].func
    merge = [structlog.contextvars.merge_contextvars]
    with structlog.testing.capture_logs(processors=merge) as logs:
        await job(SimpleNamespace(job=SimpleNamespace(attempts=0)), str(kb))
        structlog.get_logger().info("after")  # the job's own lines name its company again
    named = {line["event"]: line.get("workspace_id") for line in logs}
    assert named.pop("after") == str(ACME)
    assert named.pop("knowledge.reindex.base_done", str(ACME)) == str(ACME)
    assert platform_event in named
    assert set(named.values()) == {None}
