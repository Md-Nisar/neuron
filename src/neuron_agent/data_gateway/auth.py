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
from jwt.exceptions import PyJWTError

AUDIENCE = "neuron-data-gateway"
# The caller asks for their workspace's own sources (ADR 0024 decision 3), never an operator's.
WORKSPACE_AUDIENCE = "neuron-data-gateway-workspace"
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
    ) -> None:
        self._service_token = service_token.encode()
        self._issuer = issuer
        self._keys = keys
        self._replay = replay or ReplayCache()

    def verify(self, authorization: str | None, assertion: str | None) -> Caller:
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            token.encode(), self._service_token
        ):
            raise Unauthenticated
        if not assertion or len(assertion) > _MAX_TOKEN_BYTES:
            raise Unauthenticated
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
        return self._caller(claims)

    def _caller(self, claims: dict[str, Any]) -> Caller:
        now = time.time()
        iat, exp, scp = claims["iat"], claims["exp"], claims["scp"]
        strings = (claims["sub"], claims["idp"], claims["run"], claims["jti"])
        if (
            claims["aud"] not in (AUDIENCE, WORKSPACE_AUDIENCE)  # one audience, as Neuron mints it
            or not all(isinstance(v, str) and 0 < len(v) <= _MAX_CLAIM_CHARS for v in strings)
            or not isinstance(scp, list)
            or not all(isinstance(s, str) and len(s) <= _MAX_CLAIM_CHARS for s in scp)
            or type(iat) is not int  # bool is an int subclass
            or type(exp) is not int
            or not 0 < exp - iat <= _MAX_LIFETIME
            or iat > now + _LEEWAY
        ):
            raise Unauthenticated
        workspace = _workspace(claims)
        if not self._replay.first_use(claims["jti"], exp, now):
            raise Unauthenticated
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
        )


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
