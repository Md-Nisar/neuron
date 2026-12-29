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

import structlog
from pydantic import BaseModel, SecretStr

from neuron_agent.config.settings import Settings
from neuron_agent.data_gateway.source_contract import (
    ConnectSourceRequest,
    DataSourceEdit,
    DataSourceState,
    DataSourceTables,
    EditSourceRequest,
    ListManagedRequest,
    ManagedSources,
    ManageReply,
    Problem,
    ReasonCode,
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

__all__ = [  # the bodies and replies of the routes, which never import the gateway
    "ConnectSourceRequest",
    "DataSourceEdit",
    "DataSourceState",
    "DataSourceTables",
    "DataSources",
    "ManageReply",
    "ManagedSources",
    "SourceTables",
]
log = structlog.get_logger(__name__)
CONNECT = "data:connect"
_MAX_REPLY_BYTES = 4_000_000  # the longest list of tables
_STATUS = {
    Problem.CHANGED: 409,
    Problem.TOO_MANY_SOURCES: 409,
    Problem.TOO_MANY_TESTS: 429,
}
_SOURCE_ID = re.compile(r"ws_[0-9a-f]{32}")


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


def _json(body: BaseModel) -> dict[str, object]:
    """The request as sent: the one place that takes the password out of its wrapper."""
    sent = body.model_dump(mode="json", exclude_none=True)
    password = getattr(body, "password", None)
    if isinstance(password, SecretStr):
        sent["password"] = password.get_secret_value()
    return sent


class DataSources:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: egress.OriginClient | None = None
        if settings.workspace_data_sources_enabled and settings.data_gateway_url:
            self._client = egress.OriginClient(
                settings.data_gateway_url,
                limit=_MAX_REPLY_BYTES,
                timeout=settings.data_gateway_timeout_seconds,
            )

    async def listed(self, principal: Principal | None) -> ManagedSources:
        """Every source for who manages them; title and state only for anyone else."""
        body = ListManagedRequest()
        found = await self._call("list_managed_sources", principal, body, ManagedSources)
        if _manages(principal):
            return found
        return ManagedSources(
            status=found.status,
            sources=[s.model_copy(update={"details": None}) for s in found.sources],
        )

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

    async def switch(
        self, principal: Principal | None, source_id: str, state: DataSourceState
    ) -> ManageReply:
        return await self._change("switch_source", principal, state, SwitchSourceRequest, source_id)

    async def delete(self, principal: Principal | None, source_id: str) -> ManageReply:
        return await self._change("delete_source", principal, None, SourceRequest, source_id)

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
        self._may_manage(principal, done)
        outcome: Outcome = "error"
        reason: str | None = "cancelled"
        named: str | None = None  # only in the form the gateway gives: the rest is anyone's text
        try:
            if source_id is not None:
                body = _of(request, source_id, body)
                named = source_id
            assert body is not None  # noqa: S101 # nosec B101 - `connect` has one
            reply = await self._call(action, principal, body, ManageReply)
            if _SOURCE_ID.fullmatch(reply.source_id or "") is None:
                raise DataSourcesUnavailableError("the data service named no source")
            outcome, reason, named = "allowed", None, reply.source_id
            return reply
        except AppError as exc:
            refused = DataSourceRefusedError | DataSourceNotFoundError | AuthorizationError
            outcome = "denied" if isinstance(exc, refused) else "error"
            reason = exc.context.code
            raise
        finally:
            self._audit(principal, done, named, outcome, reason)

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

    def _assertion(self, principal: Principal | None) -> str:
        key, hash_key = self._settings.identity_assertion_key, self._settings.identity_hash_key
        if principal is None or key is None or hash_key is None:
            raise AuthorizationError("a data source needs a verified identity")
        context = AuthorizationContext(
            principal.scopes,
            principal,
            owner_key=principal_owner_key(principal, hash_key.get_secret_value()),
        )
        return identity_assertion.mint(
            context,
            private_pem=key.get_secret_value(),
            issuer=self._settings.identity_assertion_issuer or "",
            run_id=uuid.uuid4().hex,
            for_workspace=True,
        )
