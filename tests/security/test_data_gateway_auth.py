"""Gateway verification, scopes and role mapping (DG-01.05, #682; ADR 0016 decisions 2, 3)."""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import jwt
import pytest
from pydantic import ValidationError
from tests.data_gateway_support import (
    ACME,
    ALL_TOOLS,
    ISSUER,
    KEY,
    SERVICE_TOKEN,
    assertion,
    gateway,
    headers,
    user,
)

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.auth import JwksKeys
from neuron_agent.data_gateway.sources import SourceConfig, load_sources
from neuron_agent.security.identity_assertion import public_jwk

ASK = {"source_id": "acme", "question": "How many mortgage complaints were untimely?"}
UNAUTHENTICATED = {"contract_version": "1.1", "status": "denied", "reason_code": "unauthenticated"}


def _crafted(*, drop: str | None = None, with_kid: bool = True, **overrides: Any) -> str:
    """An assertion signed with the trusted key but with claims or header set by the test."""
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": "neuron-data-gateway",
        "sub": "user-1",
        "idp": "https://idp.example.test",
        "scp": sorted(user("acme_compliance_analyst")),
        "run": "run-1",
        "iat": now,
        "exp": now + 60,
        "jti": uuid.uuid4().hex,
    }
    claims.update(overrides)
    if drop:
        del claims[drop]
    kid = public_jwk(KEY.public_key())["kid"]
    return jwt.encode(claims, KEY, algorithm="ES256", headers={"kid": kid} if with_kid else None)


def _ask(identity: str | None, token: str = SERVICE_TOKEN, body: Any = None) -> Any:
    sent = {"Authorization": f"Bearer {token}"}
    if identity is not None:
        sent["Neuron-Identity"] = identity
    return gateway().post("/v1/ask", json=body or ASK, headers=sent)


def test_a_valid_caller_with_a_role_gets_past_every_check() -> None:
    reply = gateway().post("/v1/ask", json=ASK, headers=headers(user("acme_mortgage_lead")))
    assert reply.status_code == 200
    # Engines arrive in DG-01.09: a permitted question is `disabled`, not refused.
    assert reply.json()["status"] == "disabled"


@pytest.mark.parametrize(
    "identity",
    [
        None,
        "not-a-jwt",
        _crafted(aud="someone-else"),
        _crafted(iss="https://evil.example.test"),
        _crafted(exp=int(time.time()) - 120, iat=int(time.time()) - 180),
        _crafted(exp=int(time.time()) + 3600),  # lifetime over 60 s
        _crafted(iat=int(time.time()) + 600, exp=int(time.time()) + 660),  # issued in the future
        _crafted(sub=""),
        _crafted(scp="data:source.acme"),
        _crafted(iat=int(time.time()), exp=int(time.time())),  # no lifetime at all
        _crafted(iat=True, exp=int(time.time()) + 30),  # bool is not a timestamp
        _crafted(exp=[1]),
        _crafted(iat={}),
        _crafted(aud=["neuron-data-gateway", "someone-else"]),
        _crafted(jti="j" * 257),
        _crafted(with_kid=False),
        _crafted(emp="EMP4' OR '1'='1"),
        _crafted(emp=["EMP4"]),
        _crafted(emp=""),
        "x" * 5000,
        *(
            _crafted(drop=claim)
            for claim in ("iss", "aud", "sub", "idp", "scp", "run", "iat", "exp", "jti")
        ),
    ],
)
def test_bad_assertions_are_refused_alike(identity: str | None) -> None:
    reply = _ask(identity)
    assert reply.status_code == 401
    assert reply.json() == UNAUTHENTICATED


def test_missing_claims_are_refused() -> None:
    for claim in ("idp", "scp", "run", "jti"):
        token = _crafted(**{claim: None})
        claims = jwt.decode(token, options={"verify_signature": False})
        assert claims[claim] is None
        assert _ask(token).status_code == 401


def test_malformed_json_is_refused_as_unauthenticated_before_it_is_parsed() -> None:
    reply = gateway().post(
        "/v1/ask",
        content=b"{not json",
        headers={"Authorization": "Bearer wrong", "Content-Type": "application/json"},
    )
    assert reply.status_code == 401
    assert reply.json() == UNAUTHENTICATED


def test_an_unknown_kid_cannot_force_a_refetch_storm(monkeypatch: pytest.MonkeyPatch) -> None:
    fetches: list[str] = []

    def fetch(self: jwt.PyJWKClient) -> dict[str, Any]:
        fetches.append(self.uri)
        return {"keys": [public_jwk(KEY.public_key())]}

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fetch)
    keys = JwksKeys("https://neuron.example.test/.well-known/jwks.json", cache_seconds=300)
    for _ in range(20):
        with pytest.raises(jwt.PyJWKClientError):
            keys.get_signing_key("unknown")
    assert len(fetches) <= 2  # the first fill and at most one refresh per cooldown


def test_unsigned_and_symmetric_assertions_are_refused() -> None:
    claims = jwt.decode(_crafted(), options={"verify_signature": False})
    kid = public_jwk(KEY.public_key())["kid"]
    unsigned = jwt.encode(claims, None, algorithm="none", headers={"kid": kid})
    hmac_signed = jwt.encode(claims, "x" * 32, algorithm="HS256", headers={"kid": kid})
    assert _ask(unsigned).status_code == 401
    assert _ask(hmac_signed).status_code == 401


def test_an_unknown_key_is_refused() -> None:
    from cryptography.hazmat.primitives.asymmetric import ec

    other = ec.generate_private_key(ec.SECP256R1())
    token = jwt.encode(
        jwt.decode(_crafted(), options={"verify_signature": False}),
        other,
        algorithm="ES256",
        headers={"kid": public_jwk(other.public_key())["kid"]},
    )
    assert _ask(token).status_code == 401


def test_a_replayed_assertion_is_refused() -> None:
    client = gateway()
    sent = headers(user("acme_compliance_analyst"))
    assert client.post("/v1/ask", json=ASK, headers=sent).status_code == 200
    assert client.post("/v1/ask", json=ASK, headers=sent).json() == UNAUTHENTICATED


def test_a_wrong_service_token_is_refused_even_with_a_good_assertion() -> None:
    assert _ask(assertion(user("acme_compliance_analyst")), token="t" * 40).status_code == 401


def test_authentication_comes_before_body_validation() -> None:
    reply = _ask(None, body={"source_id": "acme", "question": "x" * 5000})
    assert reply.status_code == 401


def test_an_expired_assertion_from_neuron_is_refused() -> None:
    old = datetime.now(UTC) - timedelta(minutes=5)
    reply = gateway().post(
        "/v1/ask",
        json=ASK,
        headers=headers(user("acme_compliance_analyst"), now=old),
    )
    assert reply.status_code == 401


@pytest.mark.parametrize(
    ("scopes", "reason"),
    [
        ({*ALL_TOOLS, "data:role.acme.acme_compliance_analyst"}, "source_forbidden"),
        (user("acme_compliance_analyst") - {"tools:data_ask"}, "tool_forbidden"),
        (user(None), "no_data_role"),
        (user("acme_mortgage_lead") | {"data:role.acme.acme_complaints_lead_east"}, "no_data_role"),
        (user("unknown_role"), "no_data_role"),
    ],
)
def test_scopes_and_role_mapping_refuse_with_a_reason(scopes: set[str], reason: str) -> None:
    reply = gateway().post("/v1/ask", json=ASK, headers=headers(scopes))
    assert reply.status_code == 200
    assert reply.json() == {"contract_version": "1.1", "status": "denied", "reason_code": reason}


def test_an_unmapped_role_scope_beside_one_mapped_role_is_ignored() -> None:
    # Deliberate: only roles mapped for the source count, so exactly one mapped role is used.
    scopes = user("acme_mortgage_lead") | {"data:role.acme.unknown_role"}
    reply = gateway().post("/v1/ask", json=ASK, headers=headers(scopes))
    assert reply.json()["status"] == "disabled"


@pytest.mark.parametrize(
    "role_scope",
    [
        "data:role.acme_compliance_analyst",  # unqualified: the form before the amendment
        "data:role.payroll.acme_compliance_analyst",  # the same role name, on another source
        "data:role.acme_x.acme_compliance_analyst",  # a source id that only starts like `acme`
    ],
)
def test_a_role_grants_only_on_the_source_it_names(role_scope: str) -> None:
    """ADR 0016 amendment (#708): a role name reused across sources does not cross them."""
    scopes = {*ALL_TOOLS, "data:source.acme", role_scope}
    reply = gateway().post("/v1/ask", json=ASK, headers=headers(scopes))
    assert reply.json() == {
        "contract_version": "1.1",
        "status": "denied",
        "reason_code": "no_data_role",
    }


def test_an_unknown_source_looks_like_a_forbidden_one() -> None:
    sent = headers(user("acme_compliance_analyst") | {"data:source.payroll"})
    reply = gateway().post("/v1/ask", json={**ASK, "source_id": "payroll"}, headers=sent)
    assert reply.json()["reason_code"] == "source_forbidden"


@pytest.mark.parametrize(
    ("role", "visible"),
    [
        ("acme_compliance_analyst", ["acme"]),
        ("acme_complaints_lead_east", ["acme"]),
        ("acme_mortgage_lead", ["acme"]),
        (None, []),  # signed in, no data scope
    ],
)
def test_acme_test_users_see_their_sources(role: str | None, visible: list[str]) -> None:
    reply = gateway().post("/v1/list_sources", headers=headers(user(role)))
    assert [s["source_id"] for s in reply.json()["sources"]] == visible


def test_without_auth_settings_every_call_is_refused() -> None:
    settings = DataGatewaySettings(_env_file=None)  # type: ignore[call-arg]
    from fastapi.testclient import TestClient

    client = TestClient(create_app(settings, sources={"acme": ACME}))
    assert client.post("/v1/list_sources", headers=headers(user("acme_mortgage_lead"))).json() == (
        UNAUTHENTICATED
    )
    assert client.get("/health/live").status_code == 200


def test_staging_refuses_to_start_without_auth() -> None:
    with pytest.raises(ValidationError, match="staging/production"):
        DataGatewaySettings(_env_file=None, APP_DATA_GATEWAY_ENV="staging")  # type: ignore[call-arg]
    with pytest.raises(ValidationError, match="HTTPS"):
        DataGatewaySettings(  # type: ignore[call-arg]
            _env_file=None,
            APP_DATA_GATEWAY_ENV="production",
            service_token=SERVICE_TOKEN,
            assertion_issuer=ISSUER,
            assertion_jwks_url="http://neuron:8000/.well-known/jwks.json",
        )
    with pytest.raises(ValidationError, match="32 characters"):
        DataGatewaySettings(_env_file=None, service_token="short")  # type: ignore[call-arg]  # noqa: S106


def test_the_askers_column_must_be_one_the_gateway_may_read() -> None:
    fields = ACME.model_dump()
    fields["tables"] = {"hr.people": {"id": {"type": "text", "tag": "category"}}}
    fields["tables"]["hr.people"]["email"] = {"type": "text", "tag": "pii"}
    fields |= {"database": None, "value_scope": None, "full_view": {}}
    SourceConfig.model_validate(fields | {"asker_column": "hr.people.id"})
    for wrong in ("hr.people.email", "hr.people.none", "hr.none.id", "id", ""):
        with pytest.raises(ValueError, match="asker_column"):
            SourceConfig.model_validate(fields | {"asker_column": wrong})


def test_sources_file_loads_and_rejects_duplicates(tmp_path: Path) -> None:
    path = tmp_path / "sources.json"
    path.write_text(json.dumps({"sources": [ACME.model_dump()]}))
    assert load_sources(path) == {"acme": ACME}
    path.write_text(json.dumps({"sources": [ACME.model_dump(), ACME.model_dump()]}))
    with pytest.raises(ValueError, match="unique"):
        load_sources(path)
