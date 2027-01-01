"""The Data Gateway identity assertion (DG-01.04, #681; ADR 0016 decision 2)."""

from __future__ import annotations

import dataclasses
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
import structlog
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from tests.conftest import PRODUCTION_PROFILE

from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import AuthorizationError
from neuron_agent.security import identity_assertion
from neuron_agent.security.auth import Principal
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.security.workspaces import WorkspaceMembership

ISSUER = "https://neuron.example.test"
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def _pem(key: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def _public_pem(key: ec.EllipticCurvePrivateKey) -> str:
    return (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )


KEY_A = ec.generate_private_key(ec.SECP256R1())
KEY_B = ec.generate_private_key(ec.SECP256R1())


def _context(
    permissions: set[str] | None = None, *, principal: bool = True, employee_id: str | None = None
) -> AuthorizationContext:
    who = Principal(
        issuer="https://idp.example.test/realms/acme",
        subject="user-7f3a",
        scopes=frozenset(),
        token_id=None,
        expires_at=NOW + timedelta(hours=1),
        employee_id=employee_id,
    )
    return AuthorizationContext(
        permissions=frozenset(permissions or set()), principal=who if principal else None
    )


def _mint(context: AuthorizationContext, key: ec.EllipticCurvePrivateKey = KEY_A) -> str:
    return identity_assertion.mint(
        context, private_pem=_pem(key), issuer=ISSUER, run_id="run-1", now=NOW
    )


def _verify(token: str, keys: dict[str, Any]) -> dict[str, Any]:
    kid = jwt.get_unverified_header(token)["kid"]
    (jwk,) = [k for k in keys["keys"] if k["kid"] == kid]
    return jwt.decode(
        token,
        jwt.PyJWK(jwk).key,
        algorithms=["ES256"],
        audience="neuron-data-gateway",
        issuer=ISSUER,
        options={"verify_exp": False},
    )


def test_no_assertion_without_a_verified_principal() -> None:
    context = _context({"tools:data_ask"}, principal=False)
    with pytest.raises(AuthorizationError):
        _mint(context)
    context = _context()
    private_pem = _pem(KEY_A)
    with pytest.raises(ValueError, match="run id"):
        identity_assertion.mint(context, private_pem=private_pem, issuer=ISSUER, run_id="")


def test_claims_are_exactly_the_contract_and_live_sixty_seconds() -> None:
    permissions = {
        "agent:invoke",
        "tools:calculator",
        "tools:data_ask",
        "data:source.acme",
        "data:role.acme.acme_mortgage_lead",
    }
    token = _mint(_context(permissions))
    claims = _verify(token, identity_assertion.jwks(_pem(KEY_A)))
    assert set(claims) == {"iss", "aud", "sub", "idp", "scp", "run", "iat", "exp", "jti"}
    assert claims["sub"] == "user-7f3a"
    assert claims["idp"] == "https://idp.example.test/realms/acme"
    assert claims["scp"] == [
        "data:role.acme.acme_mortgage_lead",
        "data:source.acme",
        "tools:data_ask",
    ]
    assert claims["run"] == "run-1"
    assert claims["iat"] == int(NOW.timestamp())
    assert claims["exp"] - claims["iat"] == 60
    assert jwt.get_unverified_header(token)["alg"] == "ES256"


def test_the_verified_employee_id_is_one_more_claim() -> None:
    claims = _verify(_mint(_context(employee_id="EMP4")), identity_assertion.jwks(_pem(KEY_A)))
    assert claims["emp"] == "EMP4"


def test_a_workspaces_own_source_is_not_sent_the_employee_id() -> None:
    context = dataclasses.replace(_context(employee_id="EMP4"), owner_key="a" * 64)
    token = identity_assertion.mint(
        context, private_pem=_pem(KEY_A), issuer=ISSUER, run_id="run-1", for_workspace=True
    )
    assert "emp" not in jwt.decode(token, options={"verify_signature": False})
    company = WorkspaceMembership(uuid.uuid4(), "member", member_key="b" * 64)
    principal = dataclasses.replace(context.principal, workspace=company)
    in_company = _mint(dataclasses.replace(context, principal=principal))
    claims = jwt.decode(in_company, options={"verify_signature": False})
    assert claims["workspace"] == str(company.workspace_id)
    assert "emp" not in claims


def test_each_assertion_has_its_own_jti() -> None:
    keys = identity_assertion.jwks(_pem(KEY_A))
    first, second = (_verify(_mint(_context()), keys)["jti"] for _ in range(2))
    assert first != second


def test_rotation_keeps_the_previous_key_verifiable() -> None:
    old_token = _mint(_context(), KEY_A)
    new_token = _mint(_context(), KEY_B)
    keys = identity_assertion.jwks(_pem(KEY_B), (_public_pem(KEY_A),))
    assert [k["kid"] for k in keys["keys"]] == [
        jwt.get_unverified_header(new_token)["kid"],
        jwt.get_unverified_header(old_token)["kid"],
    ]
    assert _verify(old_token, keys)["sub"] == _verify(new_token, keys)["sub"]
    assert all("d" not in k for k in keys["keys"])  # public keys only
    # The current key listed again as a previous one is published once.
    assert len(identity_assertion.jwks(_pem(KEY_B), (_public_pem(KEY_B),))["keys"]) == 1


def test_minting_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    with structlog.testing.capture_logs() as events:
        _mint(_context({"tools:data_ask"}))
    assert events == []
    assert caplog.records == []


def test_settings_refuse_a_key_that_is_not_p256() -> None:
    for pem in (_pem(rsa.generate_private_key(public_exponent=65537, key_size=2048)), "not a key"):
        with pytest.raises(ValidationError) as error:
            Settings(identity_assertion_key=SecretStr(pem), identity_assertion_issuer=ISSUER)
        assert "EC P-256" in str(error.value)
        assert pem not in str(error.value)


def test_settings_refuse_an_encrypted_key_and_a_bad_previous_key() -> None:
    encrypted = KEY_A.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(b"pw"),
    ).decode()
    with pytest.raises(ValidationError, match="EC P-256"):
        Settings(identity_assertion_key=SecretStr(encrypted), identity_assertion_issuer=ISSUER)
    identity_assertion_key = SecretStr(_pem(KEY_A))
    with pytest.raises(ValidationError, match="EC P-256"):
        Settings(
            identity_assertion_key=identity_assertion_key,
            identity_assertion_issuer=ISSUER,
            identity_assertion_previous_public_keys=["not a key"],
        )


def test_empty_settings_mean_not_configured() -> None:
    settings = Settings(identity_assertion_key="", identity_assertion_issuer="")  # type: ignore[arg-type]
    assert settings.identity_assertion_key is None
    assert settings.identity_assertion_issuer is None


def test_settings_need_an_issuer_and_https_in_production() -> None:
    identity_assertion_key = SecretStr(_pem(KEY_A))
    with pytest.raises(ValidationError, match="ISSUER is required"):
        Settings(identity_assertion_key=identity_assertion_key)
    openai_api_key = SecretStr("test-key")
    identity_assertion_key = SecretStr(_pem(KEY_A))
    with pytest.raises(ValidationError, match="HTTPS"):
        Settings(
            env="production",
            auth_mode="jwt",
            auth_issuer="https://issuer.example.test",
            auth_audience="neuron-api",
            auth_jwks_url="https://issuer.example.test/.well-known/jwks.json",
            identity_hash_key="x" * 32,
            openai_api_key=openai_api_key,
            identity_assertion_key=identity_assertion_key,
            identity_assertion_issuer="http://neuron.example.test",
            **PRODUCTION_PROFILE,
        )


def test_jwks_route_publishes_public_keys_or_404(monkeypatch: pytest.MonkeyPatch) -> None:
    from neuron_agent.api import main as api_main

    client = TestClient(api_main.app)
    monkeypatch.setattr(api_main.settings, "identity_assertion_key", None)
    assert client.get("/.well-known/jwks.json").status_code == 404
    monkeypatch.setattr(api_main.settings, "identity_assertion_key", SecretStr(_pem(KEY_B)))
    monkeypatch.setattr(
        api_main.settings, "identity_assertion_previous_public_keys", [_public_pem(KEY_A)]
    )
    reply = client.get("/.well-known/jwks.json")
    assert reply.status_code == 200
    assert reply.headers["cache-control"] == "public, max-age=300"
    assert reply.json() == identity_assertion.jwks(_pem(KEY_B), (_public_pem(KEY_A),))
