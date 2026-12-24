# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Privacy-safe security audit events on a separately routable logger."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Literal

import structlog

from neuron_agent.observability.logging import correlation_context

Outcome = Literal["allowed", "denied", "error"]

_logger = structlog.get_logger("neuron_agent.audit")

Recorder = Callable[[Mapping[str, object]], None]
_recorders: list[Recorder] = []


@contextmanager
def recording(recorder: Recorder) -> Iterator[None]:
    """Also hand every audit event to `recorder` (the audit log, ADR 0021), which must not
    block or raise. The newest recorder gets the events."""
    _recorders.append(recorder)
    try:
        yield
    finally:
        _recorders.remove(recorder)


def audit(
    event: str,
    *,
    outcome: Outcome,
    actor: str | None = None,
    issuer_id: str | None = None,
    action: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    request_id: str | None = None,
    run_id: str | None = None,
    reason: str | None = None,
    count: int | None = None,
    role: str | None = None,
    access: str | None = None,
) -> None:
    """Emit exactly the audit schema; callers must pass only allowlisted identifiers/codes."""
    context = correlation_context()
    fields: dict[str, object] = {
        "outcome": outcome,
        "actor": actor,
        "issuer_id": issuer_id,
        "action": action,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "request_id": request_id or context.get("request_id"),
        "run_id": run_id or context.get("run_id"),
        # The verified company (ADR 0023); None in the personal workspace.
        "workspace_id": context.get("workspace_id"),
        "reason": reason,
        "count": count,
        # A knowledge grant's role and access level (RAG-09.03): set by the base's admin, not
        # a user's token roles, which are never logged. Also a member's new role in a company.
        "role": role,
        "access": access,
        "timestamp": datetime.now(UTC).isoformat(),
    }
    _logger.info(event, audit=True, **fields)
    if _recorders:
        _recorders[-1]({"event": event, **fields})
