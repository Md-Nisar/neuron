# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The identity assertion Neuron sends the Data Gateway (ADR 0016 decision 2; DG-01.04).

Minted only from the run's `AuthorizationContext` with a verified principal: ES256, 60 seconds,
audience `neuron-data-gateway`, one `jti` per call. The user's bearer token is never forwarded,
and neither the assertion nor the subject is ever logged. The public keys are published as a
JWKS, the current key first, then any previous keys kept for rotation.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from neuron_agent.errors.base import AuthorizationError
from neuron_agent.security.authorization import AuthorizationContext

AUDIENCE = "neuron-data-gateway"
# For the caller's workspace's own sources (ADR 0024 decision 3). Another audience, so that a
# gateway that does not know workspaces refuses it, instead of answering from operator sources.
WORKSPACE_AUDIENCE = "neuron-data-gateway-workspace"
# For the job that finishes a company's deletion, which has no user and signs with its own key.
DELETION_AUDIENCE = "neuron-data-gateway-deletion"
LIFETIME = timedelta(seconds=60)
# Only these permissions reach the gateway: its source and role scopes, and the data tools.
_FORWARDED_PREFIXES = ("data:", "tools:data_")
_OPERATOR_PREFIXES = ("data:source.", "data:role.")  # grants on operator sources


def load_private_key(pem: str) -> ec.EllipticCurvePrivateKey:
    """The signing key: an EC P-256 private key in PEM, as ES256 requires."""
    key = serialization.load_pem_private_key(pem.encode(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("the identity assertion key must be an EC P-256 private key")
    return key


def load_public_key(pem: str) -> ec.EllipticCurvePublicKey:
    key = serialization.load_pem_public_key(pem.encode())
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("a previous identity assertion key must be an EC P-256 public key")
    return key


def _b64(value: int) -> str:
    return base64.urlsafe_b64encode(value.to_bytes(32, "big")).rstrip(b"=").decode()


def public_jwk(key: ec.EllipticCurvePublicKey) -> dict[str, str]:
    """The key as a JWK, with its RFC 7638 thumbprint as `kid`."""
    numbers = key.public_numbers()
    members = {"crv": "P-256", "kty": "EC", "x": _b64(numbers.x), "y": _b64(numbers.y)}
    canonical = json.dumps(members, separators=(",", ":"), sort_keys=True).encode()
    kid = base64.urlsafe_b64encode(hashlib.sha256(canonical).digest()).rstrip(b"=").decode()
    return {**members, "kid": kid, "use": "sig", "alg": "ES256"}


@functools.lru_cache(maxsize=2)
def _signing_key(pem: str) -> tuple[ec.EllipticCurvePrivateKey, str]:
    key = load_private_key(pem)
    return key, public_jwk(key.public_key())["kid"]


def jwks(private_pem: str, previous_public_pems: tuple[str, ...] = ()) -> dict[str, Any]:
    keys = [public_jwk(_signing_key(private_pem)[0].public_key())]
    for pem in previous_public_pems:
        jwk = public_jwk(load_public_key(pem))
        if all(k["kid"] != jwk["kid"] for k in keys):
            keys.append(jwk)
    return {"keys": keys}


def mint(
    context: AuthorizationContext,
    *,
    private_pem: str,
    issuer: str,
    run_id: str,
    now: datetime | None = None,
    for_workspace: bool = False,
) -> str:
    """Sign an assertion for the run's verified principal; refuse without one. Inside a company
    it always asks for the company's own sources; `for_workspace` asks for the person's own."""
    principal = context.principal
    if principal is None or not principal.subject or not principal.issuer:
        raise AuthorizationError("A verified identity is required to query data.")
    if not issuer or not run_id:
        raise ValueError("an identity assertion needs an issuer and a run id")
    key, kid = _signing_key(private_pem)
    issued = (now or datetime.now(UTC)).replace(microsecond=0)
    claims: dict[str, Any] = {
        "iss": issuer,
        "aud": AUDIENCE,
        "sub": principal.subject,
        "idp": principal.issuer,
        "scp": sorted(p for p in context.permissions if p.startswith(_FORWARDED_PREFIXES)),
        "run": run_id,
        "iat": int(issued.timestamp()),
        "exp": int((issued + LIFETIME).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    # Only operators' sources can say which column holds it, so no workspace's is sent it.
    if principal.employee_id is not None and not for_workspace and context.workspace is None:
        claims["emp"] = principal.employee_id
    if for_workspace or context.workspace is not None:
        claims |= {
            "aud": WORKSPACE_AUDIENCE,
            "scp": [p for p in claims["scp"] if not p.startswith(_OPERATOR_PREFIXES)],
        }
        if context.workspace is not None:
            claims["workspace"] = str(context.workspace.workspace_id)
            claims["workspace_role"] = context.workspace.role
        elif context.owner_key:
            claims["owner"] = context.owner_key
        else:
            raise AuthorizationError("A verified identity is required to query data.")
    return jwt.encode(claims, key, algorithm="ES256", headers={"kid": kid, "typ": "JWT"})


def mint_deletion(workspace_id: uuid.UUID, *, private_pem: str, issuer: str) -> str:
    """For the deletion job only (ADR 0024 decision 11): lets it delete this company's data
    sources and nothing else. `private_pem` is that job's key, never the one above."""
    issued = int(datetime.now(UTC).timestamp())
    claims = {
        "iss": issuer,
        "aud": DELETION_AUDIENCE,
        "workspace": str(workspace_id),
        "iat": issued,
        "exp": issued + int(LIFETIME.total_seconds()),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, load_private_key(private_pem), algorithm="ES256")
