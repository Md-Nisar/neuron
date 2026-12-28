# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Bearer-token authentication and verified caller principals."""

from __future__ import annotations

import functools
import hashlib
import hmac
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

import anyio
import jwt
import structlog
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import Depends, Header, HTTPException, Request
from jwt import PyJWKClient
from jwt.exceptions import (
    DecodeError,
    ExpiredSignatureError,
    ImmatureSignatureError,
    InvalidAudienceError,
    InvalidIssuedAtError,
    InvalidIssuerError,
    InvalidSignatureError,
    MissingRequiredClaimError,
    PyJWKClientConnectionError,
    PyJWKClientError,
    PyJWTError,
)
from pydantic import SecretStr

from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import (
    AuthenticationError,
    AuthenticationUnavailableError,
    AuthorizationError,
    PersistenceError,
)
from neuron_agent.observability import metrics
from neuron_agent.observability.audit import audit
from neuron_agent.observability.logging import bind_workspace
from neuron_agent.security.authorization import (
    DEV_PERMISSIONS,
)
from neuron_agent.security.authorization import (
    require_permission as check_permission,
)
from neuron_agent.security.rate_limiter import RateLimitDecision, RateLimiter
from neuron_agent.security.workspaces import WORKSPACE_HEADER, WorkspaceMembership, Workspaces

logger = structlog.get_logger(__name__)
# Readiness refreshes a failed JWKS at most this often per process, whoever probes.
_READINESS_PROBE_INTERVAL_SECONDS = 5.0
# After the JWKS fetch fails, verifications that would fetch again fail closed at once for this
# long (API-04): one fetch at a time, each up to the JWKS timeout, would otherwise queue every
# caller with an uncached key behind the outage.
_FETCH_FAILURE_COOLDOWN_SECONDS = 2.0


class _FetchFailedWithCachedKeys(PyJWKClientConnectionError):
    """A refetch for an uncached `kid` failed while valid cached keys remain usable."""


_shared_token_verifier: TokenVerifier | None = None
# Bounds on the roles a principal keeps (RAG-09.02): RAG-09.03 matches them against grant rows.
_MAX_ROLES = 100
_MAX_ROLE_CHARS = 256


@dataclass(frozen=True)
class Principal:
    """The small, verified identity contract shared by API and service layers."""

    issuer: str
    subject: str
    scopes: frozenset[str]
    token_id: str | None
    expires_at: datetime
    # The verified values of APP_AUTH_ROLES_CLAIM, for sharing by role (ADR 0006 amendment,
    # RAG-09.02). They grant no permission by themselves and are never logged.
    roles: frozenset[str] = field(default=frozenset(), repr=False)
    # The verified token itself, kept for the request only when MCP servers use the caller's own
    # access (ADR 0022). Only `security/token_exchange.py` reads it.
    credential: SecretStr | None = field(default=None, repr=False, compare=False)
    # The verified value of APP_AUTH_EMPLOYEE_ID_CLAIM, only for the Data Gateway's identity
    # assertion (ADR 0016). It grants nothing, and is never logged or shown to a model.
    employee_id: str | None = field(default=None, repr=False)
    # The company this request works in, set only by `require_permission` after checking the
    # membership; None is the personal workspace (ADR 0023).
    workspace: WorkspaceMembership | None = None

    @property
    def person(self) -> str:
        """Who this is, the same in every workspace. Kept in memory only: it needs no key."""
        return hashlib.sha256(f"{self.issuer}\x1f{self.subject}".encode()).hexdigest()


_EMPLOYEE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,63}")


def is_employee_id(value: object) -> bool:
    """Whether a claim is one plain id; anything else is as if there were none."""
    return isinstance(value, str) and _EMPLOYEE_ID.fullmatch(value) is not None


def principal_owner_key(principal: Principal, identity_hash_key: str) -> str:
    """Derive the non-reversible key of a verified person, whichever workspace they work in.

    Private data is filed under `principal_data_key`; this one is for personal data, membership
    and limits per person.
    """
    identity = f"{principal.issuer}\x1f{principal.subject}".encode()
    return hmac.new(identity_hash_key.encode("utf-8"), identity, hashlib.sha256).hexdigest()


# HKDF `info` label of the IP-key derivation. The owner key is the identity key itself used as
# an HMAC key; this one is derived from it, so no owner key can equal an IP key (ADR 0008).
_IP_KEY_LABEL = b"neuron.rate-limit.ip-key.v1"


@functools.cache
def _ip_hmac_key(identity_hash_key: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_IP_KEY_LABEL).derive(
        identity_hash_key.encode("utf-8")
    )


_MEMBER_KEY_LABEL = b"neuron.workspaces.member-key.v1"


@functools.cache
def _member_hmac_key(identity_hash_key: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_MEMBER_KEY_LABEL).derive(
        identity_hash_key.encode("utf-8")
    )


def member_key(principal: Principal, workspace_id: UUID, identity_hash_key: str) -> str:
    """The key that files a person's private data in one company (ADR 0023 decision 4).

    It takes the owner key's place there, so the person's data in each company, and their
    personal data, belong to different owners. Its HMAC key is derived, so no login subject can
    make an owner key equal to a member key.
    """
    owner_key = principal_owner_key(principal, identity_hash_key)
    message = workspace_id.bytes + bytes.fromhex(owner_key)
    return hmac.new(_member_hmac_key(identity_hash_key), message, hashlib.sha256).hexdigest()


def principal_data_key(principal: Principal, identity_hash_key: str) -> str:
    """What the caller's private data is filed under: their member key in the company this
    request works in, else their owner key."""
    if principal.workspace is not None:
        return principal.workspace.member_key
    return principal_owner_key(principal, identity_hash_key)


def ip_rate_key(client_ip: str, identity_hash_key: str | None) -> str:
    """The `ip:` rate-limit key: an HMAC of the client address, so no raw IP is ever stored.

    `client_ip` is already normalised (IPv6 as its /64). The result is pseudonymous, not
    anonymous: whoever holds the key can reverse it by trying the IPv4 space. Without a key
    (local development) the address itself is the key, in process memory only.
    """
    if identity_hash_key is None:
        return f"ip:{client_ip}"
    digest = hmac.new(_ip_hmac_key(identity_hash_key), client_ip.encode(), hashlib.sha256)
    return f"ip:{digest.hexdigest()}"


@dataclass(frozen=True)
class RequestSecurity:
    """What the `/v1` dependencies need from the app, supplied by `api/main.py`.

    The app hands over a provider through `app.state.request_security`, so `security/` never
    imports `api/`. The provider is called per request and reads the app's current objects.
    `ip_pre_limiter` and `principal_pre_limiter` are the bounded in-memory limiters in front of
    the shared ones (None when those are themselves in memory).
    """

    settings: Settings
    verifier: TokenVerifier
    ip_limiter: RateLimiter
    principal_limiter: RateLimiter
    ip_pre_limiter: RateLimiter | None
    principal_pre_limiter: RateLimiter | None
    is_rate_limited: Callable[[Request], bool]
    client_ip: Callable[[Request], str]
    log_prefix: Callable[[str], str]
    # None while company workspaces are off (ADR 0023).
    workspaces: Workspaces | None = None

    async def check_ip(self, key: str) -> RateLimitDecision:
        return await _check_limits(self.ip_pre_limiter, self.ip_limiter, key)

    async def check_principal(self, key: str) -> RateLimitDecision:
        return await _check_limits(self.principal_pre_limiter, self.principal_limiter, key)


async def _check_limits(
    first: RateLimiter | None, shared: RateLimiter, key: str
) -> RateLimitDecision:
    """Pre-limit first, so a flood is shed in memory; only then the shared limiter."""
    if first is not None:
        decision = await first.check(key)
        if not decision.allowed:
            return decision
    return await shared.check(key)


def persistence_unavailable(
    exc: PersistenceError, event: str = "rate_limiter_unavailable"
) -> HTTPException:
    """A guard store failure fails the request closed: 503, with no detail to the caller."""
    metrics.record_error(exc.context.code)
    logger.warning(event, error_code=exc.context.code)
    return HTTPException(status_code=exc.context.http_status, detail="internal_server_error")


def _request_security(request: Request) -> RequestSecurity:
    provider: Callable[[], RequestSecurity] = request.app.state.request_security
    return provider()


class TokenVerifier:
    """Verify JWT bearer tokens without exposing token or claim values to logs."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = (
            PyJWKClient(
                settings.auth_jwks_url or "",
                cache_jwk_set=True,
                lifespan=settings.auth_jwks_cache_seconds,
                timeout=settings.auth_jwks_timeout_seconds,
            )
            if settings.auth_mode == "jwt"
            else None
        )
        self._refresh_lock = anyio.Lock()
        # One process-wide cooldown bounds refreshes for attacker-chosen kids.
        # A per-kid map would grow without bound and is trivially bypassed.
        self._last_unknown_kid_failure: float | None = None
        self._last_unavailable_at: float | None = None
        self._last_fetch_failure_at: float | None = None
        self._clock = time.monotonic
        self._probe_lock = anyio.Lock()
        self._last_probe_at: float | None = None
        self._probe_timeout = float(settings.auth_jwks_timeout_seconds)

    async def verify(self, authorization: str | None) -> Principal:
        """Verify an Authorization header and return a typed principal."""
        if self._settings.auth_mode != "jwt":
            raise RuntimeError("TokenVerifier.verify requires APP_AUTH_MODE=jwt")

        token = self._extract_bearer_token(authorization)
        if len(token.encode("utf-8")) > self._settings.auth_token_max_bytes:
            raise self._reject("token_too_large")

        try:
            header = jwt.get_unverified_header(token)
            algorithm = header.get("alg")
            kid = header.get("kid")
            if algorithm not in self._settings.auth_algorithms or not kid:
                raise self._reject("invalid_header")

            signing_key = await self._get_signing_key(token, kid)
            options = cast(Any, {"require": ["iss", "aud", "exp", "nbf", "iat", "sub"]})
            # Pass the PyJWK itself, not its raw key: PyJWT then verifies with the key's
            # own algorithm and rejects a token whose `alg` names a different one.
            claims = jwt.decode(
                token,
                signing_key,
                algorithms=self._settings.auth_algorithms,
                issuer=self._settings.auth_issuer,
                audience=self._settings.auth_audience,
                leeway=self._settings.auth_leeway_seconds,
                options=options,
            )
            if self._settings.auth_require_typ and header.get("typ") != "at+jwt":
                raise self._reject("invalid_type")
            principal = self._principal_from_claims(claims)
            if self._settings.mcp_token_exchange_url is not None:
                principal = replace(principal, credential=SecretStr(token))
            return principal
        except AuthenticationUnavailableError:
            raise
        except AuthenticationError:
            raise
        except PyJWKClientConnectionError as exc:
            if not isinstance(exc, _FetchFailedWithCachedKeys):
                self._last_unavailable_at = time.monotonic()
            audit(
                "auth_failed",
                outcome="error",
                issuer_id=self._settings.auth_issuer_id,
                reason="jwks_unavailable",
            )
            raise AuthenticationUnavailableError() from exc
        except PyJWKClientError as exc:
            audit(
                "auth_failed",
                outcome="denied",
                issuer_id=self._settings.auth_issuer_id,
                reason="unknown_signing_key",
            )
            raise AuthenticationError() from exc
        except ExpiredSignatureError as exc:
            raise self._reject("expired") from exc
        except ImmatureSignatureError as exc:
            raise self._reject("not_yet_valid") from exc
        except InvalidAudienceError as exc:
            raise self._reject("wrong_audience") from exc
        except InvalidIssuerError as exc:
            raise self._reject("wrong_issuer") from exc
        except (InvalidIssuedAtError, MissingRequiredClaimError) as exc:
            raise self._reject("invalid_claims") from exc
        except (InvalidSignatureError, DecodeError, PyJWTError) as exc:
            raise self._reject("invalid_token") from exc

    async def ready(self) -> bool:
        """Report whether the JWKS is usable, refreshing it after a failure (throttled)."""
        if self._settings.auth_mode != "jwt":
            return True
        if self._last_unavailable_at is None:
            return True
        await self._probe_jwks()
        return self._last_unavailable_at is None

    async def _probe_jwks(self) -> None:
        """Refresh the JWKS once per window, shared by concurrent probes and time-bounded."""
        if self._client is None:
            return
        async with self._probe_lock:
            now = self._clock()
            last = self._last_probe_at
            if last is not None and now - last < _READINESS_PROBE_INTERVAL_SECONDS:
                return
            self._last_probe_at = now
            try:
                with anyio.fail_after(self._probe_timeout):
                    await anyio.to_thread.run_sync(
                        lambda: self._client.get_signing_keys(refresh=True),  # type: ignore[union-attr]
                        abandon_on_cancel=True,
                    )
            except (PyJWTError, TimeoutError):  # includes a malformed JWK set
                return
            self._last_unavailable_at = None
            self._last_fetch_failure_at = None

    async def issued_claims(self, token: str, audience: str) -> dict[str, Any]:
        """The verified claims of a token the same issuer made for `audience` (ADR 0022).

        Raises `PyJWTError`. Not for a caller's token: it gives no principal and audits nothing.
        """
        # Read only to pick one of the issuer's published keys; `jwt.decode` verifies with it.
        header = jwt.get_unverified_header(token)  # NOSONAR
        kid = header.get("kid")
        if header.get("alg") not in self._settings.auth_algorithms or not kid:
            raise DecodeError("the token's header is not usable")
        claims: dict[str, Any] = jwt.decode(
            token,
            await self._get_signing_key(token, kid),
            algorithms=self._settings.auth_algorithms,
            issuer=self._settings.auth_issuer,
            audience=audience,
            leeway=self._settings.auth_leeway_seconds,
            options=cast(Any, {"require": ["iss", "aud", "exp", "sub"]}),
        )
        return claims

    async def _get_signing_key(self, token: str, kid: str) -> Any:
        if self._client is None:
            raise RuntimeError("JWT client is not configured")
        # A key in the unexpired JWKS cache needs neither the lock nor a worker thread, so
        # verifications do not queue behind each other or behind a refresh.
        if (cached := self._cached_signing_key(kid)) is not None:
            self._last_unavailable_at = None
            return cached
        now = time.monotonic()
        async with self._refresh_lock:
            # The caller ahead in the queue may have refreshed the cache.
            if (cached := self._cached_signing_key(kid)) is not None:
                self._last_unavailable_at = None
                return cached
            failed = self._last_fetch_failure_at
            if failed is not None and self._clock() - failed < _FETCH_FAILURE_COOLDOWN_SECONDS:
                if self._cached_any_key():
                    raise _FetchFailedWithCachedKeys("signing-key fetch is cooling down")
                raise PyJWKClientConnectionError("signing-key fetch is cooling down")
            try:
                return await self._fetch_signing_key(token, kid, now)
            except PyJWKClientConnectionError:
                self._last_fetch_failure_at = self._clock()
                raise

    async def _fetch_signing_key(self, token: str, kid: str, now: float) -> Any:
        """The locked path: the JWKS cache through PyJWKClient, then a refetch for `kid`."""
        assert self._client is not None  # nosec B101 - checked by the caller
        # Preserve valid tokens from the local JWKS cache during the
        # unknown-kid cooldown. PyJWKClient's public method uses its cache.
        get_signing_keys = getattr(self._client, "get_signing_keys", None)
        cached_keys: list[Any] = []
        if get_signing_keys is not None:
            cached_keys = await anyio.to_thread.run_sync(get_signing_keys)
            for cached_key in cached_keys:
                if cached_key.key_id == kid:
                    self._last_unavailable_at = None
                    return cached_key

        previous_failure = self._last_unknown_kid_failure
        if previous_failure is not None and now - previous_failure < 1.0:
            raise PyJWKClientError("signing-key refresh rate limited")
        try:
            key = await anyio.to_thread.run_sync(self._client.get_signing_key_from_jwt, token)
        except PyJWKClientConnectionError as exc:
            if cached_keys:
                raise _FetchFailedWithCachedKeys(str(exc)) from exc
            raise
        except PyJWKClientError:
            self._last_unknown_kid_failure = time.monotonic()
            raise
        self._last_unavailable_at = None
        self._last_fetch_failure_at = None
        return key

    def _cached_any_key(self) -> bool:
        cache = getattr(self._client, "jwk_set_cache", None)
        jwk_set = cache.get() if cache is not None else None
        return jwk_set is not None and bool(jwk_set.keys)

    def _cached_signing_key(self, kid: str) -> Any | None:
        """The signing key `kid` from PyJWKClient's cache while it is unexpired, else None.

        The same keys `get_signing_keys` returns (use `sig` or unset, with a `kid`), read
        without a fetch: an expired or empty cache falls through to the locked path.
        """
        cache = getattr(self._client, "jwk_set_cache", None)
        jwk_set = cache.get() if cache is not None else None
        if jwk_set is None:
            return None
        for key in jwk_set.keys:
            if key.key_id and key.key_id == kid and key.public_key_use in ("sig", None):
                return key
        return None

    def _extract_bearer_token(self, authorization: str | None) -> str:
        if authorization is None:
            audit(
                "auth_failed",
                outcome="denied",
                issuer_id=self._settings.auth_issuer_id,
                reason="missing_token",
            )
            raise AuthenticationError()
        scheme, separator, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not separator or not token or " " in token:
            audit(
                "auth_failed",
                outcome="denied",
                issuer_id=self._settings.auth_issuer_id,
                reason="invalid_scheme",
            )
            raise AuthenticationError()
        return token

    def _principal_from_claims(self, claims: dict[str, Any]) -> Principal:
        issuer = claims["iss"]
        subject = claims["sub"]
        expires_at = claims["exp"]
        if not isinstance(issuer, str) or not issuer or not isinstance(subject, str) or not subject:
            raise self._reject("invalid_claims")
        if not isinstance(expires_at, (int, float)):
            raise self._reject("invalid_claims")
        raw_scope = claims.get(
            self._settings.auth_scope_claim,
            claims.get("scp" if self._settings.auth_scope_claim != "scp" else "scope", ""),
        )
        if isinstance(raw_scope, str):
            scopes = frozenset(value for value in raw_scope.split() if value)
        elif isinstance(raw_scope, list) and all(isinstance(value, str) for value in raw_scope):
            scopes = frozenset(raw_scope)
        else:
            scopes = frozenset()
        role_claim = self._settings.auth_roles_claim
        raw_roles = claims.get(role_claim, []) if role_claim else []
        if isinstance(raw_roles, str):
            raw_roles = [raw_roles]
        roles = (
            [role for role in raw_roles if isinstance(role, str) and role]
            if isinstance(raw_roles, list)
            else []
        )
        scopes = scopes | frozenset(
            permission
            for role in roles
            for permission in self._settings.auth_role_permissions.get(role, [])
        )
        token_id = claims.get("jti")
        if token_id is not None and not isinstance(token_id, str):
            token_id = None
        id_claim = self._settings.auth_employee_id_claim
        employee_id = claims.get(id_claim) if id_claim else None
        return Principal(
            issuer=issuer,
            subject=subject,
            scopes=scopes,
            token_id=token_id,
            employee_id=employee_id if is_employee_id(employee_id) else None,
            expires_at=datetime.fromtimestamp(expires_at, tz=UTC),
            # Only roles bases may be shared with count, so a grant on any other role (one
            # written before the role left the list) gives nobody access.
            roles=self._kept_roles(frozenset(roles))
            & frozenset(self._settings.knowledge_sharing_roles),
        )

    def _kept_roles(self, roles: frozenset[str]) -> frozenset[str]:
        """The roles kept for sharing; an oversized claim keeps none (fails closed)."""
        if len(roles) > _MAX_ROLES:
            reason = "too_many_roles"
        elif any(len(role) > _MAX_ROLE_CHARS for role in roles):
            reason = "role_too_long"
        else:
            return roles
        audit(
            "auth_roles_dropped",
            outcome="denied",
            issuer_id=self._settings.auth_issuer_id,
            reason=reason,
            count=len(roles),
        )
        return frozenset()

    def _reject(self, reason: str) -> AuthenticationError:
        audit(
            "auth_failed",
            outcome="denied",
            issuer_id=self._settings.auth_issuer_id,
            reason=reason,
        )
        return AuthenticationError()


def get_shared_token_verifier(settings: Settings) -> TokenVerifier:
    """Return the process-wide verifier shared by both deployment entrypoints."""
    global _shared_token_verifier
    if _shared_token_verifier is None:
        _shared_token_verifier = TokenVerifier(settings)
    return _shared_token_verifier


def authentication_http_error(
    error: AuthenticationError | AuthenticationUnavailableError,
) -> HTTPException:
    """Map internal authentication failures to stable RFC 6750 API responses."""
    if isinstance(error, AuthenticationUnavailableError):
        return HTTPException(status_code=503, detail="authentication_unavailable")
    return HTTPException(
        status_code=401,
        detail="authentication_error",
        headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
    )


async def require_principal(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> Principal | None:
    """FastAPI dependency used on every protected `/v1/*` route."""
    security = _request_security(request)
    settings = security.settings
    if settings.auth_mode == "none":
        return None
    ip_key: str | None = None
    if security.is_rate_limited(request):
        key = settings.identity_hash_key
        ip_key = ip_rate_key(security.client_ip(request), key.get_secret_value() if key else None)
    try:
        principal = await security.verifier.verify(authorization)
    except (AuthenticationError, AuthenticationUnavailableError) as exc:
        if ip_key is not None and isinstance(exc, AuthenticationError):
            try:
                decision = await security.check_ip(ip_key)
            except PersistenceError as failure:
                raise persistence_unavailable(failure) from failure
            if not decision.allowed:
                retry_after = max(1, int(decision.retry_after_seconds + 0.999))
                logger.warning(
                    "user_limit_exceeded",
                    limit_type="authentication_attempts",
                    owner_key_prefix=security.log_prefix(ip_key),
                    retry_after=retry_after,
                )
                audit(
                    "limit_exceeded",
                    outcome="denied",
                    issuer_id=settings.auth_issuer_id,
                    action="authentication",
                    resource_type="api",
                    reason="authentication_attempts",
                )
                raise HTTPException(
                    status_code=429,
                    detail="rate_limited",
                    headers={"Retry-After": str(retry_after)},
                ) from exc
        raise authentication_http_error(exc) from exc
    if settings.auth_audit_success_enabled:
        identity_key = settings.identity_hash_key
        actor = (
            principal_owner_key(principal, identity_key.get_secret_value())[:12]
            if principal is not None and identity_key is not None
            else None
        )
        audit(
            "auth_succeeded",
            outcome="allowed",
            actor=actor,
            issuer_id=settings.auth_issuer_id,
        )
    return principal


async def _enter_workspace(
    request: Request, security: RequestSecurity, principal: Principal | None
) -> Principal | None:
    """The principal in the company `X-Workspace-Id` names, or unchanged without the header.

    The header only selects: membership is read from the database each time. Every ID the caller
    may not use gets the same 404, also while the feature is off, so a client that still names a
    company never has its data saved as personal.
    """
    named = request.headers.getlist(WORKSPACE_HEADER)
    if not named:
        return principal
    settings = security.settings
    identity_key = settings.identity_hash_key
    owner_key = None
    workspace_id = _workspace_id(named)
    if principal is not None and identity_key is not None:
        owner_key = principal_owner_key(principal, identity_key.get_secret_value())
        if security.workspaces is not None and workspace_id is not None:
            try:
                membership = await security.workspaces.membership(workspace_id, owner_key)
            except PersistenceError as failure:
                raise persistence_unavailable(failure, "workspace_check_unavailable") from failure
            if membership is not None and hmac.compare_digest(
                membership.member_key,
                member_key(principal, workspace_id, identity_key.get_secret_value()),
            ):
                bind_workspace(workspace_id)
                return replace(principal, workspace=membership)
    audit(
        "authorization_denied",
        outcome="denied",
        actor=owner_key[:12] if owner_key else None,
        issuer_id=settings.auth_issuer_id,
        action="workspaces:enter",
        resource_type="workspace",
        # Parsed, so the log never holds what the caller typed.
        resource_id=str(workspace_id) if workspace_id else None,
        reason="workspace_not_found",
    )
    raise HTTPException(status_code=404, detail="workspace_not_found")


def _workspace_id(named: list[str]) -> UUID | None:
    """The one canonical UUID the header holds; None for anything else."""
    try:
        workspace_id = UUID(named[0])
    except ValueError:
        return None
    return workspace_id if named == [str(workspace_id)] else None


def require_permission(permission: str) -> Any:
    """Create the single route dependency that authenticates and authorizes a `/v1` route."""

    async def dependency(
        request: Request,
        principal: Principal | None = Depends(require_principal),  # noqa: B008
    ) -> Principal | None:
        security = _request_security(request)
        settings = security.settings
        permissions: frozenset[str]
        if settings.auth_mode == "none":
            permissions = DEV_PERMISSIONS
        elif principal is not None:
            permissions = principal.scopes
        else:
            permissions = frozenset()
        if principal is not None and security.is_rate_limited(request):
            identity_hash_key = settings.identity_hash_key
            if identity_hash_key is None:
                raise RuntimeError(
                    "APP_IDENTITY_HASH_KEY is required for authenticated rate limits"
                )
            owner_key = principal_owner_key(principal, identity_hash_key.get_secret_value())
            try:
                decision = await security.check_principal(f"principal:{owner_key}")
            except PersistenceError as failure:
                raise persistence_unavailable(failure) from failure
            if not decision.allowed:
                retry_after = max(1, int(decision.retry_after_seconds + 0.999))
                logger.warning(
                    "user_limit_exceeded",
                    limit_type="request_rate",
                    owner_key_prefix=owner_key[:12],
                    retry_after=retry_after,
                )
                audit(
                    "limit_exceeded",
                    outcome="denied",
                    actor=owner_key[:12],
                    issuer_id=settings.auth_issuer_id,
                    action=permission,
                    resource_type="api",
                    reason="request_rate",
                )
                raise HTTPException(
                    status_code=429,
                    detail="rate_limited",
                    headers={"Retry-After": str(retry_after)},
                )
        principal = await _enter_workspace(request, security, principal)
        try:
            check_permission(permission, permissions)
        except AuthorizationError as exc:
            thread_id = request.path_params.get("thread_id")
            identity_key = settings.identity_hash_key
            actor = (
                principal_data_key(principal, identity_key.get_secret_value())[:12]
                if principal is not None and identity_key is not None
                else None
            )
            audit(
                "authorization_denied",
                outcome="denied",
                actor=actor,
                issuer_id=settings.auth_issuer_id,
                action=permission,
                resource_type="thread" if thread_id else "agent",
                resource_id=str(thread_id) if thread_id else None,
                reason="insufficient_scope",
            )
            raise HTTPException(
                status_code=403,
                detail="authorization_error",
                headers={
                    "WWW-Authenticate": f'Bearer error="insufficient_scope", scope="{permission}"'
                },
            ) from exc
        return principal

    dependency.required_permission = permission  # type: ignore[attr-defined]
    return dependency
