# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Who is calling (ADR 0016 decision 2; DG-01.05).

Neuron's service token first, then its identity assertion: ES256 only, the key chosen by `kid`
from Neuron's JWKS, issuer, audience and every claim required, at most 60 seconds of life, and a
`jti` never seen before. Any failure is the same refusal; the reason is never returned.
"""

from __future__ import annotations

import hmac
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import jwt
import structlog
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.exceptions import PyJWTError

log = structlog.get_logger(__name__)
AUDIENCE = "neuron-data-gateway"
# The caller asks for their workspace's own sources (ADR 0024 decision 3), never an operator's.
WORKSPACE_AUDIENCE = "neuron-data-gateway-workspace"
# The job that finishes a company's deletion (ADR 0024 decision 11). No user: it has a key of its
# own, which nothing but this audience accepts, for one route.
DELETION_AUDIENCE = "neuron-data-gateway-deletion"
_MAX_TOKEN_BYTES = 4096
_MAX_LIFETIME = 60
_LEEWAY = 5
_MAX_CLAIM_CHARS = 256
_JWKS_REFRESH_COOLDOWN = 30  # an unknown `kid` refetches the JWKS at most this often
_CLAIMS = ["iss", "aud", "sub", "idp", "scp", "run", "iat", "exp", "jti"]
_FORWARDED_PREFIXES = ("data:", "tools:data_")
_OPERATOR_PREFIXES = ("data:source.", "data:role.")
_COMPANY_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_OWNER_KEY = re.compile(r"[0-9a-f]{64}")
_COMPANY_ROLES = frozenset({"owner", "admin", "member"})
_EMPLOYEE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,63}")


class Unauthenticated(Exception):
    """The request is refused; deliberately carries no detail."""


@dataclass(frozen=True)
class Workspace:
    """Whose own sources the caller asks for: a company's, with their role, or a person's."""

    company_id: str | None = None
    role: str | None = None
    owner_key: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Caller:
    subject: str
    identity_provider: str
    scopes: frozenset[str]
    run_id: str
    workspace: Workspace | None = None  # None: operator sources
    deletion_job: bool = False  # set only for the job that finishes a company's deletion
    employee_id: str | None = field(default=None, repr=False)  # which record is their own


class SigningKeys(Protocol):
    def get_signing_key(self, kid: str) -> Any: ...


class ReplayCache:
    """`jti`s seen within their lifetime. One process only: see DG-01.05 notes."""

    def __init__(self, max_entries: int = 100_000) -> None:
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()
        self._max = max_entries

    def first_use(self, jti: str, expires_at: float, now: float) -> bool:
        with self._lock:
            if len(self._seen) >= self._max:
                self._seen = {k: v for k, v in self._seen.items() if v > now}
                if len(self._seen) >= self._max:
                    return False  # fail closed rather than forget
            if jti in self._seen and self._seen[jti] > now:
                return False
            self._seen[jti] = expires_at + _LEEWAY
            return True


class Verifier:
    def __init__(
        self,
        *,
        service_token: str,
        issuer: str,
        keys: SigningKeys,
        replay: ReplayCache | None = None,
        deletion_key: str | None = None,
    ) -> None:
        """`deletion_key` is the deletion job's public key in PEM; raises `ValueError` for another
        kind of key."""
        self._service_token = service_token.encode()
        self._issuer = issuer
        self._keys = keys
        self._replay = replay or ReplayCache()
        self._deletion_key = None if deletion_key is None else _public_key(deletion_key)

    def verify(self, authorization: str | None, assertion: str | None) -> Caller:
        assertion = self._from_neuron(authorization, assertion)
        try:
            header = jwt.get_unverified_header(assertion)
            if header.get("alg") != "ES256" or not isinstance(header.get("kid"), str):
                raise Unauthenticated
            key = self._keys.get_signing_key(header["kid"])
            claims = jwt.decode(
                assertion,
                key,
                algorithms=["ES256"],
                audience=[AUDIENCE, WORKSPACE_AUDIENCE],
                issuer=self._issuer,
                leeway=_LEEWAY,
                options=cast(Any, {"require": _CLAIMS}),
            )
        except (PyJWTError, KeyError, ValueError, TypeError, OverflowError) as exc:
            raise Unauthenticated from exc
        # The same key for both would let the deletion job speak for any user.
        if self._deletion_key is not None and (
            key.key.public_numbers() == self._deletion_key.public_numbers()
        ):
            log.error("data_gateway_deletion_key_is_an_identity_key")
            raise Unauthenticated
        return self._caller(claims)

    def verify_deletion(self, authorization: str | None, assertion: str | None) -> Caller:
        """The deletion job, for one company. It has no permission, so no other route serves it."""
        assertion = self._from_neuron(authorization, assertion)
        if self._deletion_key is None:
            raise Unauthenticated
        try:
            claims = jwt.decode(
                assertion,
                self._deletion_key,
                algorithms=["ES256"],
                audience=DELETION_AUDIENCE,
                issuer=self._issuer,
                leeway=_LEEWAY,
                options=cast(Any, {"require": ["iss", "aud", "workspace", "iat", "exp", "jti"]}),
            )
        except (PyJWTError, ValueError, TypeError, OverflowError) as exc:
            raise Unauthenticated from exc
        company, jti = claims["workspace"], claims["jti"]
        if not isinstance(company, str) or not _COMPANY_ID.fullmatch(company):
            raise Unauthenticated
        self._once(claims["iat"], claims["exp"], jti)
        place = Workspace(company_id=company)
        return Caller("deletion-job", self._issuer, frozenset(), jti, place, deletion_job=True)

    def _from_neuron(self, authorization: str | None, assertion: str | None) -> str:
        """The assertion, unread, of a caller that has the service token."""
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            token.encode(), self._service_token
        ):
            raise Unauthenticated
        if not assertion or len(assertion) > _MAX_TOKEN_BYTES:
            raise Unauthenticated
        return assertion

    def _once(self, iat: object, exp: object, jti: object) -> None:
        """Refuse a life longer than allowed, a future one, and a second use."""
        now = time.time()
        if (
            type(iat) is not int  # bool is an int subclass
            or type(exp) is not int
            or not 0 < exp - iat <= _MAX_LIFETIME
            or iat > now + _LEEWAY
            or not isinstance(jti, str)
            or not 0 < len(jti) <= _MAX_CLAIM_CHARS
            or not self._replay.first_use(jti, exp, now)
        ):
            raise Unauthenticated

    def _caller(self, claims: dict[str, Any]) -> Caller:
        scp, employee_id = claims["scp"], claims.get("emp")
        strings = (claims["sub"], claims["idp"], claims["run"])
        if (
            claims["aud"] not in (AUDIENCE, WORKSPACE_AUDIENCE)  # one audience, as Neuron mints it
            or not all(isinstance(v, str) and 0 < len(v) <= _MAX_CLAIM_CHARS for v in strings)
            or not isinstance(scp, list)
            or not all(isinstance(s, str) and len(s) <= _MAX_CLAIM_CHARS for s in scp)
            or not (
                employee_id is None
                or (isinstance(employee_id, str) and _EMPLOYEE_ID.fullmatch(employee_id))
            )
        ):
            raise Unauthenticated
        workspace = _workspace(claims)
        self._once(claims["iat"], claims["exp"], claims["jti"])
        # Grants on operator sources mean nothing in a workspace, so none is reached from one.
        ignored = () if workspace is None else _OPERATOR_PREFIXES
        return Caller(
            subject=claims["sub"],
            identity_provider=claims["idp"],
            scopes=frozenset(
                s for s in scp if s.startswith(_FORWARDED_PREFIXES) and not s.startswith(ignored)
            ),
            run_id=claims["run"],
            workspace=workspace,
            employee_id=employee_id,
        )


def _public_key(pem: str) -> ec.EllipticCurvePublicKey:
    key = serialization.load_pem_public_key(pem.encode())
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("the deletion job's key must be an EC P-256 public key")
    return key


def _workspace(claims: dict[str, Any]) -> Workspace | None:
    """Exactly a company and a role in it, or an owner key; for the other audience, neither."""
    found = {
        name: claims[name] for name in ("workspace", "workspace_role", "owner") if name in claims
    }
    if claims["aud"] == AUDIENCE and not found:
        return None
    if claims["aud"] == WORKSPACE_AUDIENCE and all(isinstance(v, str) for v in found.values()):
        if found.keys() == {"owner"} and _OWNER_KEY.fullmatch(found["owner"]):
            return Workspace(owner_key=found["owner"])
        if (
            found.keys() == {"workspace", "workspace_role"}
            and _COMPANY_ID.fullmatch(found["workspace"])
            and found["workspace_role"] in _COMPANY_ROLES
        ):
            return Workspace(company_id=found["workspace"], role=found["workspace_role"])
    raise Unauthenticated


class JwksKeys:
    """Neuron's public keys, cached by PyJWT; an unknown `kid` cannot force a refetch storm."""

    def __init__(self, url: str, cache_seconds: int) -> None:
        self._client = jwt.PyJWKClient(
            url,
            cache_jwk_set=True,
            lifespan=cache_seconds,
            timeout=5,
            cooldown_duration=_JWKS_REFRESH_COOLDOWN,
        )

    def get_signing_key(self, kid: str) -> Any:
        return self._client.get_signing_key(kid)
