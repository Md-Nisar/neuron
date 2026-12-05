# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Source configuration and role mapping (ADR 0016 decision 3; DG-01.05).

A JSON file names each source and maps `data:role.<name>` scopes to the database role a query
runs as. A caller needs `data:source.<id>`, and exactly one mapped role; there is no default
role. Connection details arrive with the executor (DG-01.07).
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

_NAME = r"^[a-z][a-z0-9_]{0,62}$"


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source_id: str = Field(pattern=_NAME)
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(max_length=500)
    # `data:role.<name>` -> database role.
    roles: dict[str, str] = Field(default_factory=dict)


class SourcesFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sources: list[SourceConfig] = Field(default_factory=list)


def load_sources(path: Path | None) -> dict[str, SourceConfig]:
    if path is None:
        return {}
    parsed = SourcesFile.model_validate(json.loads(path.read_text(encoding="utf-8")))
    sources = {source.source_id: source for source in parsed.sources}
    if len(sources) != len(parsed.sources):
        raise ValueError("source ids must be unique")
    return sources


def can_use(scopes: frozenset[str], source: SourceConfig) -> bool:
    return f"data:source.{source.source_id}" in scopes


def mapped_role(scopes: frozenset[str], source: SourceConfig) -> str | None:
    """The one database role the caller's scopes map to on `source`, or None."""
    names = {scope.removeprefix("data:role.") for scope in scopes if scope.startswith("data:role.")}
    roles = {source.roles[name] for name in names if name in source.roles}
    return roles.pop() if len(roles) == 1 else None
