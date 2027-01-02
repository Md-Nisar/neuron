# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Requests and replies for managing a workspace's own source (ADR 0024 decisions 4 and 8;
DG-05.08). Neuron's service layer may import this module and nothing else from `data_gateway/`.

Table and column names in a reply come from the customer's database: untrusted text. No reply
holds a password or a database's message.
"""

from __future__ import annotations

import unicodedata
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    field_validator,
    model_validator,
)

from neuron_agent.data_gateway.contract import (
    ReasonCode as ReasonCode,  # re-exported with Status for that layer
)
from neuron_agent.data_gateway.contract import Status as Status

MAX_TABLES = 100  # one source uses at most
MAX_COLUMNS = 300  # one table uses at most
MAX_ALL_COLUMNS = 2000  # one source uses at most, so that a list of sources stays small

MAX_DEFINITIONS = 50  # of one source: all of them go to the model with each question

_ONE_LINE = r"^[^\x00-\x1f\x7f]+$"
SourceId = Annotated[str, Field(pattern=r"^ws_[0-9a-f]{32}$")]
Version = Annotated[int, Field(strict=True, ge=1)]
TableName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}\.[a-z][a-z0-9_]{0,62}$")]
ColumnName = Annotated[str, Field(pattern=r"^[a-z_][a-z0-9_]{0,62}$")]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Problem(StrEnum):
    """Why an operation did nothing: the only explanation given."""

    WRONG_LOGIN = "wrong_login"  # the user, the password or the database name
    UNREACHABLE = "unreachable"  # a refused address too
    CERTIFICATE = "certificate_not_trusted"
    LOGIN_CAN_WRITE = "login_can_write"
    CHANGED = "changed_meanwhile"  # reload, then try again
    PASSWORD_NEEDED = "password_needed"  # noqa: S105 # nosec B105 - a code
    NO_TABLES = "no_tables"
    TOO_MANY_TESTS = "too_many_tests"
    TOO_MANY_SOURCES = "too_many_sources"


class Show(StrEnum):
    """What a member's question may do with a column."""

    LISTED = "listed"  # shown, and the model that writes the SQL is given all its values
    SHOWN = "shown"
    COUNTED = "counted"  # personal data: counted, never shown
    HIDDEN = "hidden"


# --- Requests ---------------------------------------------------------------------------


class Place(_Model):
    host: str = Field(max_length=253, pattern=_ONE_LINE)
    port: int = Field(default=5432, strict=True, ge=1, le=65_535)
    dbname: str = Field(max_length=63, pattern=_ONE_LINE)
    username: str = Field(max_length=63, pattern=_ONE_LINE)
    ca_pem: str | None = Field(default=None, min_length=1, max_length=65_536)


class _WithPassword(_Model):
    @field_validator("password", check_fields=False)
    @classmethod
    def _is_one_text(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and "\0" in value.get_secret_value():
            raise ValueError("a password must not hold a NUL")
        return value


Password = Annotated[SecretStr, Field(min_length=1, max_length=500)]


class ConnectSourceRequest(_WithPassword):
    title: str = Field(max_length=100, pattern=_ONE_LINE)
    place: Place
    password: Password


class DataSourceEdit(_WithPassword):
    """What is left out stays. A new place needs the password again."""

    version: Version
    title: str | None = Field(default=None, max_length=100, pattern=_ONE_LINE)
    place: Place | None = None
    password: Password | None = None


class EditSourceRequest(DataSourceEdit):
    source_id: SourceId


class SourceRequest(_Model):
    source_id: SourceId


class ChosenColumn(_Model):
    type: str = Field(max_length=64, pattern=_ONE_LINE)  # as listed: another type later hides it
    show: Show


class DataSourceTables(_Model):
    """Every table and column in use. One left out is hidden."""

    version: Version
    tables: dict[
        TableName, Annotated[dict[ColumnName, ChosenColumn], Field(max_length=MAX_COLUMNS)]
    ] = Field(max_length=MAX_TABLES)
    # Whoever saves this agrees that the AI provider gets all values of the `listed` columns.
    share_values: StrictBool = False

    @model_validator(mode="after")
    def _agreed(self) -> DataSourceTables:
        shows = {c.show for columns in self.tables.values() for c in columns.values()}
        if Show.LISTED in shows and not self.share_values:
            raise ValueError("a value list needs share_values")
        return self

    @model_validator(mode="after")
    def _not_too_many(self) -> DataSourceTables:
        if sum(map(len, self.tables.values())) > MAX_ALL_COLUMNS:
            raise ValueError("too many columns")
        return self


class SaveTablesRequest(DataSourceTables):
    source_id: SourceId


class Definition(_Model):
    """What a word means to the workspace. It goes to the AI provider with each question."""

    name: str = Field(max_length=60)
    text: str = Field(max_length=300)

    @field_validator("name", "text")
    @classmethod
    def _one_visible_line(cls, value: str) -> str:
        # Members must see all that the model reads. The two joiners are part of some scripts.
        if any(
            unicodedata.category(c) in {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}
            and c not in "\u200c\u200d"
            for c in value
        ):
            raise ValueError("it holds a line break or an invisible character")
        if not (value := value.strip()):
            raise ValueError("it is empty")
        return value


class DataSourceDefinitions(_Model):
    """Every definition of the source. One left out is deleted."""

    version: Version
    definitions: list[Definition] = Field(max_length=MAX_DEFINITIONS)

    @model_validator(mode="after")
    def _each_name_once(self) -> DataSourceDefinitions:
        if len({d.name.casefold() for d in self.definitions}) < len(self.definitions):
            raise ValueError("a name is defined twice")
        return self


class SaveDefinitionsRequest(DataSourceDefinitions):
    source_id: SourceId


class DataSourceState(_Model):
    version: Version
    on: StrictBool


class SwitchSourceRequest(DataSourceState):
    source_id: SourceId


class ListManagedRequest(_Model):
    pass


# --- Replies ----------------------------------------------------------------------------


class ManageReply(_Model):
    status: Status
    problem: Problem | None = None
    source_id: str | None = None
    version: int | None = None  # after the change


class SourceDetails(_Model):
    """What only those who manage the source see. The password is only said to be set."""

    version: int
    place: Place
    password_set: Literal[True] = True
    tables: dict[str, dict[str, ChosenColumn]]


class ManagedSource(_Model):
    source_id: str
    title: str
    state: Literal["draft", "on", "off"]
    details: SourceDetails | None = None
    # For every member, who may want to know what a figure means.
    definitions: list[Definition] = Field(default_factory=list)


class ManagedSources(_Model):
    status: Status
    sources: list[ManagedSource] = Field(default_factory=list)
    definitions_on: bool = False  # whether the operator lets questions use definitions


class Unusable(_Model):
    name: str
    why: Literal["name", "not_readable"]


class ListedColumn(_Model):
    type: str
    # Text and other types that can hold anything: hidden until someone chooses otherwise.
    text: bool


class SourceTables(_Model):
    status: Status
    problem: Problem | None = None
    tables: dict[str, dict[str, ListedColumn]] = Field(default_factory=dict)
    unusable: list[Unusable] = Field(default_factory=list)
    truncated: bool = False  # the database has more than is listed
    value_lists: bool = False  # whether the operator lets a column's values be shared
