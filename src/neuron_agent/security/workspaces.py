# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The company a request works in (ADR 0023)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Literal, Protocol

WORKSPACE_HEADER = "X-Workspace-Id"

WorkspaceRole = Literal["owner", "admin", "member"]


@dataclass(frozen=True)
class WorkspaceMembership:
    """A verified member's place in one company, read from the database for this request."""

    workspace_id: uuid.UUID
    role: WorkspaceRole
    # What the member's private data in this company is filed under, instead of their owner key.
    member_key: str = field(repr=False)


class Workspaces(Protocol):
    async def membership(
        self, workspace_id: uuid.UUID, owner_key: str
    ) -> WorkspaceMembership | None: ...
