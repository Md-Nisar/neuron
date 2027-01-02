"""Who may manage a workspace's own source (ADR 0024 decision 4; DG-05.08), without a database.
What each operation does is in `tests/integration/test_postgres_data_gateway_manage.py`."""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from tests.data_gateway_support import (
    ALL_TOOLS,
    ISSUER,
    SERVICE_TOKEN,
    StaticKeys,
    headers,
    user,
)

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.auth import Verifier
from neuron_agent.data_gateway.source_contract import ManageReply
from neuron_agent.data_gateway.workspaces import WorkspaceSources
from neuron_agent.security.workspaces import WorkspaceMembership

PLACE = {"host": "db.example.com", "dbname": "shop", "username": "reader"}
SOURCE = {"source_id": f"ws_{'a' * 32}"}
CHANGE = {**SOURCE, "version": 1}
OPERATIONS: dict[str, dict[str, Any]] = {
    "connect_source": {"title": "T", "place": PLACE, "password": "p"},
    "edit_source": {**CHANGE, "title": "T"},
    "list_source_tables": SOURCE,
    "save_source_tables": {**CHANGE, "tables": {}},
    "save_source_definitions": {**CHANGE, "definitions": []},
    "switch_source": {**CHANGE, "on": False},
    "delete_source": SOURCE,
}
MANAGE = {*ALL_TOOLS, "data:connect"}


class _Reached(Exception):
    pass


class _Store:
    """Any use of it means the caller was let in."""

    def __getattr__(self, _: str) -> Any:
        raise _Reached


class _Sources:
    store = _Store()

    def close(self) -> None:
        pass


def _company(role: Any) -> WorkspaceMembership:
    return WorkspaceMembership(uuid.UUID(int=1), role, member_key="d" * 64)


def _post(tool: str, sent: dict[str, str]) -> dict[str, Any]:
    app = create_app(
        DataGatewaySettings(_env_file=None),  # type: ignore[call-arg]
        verifier=Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys()),
        sources={},
        workspaces=cast(WorkspaceSources, _Sources()),
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        reply = client.post(f"/v1/{tool}", json=OPERATIONS[tool], headers=sent)
        return {"code": reply.status_code, **reply.json()}


@pytest.mark.parametrize("tool", sorted(OPERATIONS))
def test_only_who_manages_the_workspace_gets_in(tool: str) -> None:
    refused = {
        "a member": headers(MANAGE, company=_company("member")),
        "no permission": headers(ALL_TOOLS, company=_company("owner")),
        "a person without permission": headers(ALL_TOOLS, for_workspace=True),
        "an operator's caller": headers(MANAGE | user("acme_mortgage_lead")),
    }
    for who, sent in refused.items():
        assert _post(tool, sent)["reason_code"] == "tool_forbidden", who
    let_in = {
        "an owner": headers(MANAGE, company=_company("owner")),
        "an admin": headers(MANAGE, company=_company("admin")),
        "a person": headers(MANAGE, for_workspace=True),
    }
    for who, sent in let_in.items():
        assert _post(tool, sent)["code"] == 500, who  # reached the store


def test_a_reply_has_no_place_for_a_password() -> None:
    assert set(ManageReply.model_fields) == {"status", "problem", "source_id", "version"}
