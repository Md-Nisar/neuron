"""The deletion job's own key opens one route, for one company, and nothing else (T58; DG-05.12).

What the route deletes is in `tests/integration/test_postgres_data_gateway_manage.py`.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, cast

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from tests.data_gateway_support import (
    ALL_TOOLS,
    DELETION_KEY,
    DELETION_PEM,
    DELETION_PUBLIC_PEM,
    ISSUER,
    KEY,
    KEY_PEM,
    SERVICE_TOKEN,
    StaticKeys,
    deletion,
    headers,
)

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.config.settings import Settings
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.auth import Verifier
from neuron_agent.data_gateway.workspaces import WorkspaceSources
from neuron_agent.security.workspaces import WorkspaceMembership
from neuron_agent.services.data_sources import company_deleter

COMPANY = uuid.UUID(int=7)
PATH = "/v1/delete_workspace_sources"
REFUSED = "unauthenticated"


class _Store:
    def __init__(self) -> None:
        self.asked: list[str | None] = []

    def delete_all(self, workspace: Any) -> list[str]:
        self.asked.append(workspace.company_id)
        return []


class _Sources:
    def __init__(self) -> None:
        self.store = _Store()

    def close(self) -> None:
        pass


def _client(key: str | None = DELETION_PUBLIC_PEM) -> tuple[TestClient, _Store]:
    sources = _Sources()
    verifier = Verifier(
        service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys(), deletion_key=key
    )
    settings = DataGatewaySettings(_env_file=None)  # type: ignore[call-arg]
    app = create_app(
        settings, verifier=verifier, sources={}, workspaces=cast(WorkspaceSources, sources)
    )
    return TestClient(app, raise_server_exceptions=False), sources.store


def _crafted(**changes: Any) -> dict[str, str]:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": "neuron-data-gateway-deletion",
        "workspace": str(COMPANY),
        "iat": now,
        "exp": now + 60,
        "jti": uuid.uuid4().hex,
        **changes,
    }
    signed = jwt.encode(
        {k: v for k, v in claims.items() if v is not None}, DELETION_KEY, algorithm="ES256"
    )
    return {"Authorization": f"Bearer {SERVICE_TOKEN}", "Neuron-Identity": signed}


def test_the_job_deletes_the_company_it_names_once_per_assertion() -> None:
    client, store = _client()
    sent = deletion(COMPANY)
    # The body decides nothing.
    reply = client.post(PATH, json={"workspace": str(uuid.uuid4())}, headers=sent)
    assert (reply.status_code, reply.json()["status"]) == (200, "ok")
    assert client.post(PATH, json={}, headers=sent).json()["reason_code"] == REFUSED
    assert store.asked == [str(COMPANY)]


def test_its_key_opens_no_other_route() -> None:
    client, _ = _client()
    others = [
        path
        for path in (getattr(route, "path", "") for route in client.app.routes)  # type: ignore[attr-defined]
        if path.startswith("/v1/") and path != PATH
    ]
    assert len(others) > 10
    for path in others:
        for aud in ("neuron-data-gateway-deletion", "neuron-data-gateway"):
            reply = client.post(path, json={}, headers=_crafted(aud=aud))
            assert (reply.status_code, reply.json()["reason_code"]) == (401, REFUSED), path


def test_no_person_and_no_other_key_opens_this_route() -> None:
    client, store = _client()
    owner = WorkspaceMembership(COMPANY, "owner", member_key="d" * 64)
    everything = {*ALL_TOOLS, "data:connect"}
    good = deletion(COMPANY)
    for sent in (
        headers(everything, company=owner, for_workspace=True),
        headers(everything),
        deletion(COMPANY, KEY_PEM),  # Neuron's identity key
        {**good, "Authorization": f"Bearer {'x' * 40}"},
        {"Authorization": good["Authorization"]},
        _crafted(aud="neuron-data-gateway-workspace"),
        _crafted(iss="https://other.example"),
        _crafted(exp=int(time.time()) + 600),
        _crafted(iat=int(time.time()) - 600, exp=int(time.time()) - 540),
        _crafted(workspace="acme"),
        _crafted(workspace=[str(COMPANY)]),
        *(_crafted(**{name: None}) for name in ("workspace", "iat", "exp", "jti", "aud", "iss")),
    ):
        reply = client.post(PATH, json={}, headers=sent)
        assert (reply.status_code, reply.json()["reason_code"]) == (401, REFUSED)
    assert store.asked == []


def test_without_its_public_key_the_gateway_refuses_the_job() -> None:
    client, store = _client(None)
    assert client.post(PATH, json={}, headers=deletion(COMPANY)).status_code == 401
    assert store.asked == []


def test_one_key_for_both_uses_is_refused() -> None:
    public = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    client, _ = _client(public.decode())
    assert client.post("/v1/list_sources", json={}, headers=headers(ALL_TOOLS)).status_code == 401
    client, _ = _client()
    assert client.post("/v1/list_sources", json={}, headers=headers(ALL_TOOLS)).status_code == 200


def test_the_route_itself_refuses_a_person(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Verifier, "verify_deletion", Verifier.verify)
    client, store = _client()
    owner = WorkspaceMembership(COMPANY, "owner", member_key="d" * 64)
    sent = headers({"data:connect"}, company=owner, for_workspace=True)
    assert client.post(PATH, json={}, headers=sent).json()["reason_code"] == "tool_forbidden"
    assert store.asked == []


def test_a_gateway_does_not_start_with_a_key_of_another_kind() -> None:
    for wrong in ("not a key", DELETION_PEM):
        with pytest.raises(ValueError):  # noqa: PT011 - from the cryptography library
            _client(wrong)


JOB: dict[str, Any] = {
    "env": "test",
    "data_gateway_url": "http://gateway.test",
    "data_gateway_service_token": SecretStr(SERVICE_TOKEN),
    "identity_assertion_issuer": ISSUER,
    "data_gateway_deletion_key": SecretStr(DELETION_PEM),
}


def _settings(**changes: Any) -> Settings:
    return Settings(_env_file=None, **{**JOB, **changes})  # type: ignore[call-arg]


def test_the_job_needs_its_own_key_and_not_the_identity_key() -> None:
    assert company_deleter(_settings()) is not None
    without = _settings(data_gateway_deletion_key=None, identity_assertion_key=SecretStr(KEY_PEM))
    assert company_deleter(without) is None
    for changes in (
        {"identity_assertion_key": SecretStr(DELETION_PEM)},
        {"data_gateway_deletion_key": SecretStr("marked-not-a-key")},
        {"data_gateway_deletion_key": SecretStr("")},  # then the identity key is missing
        {"identity_assertion_issuer": None},
        {"data_gateway_url": None},
        {"workspace_data_sources_enabled": True, "auth_mode": "jwt"},
    ):
        with pytest.raises(ValidationError) as refused:
            _settings(**changes)
        assert "marked-not-a-key" not in str(refused.value)
