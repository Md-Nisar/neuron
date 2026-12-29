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

from neuron_agent.data_gateway.audit import AnswerCheck, PostgresSink, Record, sql_hash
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
        for login in ("gateway_audit_writer", "gateway_audit_reader"):
            admin.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(login), sql.Literal(password)
                )
            )
    yield database, password
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


def _writer_dsn(database: str, user: str = "gateway_audit_writer") -> str:
    params = psycopg.conninfo.conninfo_to_dict(_DSN)
    params.pop("password", None)
    return make_conninfo(**{**params, "dbname": database, "user": user})  # type: ignore[arg-type]


def test_the_company_is_recorded_also_in_a_table_from_before_it(
    audit_db: tuple[str, str],
) -> None:
    database, password = audit_db
    company = str(uuid.uuid4())
    old, new = uuid.uuid4().hex, uuid.uuid4().hex
    with psycopg.connect(make_conninfo(_DSN, dbname=database), autocommit=True) as admin:
        admin.execute("ALTER TABLE gateway_audit.calls DROP COLUMN workspace_id")
        admin.execute(SCHEMA.read_text())
        # What the previous gateway writes: no workspace.
        with psycopg.connect(_writer_dsn(database), password=password) as writer:
            writer.execute(
                "INSERT INTO gateway_audit.calls (query_id, at, tool, status, duration_ms,"
                " passages_found, users_words) VALUES (%s, now(), 'ask', 'ok', 1, NULL, false)",
                (old,),
            )
        sink = PostgresSink(_writer_dsn(database), SecretStr(password), verify_tls=False)
        sink.write(Record(query_id=new, tool="ask", status=Status.OK, workspace_id=company))
        sink.close()
        rows = admin.execute(
            "SELECT query_id, workspace_id::text FROM gateway_audit.calls WHERE query_id = ANY(%s)",
            ([old, new],),
        ).fetchall()
    assert dict(rows) == {old: None, new: company}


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
        passages_found=True,
    )
    sink.write(record)
    with psycopg.connect(make_conninfo(_DSN, dbname=database)) as admin:
        row = admin.execute(
            "SELECT tool, status, tables, row_count, passages_found, users_words"
            " FROM gateway_audit.calls WHERE query_id = %s",
            (record.query_id,),
        ).fetchone()
    assert row == ("ask", "ok", ["acme.complaints"], 3, True, False)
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


def test_the_reader_can_only_ask_whether_an_engine_answer_ran_some_sql(
    audit_db: tuple[str, str],
) -> None:
    """DG-04.04: `draft-verified`'s login confirms one answer's SQL; it reads no row."""
    database, password = audit_db
    sink = PostgresSink(_writer_dsn(database), SecretStr(password), verify_tls=False)
    answered = Record(
        query_id=uuid.uuid4().hex,
        tool="ask",
        source_id="acme",
        engine="baseline",
        engine_version="1",
        status=Status.OK,
        sql_sha256=sql_hash("SELECT 1"),
    )
    verified = Record(
        **{**answered.__dict__, "query_id": uuid.uuid4().hex, "engine": "verified_query"}
    )
    refused = Record(
        **{**answered.__dict__, "query_id": uuid.uuid4().hex, "status": Status.NO_ANSWER}
    )
    for record in (answered, verified, refused):
        sink.write(record)
    check = AnswerCheck(
        _writer_dsn(database, "gateway_audit_reader"), SecretStr(password), verify_tls=False
    )
    assert check.ran(answered.query_id, "acme", "SELECT 1")
    assert not check.ran(answered.query_id, "acme", "SELECT 2")  # another statement
    assert not check.ran(answered.query_id, "other", "SELECT 1")  # another source
    assert not check.ran(verified.query_id, "acme", "SELECT 1")  # a verified query's answer
    assert not check.ran(refused.query_id, "acme", "SELECT 1")  # not an answer
    assert not check.ran(uuid.uuid4().hex, "acme", "SELECT 1")  # never recorded
    conninfo = make_conninfo(_writer_dsn(database, "gateway_audit_reader"), password=password)
    for statement in (
        "SELECT query_id FROM gateway_audit.calls",
        "SELECT sql_sha256 FROM gateway_audit.calls",
        "UPDATE gateway_audit.calls SET status = 'denied'",
        "DELETE FROM gateway_audit.calls",
        "TRUNCATE gateway_audit.calls",
        "CREATE TABLE gateway_audit.x (a int)",
    ):
        with psycopg.connect(conninfo, autocommit=True) as reader:
            # The grants are the boundary: the read-only default is the session's to change.
            reader.execute("SET default_transaction_read_only = off")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                reader.execute(statement)
    with psycopg.connect(make_conninfo(_DSN, dbname=database)) as admin:
        public = admin.execute(
            "SELECT has_function_privilege('public',"
            " 'gateway_audit.answer_matches(text, text, text)', 'EXECUTE')"
        ).fetchone()
    assert public == (False,)


def test_draft_verified_end_to_end_against_the_audit(
    audit_db: tuple[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An answer the gateway recorded is drafted; the same answer with other SQL is refused."""
    import argparse
    import json

    from neuron_agent.config.data_gateway import DraftVerifiedSettings
    from neuron_agent.data_gateway import main
    from neuron_agent.data_gateway.contract import Envelope, Explain, Trust

    database, password = audit_db
    sql_text = "SELECT COUNT(*) AS n FROM acme.complaints AS c WHERE c.state_code = 'CA'"
    record = Record(
        query_id=uuid.uuid4().hex,
        tool="ask",
        source_id="acme",
        engine="baseline",
        engine_version="1",
        status=Status.OK,
        sql_sha256=sql_hash(sql_text),
    )
    PostgresSink(_writer_dsn(database), SecretStr(password), verify_tls=False).write(record)
    (tmp_path / "_audit_reader_password").write_text(password)
    settings = DraftVerifiedSettings(  # type: ignore[call-arg]
        _env_file=None,
        secrets_dir=tmp_path,
        audit_reader_dsn=_writer_dsn(database, "gateway_audit_reader"),
        sources_file=Path(__file__).resolve().parents[2] / "deploy" / "acme" / "sources.json",
    )

    def drafted(sql_shown: str) -> int:
        envelope = Envelope(
            status=Status.OK,
            query_id=record.query_id,
            source_id="acme",
            explain=Explain(
                sql=sql_shown,
                dialect="postgres",
                tables=["acme.complaints"],
                semantic_refs=[],
                verified_query=False,
                trust=Trust.EXPLORATORY,
            ),
        )
        answer = tmp_path / "answer.json"
        answer.write_text(envelope.model_dump_json())
        args = argparse.Namespace(
            source="acme",
            question="Complaints from CA",
            answer=str(answer),
            id=None,
            allow_fixed_literals=False,
        )
        return main.draft_verified(args, settings)

    assert drafted(sql_text) == 0
    assert json.loads(capsys.readouterr().out)["params"] == {"state_code": "text"}
    assert drafted(sql_text.replace("'CA'", "'NY'")) == 2
    assert "audit holds no engine answer" in capsys.readouterr().err
