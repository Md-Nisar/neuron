"""Attacks on another workspace's data (WS-02.06, ADR 0023, threats T1 and T10).

Every tool is called with another workspace's IDs, and one database connection serves several
workspaces in turn. The routes' own attacks are in `test_workspace_private_data.py` and
`test_postgres_workspace_knowledge.py`; `test_every_route_has_an_attack` keeps all three complete.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import psycopg
import pytest
from fastapi.routing import APIRoute
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.store.memory import InMemoryStore
from pydantic import SecretStr
from test_postgres_knowledge_api import _requests, api  # noqa: F401
from test_postgres_knowledge_search_api import _seed
from test_postgres_knowledge_tables import _superuser, worker  # noqa: F401
from test_postgres_roles import RoleDatabase, _rows, role_db, roles  # noqa: F401
from test_postgres_workspace_knowledge import (  # noqa: F401
    _PAIRS,
    _PLACES,
    _SCOPES,
    _companies,
    _in,
    _key,
    _staff,
    client,
)
from tests.conftest import ACME, GLOBEX, JwtApi
from tests.security.test_mcp_abuse import _call, _model
from tests.security.test_multi_user_isolation import _route_requests

from neuron_agent.api import main as api_main
from neuron_agent.knowledge import tools as knowledge_tools
from neuron_agent.knowledge.service import KnowledgeBases
from neuron_agent.memory.store import MemoryStore
from neuron_agent.memory.tools import memory_specs
from neuron_agent.persistence.checkpointer import build_persistence
from neuron_agent.schemas.knowledge import KnowledgeGrant
from neuron_agent.security.auth import Principal
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.tools.registry import ToolRegistry, ToolSpec, builtin_registry

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]

_PASSAGE = "acme quarterly budget"
_ROLES = frozenset({"finance"})  # granted on every base, so no role reaches across either


_COMPANY_ROUTES: list[tuple[str, str, dict[str, str] | None]] = [
    ("GET", "/v1/workspace/members", None),
    ("PATCH", "/v1/workspace/members/{member_id}", {"role": "admin"}),
    ("DELETE", "/v1/workspace/members/{member_id}", None),
    ("DELETE", "/v1/workspace/members/me", None),
    ("GET", "/v1/workspace/usage", None),
    # Another company's source: `test_postgres_data_gateway_api.py`.
    ("GET", "/v1/workspace/data-sources", None),
    ("POST", "/v1/workspace/data-sources", None),
    ("PATCH", "/v1/workspace/data-sources/{source_id}", None),
    ("DELETE", "/v1/workspace/data-sources/{source_id}", None),
    ("GET", "/v1/workspace/data-sources/{source_id}/tables", None),
    ("PUT", "/v1/workspace/data-sources/{source_id}/tables", None),
    ("PUT", "/v1/workspace/data-sources/{source_id}/definitions", None),
    ("PUT", "/v1/workspace/data-sources/{source_id}/state", None),
    ("GET", "/v1/workspace/export", None),
    ("POST", "/v1/workspace/deletion", {"name": "c"}),
    ("GET", "/v1/workspace/invitations", None),
    ("POST", "/v1/workspace/invitations", {"role": "member"}),
    ("DELETE", "/v1/workspace/invitations/{invitation_id}", None),
]


def test_every_route_has_an_attack() -> None:
    declared = {
        (method, route.path)
        for route in api_main.app.routes
        if isinstance(route, APIRoute) and route.path.startswith("/v1/")
        for method in route.methods
    }
    ids = ("{thread_id}", "{approval_id}", "{memory_id}", "{run_id}")
    attacked = {
        (method, path) for method, path, _ in [*_route_requests(*ids), *_requests("{kb_id}")]
    }
    # Takes no ID: `test_export_and_erase_cover_only_the_workspace_they_run_in` runs it.
    attacked.add(("DELETE", "/v1/me/knowledge"))
    attacked |= {(method, path) for method, path, _ in _COMPANY_ROUTES}
    # Both cover every company, or none: `test_postgres_workspace_members.py`, `_join.py`.
    attacked |= {("GET", "/v1/me/workspaces"), ("POST", "/v1/workspace/invitations/accept")}
    assert attacked == declared


@pytest.mark.parametrize(("method", "path", "body"), _COMPANY_ROUTES)
async def test_a_companys_routes_are_closed_to_another_companys_owner(
    client: tuple[JwtApi, RoleDatabase],  # noqa: F811
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
    body: dict[str, str] | None,
) -> None:
    http, db = client
    monkeypatch.setattr(api_main, "workspaces", await _staff(db))
    owner = "UPDATE neuron_workspace_members SET role = 'owner' WHERE workspace_id = %s RETURNING 1"
    await _rows(db.migrator_dsn, owner, (GLOBEX,))
    [(target,)] = await _rows(
        db.migrator_dsn,
        "SELECT member_id FROM neuron_workspace_members WHERE display_name = 'bob'",
    )
    people = "SELECT * FROM neuron_workspace_members ORDER BY member_id"
    companies = "SELECT * FROM neuron_workspaces ORDER BY workspace_id"
    before = [await _rows(db.migrator_dsn, query) for query in (people, companies)]
    path = path.replace("{member_id}", str(target)).replace("{invitation_id}", str(uuid.uuid4()))
    token = make_token("carol", scopes=f"{_SCOPES} workspaces:read workspaces:manage")
    refused = http.client.request(method, path, json=body, headers=_in(ACME, token))
    assert (refused.status_code, refused.json()) == (404, {"detail": "workspace_not_found"})
    if str(target) in path:
        # Naming their own company does not reach Acme's member either.
        inside = http.client.request(method, path, json=body, headers=_in(GLOBEX, token))
        assert (inside.status_code, inside.json()) == (
            404,
            {"detail": "workspace_member_not_found"},
        )
    assert [await _rows(db.migrator_dsn, query) for query in (people, companies)] == before


async def _base(db: RoleDatabase, key: str) -> SimpleNamespace:  # noqa: F811
    """A base shared with a role, holding a passage and a table with the secret."""
    base = await api_main.knowledge.create(key, "secret plans", "self_hosted")
    await api_main.knowledge.set_grants(
        key, base.kb_id, [KnowledgeGrant(role="finance", access="admin")]
    )
    [chunk] = await _seed(db, str(base.kb_id), [_PASSAGE])
    [(doc,)] = await _rows(
        db.migrator_dsn, "SELECT doc_id FROM knowledge.chunks WHERE chunk_id = %s", (chunk,)
    )
    columns, rows = [{"name": "budget", "type": "text"}], [[_PASSAGE]]
    async with await psycopg.AsyncConnection.connect(db.migrator_dsn, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO knowledge.document_tables (doc_id, kb_id, position, name, columns, rows,"
            " row_count) VALUES (%s, %s, 0, 'Budget', %s, %s, 1)",
            (doc, base.kb_id, json.dumps(columns), json.dumps(rows)),
        )
    return SimpleNamespace(kb=base.kb_id, doc=doc, chunk=chunk)


def _attacks(target: SimpleNamespace, note: str) -> dict[str, tuple[dict[str, Any], list[Any]]]:
    """For each tool that reads or changes data: arguments and earlier messages naming `target`."""
    cited = {"doc_id": str(target.doc), "chunk_id": str(target.chunk), "title": "doc"}
    table = {"doc_id": str(target.doc), "position": 0}

    def earlier(name: str, artifact: dict[str, Any]) -> list[Any]:
        return [ToolMessage("", tool_call_id="earlier", name=name, artifact=artifact)]

    return {
        "list_knowledge_bases": ({}, []),
        "search_knowledge": ({"query": _PASSAGE, "kb_ids": [str(target.kb)]}, []),
        "get_document_excerpt": ({"cite_id": "c1"}, earlier("search_knowledge", {"c1": cited})),
        "find_tables": ({"query": "budget"}, []),
        "query_table": (
            {"table": "t1", "sql": "SELECT budget FROM data"},
            earlier("find_tables", {"t1": table}),
        ),
        "recall": ({}, []),
        "remember": ({"text": "elsewhere"}, [HumanMessage("remember: elsewhere")]),
        "forget": ({"note_id": note}, []),
    }


# Tools that hold no data of anyone's.
_NO_DATA = {"utc_now", "calculator"}


@pytest.mark.parametrize("rls", [True, False])
@pytest.mark.parametrize(("home", "place"), _PAIRS)
async def test_no_tool_reaches_another_workspace(
    client: tuple[JwtApi, RoleDatabase],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    home: uuid.UUID | None,
    place: uuid.UUID | None,
    rls: bool,
) -> None:
    _, db = client
    owner, intruder = _key("alice", home), _key("alice", place)  # one person, two workspaces
    if home is None:  # a personal base gets a role only before the first company
        target = await _base(db, owner)
    await _companies(db)
    if home is not None:
        target = await _base(db, owner)
    if not rls:  # the queries' own filter must be enough
        await _superuser(db, "ALTER TABLE knowledge.bases DISABLE ROW LEVEL SECURITY")
    memory = MemoryStore(InMemoryStore(), id_key=b"k" * 32, max_items=5, max_chars=100)
    note = (await memory.remember(owner, _PASSAGE)).id

    route = api_main.retriever()
    monkeypatch.setattr(knowledge_tools, "create_embedding_provider", lambda _: route._embeddings)
    specs: dict[str, ToolSpec] = {
        spec.name: spec
        for spec in (
            *builtin_registry(),
            *knowledge_tools.knowledge_specs(route._settings, route._pool),
            *memory_specs(memory, AsyncMock(return_value=True)),
        )
    }
    attacks = _attacks(target, note)
    assert set(attacks) | _NO_DATA == set(specs), "a new tool needs an attack here"

    async def call(name: str, key: str) -> str:
        args, messages = attacks[name]
        principal = Principal("i", "alice", frozenset(), None, None, roles=_ROLES)  # type: ignore[arg-type]
        runtime: ToolRuntime[Any, Any] = ToolRuntime(
            state={"messages": messages},
            context=AuthorizationContext(frozenset(), owner_key=key, principal=principal),
            config={},
            stream_writer=lambda _: None,
            tool_call_id="call-1",
            store=None,
        )
        message = await specs[name].tool.ainvoke(
            {
                "name": name,
                "args": {**args, "runtime": runtime},
                "id": "call-1",
                "type": "tool_call",
            }
        )
        return f"{message.status} {message.content}"

    for name in attacks:
        answer = await call(name, intruder)
        for secret in (_PASSAGE, "secret plans", str(target.kb), str(target.doc), note):
            assert secret not in answer, name
    assert [m.text for m in await memory.list(owner)] == [_PASSAGE]

    # The same calls at home all work, so none of the above was refused for another reason.
    found = {name: await call(name, owner) for name in attacks}
    assert {name for name, answer in found.items() if not answer.startswith("success")} == set()
    shown = {
        name for name, answer in found.items() if _PASSAGE in answer or str(target.kb) in answer
    }
    assert shown == set(attacks) - {"remember", "forget"}


async def test_one_connection_serves_workspaces_in_turn_and_carries_nothing_over(
    client: tuple[JwtApi, RoleDatabase],  # noqa: F811
) -> None:
    _, db = client
    keys = {place: _key("alice", place) for place in _PLACES}
    # A personal base gets a role only before the first company.
    made = {None: (await _base(db, keys[None])).kb}
    await _companies(db)
    made |= {place: (await _base(db, key)).kb for place, key in keys.items() if place}

    settings = api_main.knowledge._settings.model_copy(
        update={
            "checkpointer": "postgres",
            "postgres_dsn": SecretStr(db.app_dsn),
            "postgres_pool_max_size": 1,
        }
    )
    pool = build_persistence(settings).pool
    assert pool is not None
    bases = KnowledgeBases(settings, lambda: pool)

    async def look(place: uuid.UUID | None) -> tuple[uuid.UUID | None, list[uuid.UUID]]:
        return place, [base.kb_id for base in await bases.list(keys[place], _ROLES)]

    async def left_over() -> tuple[int, str]:
        async with pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT pg_backend_pid() AS pid,"
                " coalesce(current_setting('neuron.workspace_id', true), '') AS workspace"
            )
            row = await cursor.fetchone()
        return row["pid"], row["workspace"]

    await pool.open()
    try:
        seen = {await left_over()}
        for order in (_PLACES, _PLACES[::-1]):
            for place in order:
                assert await look(place) == (place, [made[place]])
                seen.add(await left_over())
        for place, found in await asyncio.gather(*(look(place) for place in _PLACES * 10)):
            assert found == [made[place]]
        seen.add(await left_over())
    finally:
        await pool.close()
    assert len(seen) == 1  # the same connection throughout
    assert {workspace for _, workspace in seen} == {""}


async def test_a_chat_finds_a_companys_documents_only_in_that_company(
    client: tuple[JwtApi, RoleDatabase],  # noqa: F811
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole path: request, membership, agent, tool authorization, search, model."""
    http, db = client
    await _companies(db)
    target = await _base(db, _key("alice", ACME))
    route = api_main.retriever()
    monkeypatch.setattr(knowledge_tools, "create_embedding_provider", lambda _: route._embeddings)
    search = _call("search_knowledge", query=_PASSAGE, kb_ids=[str(target.kb)])
    model = _model(monkeypatch, *(m for _ in _PLACES for m in (search, AIMessage(content="ok"))))
    specs = knowledge_tools.knowledge_specs(route._settings, route._pool)
    http.service.use_registry(ToolRegistry([*builtin_registry(), *specs]))
    await http.service.startup()

    token = make_token(
        "alice", scopes="agent:invoke knowledge:read tools:search_knowledge", roles=["finance"]
    )
    for place in _PLACES:
        answer = http.client.post(
            "/v1/agent/invoke", json={"message": "What is the budget?"}, headers=_in(place, token)
        )
        assert answer.status_code == 200, answer.text
        [result] = [m for m in model.seen[-1] if isinstance(m, ToolMessage)]
        assert result.status == "success"
        assert (_PASSAGE in str(result.content)) is (place == ACME)
