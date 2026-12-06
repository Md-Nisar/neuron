"""The audit table: the gateway's login may only append (DG-01.13, #690)."""

from __future__ import annotations

import os
import secrets
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr

from neuron_agent.data_gateway.audit import PostgresSink, Record, sql_hash
from neuron_agent.data_gateway.contract import Status

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

_DSN = os.environ.get("APP_TEST_POSTGRES_DSN", "")
SCHEMA = Path(__file__).resolve().parents[2] / "deploy" / "data_gateway" / "audit.sql"


@pytest.fixture(scope="module")
def audit_db() -> Iterator[tuple[str, str]]:
    if not _DSN:
        pytest.skip("APP_TEST_POSTGRES_DSN is not set")
    database = f"audit_test_{uuid.uuid4().hex[:8]}"
    password = secrets.token_urlsafe(16)
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    with psycopg.connect(make_conninfo(_DSN, dbname=database), autocommit=True) as admin:
        admin.execute(SCHEMA.read_text())  # twice: the script can be run again
        admin.execute(SCHEMA.read_text())
        admin.execute(
            sql.SQL("ALTER ROLE gateway_audit_writer PASSWORD {}").format(sql.Literal(password))
        )
    yield database, password
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


def _writer_dsn(database: str) -> str:
    params = psycopg.conninfo.conninfo_to_dict(_DSN)
    params.pop("password", None)
    return make_conninfo(**{**params, "dbname": database, "user": "gateway_audit_writer"})  # type: ignore[arg-type]


def test_the_gateway_appends_records_it_cannot_change(audit_db: tuple[str, str]) -> None:
    database, password = audit_db
    sink = PostgresSink(_writer_dsn(database), SecretStr(password), verify_tls=False)
    record = Record(
        query_id=uuid.uuid4().hex,
        tool="ask",
        status=Status.OK,
        sql_sha256=sql_hash("SELECT 1"),
        tables=("acme.complaints",),
        row_count=3,
        role="acme_mortgage_lead",
    )
    sink.write(record)
    with psycopg.connect(make_conninfo(_DSN, dbname=database)) as admin:
        row = admin.execute(
            "SELECT tool, status, tables, row_count FROM gateway_audit.calls WHERE query_id = %s",
            (record.query_id,),
        ).fetchone()
    assert row == ("ask", "ok", ["acme.complaints"], 3)
    conninfo = make_conninfo(_writer_dsn(database), password=password)
    for statement in (
        "UPDATE gateway_audit.calls SET status = 'denied'",
        "DELETE FROM gateway_audit.calls",
        "TRUNCATE gateway_audit.calls",
        "SELECT count(*) FROM gateway_audit.calls",
    ):
        with (
            psycopg.connect(conninfo) as writer,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            writer.execute(statement)
    with pytest.raises(psycopg.errors.UniqueViolation):
        sink.write(record)  # a query id is recorded once
