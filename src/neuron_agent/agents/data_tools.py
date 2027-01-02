# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Wiring for the Data Gateway's tools (ADR 0016 decision 2; DG-01.12, #689).

The tools (`tools/data_gateway.py`) neither read settings nor open connections: they are given
here a way to mint an identity assertion for the run's verified principal and a way to post to
the gateway, the one private origin the API calls (`security/egress.py`).
"""

from __future__ import annotations

import uuid
from functools import partial
from typing import Any

from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import AuthorizationError
from neuron_agent.observability.logging import correlation_context
from neuron_agent.security import egress, identity_assertion
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.tools.charts import chart_specs
from neuron_agent.tools.data_gateway import (
    DEADLINE_HEADER,
    MAX_REPLY_BYTES,
    StillMember,
    data_specs,
)
from neuron_agent.tools.flint import flint_client
from neuron_agent.tools.registry import ToolSpec


def data_gateway_specs(
    settings: Settings, still_member: StillMember | None = None
) -> list[ToolSpec]:
    """The four data tools, or none when `APP_DATA_GATEWAY_URL` is unset; with them,
    `make_chart` unless `APP_FLINT_ENDPOINT` is `off` (ADR 0019)."""
    url, token, key = (
        settings.data_gateway_url,
        settings.data_gateway_service_token,
        settings.identity_assertion_key,
    )
    if url is None or token is None or key is None:
        return []
    issuer, timeout = (
        settings.identity_assertion_issuer or "",
        settings.data_gateway_timeout_seconds,
    )

    def mint(context: Any, *, own: bool = False) -> str:
        if not isinstance(context, AuthorizationContext):
            raise AuthorizationError("no authorization context")
        # The agent run's id, so the gateway can link one run's calls; `jti` names each call.
        run_id = str(correlation_context().get("run_id") or uuid.uuid4().hex)
        return identity_assertion.mint(
            context,
            private_pem=key.get_secret_value(),
            issuer=issuer,
            run_id=run_id,
            for_workspace=own,
        )

    client = egress.OriginClient(url, limit=MAX_REPLY_BYTES, timeout=timeout)

    async def post(path: str, body: dict[str, object], assertion: str) -> tuple[int, bytes]:
        headers = {
            "Authorization": f"Bearer {token.get_secret_value()}",
            "Neuron-Identity": assertion,
            # The gateway's model calls end before this tool stops waiting (DG-10).
            DEADLINE_HEADER: str(int(timeout * 1000)),
        }
        return await client.post(path, body, headers=headers)

    flint = flint_client(
        settings.flint_endpoint,
        settings.flint_url,
        env=settings.env,
        timeout=settings.flint_timeout_seconds,
    )
    if settings.workspace_data_sources_enabled:
        specs = data_specs(
            mint,
            post,
            still_member,
            partial(mint, own=True),
            count_rows=settings.data_gateway_count_rows,
        )
    else:
        specs = data_specs(mint, post, count_rows=settings.data_gateway_count_rows)
    return specs + (chart_specs(flint) if flint else [])
