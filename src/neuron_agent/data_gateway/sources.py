# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The source registry (ADR 0016 decisions 3, 5 and 8; DG-01.05, DG-01.07).

A JSON file names each source and maps `data:role.<source_id>.<name>` scopes to the database role
a query runs as (ADR 0016, amendment on source-qualified role scopes). A caller needs
`data:source.<id>`, and exactly one mapped role; there is no default role. For a connected source
it also names the database, each data role's own login (decision 5), the tables and their column
tags the validator enforces, and the egress policy (decision 8). Passwords never appear here: they
come from the gateway's own environment or secret files.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from enum import StrEnum
from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from neuron_agent.data_gateway.validator import Catalog, Column, PiiPolicy, Tag, readable

_NAME = r"^[a-z][a-z0-9_]{0,62}$"
_TABLE = r"^[a-z][a-z0-9_]{0,62}\.[a-z][a-z0-9_]{0,62}$"


# A workspace's login stands under this name everywhere: the login's own name is the customer's.
WORKSPACE_ROLE = "workspace"


class Egress(StrEnum):
    """What an engine may send the model (decision 8)."""

    SCHEMA_ONLY = "schema_only"
    SAMPLE_VALUES = "sample_values"


class ColumnConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: str = Field(min_length=1, max_length=64)
    tag: Tag | None = None
    # Its values are listed to the model that writes the SQL (DG-05.25): a workspace's column only.
    listed: bool = False


class DatabaseConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=5432, ge=1, le=65_535)
    dbname: str = Field(min_length=1, max_length=63)
    sslmode: Literal["disable", "require", "verify-ca", "verify-full"] = "verify-full"
    # The CA (a PEM file) that signed this database's certificate, relative to the sources file.
    # Unset: libpq's own default, one for the whole process.
    ca_file: Path | None = None


class ValueScope(BaseModel):
    """How the value check tells a value outside the caller's scope (D28, DG-01.09): the
    columns that partition the source by access, and a table whose visible rows show which
    values of them the caller may see."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    columns: list[str] = Field(min_length=1, max_length=4)
    visible_in: str


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source_id: str = Field(pattern=_NAME)
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(max_length=500)
    # `<name>` of `data:role.<source_id>.<name>` -> database role.
    roles: dict[str, str] = Field(default_factory=dict)
    # Unset: the source is listed but nothing runs on it.
    database: DatabaseConfig | None = None
    # Database role -> its own login, a member of that role only (decision 5).
    logins: dict[str, str] = Field(default_factory=dict)
    tables: dict[str, dict[str, ColumnConfig]] = Field(default_factory=dict)
    # Data role -> the tables whose every row it sees, as the data owner states it. A policy can
    # read any mapping table, so the gateway cannot tell; an answer from a table not named here
    # is marked as covering only the caller's rows.
    full_view: dict[str, list[str]] = Field(default_factory=dict)
    # `schema.table.column` holding the id that Neuron's token claim gives for each person, so
    # "my" can be answered. Unset: the engine is not told who is asking.
    asker_column: str | None = None
    pii: PiiPolicy = PiiPolicy.DENY
    egress: Egress = Egress.SCHEMA_ONLY
    statement_timeout_ms: int = Field(default=10_000, ge=100, le=60_000)
    # The source's Apache Ossie model (DG-01.08), relative to the sources file.
    semantic_model: Path | None = None
    value_scope: ValueScope | None = None
    # The source's verified queries (DG-01.10), relative to the sources file.
    verified_queries: Path | None = None
    # Auto Ontology's name for this source's database, for engine `t4` (DG-03.02). Only a source
    # whose policy lets sample values reach the model may name one (control C3).
    auto_ontology_target_db: str | None = Field(default=None, pattern=_NAME)

    # A workspace's source (ADR 0024 decision 5): one read-only login, whose rows everyone in the
    # workspace sees, so its tables need no row-level security. Never set in a sources file.
    shared_login: bool = False

    @model_validator(mode="after")
    def _connected_sources_are_complete(self) -> SourceConfig:
        # Role names too: a scope is `data:role.<source_id>.<name>`, so a dot in one is ambiguous.
        names = [*self.roles, *self.roles.values(), *self.logins]
        if not self.shared_login:  # a workspace's are whatever the customer's server calls them
            names += self.logins.values()
            names += [] if self.database is None else [self.database.dbname]
        if any(not _is_name(n) for n in names) or any(not is_table(t) for t in self.tables):
            raise ValueError(
                "role, login, database and table names must be plain lower-case identifiers"
            )
        if self.shared_login and (self.roles or list(self.logins) != [WORKSPACE_ROLE]):
            raise ValueError("a shared login is the source's only data role")
        listed = [c for columns in self.tables.values() for c in columns.values() if c.listed]
        if any(not self.shared_login or c.tag is not Tag.CATEGORY for c in listed):
            raise ValueError("only a workspace's shown text column may have its values listed")
        if self.shared_login and self.value_scope is not None:
            raise ValueError(
                "value_scope needs row-level security, which a shared login has none of"
            )
        # Secret files are named `<source_id>__<login>`: `__` inside either could collide.
        if not self.shared_login and (
            "__" in self.source_id or any("__" in login for login in self.logins.values())
        ):
            raise ValueError("source ids and logins must not contain '__'")
        if self.database is not None:
            missing = set(self.roles.values()) - set(self.logins)
            if missing or not self.logins or not self.tables:
                raise ValueError("a connected source needs a login per data role and its tables")
        if self.auto_ontology_target_db is not None and self.egress is not Egress.SAMPLE_VALUES:
            raise ValueError('only a source with "egress": "sample_values" may use Auto Ontology')
        if not set(self.full_view) <= set(self.logins) or any(
            not set(tables) <= set(self.tables) for tables in self.full_view.values()
        ):
            raise ValueError("full_view must name data roles and tables of the source")
        table, _, name = (self.asker_column or "").rpartition(".")
        column = self.catalog().tables.get(table, {}).get(name)
        if self.asker_column is not None and (
            column is None or column.tag is Tag.PII or not readable(column)
        ):
            raise ValueError("asker_column must name a column of the source that may be read")
        scope = self.value_scope
        if scope is not None and not set(scope.columns) <= set(
            self.tables.get(scope.visible_in, {})
        ):
            raise ValueError("value_scope must name columns of a table of the source")
        return self

    def row_limited(self, role: str, tables: Iterable[str]) -> bool:
        """Whether `role` may be missing rows of one of `tables`. Not in a workspace's source, where
        everyone sees the same rows (ADR 0024 decision 5)."""
        return not self.shared_login and not set(tables) <= set(self.full_view.get(role, ()))

    def catalog(self) -> Catalog:
        """The source's catalog, one per (immutable) source config, so its sqlglot schema is
        built once (DG-06)."""
        return self._catalog

    @cached_property
    def _catalog(self) -> Catalog:
        return Catalog(
            tables={
                table: {name: Column(c.type, c.tag) for name, c in columns.items()}
                for table, columns in self.tables.items()
            },
            pii=self.pii,
        )


class SourcesFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sources: list[SourceConfig] = Field(default_factory=list)


def load_sources(path: Path | None) -> dict[str, SourceConfig]:
    if path is None:
        return {}
    parsed = SourcesFile.model_validate(json.loads(path.read_text(encoding="utf-8")))
    if any(source.source_id.startswith("ws_") for source in parsed.sources):
        raise ValueError("source ids that start with ws_ belong to workspaces")
    if any(source.shared_login for source in parsed.sources):
        raise ValueError("a source of the sources file cannot set shared_login")
    sources = {source.source_id: _relative_to(path.parent, source) for source in parsed.sources}
    if len(sources) != len(parsed.sources):
        raise ValueError("source ids must be unique")
    return sources


def _is_name(value: str) -> bool:
    return re.fullmatch(_NAME, value) is not None


def is_column(value: str) -> bool:
    """A name safe in the SQL model's prompt (ADR 0024 threat: names from a customer's server)."""
    return re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", value) is not None


def is_table(value: str) -> bool:
    return re.fullmatch(_TABLE, value) is not None


def can_use(scopes: frozenset[str], source: SourceConfig) -> bool:
    return f"data:source.{source.source_id}" in scopes


def mapped_role(scopes: frozenset[str], source: SourceConfig) -> str | None:
    """The one database role the caller's scopes map to on `source`, or None.

    Only `data:role.<source_id>.<name>` scopes for this source count: a role granted on another
    source, or an unqualified `data:role.<name>`, grants nothing here (ADR 0016 amendment, #708).
    """
    prefix = f"data:role.{source.source_id}."
    names = {scope.removeprefix(prefix) for scope in scopes if scope.startswith(prefix)}
    roles = {source.roles[name] for name in names if name in source.roles}
    return roles.pop() if len(roles) == 1 else None


def _relative_to(folder: Path, source: SourceConfig) -> SourceConfig:
    """The source with its model, verified-query and CA paths resolved from the sources file."""
    paths: dict[str, object] = {
        name: folder / value
        for name in ("semantic_model", "verified_queries")
        if (value := getattr(source, name)) is not None and not value.is_absolute()
    }
    database = source.database
    if database is not None and database.ca_file is not None:
        paths["database"] = database.model_copy(update={"ca_file": folder / database.ca_file})
    return source.model_copy(update=paths)


def load_undrafted(path: Path, source_id: str) -> SourceConfig:
    """One source's connection from a sources file whose `tables` are not written yet, for
    `draft-source` only: the gateway itself never serves a connected source without tables."""
    keys = ("source_id", "title", "description", "roles", "database", "logins")
    for entry in json.loads(path.read_text(encoding="utf-8"))["sources"]:
        if entry["source_id"] == source_id:
            source = SourceConfig.model_validate(
                {key: entry[key] for key in keys if key in entry} | {"tables": {"draft.draft": {}}}
            )
            return _relative_to(path.parent, source)
    raise ValueError("no such source")
