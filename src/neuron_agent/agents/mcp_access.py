# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Wiring for MCP servers that act as the signed-in user (ADR 0022): who the caller is, which
token they get at a server, and the audit record when they get none."""

from __future__ import annotations

from pydantic import SecretStr

from neuron_agent.config.settings import Settings
from neuron_agent.observability.audit import audit
from neuron_agent.security.auth import TokenVerifier
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.security.token_exchange import Target, TokenExchange, TokenExchangeError
from neuron_agent.tools.mcp.client import McpAccessError
from neuron_agent.tools.mcp.config import McpServerConfig


class ExchangedTokens:
    """The `UserTokens` of `tools/mcp/client.py`, from the identity provider."""

    def __init__(self, exchange: TokenExchange) -> None:
        self._exchange = exchange

    async def for_user(self, server: McpServerConfig, context: object, action: str) -> SecretStr:
        if not isinstance(context, AuthorizationContext):
            raise McpAccessError("no authorization context")
        try:
            return await self._exchange.for_user(context.principal, _target(server))
        except TokenExchangeError as exc:
            audit(
                "mcp_user_access_denied",
                outcome="error" if exc.reason == "token_exchange_unavailable" else "denied",
                actor=context.actor,
                issuer_id=context.issuer_id,
                action=action,
                resource_type="mcp_server",
                resource_id=server.name,
                reason=exc.reason,
            )
            raise McpAccessError("no token for the user") from None

    async def for_service(self, server: McpServerConfig) -> SecretStr:
        return await self._exchange.for_service(_target(server))


def _target(server: McpServerConfig) -> Target:
    return Target(server.audience or "", server.scope)


def user_tokens(settings: Settings) -> ExchangedTokens | None:
    """None unless `APP_MCP_TOKEN_EXCHANGE_URL` and its client are set."""
    url, client_id, secret = (
        settings.mcp_token_exchange_url,
        settings.mcp_token_exchange_client_id,
        settings.mcp_token_exchange_client_secret,
    )
    if url is None or client_id is None or secret is None:
        return None
    # Half the tool's time: a stalled identity provider is then refused and audited here,
    # before the tool's own timeout would end the whole run.
    timeout = settings.tool_timeout_seconds / 2
    return ExchangedTokens(
        TokenExchange(
            url,
            client_id=client_id,
            secret=secret,
            verifier=TokenVerifier(settings),
            timeout=timeout,
        )
    )
