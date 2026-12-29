"""Shared test helpers: a gateway that trusts a test key, and assertions minted by Neuron."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from jwt.exceptions import PyJWKClientError

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.auth import Verifier
from neuron_agent.data_gateway.sources import SourceConfig
from neuron_agent.security import identity_assertion
from neuron_agent.security.auth import Principal
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.security.workspaces import WorkspaceMembership

ISSUER = "https://neuron.example.test"
SERVICE_TOKEN = "s" * 40
KEY = ec.generate_private_key(ec.SECP256R1())
KEY_PEM = KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()
# The deletion job's own key (DG-05.12).
DELETION_KEY = ec.generate_private_key(ec.SECP256R1())
DELETION_PEM = DELETION_KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()
DELETION_PUBLIC_PEM = (
    DELETION_KEY.public_key()
    .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    .decode()
)
ACME = SourceConfig(
    source_id="acme",
    title="Acme complaints",
    description="CFPB complaints, 2025 sample",
    roles={
        "acme_compliance_analyst": "acme_compliance_analyst",
        "acme_complaints_lead_east": "acme_complaints_lead_east",
        "acme_mortgage_lead": "acme_mortgage_lead",
    },
)
ALL_TOOLS = {f"tools:data_{t}" for t in ("list_sources", "search_semantics", "ask", "query_metric")}


class StaticKeys:
    def __init__(self, private_pem: str = KEY_PEM) -> None:
        self._keys = identity_assertion.jwks(private_pem)["keys"]

    def get_signing_key(self, kid: str) -> Any:
        for jwk in self._keys:
            if jwk["kid"] == kid:
                return jwt.PyJWK(jwk)
        raise PyJWKClientError("unknown kid")


def gateway(sources: dict[str, SourceConfig] | None = None) -> TestClient:
    settings = DataGatewaySettings(_env_file=None)
    verifier = Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys())
    return TestClient(
        create_app(
            settings, verifier=verifier, sources={"acme": ACME} if sources is None else sources
        )
    )


def assertion(
    permissions: set[str],
    *,
    now: datetime | None = None,
    company: WorkspaceMembership | None = None,
    for_workspace: bool = False,
) -> str:
    principal = Principal(
        issuer="https://idp.example.test",
        subject="user-1",
        scopes=frozenset(),
        token_id=None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        workspace=company,
    )
    context = AuthorizationContext(
        permissions=frozenset(permissions), principal=principal, owner_key="a" * 64
    )
    return identity_assertion.mint(
        context,
        private_pem=KEY_PEM,
        issuer=ISSUER,
        run_id="run-1",
        now=now,
        for_workspace=for_workspace,
    )


def headers(permissions: set[str], **kwargs: Any) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {SERVICE_TOKEN}",
        "Neuron-Identity": assertion(permissions, **kwargs),
    }


def deletion(company: uuid.UUID, private_pem: str = DELETION_PEM) -> dict[str, str]:
    signed = identity_assertion.mint_deletion(company, private_pem=private_pem, issuer=ISSUER)
    return {"Authorization": f"Bearer {SERVICE_TOKEN}", "Neuron-Identity": signed}


def user(role: str | None) -> set[str]:
    """One of Acme's test users: every data tool, the source, and their data role (if any)."""
    scopes = {*ALL_TOOLS, "data:source.acme"}
    return scopes | ({f"data:role.acme.{role}"} if role else set())


def audit_ready(secrets_dir: Path) -> dict[str, Any]:
    """Settings a staging or production gateway needs for its audit table (DG-01.13), and its
    certificate (the paths only: settings do not read them)."""
    (secrets_dir / "_audit_password").write_text("audit-password")
    (secrets_dir / "_audit_subject_key").write_text("k" * 32)
    return {
        "secrets_dir": secrets_dir,
        "audit_dsn": "host=audit-db dbname=gateway_audit",
        "tls_cert_file": secrets_dir / "tls.crt",
        "tls_key_file": secrets_dir / "tls.key",
    }
