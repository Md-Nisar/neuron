# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Flint's chart validator, reached over MCP (ADR 0019, decisions 3 and 4).

The model writes Flint's chart input; this client asks Flint whether it draws, with the rows of
a cited result as its data. It is not a model-facing MCP tool: it uses the MCP client's
transport and session rules (ADR 0009 decision 5: a fresh session per call, no client
callbacks, a pinned definition, text-only and capped replies) on one fixed tool,
`validate_chart`.

`APP_FLINT_ENDPOINT` picks the server: `self`, Neuron's sidecar at `APP_FLINT_URL` on its own
network; `hosted`, Microsoft's endpoint, which receives the rows (development and test only,
refused in staging and production by settings); `off`, no validator.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import structlog

from neuron_agent.tools.mcp.client import PinnedToolUnavailableError, call_pinned_tool

logger = structlog.get_logger(__name__)

FLINT_HOSTED_URL = "https://flint.data-formulator.ai/mcp"
TOOL = "validate_chart"
# `validate_chart` as flint-chart-mcp 1.2.2 defines it. Neuron's sidecar serves the Vega-Lite
# backend only and the hosted server every backend, so the two definitions differ. A server
# whose definition no longer matches is not used (tests/fixtures/flint holds both).
PINS: Mapping[str, str] = {
    "self": "sha256:078900176675f8f5b4cac6605faeb35ac1dbb41e639b399f04d29333abcef4f6",
    "hosted": "sha256:2d892932065ba09688bd8f9856b77f9c1890f330db4ed6132dc5c2bcf3c4af92",
}
_MAX_REPLY_BYTES = 65_536


class FlintUnavailableError(Exception):
    """Flint could not give a verdict: unreachable, changed, or an unusable reply."""


@dataclass(frozen=True)
class FlintVerdict:
    """Whether Flint would draw the chart, and its report: untrusted text, for the model."""

    valid: bool
    report: str


@dataclass(frozen=True)
class FlintClient:
    endpoint: Literal["self", "hosted"]
    url: str
    env: str
    timeout: float
    pin: str

    async def validate(
        self, chart: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]
    ) -> FlintVerdict:
        """Flint's verdict on `chart` drawn from `rows`, which replace any data in `chart`."""
        try:
            reply = await call_pinned_tool(
                self.url,
                name=TOOL,
                pin=self.pin,
                arguments={**chart, "data": {"values": list(rows)}, "backend": "vegalite"},
                env=self.env,
                timeout=self.timeout,
                max_reply_bytes=_MAX_REPLY_BYTES,
                # The sidecar is on Neuron's own network, at the URL the operator set.
                private_allowed=self.endpoint == "self",
            )
        except PinnedToolUnavailableError as exc:
            logger.warning("flint_unavailable", endpoint=self.endpoint, reason=str(exc))
            raise FlintUnavailableError(str(exc)) from exc
        return _verdict(reply.texts, is_error=reply.is_error)


def _verdict(texts: list[str], *, is_error: bool) -> FlintVerdict:
    # Flint answers an argument it cannot read with an error reply, and a readable chart with
    # its JSON result first and its "what to fix" report after. Either way the model can act.
    report = "\n".join(texts)
    if is_error or not texts:
        return FlintVerdict(valid=False, report=report)
    try:
        first = json.loads(texts[0])
    except json.JSONDecodeError:
        return FlintVerdict(valid=False, report=report)
    return FlintVerdict(valid=isinstance(first, dict) and first.get("valid") is True, report=report)


def flint_client(
    endpoint: Literal["self", "hosted", "off"], url: str | None, *, env: str, timeout: float
) -> FlintClient | None:
    """The validator `APP_FLINT_ENDPOINT` names, or `None` when it is `off`.

    Settings have already refused `hosted` outside development and test, and `self` without a
    sidecar URL.
    """
    if endpoint == "off":
        return None
    if endpoint == "hosted":
        # It sends each cited result's rows to Microsoft.
        logger.warning("flint_hosted_endpoint", url=FLINT_HOSTED_URL)
        url = FLINT_HOSTED_URL
    elif url is None:
        raise ValueError("APP_FLINT_ENDPOINT=self needs APP_FLINT_URL")
    return FlintClient(endpoint=endpoint, url=url, env=env, timeout=timeout, pin=PINS[endpoint])
