# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""One audit record per `/v1` call, as a log event and a table row (DG-01.13, #690).

A record says who asked (an HMAC of the subject, never the subject), which tool and source,
which engine, how it ended, and what ran: the SHA-256 of the SQL, the tables, the row count, the
data role and the duration; for `ask` and `query_metric`, also whether passages were reported
found and whether the check on the user's own words decided (DG-02.10). It never holds question
text, SQL text or row data. Only the
middleware in `app.py` writes records, once per call whatever its outcome; if the table cannot
be written, the caller gets an error instead of an answer (fail closed).
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import psycopg
import structlog
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from neuron_agent.data_gateway.contract import ReasonCode, Status
from neuron_agent.data_gateway.source_contract import Problem
from neuron_agent.data_gateway.validator import Rejection

TOOLS = frozenset(
    {
        "list_sources",
        "search_semantics",
        "ask",
        "query_metric",
        # Managing a workspace's own source (DG-05.08).
        "list_managed_sources",
        "connect_source",
        "edit_source",
        "list_source_tables",
        "save_source_tables",
        "save_source_definitions",
        "switch_source",  # refused before it was clear which way
        "turn_on_source",
        "turn_off_source",
        "delete_source",
        "delete_workspace_sources",
        "delete_own_sources",
    }
)
# `audit.sql`'s bound on `tables`: above a statement's tables plus every value-check lookup's,
# or a wide source's answer is refused because its audit row cannot be written.
MAX_TABLES = 128
_CONNECT_TIMEOUT = 5
_POOL_SIZE = 8  # below the writer's CONNECTION LIMIT
_VERIFIED_TLS = frozenset({"verify-full"})  # `verify-ca` does not check the host name

log = structlog.get_logger("neuron_data_gateway.audit")


def subject_hash(issuer: str, subject: str, key: bytes) -> str:
    """Keyed, so guessed subjects cannot be hashed and matched; the issuer is included, since a
    subject is unique only within its identity provider."""
    return hmac.new(key, f"{issuer}\0{subject}".encode(), hashlib.sha256).hexdigest()


def sql_hash(sql: str) -> str:
    return hashlib.sha256(sql.encode()).hexdigest()


@dataclass
class Record:
    """Filled in while a call runs; every field is an id, a code, a hash or a number."""

    query_id: str
    tool: str
    at: datetime = field(default_factory=lambda: datetime.now(UTC))
    subject_hash: str | None = None
    workspace_id: str | None = None  # the company, as signed; None too for a person's own sources
    source_id: str | None = None
    engine: str | None = None
    engine_version: str | None = None
    status: Status | None = None
    reason_code: ReasonCode | Problem | None = None
    rejection: Rejection | None = None  # the validator's code: for the audit, never the caller
    sql_sha256: str | None = None
    tables: tuple[str, ...] = ()  # only names the validator found in the source's catalog
    row_count: int | None = None
    role: str | None = None
    duration_ms: int = 0
    # DG-02.10: what the agent said about the run's knowledge search, and whether the check on
    # the user's own words (DG-02.08) gave the reply; `None` where the tool has no such field.
    passages_found: bool | None = None
    users_words: bool = False

    def fields(self) -> dict[str, Any]:
        values = asdict(self)
        values["at"] = self.at.isoformat()
        values["tables"] = list(self.tables)
        return values


class Sink(Protocol):
    def write(self, record: Record) -> None: ...


class NoTable:
    """Development without an audit database: the log event is the only record."""

    def write(self, record: Record) -> None:
        return None


class PostgresSink:
    """Appends to `gateway_audit.calls` as a login that may only insert
    (`deploy/data_gateway/audit.sql`), through a small pool of connections."""

    def __init__(self, dsn: str, password: SecretStr, *, verify_tls: bool) -> None:
        self._pool = ConnectionPool(
            conninfo(dsn, password, verify_tls=verify_tls, application="neuron-data-gateway-audit"),
            min_size=1,
            max_size=_POOL_SIZE,
            kwargs={"autocommit": True},
            timeout=_CONNECT_TIMEOUT,
            open=False,
        )
        self._pool.open(wait=False)

    def write(self, record: Record) -> None:
        values = record.fields()
        with self._pool.connection() as conn:
            conn.execute(
                "INSERT INTO gateway_audit.calls (query_id, at, subject_hash, source_id, tool,"
                " engine, engine_version, status, reason_code, rejection, sql_sha256, tables,"
                " row_count, role, duration_ms, passages_found, users_words, workspace_id) VALUES"
                " (%(query_id)s, %(at)s, %(subject_hash)s, %(source_id)s, %(tool)s, %(engine)s,"
                " %(engine_version)s, %(status)s, %(reason_code)s, %(rejection)s,"
                " %(sql_sha256)s, %(tables)s, %(row_count)s, %(role)s, %(duration_ms)s,"
                " %(passages_found)s, %(users_words)s, %(workspace_id)s)",
                values,
            )

    def close(self) -> None:
        self._pool.close()


def conninfo(dsn: str, password: SecretStr, *, verify_tls: bool, application: str) -> str:
    params = conninfo_to_dict(dsn)
    if params.keys() & {"password", "passfile", "service"}:
        raise ValueError("a gateway DSN must not name a password: use the secrets directory")
    if verify_tls and params.get("sslmode") not in _VERIFIED_TLS:
        raise ValueError("a gateway DSN must verify the database's certificate")
    return make_conninfo(
        dsn,
        password=password.get_secret_value(),
        connect_timeout=_CONNECT_TIMEOUT,
        application_name=application,
    )


class AnswerCheck:
    """Asks the audit whether an `ask` answer ran some SQL, as `gateway_audit_reader`, which may
    only call `gateway_audit.answer_matches()` (DG-04.04): it can read no row."""

    def __init__(self, dsn: str, password: SecretStr, *, verify_tls: bool) -> None:
        self._conninfo = conninfo(
            dsn, password, verify_tls=verify_tls, application="neuron-data-gateway-draft"
        )

    def ran(self, query_id: str, source_id: str, sql: str) -> bool:
        with psycopg.connect(self._conninfo, autocommit=True) as conn:
            row = conn.execute(
                "SELECT gateway_audit.answer_matches(%s, %s, %s)",
                (query_id, source_id, sql_hash(sql)),
            ).fetchone()
        return bool(row and row[0])


def emit(record: Record) -> None:
    try:
        log.info("data_gateway_call", audit=True, **record.fields())
    except Exception:  # noqa: BLE001, S110 # nosec B110 - a logging failure must not cost the row
        pass
