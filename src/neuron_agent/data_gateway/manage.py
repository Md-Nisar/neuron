# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Managing a workspace's own source: test, choose tables, turn on, change, delete (ADR 0024
decisions 4 and 8; DG-05.08). `app.py` checks who may, admits the call and audits it.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque
from collections.abc import Hashable
from dataclasses import replace
from typing import Any

from cryptography import x509
from pydantic import SecretStr

from neuron_agent.data_gateway.auth import Workspace
from neuron_agent.data_gateway.contained import ContainedExecutor
from neuron_agent.data_gateway.contract import Status
from neuron_agent.data_gateway.source_contract import (
    ChosenColumn,
    ConnectSourceRequest,
    Definition,
    EditSourceRequest,
    ManagedSource,
    ManagedSources,
    ManageReply,
    Place,
    Problem,
    SaveDefinitionsRequest,
    SaveTablesRequest,
    Show,
    SourceDetails,
    SourceRequest,
    SourceTables,
    SwitchSourceRequest,
)
from neuron_agent.data_gateway.store import PREFIX, StoredSource, owner_of
from neuron_agent.data_gateway.validator import Column, Tag, readable
from neuron_agent.data_gateway.vault import Binding
from neuron_agent.data_gateway.workspaces import WorkspaceSources

MAX_SOURCES = 10  # per workspace
# In one hour, and in each gateway process. A test connects to a server of the asker's choice, and
# so does a list of tables once its name leads elsewhere (T39). "Overall" is counted for companies
# and for personal workspaces apart, so many personal accounts cannot stop a company's tests.
# A company has its own limit below that one, so its admins together cannot use up every company's.
TESTS_PER_PERSON, TESTS_PER_COMPANY, TESTS_OVERALL = 10, 30, 100
LISTS_PER_PERSON, LISTS_PER_COMPANY, LISTS_OVERALL = 30, 90, 300
_HOUR = 3600.0
_UNSAVED = PREFIX + "0" * 32

_TAGS = {Show.SHOWN: Tag.CATEGORY, Show.COUNTED: Tag.PII, Show.HIDDEN: Tag.FREE_TEXT}
_SHOWS: dict[str | None, Show] = {str(tag): show for show, tag in _TAGS.items()}
_SHOWS[None] = Show.SHOWN


class NoSuchSource(Exception):
    """None, or another workspace's: the same to the caller."""


class _Limit:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._all: deque[tuple[float, str | None]] = deque()  # when, and for which company
        self._by_person: OrderedDict[Hashable, deque[float]] = OrderedDict()

    def allow(
        self, person: Hashable, company: str | None, each: int, per_company: int, overall: int
    ) -> bool:
        """Count one more, unless a limit is reached."""
        now = time.monotonic()
        with self._lock:
            while self._all and now - self._all[0][0] > _HOUR:
                self._all.popleft()
            # At most `overall` people have one in the last hour.
            for who, times in list(self._by_person.items()):
                while times and now - times[0] > _HOUR:
                    times.popleft()
                if not times:
                    del self._by_person[who]
            mine = self._by_person.setdefault(person, deque())
            if len(mine) >= each or len(self._all) >= overall:
                return False
            if company is not None and sum(c == company for _, c in self._all) >= per_company:
                return False
            mine.append(now)
            self._all.append((now, company))
            return True


class Manager:
    def __init__(
        self, workspaces: WorkspaceSources, *, value_lists: bool, definitions: bool
    ) -> None:
        self._value_lists, self._definitions = value_lists, definitions
        self._store, self._workspaces = workspaces.store, workspaces
        self._tests = {True: _Limit(), False: _Limit()}  # by whether a company asks
        self._lists = {True: _Limit(), False: _Limit()}

    def list_managed(self, workspace: Workspace, *, details: bool) -> ManagedSources:
        """Title, state and definitions for a member, everything but the password for who
        manages it."""
        return ManagedSources(
            status=Status.OK,
            definitions_on=self._definitions,
            sources=[
                ManagedSource(
                    source_id=stored.source_id,
                    title=stored.title,
                    state=stored.state,
                    details=_details(stored) if details else None,
                    definitions=[Definition.model_validate(d) for d in stored.definitions],
                )
                for stored in self._store.owned(workspace)
            ],
        )

    def connect(
        self, workspace: Workspace, person: Hashable, request: ConnectSourceRequest
    ) -> ManageReply:
        if len(self._store.owned(workspace)) >= MAX_SOURCES:
            return _refused(Problem.TOO_MANY_SOURCES)
        binding = _binding(_UNSAVED, workspace, request.place)
        problem = self._test(workspace, person, binding, request.password)
        if problem is not None:
            return _refused(problem)
        source_id = self._store.add(
            workspace,
            title=request.title,
            host=binding.host,
            port=binding.port,
            dbname=binding.dbname,
            username=binding.username,
            ca_pem=binding.ca_pem,
            password=request.password,
            most=MAX_SOURCES,
        )
        if source_id is None:
            return _refused(Problem.TOO_MANY_SOURCES)
        return ManageReply(status=Status.OK, source_id=source_id, version=1)

    def edit(
        self, workspace: Workspace, person: Hashable, request: EditSourceRequest
    ) -> ManageReply:
        stored = self._current(workspace, request.source_id, request.version)
        if stored is None:
            return _refused(Problem.CHANGED)
        binding = stored.binding
        if request.place is not None:
            binding = _binding(stored.source_id, workspace, request.place)
        elsewhere = (binding.host, binding.port, binding.dbname) != (
            stored.host,
            stored.port,
            stored.dbname,
        )
        if request.password is None:
            if binding != stored.binding:
                return _refused(Problem.PASSWORD_NEEDED)
        else:
            problem = self._test(workspace, person, binding, request.password)
            if problem is not None:
                return _refused(problem)
        return self._save(
            workspace,
            stored,
            replace(
                stored,
                title=request.title or stored.title,
                host=binding.host,
                port=binding.port,
                dbname=binding.dbname,
                username=binding.username,
                ca_pem=binding.ca_pem,
                # The columns were chosen for the other database: someone chooses again.
                state="off" if elsewhere and stored.on else stored.state,
                tables={} if elsewhere else stored.tables,
            ),
            request.password,
        )

    def tables(
        self, workspace: Workspace, person: Hashable, request: SourceRequest
    ) -> SourceTables:
        stored = self._found(workspace, request.source_id)
        lists = self._lists[workspace.company_id is not None]
        if not lists.allow(
            person, workspace.company_id, LISTS_PER_PERSON, LISTS_PER_COMPANY, LISTS_OVERALL
        ):
            return SourceTables(status=Status.ERROR, problem=Problem.TOO_MANY_TESTS)
        executor = self._workspaces.executor(
            stored.binding, self._store.password(workspace, stored)
        )
        try:
            found = executor.list_tables()
            return found.model_copy(update={"value_lists": self._value_lists})
        finally:
            executor.close()

    def save_tables(
        self, workspace: Workspace, person: Hashable, request: SaveTablesRequest
    ) -> ManageReply:
        stored = self._current(workspace, request.source_id, request.version)
        if stored is None:
            return _refused(Problem.CHANGED)
        tables = {
            table: {name: _column(column) for name, column in columns.items()}
            for table, columns in request.tables.items()
            if columns
        }
        if stored.on and not _any_shown(tables):
            return _refused(Problem.NO_TABLES)
        return self._save(workspace, stored, replace(stored, tables=tables))

    def save_definitions(
        self, workspace: Workspace, person: Hashable, request: SaveDefinitionsRequest
    ) -> ManageReply:
        stored = self._current(workspace, request.source_id, request.version)
        if stored is None:
            return _refused(Problem.CHANGED)
        definitions = [d.model_dump() for d in request.definitions]
        return self._save(workspace, stored, replace(stored, definitions=definitions))

    def switch(
        self, workspace: Workspace, person: Hashable, request: SwitchSourceRequest
    ) -> ManageReply:
        stored = self._current(workspace, request.source_id, request.version)
        if stored is None:
            return _refused(Problem.CHANGED)
        if request.on and not _any_shown(stored.tables):
            return _refused(Problem.NO_TABLES)
        off = "off" if stored.on else stored.state  # a draft stays one, and is deleted in a day
        return self._save(workspace, stored, replace(stored, state="on" if request.on else off))

    def delete(self, workspace: Workspace, person: Hashable, request: SourceRequest) -> ManageReply:
        if not self._store.delete(workspace, request.source_id):
            raise NoSuchSource
        self._workspaces.find(workspace, request.source_id)  # forgets the password kept for it
        return ManageReply(status=Status.OK, source_id=request.source_id)

    def delete_all(self, workspace: Workspace) -> ManageReply:
        """For a company whose deletion is being finished, or a person who erases what is theirs.
        Done again, it finds nothing."""
        for source_id in self._store.delete_all(workspace):
            self._workspaces.find(workspace, source_id)  # as above
        return ManageReply(status=Status.OK)

    def _found(self, workspace: Workspace, source_id: str) -> StoredSource:
        stored = self._store.get(workspace, source_id)
        if stored is None:
            raise NoSuchSource
        return stored

    def _current(self, workspace: Workspace, source_id: str, version: int) -> StoredSource | None:
        """The source, or None when it is no longer the version the caller looked at."""
        stored = self._found(workspace, source_id)
        return stored if stored.version == version else None

    def _save(
        self,
        workspace: Workspace,
        old: StoredSource,
        new: StoredSource,
        password: SecretStr | None = None,
    ) -> ManageReply:
        if not self._store.change(workspace, old, new, password):
            return _refused(Problem.CHANGED)
        return ManageReply(status=Status.OK, source_id=old.source_id, version=old.version + 1)

    def owns(self, workspace: Workspace, source_id: str) -> None:
        """Raises `NoSuchSource`."""
        self._found(workspace, source_id)

    def _test(
        self, workspace: Workspace, person: Hashable, binding: Binding, password: SecretStr
    ) -> Problem | None:
        tests = self._tests[workspace.company_id is not None]
        if not tests.allow(
            person, workspace.company_id, TESTS_PER_PERSON, TESTS_PER_COMPANY, TESTS_OVERALL
        ):
            return Problem.TOO_MANY_TESTS
        if binding.ca_pem is not None and not _is_certificate(binding.ca_pem):
            return Problem.CERTIFICATE
        try:
            executor: ContainedExecutor = self._workspaces.executor(binding, password)
        except ValueError:  # not a public DNS name
            return Problem.UNREACHABLE
        try:
            return executor.test()
        finally:
            executor.close()


def _refused(problem: Problem) -> ManageReply:
    return ManageReply(status=Status.ERROR, problem=problem)


def _binding(source_id: str, workspace: Workspace, place: Place) -> Binding:
    return Binding(
        source_id,
        owner_of(workspace),
        place.host.lower(),
        place.port,
        place.dbname,
        place.username,
        place.ca_pem,
    )


def _is_certificate(text: str) -> bool:
    try:
        return bool(x509.load_pem_x509_certificates(text.encode()))
    except ValueError:
        return False


def _column(chosen: ChosenColumn) -> dict[str, Any]:
    """As in a sources file. A shown number or date needs no tag; shown text is `category`."""
    listed = chosen.show is Show.LISTED
    tag = _TAGS[Show.SHOWN if listed else chosen.show]
    if tag is Tag.CATEGORY and readable(Column(chosen.type)):
        return {"type": chosen.type}
    column = {"type": chosen.type, "tag": str(tag)}
    return {**column, "listed": True} if listed else column


def _any_shown(tables: dict[str, dict[str, Any]]) -> bool:
    return any(
        c.get("tag") != Tag.FREE_TEXT for columns in tables.values() for c in columns.values()
    )


def _details(stored: StoredSource) -> SourceDetails:
    return SourceDetails(
        version=stored.version,
        place=Place(
            host=stored.host,
            port=stored.port,
            dbname=stored.dbname,
            username=stored.username,
            ca_pem=stored.ca_pem,
        ),
        tables={
            table: {
                name: ChosenColumn(
                    type=c["type"], show=Show.LISTED if c.get("listed") else _SHOWS[c.get("tag")]
                )
                for name, c in columns.items()
            }
            for table, columns in stored.tables.items()
        },
    )
