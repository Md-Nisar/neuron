# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""A workspace's own data source, managed through the Data Gateway (ADR 0024; DG-05.09).

The gateway tests, stores and checks everything again; this layer decides who may ask, sends the
request with the caller's signed assertion and turns the answer into Neuron's errors. The password
is passed on and never kept, logged or returned.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any, Protocol

import structlog
from pydantic import BaseModel, SecretStr

from neuron_agent.config.settings import Settings
from neuron_agent.data_gateway.source_contract import (
    ConnectSourceRequest,
    DataSourceDefinitions,
    DataSourceEdit,
    DataSourceState,
    DataSourceTables,
    EditSourceRequest,
    ListManagedRequest,
    ManagedSource,
    ManagedSources,
    ManageReply,
    Problem,
    ReasonCode,
    SaveDefinitionsRequest,
    SaveTablesRequest,
    SourceRequest,
    SourceTables,
    Status,
    SwitchSourceRequest,
)
from neuron_agent.errors.base import (
    AppError,
    AuthorizationError,
    DataSourceNotFoundError,
    DataSourceRefusedError,
    DataSourcesDisabledError,
    DataSourcesUnavailableError,
)
from neuron_agent.observability.audit import Outcome, audit
from neuron_agent.security import egress, identity_assertion
from neuron_agent.security.auth import Principal, principal_data_key, principal_owner_key
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.security.workspaces import WorkspaceMembership

__all__ = [  # the bodies and replies of the routes, which never import the gateway
    "ConnectSourceRequest",
    "DataSourceDefinitions",
    "DataSourceEdit",
    "DataSourceState",
    "DataSourceTables",
    "DataSources",
    "ManageReply",
    "SourceTables",
    "WorkspaceDataSources",
    "company_deleter",
]
log = structlog.get_logger(__name__)
CONNECT = "data:connect"
_MAX_REPLY_BYTES = 4_000_000  # the longest list of tables
_STATUS = {
    Problem.CHANGED: 409,
    Problem.TOO_MANY_SOURCES: 409,
    Problem.TOO_MANY_TESTS: 429,
}
# How long the gateway may go on storing a new source after we stopped waiting for its answer.
_LATE = timedelta(minutes=5)
_SOURCE_ID = re.compile(r"ws_[0-9a-f]{32}")


class WorkspaceDataSource(ManagedSource):
    # Whoever typed its password has left or manages it no more: only for who manages it.
    change_password: bool = False


class WorkspaceDataSources(BaseModel):
    status: Status
    can_manage: bool  # whether the caller may connect and change them
    sources: list[WorkspaceDataSource]
    definitions_on: bool = False  # whether the operator lets questions use definitions


class Passwords(Protocol):
    """Who typed a password in a company, never the password, and who may have a source of their
    own (`persistence/workspaces.py`)."""

    async def typing_password(self, place: WorkspaceMembership) -> uuid.UUID: ...
    async def typed_password(self, entry: uuid.UUID, source_id: str) -> None: ...
    async def passwords_to_change(self, place: WorkspaceMembership) -> frozenset[str]: ...
    async def connecting_own(self, owner_key: str, at_most: timedelta) -> uuid.UUID: ...
    async def connected_own(self, entry: uuid.UUID, source_id: str | None) -> None: ...
    async def deleted_own(self, owner_key: str, source_id: str) -> None: ...
    async def has_own(self, owner_key: str) -> datetime | None: ...
    async def deleted_all_own(self, owner_key: str, since: datetime) -> bool: ...


class _Head(BaseModel):
    """What every reply of the gateway starts with; anything else in it is ignored here."""

    status: Status
    reason_code: ReasonCode | None = None
    problem: Problem | None = None


def _of[T: BaseModel](model: type[T], source_id: str, body: BaseModel | None = None) -> T:
    """`body` for that source. An ID of another form is one that does not exist."""
    if _SOURCE_ID.fullmatch(source_id) is None:
        raise DataSourceNotFoundError("no such data source")
    return model.model_validate({"source_id": source_id, **(dict(body) if body else {})})


def _manages(principal: Principal | None) -> bool:
    if principal is None or CONNECT not in principal.scopes:
        return False
    return principal.workspace is None or principal.workspace.role in {"owner", "admin"}


def _exported(found: WorkspaceDataSources) -> list[dict[str, Any]]:
    return [source.model_dump(mode="json", exclude={"change_password"}) for source in found.sources]


def _json(body: BaseModel) -> dict[str, object]:
    """The request as sent: the one place that takes the password out of its wrapper."""
    sent = body.model_dump(mode="json", exclude_none=True)
    password = getattr(body, "password", None)
    if isinstance(password, SecretStr):
        sent["password"] = password.get_secret_value()
    return sent


class DataSources:
    def __init__(self, settings: Settings, passwords: Callable[[], Passwords]) -> None:
        self._settings = settings
        self._passwords = passwords
        self._client: egress.OriginClient | None = None
        if settings.workspace_data_sources_enabled and settings.data_gateway_url:
            self._client = egress.OriginClient(
                settings.data_gateway_url,
                limit=_MAX_REPLY_BYTES,
                timeout=settings.data_gateway_timeout_seconds,
            )

    async def listed(self, principal: Principal | None) -> WorkspaceDataSources:
        """Every source, with its settings for who manages them; title, state and definitions for
        a member."""
        found = await self._everything(principal)
        place = principal.workspace if principal is not None else None
        manages, stale = _manages(principal), frozenset[str]()
        settings = manages or place is None  # a person may always read those of their own
        if manages and place is not None and found.sources:
            stale = await self._passwords().passwords_to_change(place)
        return WorkspaceDataSources(
            status=found.status,
            can_manage=manages,
            definitions_on=found.definitions_on,
            sources=[
                WorkspaceDataSource(
                    source_id=source.source_id,
                    title=source.title,
                    state=source.state,
                    details=source.details if settings else None,
                    definitions=source.definitions,
                    change_password=source.source_id in stale,
                )
                for source in found.sources
            ],
        )

    async def export(self, principal: Principal | None) -> list[dict[str, Any]]:
        """Every source with its settings. No reply of the gateway holds a password."""
        self._may_manage(principal, "export_sources")
        return _exported(await self.listed(principal))

    async def connect(
        self, principal: Principal | None, request: ConnectSourceRequest
    ) -> ManageReply:
        return await self._change("connect_source", principal, request)

    async def edit(
        self, principal: Principal | None, source_id: str, edit: DataSourceEdit
    ) -> ManageReply:
        return await self._change("edit_source", principal, edit, EditSourceRequest, source_id)

    async def tables(self, principal: Principal | None, source_id: str) -> SourceTables:
        self._may_manage(principal, "list_source_tables")
        body = _of(SourceRequest, source_id)
        return await self._call("list_source_tables", principal, body, SourceTables)

    async def save_tables(
        self, principal: Principal | None, source_id: str, tables: DataSourceTables
    ) -> ManageReply:
        return await self._change(
            "save_source_tables", principal, tables, SaveTablesRequest, source_id
        )

    async def save_definitions(
        self, principal: Principal | None, source_id: str, definitions: DataSourceDefinitions
    ) -> ManageReply:
        return await self._change(
            "save_source_definitions", principal, definitions, SaveDefinitionsRequest, source_id
        )

    async def switch(
        self, principal: Principal | None, source_id: str, state: DataSourceState
    ) -> ManageReply:
        return await self._change("switch_source", principal, state, SwitchSourceRequest, source_id)

    async def delete(self, principal: Principal | None, source_id: str) -> ManageReply:
        # Not when it is not found: a draft too old to be shown is still stored for a while.
        reply = await self._change("delete_source", principal, None, SourceRequest, source_id)
        if principal is None or principal.workspace is not None:
            return reply
        try:
            await self._passwords().deleted_own(self._owner(principal), source_id)
        except AppError:  # it is gone, and an erase clears what is left here
            log.warning("data_source_deletion_not_recorded")
        return reply

    async def erase(self, principal: Principal | None) -> bool | None:
        """A person's own sources, with everything else of theirs: whether they are gone, or None
        when there was none. A company's sources are not the person's."""
        if principal is None or principal.workspace is not None:
            return None
        if self._settings.identity_hash_key is None:
            return None
        owner = self._owner(principal)
        try:
            since = await self._passwords().has_own(owner)
            if since is None:
                return None
            await self._call("delete_own_sources", principal, ListManagedRequest(), ManageReply)
            gone = await self._passwords().deleted_all_own(owner, since)
        except AppError:
            gone = False
        self._audit(
            principal,
            "erase_sources",
            None,
            "allowed" if gone else "error",
            None if gone else "erasure_failed",
        )
        return gone

    async def _everything(self, principal: Principal | None) -> ManagedSources:
        body = ListManagedRequest()
        return await self._call("list_managed_sources", principal, body, ManagedSources)

    async def personal_export(
        self, principal: Principal | None
    ) -> tuple[list[dict[str, Any]] | None, bool]:
        """The person's own sources with their settings, None while that is off; and whether some
        are missing because of that. Raises when the gateway cannot be asked, as an export that
        silently lacks them would mislead."""
        if principal is None or principal.workspace is not None:
            return None, False
        if self._settings.identity_hash_key is None:
            return None, False
        found = await self._passwords().has_own(self._owner(principal)) is not None
        if self._client is None:
            return None, found
        return _exported(await self.listed(principal)) if found else [], False

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    def _may_manage(self, principal: Principal | None, action: str) -> None:
        """An owner or admin of the company, or a person in their own workspace. The role was read
        for this request; the gateway checks the one in the assertion again."""
        self._on()
        if _manages(principal):
            return
        self._audit(principal, action, None, "denied", "not_allowed")
        raise AuthorizationError("managing a data source needs the owner or admin role")

    def _audit(
        self,
        principal: Principal | None,
        action: str,
        source_id: str | None,
        outcome: Outcome,
        reason: str | None,
    ) -> None:
        """Who, in which workspace (from the request's context), did what to which source."""
        key = self._settings.identity_hash_key
        audit(
            "data_source_managed",
            outcome=outcome,
            actor=principal_data_key(principal, key.get_secret_value())[:12]
            if principal is not None and key is not None
            else None,
            issuer_id=self._settings.auth_issuer_id,
            action=f"data:{action}",
            resource_type="data_source",
            resource_id=source_id,
            reason=reason,
        )

    async def _change(
        self,
        action: str,
        principal: Principal | None,
        body: BaseModel | None,
        request: type[BaseModel] = ConnectSourceRequest,
        source_id: str | None = None,
    ) -> ManageReply:
        """`body` for that source, or a new one; recorded however it ends, since the gateway may
        have done it even where its answer never came."""
        done = action
        if isinstance(body, DataSourceState):
            done = "turn_on_source" if body.on else "turn_off_source"
        elif isinstance(body, DataSourceTables) and body.share_values:
            done = "share_source_values"  # who agreed to it, and when
        self._may_manage(principal, done)
        outcome: Outcome = "error"
        reason: str | None = "cancelled"
        named: str | None = None  # only in the form the gateway gives: the rest is anyone's text
        entry: uuid.UUID | None = None  # of a password on its way
        own: uuid.UUID | None = None  # of a person's source on its way
        try:
            if source_id is not None:
                body = _of(request, source_id, body)
                named = source_id
            assert body is not None  # noqa: S101 # nosec B101 - `connect` has one
            place = principal.workspace if principal is not None else None
            if place is not None and getattr(body, "password", None) is not None:
                entry = await self._passwords().typing_password(place)
            if place is None and action == "connect_source":
                longest = timedelta(seconds=self._settings.data_gateway_timeout_seconds) + _LATE
                own = await self._passwords().connecting_own(self._owner(principal), longest)
            reply = await self._call(action, principal, body, ManageReply)
            if _SOURCE_ID.fullmatch(reply.source_id or "") is None:
                raise DataSourcesUnavailableError("the data service named no source")
            outcome, reason, named = "allowed", None, reply.source_id
            await self._typed(entry, named)
            await self._connected(own, named)
            return reply
        except AppError as exc:
            refused = DataSourceRefusedError | DataSourceNotFoundError | AuthorizationError
            outcome = "denied" if isinstance(exc, refused) else "error"
            reason = exc.context.code
            if isinstance(exc, DataSourcesUnavailableError):  # it may have been changed
                await self._typed(entry, named)
            else:
                await self._connected(own, None)
            raise
        finally:
            self._audit(principal, done, named, outcome, reason)

    async def _connected(self, own: uuid.UUID | None, source_id: str | None) -> None:
        if own is None:
            return
        try:
            await self._passwords().connected_own(own, source_id)
        except AppError:  # it then counts as one that may have been stored
            log.warning("data_source_connection_not_recorded")

    async def _typed(self, entry: uuid.UUID | None, source_id: str | None) -> None:
        if entry is None or source_id is None:
            return
        try:
            await self._passwords().typed_password(entry, source_id)
        except AppError:  # only the later reminder is lost
            log.warning("data_source_password_not_recorded")

    async def _call[T: BaseModel](
        self, action: str, principal: Principal | None, body: BaseModel, reply: type[T]
    ) -> T:
        client = self._on()
        headers = {
            "Authorization": f"Bearer {self._token()}",
            "Neuron-Identity": self._assertion(principal),
        }
        try:
            status, content = await client.post(f"/v1/{action}", _json(body), headers=headers)
            head = _Head.model_validate_json(content)
            done = status == 200 and head.status is Status.OK
            found = reply.model_validate_json(content) if done else None
        except Exception as exc:  # noqa: BLE001 - nothing of the request or the reply is told
            log.warning("data_sources_unavailable", action=action, error=type(exc).__name__)
            raise DataSourcesUnavailableError("the data service did not answer") from None
        if found is not None:
            return found
        if head.problem is not None:
            raise DataSourceRefusedError(head.problem, _STATUS.get(head.problem, 422))
        if head.reason_code is ReasonCode.SOURCE_FORBIDDEN:
            raise DataSourceNotFoundError("no such data source")
        if head.reason_code is ReasonCode.TOOL_FORBIDDEN:
            raise AuthorizationError("the data service refused this caller")
        log.warning("data_sources_unavailable", action=action, status=status)
        raise DataSourcesUnavailableError("the data service could not do this")

    def _on(self) -> egress.OriginClient:
        if self._client is None:
            raise DataSourcesDisabledError("workspace data sources are off")
        return self._client

    def _token(self) -> str:
        token = self._settings.data_gateway_service_token
        return token.get_secret_value() if token is not None else ""

    def _owner(self, principal: Principal | None) -> str:
        hash_key = self._settings.identity_hash_key
        if principal is None or hash_key is None:
            raise AuthorizationError("a data source needs a verified identity")
        return principal_owner_key(principal, hash_key.get_secret_value())

    def _assertion(self, principal: Principal | None) -> str:
        key = self._settings.identity_assertion_key
        if principal is None or key is None:
            raise AuthorizationError("a data source needs a verified identity")
        context = AuthorizationContext(
            principal.scopes, principal, owner_key=self._owner(principal)
        )
        return identity_assertion.mint(
            context,
            private_pem=key.get_secret_value(),
            issuer=self._settings.identity_assertion_issuer or "",
            run_id=uuid.uuid4().hex,
            for_workspace=True,
        )


def company_deleter(settings: Settings) -> Callable[[uuid.UUID], Awaitable[None]] | None:
    """How `prune` deletes a closed company's sources (ADR 0024 decision 11); None unless the
    gateway and that job's own key are configured. It raises unless the gateway says it is done."""
    url, key = settings.data_gateway_url, settings.data_gateway_deletion_key
    token = settings.data_gateway_service_token
    if url is None or key is None or token is None:
        return None

    async def delete(company: uuid.UUID) -> None:
        client = egress.OriginClient(
            url, limit=_MAX_REPLY_BYTES, timeout=settings.data_gateway_timeout_seconds
        )
        assertion = identity_assertion.mint_deletion(
            company,
            private_pem=key.get_secret_value(),
            issuer=settings.identity_assertion_issuer or "",
        )
        headers = {
            "Authorization": f"Bearer {token.get_secret_value()}",
            "Neuron-Identity": assertion,
        }
        try:
            status, content = await client.post("/v1/delete_workspace_sources", {}, headers=headers)
        finally:
            await client.aclose()
        if status != 200 or _Head.model_validate_json(content).status is not Status.OK:
            raise DataSourcesUnavailableError("the data service did not delete the sources")

    return delete
