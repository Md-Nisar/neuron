"""Neuron's data tools, the real gateway and two companies on two databases (ADR 0024; DG-05.10)."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import psycopg
import pytest
from langchain.tools import ToolRuntime
from langchain_core.messages import HumanMessage
from pydantic import SecretStr
from tests.data_gateway_support import ISSUER, KEY_PEM, SERVICE_TOKEN
from tests.integration.test_postgres_data_gateway_onboard import _DSN, _PASSWORD, Shop
from tests.integration.test_postgres_data_gateway_onboard import shop as shop  # the fixtures
from tests.integration.test_postgres_data_gateway_shared_login import plain as plain
from tests.integration.test_postgres_data_gateway_store import database as database
from tests.integration.test_postgres_data_gateway_workspaces import HOST, OURS, THEIRS, Gateway
from tests.integration.test_postgres_data_gateway_workspaces import gateway as gateway
from tests.integration.test_postgres_data_gateway_workspaces import server as server

from neuron_agent.data_gateway.auth import Workspace
from neuron_agent.security import identity_assertion
from neuron_agent.security.auth import Principal
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.security.workspaces import WorkspaceMembership
from neuron_agent.tools.data_gateway import DATA_TOOL_SCOPES, data_specs

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.integration,
    pytest.mark.postgres,
    pytest.mark.skipif(sys.platform != "linux", reason="the child is confined by Linux"),
]


@pytest.fixture
def rival(plain: Shop, gateway: Gateway, server: tuple[int, str]) -> Iterator[str]:
    """The other company's source, on a database of its own; gives the source's ID."""
    other = _beside(plain)
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{other.database}"'.encode())
    try:
        other.admin(
            "CREATE TABLE patients (id integer, ward text, call_recall_and_send_notes integer)",
            "INSERT INTO patients VALUES (7, 'WARD-NINE')",
            "GRANT SELECT ON patients TO {login}",
        )
        source_id = gateway.store.add(
            Workspace(company_id=str(THEIRS.workspace_id), role="owner"),
            title="Hospital",
            host=HOST,
            port=5432,
            dbname=other.database,
            username=other.login,
            ca_pem=server[1],
            password=SecretStr(_PASSWORD),
            most=10,
        )
        assert source_id is not None
        tables = {
            "public.patients": {
                "id": {"type": "integer"},
                "call_recall_and_send_notes": {"type": "integer"},
            }
        }
        gateway.database.admin(
            "UPDATE gateway_sources.sources SET state = 'on', tables = %s::jsonb"
            " WHERE source_id = %s",
            json.dumps(tables),
            source_id,
        )
        yield source_id
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{other.database}" WITH (FORCE)'.encode())


def _beside(plain: Shop) -> Shop:
    """The same server and login, another database."""
    other = Shop()
    other.role, other.login, other.owner = plain.role, plain.login, plain.owner
    return other


class Person:
    """Someone whose every tool call goes through the real gateway."""

    def __init__(self, gateway: Gateway) -> None:
        self.gateway, self.member = gateway, True
        self.scopes, self.owner_key = frozenset[str](), "e" * 64

    async def _post(self, path: str, body: dict[str, object], assertion: str) -> tuple[int, bytes]:
        sent = {"Authorization": f"Bearer {SERVICE_TOKEN}", "Neuron-Identity": assertion}
        reply = self.gateway.client.post(path, json=body, headers=sent)
        return reply.status_code, reply.content

    async def _still(self, _: Principal) -> bool:
        return self.member

    async def __call__(self, name: str, place: WorkspaceMembership | None, **args: Any) -> str:
        scopes = frozenset(DATA_TOOL_SCOPES.values()) | self.scopes
        principal = Principal(
            issuer="https://idp.example.test",
            subject="mia",
            scopes=scopes,
            token_id=None,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            workspace=place,
        )
        context = AuthorizationContext(scopes, principal=principal, owner_key=self.owner_key)

        def mint(given: Any, own: bool = False) -> str:
            return identity_assertion.mint(
                given, private_pem=KEY_PEM, issuer=ISSUER, run_id="run-1", for_workspace=own
            )

        specs = data_specs(mint, self._post, self._still, partial(mint, own=True))
        (tool,) = [s.tool for s in specs if s.name == name]
        runtime: ToolRuntime[Any, Any] = ToolRuntime(
            state={"messages": [HumanMessage(content="Which orders are there?")]},
            context=context,
            config={},
            stream_writer=lambda _: None,
            tool_call_id="call-1",
            store=None,
        )
        call = {"name": name, "args": {**args, "runtime": runtime}, "id": "1", "type": "tool_call"}
        return str((await tool.ainvoke(call)).content)


CALLS: list[tuple[str, dict[str, Any]]] = [
    ("data_ask", {"question": "Which patients are there?"}),
    ("data_search_semantics", {"query": "patients"}),
    ("data_query_metric", {"metric": "patients"}),
]


async def test_each_company_reads_its_own_database_only(gateway: Gateway, rival: str) -> None:
    mia = Person(gateway)
    in_both = WorkspaceMembership(THEIRS.workspace_id, "member", member_key="f" * 64)
    gateway.sql = "SELECT id FROM public.orders"
    ours = await mia("data_ask", OURS, source_id=gateway.source_id, question="Which orders?")
    assert '"ok"' in ours and gateway.source_id in ours
    gateway.sql = "SELECT id FROM public.patients"
    theirs = await mia("data_ask", in_both, source_id=rival, question="Which patients?")
    assert '"ok"' in theirs and rival in theirs
    # Each selected place lists its own, and the personal one neither.
    listed = [await mia("data_list_sources", place) for place in (OURS, in_both, None)]
    assert [(gateway.source_id in text, rival in text) for text in listed] == [
        (True, False),
        (False, True),
        (False, False),
    ]
    assert "call_recall_and_send_notes" in gateway.prompts[-1]  # a name can say anything
    gateway.prompts.clear()
    said = "".join(
        [ours, listed[0], listed[2]]
        + [
            await mia(name, place, source_id=rival, **args)
            for name, args in CALLS
            for place in (OURS, None)
        ]
    )
    # Not even to the SQL model, in a run of ours.
    for hidden in ("Hospital", "patients", "call_recall", "WARD-NINE", '"rows":[[7]]'):
        assert hidden not in said.replace("Which patients are there?", ""), hidden
        assert hidden not in "".join(p.split("Question")[0] for p in gateway.prompts), hidden


async def test_a_personal_source_is_only_the_persons_and_stands_beside_the_operators(
    gateway: Gateway,
) -> None:
    mia, eve = Person(gateway), Person(gateway)
    eve.owner_key = "9" * 64
    mia.scopes = frozenset({"data:source.acme", "data:role.acme.acme_mortgage_lead"})
    own = gateway.add_for(Workspace(owner_key=mia.owner_key))
    listed = await mia("data_list_sources", None)
    assert own in listed and '"acme"' in listed
    gateway.sql = "SELECT id FROM public.orders"
    assert '"ok"' in await mia("data_ask", None, source_id=own, question="Which orders?")
    record = gateway.audit.records[-1]
    assert (record.source_id, record.role, record.workspace_id) == (own, "workspace", None)
    # The operator's is asked with the person's role on it, not as a source of their own.
    await mia("data_ask", None, source_id="acme", question="Which complaints?")
    assert gateway.audit.records[-1].source_id == "acme"
    # In her company she has the company's only, and no one else has hers.
    for person, where in ((mia, OURS), (eve, None), (eve, OURS)):
        assert own not in await person("data_list_sources", where)
        for name, args in CALLS:
            said = await person(name, where, source_id=own, **args)
            assert "not one of the user's data sources" in said


async def test_a_removed_member_gets_nothing_more(gateway: Gateway) -> None:
    mia = Person(gateway)
    assert '"ok"' in await mia("data_ask", OURS, source_id=gateway.source_id, question="Orders?")
    before = len(gateway.audit.records)
    mia.member = False
    for name, args in [*CALLS, ("data_list_sources", {})]:
        sent = args if name == "data_list_sources" else {**args, "source_id": gateway.source_id}
        assert "not available" in await mia(name, OURS, **sent)
    assert len(gateway.audit.records) == before
