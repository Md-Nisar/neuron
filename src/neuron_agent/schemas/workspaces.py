# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The API contracts for a company's members (ADR 0023; WS-03.02)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from neuron_agent.security.workspaces import WorkspaceRole


class WorkspaceMember(BaseModel):
    """One person in the company. `member_id` is random: it is not a login or a data key."""

    member_id: uuid.UUID
    display_name: str
    role: WorkspaceRole
    joined_at: datetime
    you: bool


class WorkspaceMembersResponse(BaseModel):
    members: list[WorkspaceMember]


class WorkspaceMemberUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: WorkspaceRole
