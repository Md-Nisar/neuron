# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The API contracts for a company's members (ADR 0023; WS-03.02)."""

from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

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


InvitedRole = Literal["admin", "member"]
# Hangul fillers and the blank Braille pattern: letters and symbols that show nothing.
_BLANK = "\u115f\u1160\u3164\uffa0\u2800"


class WorkspaceJoin(BaseModel):
    """`display_name` is what colleagues see; nothing is taken from the login."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=100, repr=False)
    display_name: str = Field(max_length=400)

    @field_validator("display_name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        # As for a chat's title: nothing hidden that could make one person look like another.
        if any(unicodedata.category(c)[0] == "C" or c in _BLANK for c in value):
            raise ValueError("the name has a control or invisible character")
        name = " ".join(value.split())
        if len(name) > 100 or not any(c.isalnum() for c in name):
            raise ValueError("the name must be 1 to 100 characters, with a letter or number")
        return name


class WorkspaceJoined(BaseModel):
    workspace_id: uuid.UUID
    name: str
    role: InvitedRole
