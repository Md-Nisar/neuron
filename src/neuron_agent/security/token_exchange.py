# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""A user's access to one MCP server, from the identity provider (ADR 0022).

The caller's own token is exchanged (RFC 8693) for one that names a single server as its only
audience. Neuron's token never reaches a server, a server's token is useless at Neuron or at
another server, and nothing is stored: each call asks for its own. No token is ever logged.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx2
import jwt
from pydantic import SecretStr

from neuron_agent.security.auth import Principal, TokenVerifier
from neuron_agent.security.egress import OriginClient, ResponseTooLargeError

_GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"
_ACCESS_TOKEN = "urn:ietf:params:oauth:token-type:access_token"  # noqa: S105  # nosec B105
_MAX_REPLY_BYTES = 65_536


class TokenExchangeError(Exception):
    """No usable token; `reason` is a fixed code, safe to log."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Target:
    """The one server a token is for, as the identity provider knows it."""

    audience: str
    scope: str | None = None


class TokenExchange:
    """Asks the identity provider's token endpoint, as Neuron's own confidential client."""

    def __init__(
        self,
        url: str,
        *,
        client_id: str,
        secret: SecretStr,
        verifier: TokenVerifier,
        timeout: float,
    ) -> None:
        parts = urlsplit(url)
        self._verifier = verifier
        self._timeout = timeout
        self._path = parts.path
        self._auth = httpx2.BasicAuth(client_id, secret.get_secret_value())
        self._client = OriginClient(
            f"{parts.scheme}://{parts.netloc}", limit=_MAX_REPLY_BYTES, timeout=timeout
        )

    async def for_user(self, principal: Principal | None, target: Target) -> SecretStr:
        """A token for the verified caller at `target`, and nowhere else."""
        if principal is None or principal.credential is None:
            raise TokenExchangeError("no_user_token")
        own = principal.credential.get_secret_value()
        form = {
            "grant_type": _GRANT,
            "subject_token": own,
            "subject_token_type": _ACCESS_TOKEN,
            "requested_token_type": _ACCESS_TOKEN,
            "audience": target.audience,
        }
        token, subject = await self._request(form, target)
        if token == own or subject != principal.subject:
            raise TokenExchangeError("token_not_restricted")
        return SecretStr(token)

    async def for_service(self, target: Target) -> SecretStr:
        """A token for Neuron itself at `target`, used only to read the tool list."""
        token, _ = await self._request({"grant_type": "client_credentials"}, target)
        return SecretStr(token)

    async def _request(self, form: dict[str, str], target: Target) -> tuple[str, object]:
        try:
            # The signing keys may have to be fetched too: one limit for both.
            async with asyncio.timeout(self._timeout):
                return await self._exchanged(form, target)
        except TimeoutError:
            raise TokenExchangeError("token_exchange_unavailable") from None

    async def _exchanged(self, form: dict[str, str], target: Target) -> tuple[str, object]:
        if target.scope:
            form["scope"] = target.scope
        try:
            status, body = await self._client.post_form(self._path, form, auth=self._auth)
        except (httpx2.HTTPError, ResponseTooLargeError):
            raise TokenExchangeError("token_exchange_unavailable") from None
        if 400 <= status < 500 and status != 429:
            raise TokenExchangeError("token_exchange_refused")
        if status != 200:
            raise TokenExchangeError("token_exchange_unavailable")
        return await self._restricted(body, target.audience)

    async def _restricted(self, body: bytes, audience: str) -> tuple[str, object]:
        """The token and its subject, if `audience` is the only place the token works.

        This catches an identity provider that is set up to hand out a wider token, which a
        server could then use against Neuron or another server.
        """
        try:
            reply = json.loads(body)
            token = reply["access_token"]
            bearer = reply["token_type"].lower() == "bearer"
        except (ValueError, KeyError, TypeError, AttributeError):
            raise TokenExchangeError("token_unusable") from None
        if not bearer or not isinstance(token, str):
            raise TokenExchangeError("token_unusable")
        try:
            claims = await self._verifier.issued_claims(token, audience)
        except jwt.PyJWKClientConnectionError:
            raise TokenExchangeError("token_exchange_unavailable") from None
        except jwt.InvalidAudienceError:
            raise TokenExchangeError("token_not_restricted") from None
        except jwt.PyJWTError:
            raise TokenExchangeError("token_unusable") from None
        if claims["aud"] not in (audience, [audience]):
            raise TokenExchangeError("token_not_restricted")
        return token, claims["sub"]
