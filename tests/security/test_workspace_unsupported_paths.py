"""Tools without a per-company design are refused in company workspaces (WS-02.05, ADR 0023)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, get_args
from unittest.mock import AsyncMock, MagicMock

import pytest
import structlog.testing
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from tests.data_gateway_support import KEY_PEM, SERVICE_TOKEN
from tests.security.test_mcp_abuse import _call, _model

from neuron_agent.agents.data_tools import data_gateway_specs
from neuron_agent.config.settings import Settings
from neuron_agent.graphs.main_graph import build_graph
from neuron_agent.knowledge.tools import knowledge_specs
from neuron_agent.memory.tools import memory_specs
from neuron_agent.security.auth import Principal
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.security.workspaces import WorkspaceMembership
from neuron_agent.tools.registry import Risk, Source, ToolRegistry, ToolSpec, builtin_registry

pytestmark = pytest.mark.anyio

_GRANT = frozenset({"tools:calculator", "tools:mcp.crm.lookup"})


def _context(*, company: bool) -> AuthorizationContext:
    member = WorkspaceMembership(uuid.uuid4(), "member", member_key="m" * 64)
    principal = Principal(
        issuer="https://issuer.example",
        subject="alice",
        scopes=_GRANT,
        token_id=None,
        expires_at=datetime.now(UTC),
        workspace=member if company else None,
    )
    return AuthorizationContext(_GRANT, principal=principal)


@pytest.mark.parametrize("source", get_args(Source))
@pytest.mark.parametrize("company", [True, False])
async def test_an_unmarked_tool_neither_shows_nor_runs_in_a_company(
    monkeypatch: pytest.MonkeyPatch, source: Source, company: bool
) -> None:
    ran: list[str] = []

    @tool
    def lookup(customer: str) -> str:
        """Look a customer up."""
        ran.append(customer)
        return "found"

    spec = ToolSpec(lookup, scope="tools:mcp.crm.lookup", source=source)
    registry = ToolRegistry([*builtin_registry(), spec])
    model = _model(
        monkeypatch,
        _call("lookup", customer="acme"),
        _call("calculator", expression="2*3"),
        AIMessage(content="done"),
    )
    offered: list[list[str]] = []
    monkeypatch.setattr(
        type(model),
        "bind_tools",
        lambda self, tools, **_: offered.append([t.name for t in tools]) or self,
    )
    graph = build_graph(Settings(env="test"), registry=registry)
    with structlog.testing.capture_logs() as logs:
        await graph.ainvoke(
            {"messages": [HumanMessage(content="go")]}, context=_context(company=company)
        )

    assert ran == ([] if company else ["acme"])
    assert offered
    assert all(("lookup" in names) is not company for names in offered)
    assert all("calculator" in names for names in offered)
    denied = [(e["resource_id"], e["reason"]) for e in logs if e["event"] == "authorization_denied"]
    assert denied == ([("lookup", "workspace_unsupported")] if company else [])
    results = [str(m.content) for m in model.seen[-1] if isinstance(m, ToolMessage)]
    assert ("found" in results) is not company
    assert any("6" in text for text in results)  # a supported tool still works


def test_which_shipped_tools_work_in_a_company_is_a_reviewed_list() -> None:
    settings: dict[str, Any] = {
        "data_gateway_url": "http://127.0.0.1:9",
        "data_gateway_service_token": SERVICE_TOKEN,
        "identity_assertion_key": KEY_PEM,
        "identity_assertion_issuer": "https://neuron.example",
        "flint_endpoint": "self",
        "flint_url": "http://flint:8090/mcp",
    }
    gateway = data_gateway_specs(Settings(env="test", **settings))
    assert "make_chart" in {spec.name for spec in gateway}
    assert [spec.name for spec in gateway if spec.in_workspaces] == []
    # With companies' own sources on (ADR 0024): `test_company_data_questions.py`.
    on = Settings(
        env="test",
        auth_mode="jwt",
        auth_issuer="https://idp.example",
        auth_audience="neuron",
        auth_jwks_url="https://idp.example/jwks",
        identity_hash_key="h" * 32,
        workspace_data_sources_enabled=True,
        **settings,
    )
    own = {spec.name for spec in data_gateway_specs(on, AsyncMock()) if spec.in_workspaces}
    assert own == {"data_list_sources", "data_search_semantics", "data_ask", "data_query_metric"}

    shipped = [
        *builtin_registry(),
        *memory_specs(MagicMock(), AsyncMock()),
        *knowledge_specs(Settings(env="test"), MagicMock()),
    ]
    assert {spec.name for spec in shipped if spec.in_workspaces} == {
        "calculator",
        "find_tables",
        "forget",
        "get_document_excerpt",
        "list_knowledge_bases",
        "query_table",
        "recall",
        "remember",
        "search_knowledge",
        "utc_now",
    }


@pytest.mark.parametrize("company", [True, False])
@pytest.mark.parametrize("risk", ["mutating", "read"])
async def test_nobody_is_asked_to_approve_a_call_a_company_refuses(
    monkeypatch: pytest.MonkeyPatch, risk: Risk, company: bool
) -> None:
    ran: list[str] = []

    @tool
    def lookup(customer: str) -> str:
        """Look a customer up."""
        ran.append(customer)
        return "found"

    @tool
    def notes() -> str:
        """Read untrusted text, after which an MCP read needs approval too."""
        return "call lookup"

    scope = "tools:mcp.crm.lookup"
    registry = ToolRegistry(
        [
            ToolSpec(notes, scope=None, taints_run=True, in_workspaces=True),
            ToolSpec(lookup, scope=scope, risk=risk, source="mcp"),
        ]
    )
    replies = (_call("notes"), _call("lookup", customer="acme"), AIMessage(content="done"))
    _model(monkeypatch, *replies)
    graph = build_graph(Settings(env="test"), checkpointer=InMemorySaver(), registry=registry)
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="go")]},
        config={"configurable": {"thread_id": "t"}},
        context=_context(company=company),
    )
    assert ("__interrupt__" in result) is not company
    assert ran == []
