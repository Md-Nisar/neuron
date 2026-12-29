# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The API contracts for a company's members (ADR 0023; WS-03.02)."""

from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from neuron_agent.schemas.knowledge import ExportedKnowledgeBase
from neuron_agent.security.workspaces import WorkspaceRole


class Workspace(BaseModel):
    """A company the caller is in, and their role there."""

    workspace_id: uuid.UUID
    name: str
    role: WorkspaceRole


class WorkspacesResponse(BaseModel):
    workspaces: list[Workspace]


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


class UsageOfLimit(BaseModel):
    used: int
    limit: int


class WorkspaceUsage(BaseModel):
    """A company's totals: no names, titles or content, and nobody's own share."""

    tokens: UsageOfLimit
    token_window_seconds: int
    runs: UsageOfLimit
    documents: UsageOfLimit | None  # None: knowledge is off
    bytes: UsageOfLimit | None


class WorkspaceExport(BaseModel):
    """The company's people and shared knowledge, without file contents or anything private."""

    workspace_id: uuid.UUID
    exported_at: datetime
    members: list[WorkspaceMember]
    knowledge_bases: list[ExportedKnowledgeBase] | None  # None: knowledge is off
    # Shared only with roles the caller does not have; their owners can share them with everyone.
    knowledge_bases_not_included: int | None
    # Its own databases, with their settings and never a password; None: that is off (ADR 0024).
    data_sources: list[dict[str, Any]] | None = None


class WorkspaceDeletionRequest(BaseModel):
    """`name` is the company's name, typed by an owner to confirm."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=400)


class WorkspaceDeletion(BaseModel):
    """The company is closed already; its data is deleted after `deletes_after`."""

    deletes_after: datetime


InvitedRole = Literal["admin", "member"]


class WorkspaceInvitationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: InvitedRole = "member"


class WorkspaceInvitationCreated(BaseModel):
    """`token` is shown this once: whoever has it and can sign in may join."""

    invitation_id: uuid.UUID
    token: str = Field(repr=False)
    role: InvitedRole
    expires_at: datetime


class WorkspaceInvitation(BaseModel):
    invitation_id: uuid.UUID
    role: InvitedRole
    invited_by: str
    created_at: datetime
    expires_at: datetime


class WorkspaceInvitationsResponse(BaseModel):
    invitations: list[WorkspaceInvitation]


# Hangul fillers and the blank Braille pattern: letters and symbols that show nothing.
_BLANK = "\u115f\u1160\u3164\uffa0\u2800"


def clean_name(value: str) -> str:
    """A person's or company's name as it is stored; a `ValueError` says what is wrong with it."""
    # As for a chat's title: nothing hidden that could make one name look like another.
    if any(unicodedata.category(c)[0] == "C" or c in _BLANK for c in value):
        raise ValueError("the name has a control or invisible character")
    name = " ".join(value.split())
    if len(name) > 100 or not any(c.isalnum() for c in name):
        raise ValueError("the name must be 1 to 100 characters, with a letter or number")
    return name


class WorkspaceJoin(BaseModel):
    """`display_name` is what colleagues see; nothing is taken from the login."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=100, repr=False)
    display_name: str = Field(max_length=400)

    @field_validator("display_name")
    @classmethod
    def _clean(cls, value: str) -> str:
        return clean_name(value)


class WorkspaceJoined(BaseModel):
    workspace_id: uuid.UUID
    name: str
    role: InvitedRole
