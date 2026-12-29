"""The assertion names the workspace that asks (ADR 0024 decision 3; DG-05.06)."""

from __future__ import annotations

import uuid
from typing import Any

import jwt
import pytest
from pydantic import ValidationError
from tests.data_gateway_support import (
    ALL_TOOLS,
    ISSUER,
    KEY_PEM,
    SERVICE_TOKEN,
    StaticKeys,
    assertion,
    user,
)
from tests.security.test_data_gateway_audit import Memory, _client
from tests.security.test_data_gateway_auth import ASK, _crafted

from neuron_agent.data_gateway.auth import AUDIENCE, Caller, Unauthenticated, Verifier, Workspace
from neuron_agent.data_gateway.contract import AskRequest
from neuron_agent.errors.base import AuthorizationError
from neuron_agent.security import identity_assertion
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.security.workspaces import WorkspaceMembership

COMPANY = WorkspaceMembership(uuid.uuid4(), "admin", member_key="b" * 64)
NEW = "neuron-data-gateway-workspace"
IDS = {"workspace": str(COMPANY.workspace_id), "workspace_role": "admin"}


def _verify(token: str) -> Caller:
    verifier = Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys())
    return verifier.verify(f"Bearer {SERVICE_TOKEN}", token)


def _claims(token: str) -> dict[str, Any]:
    return jwt.decode(token, options={"verify_signature": False})


def test_a_company_assertion_holds_its_verified_id_and_role() -> None:
    token = assertion(ALL_TOOLS | {"data:connect"}, company=COMPANY, for_workspace=True)
    assert _claims(token)["aud"] == NEW
    caller = _verify(token)
    assert caller.workspace == Workspace(company_id=str(COMPANY.workspace_id), role="admin")
    assert "data:connect" in caller.scopes
    assert COMPANY.member_key not in str(_claims(token))


def test_a_personal_assertion_holds_the_owner_key() -> None:
    token = assertion(ALL_TOOLS, for_workspace=True)
    assert _claims(token)["aud"] == NEW
    caller = _verify(token)
    assert caller.workspace == Workspace(owner_key="a" * 64)
    assert "a" * 64 not in repr(caller)


def test_a_personal_assertion_needs_an_owner_key() -> None:
    principal_only = AuthorizationContext(permissions=frozenset())
    with pytest.raises(AuthorizationError):
        identity_assertion.mint(
            principal_only, private_pem=KEY_PEM, issuer=ISSUER, run_id="r", for_workspace=True
        )


def test_a_company_run_can_ask_for_nothing_but_the_companys_sources() -> None:
    """The default too, so a caller that forgets to say so cannot reach operator sources."""
    token = assertion(user("acme_mortgage_lead"), company=COMPANY)
    assert _claims(token)["aud"] == NEW


def test_an_operator_assertion_is_as_before() -> None:
    token = assertion(user("acme_mortgage_lead"))
    assert _claims(token)["aud"] == AUDIENCE
    assert not {"workspace", "workspace_role", "owner"} & _claims(token).keys()
    assert _verify(token).workspace is None


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": NEW},
        {"aud": NEW, "workspace": IDS["workspace"]},
        {"aud": NEW, "workspace_role": "admin"},
        {"aud": NEW, **IDS, "workspace_role": "root"},
        {"aud": NEW, **IDS, "workspace_role": ["admin"]},
        {"aud": NEW, **IDS, "workspace": "not-a-uuid"},
        {"aud": NEW, **IDS, "workspace": IDS["workspace"].upper() + "\n"},
        {"aud": NEW, **IDS, "workspace": [IDS["workspace"], str(uuid.uuid4())]},
        {"aud": NEW, **IDS, "workspace": None},
        {"aud": NEW, **IDS, "owner": "a" * 64},
        {"aud": NEW, "owner": ""},
        {"aud": NEW, "owner": "a" * 63},
        {"aud": [NEW], **IDS},
        {"aud": [AUDIENCE, NEW], **IDS},
        # The operator's audience never carries a workspace.
        IDS,
        {"owner": "a" * 64},
    ],
)
def test_a_missing_malformed_or_doubled_workspace_is_refused(claims: dict[str, Any]) -> None:
    _verify(_crafted(aud=NEW, **IDS))
    with pytest.raises(Unauthenticated):
        _verify(_crafted(**claims))


def test_a_gateway_from_before_workspaces_refuses_the_new_assertion() -> None:
    """What it did: one accepted audience, compared exactly."""
    token = assertion(ALL_TOOLS, company=COMPANY, for_workspace=True)
    with pytest.raises(jwt.InvalidAudienceError):
        jwt.decode(
            token,
            StaticKeys().get_signing_key(jwt.get_unverified_header(token)["kid"]),
            algorithms=["ES256"],
            audience="neuron-data-gateway",
            issuer=ISSUER,
        )


@pytest.mark.parametrize("claims", [IDS, {"owner": "a" * 64}], ids=["company", "person"])
@pytest.mark.parametrize(("path", "body"), [("/v1/ask", ASK), ("/v1/list_sources", {})])
def test_a_workspace_reaches_no_operator_source_even_with_its_scope(
    path: str, body: dict[str, str], claims: dict[str, str]
) -> None:
    sink = Memory()
    scopes = sorted(user("acme_mortgage_lead"))
    sent = {
        "Authorization": f"Bearer {SERVICE_TOKEN}",
        "Neuron-Identity": _crafted(aud=NEW, scp=scopes, **claims),
    }
    operator = {**sent, "Neuron-Identity": _crafted(scp=scopes)}
    client = _client(sink)
    allowed = client.post(path, json=body, headers=operator).json()
    reply = client.post(path, json=body, headers=sent)
    assert reply.status_code == 200 and reply.json() != allowed
    assert "acme" not in reply.text.lower()
    assert sink.records[-1].workspace_id == claims.get("workspace")
    assert "a" * 64 not in str(sink.records[-1].fields())
    assert sink.records[-1].source_id is None


def test_minting_drops_grants_on_operator_sources() -> None:
    token = assertion(user("acme_mortgage_lead"), company=COMPANY, for_workspace=True)
    assert set(_claims(token)["scp"]) == ALL_TOOLS


def test_an_argument_naming_a_workspace_is_refused() -> None:
    AskRequest.model_validate(ASK)
    for name in ("workspace", "workspace_id", "owner"):
        with pytest.raises(ValidationError):
            AskRequest.model_validate({**ASK, name: IDS["workspace"]})
