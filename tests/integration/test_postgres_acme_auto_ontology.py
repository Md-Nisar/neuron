"""Auto Ontology's login on Acme (DG-03.04, #705): the security review's controls C1 and C5.

Loads Acme with scripts/acme_load.py, then connects as `acme_ao_reader`, as Auto Ontology will.
"""

from __future__ import annotations

import json
import os
import secrets
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from scripts import acme_load

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

_DSN = os.environ.get("APP_TEST_POSTGRES_DSN")
_LOGIN = "acme_ao_reader"
_SOURCES = Path(__file__).resolve().parents[2] / "deploy/acme/sources.auto_ontology.json"


@pytest.fixture(scope="module")
def ao() -> Iterator[tuple[str, str]]:
    if not _DSN:
        pytest.skip("APP_TEST_POSTGRES_DSN is not set")
    database = f"acme_test_{uuid.uuid4().hex[:8]}"
    password = secrets.token_urlsafe(16)
    acme_load.load(_DSN, database, auto_ontology=True)
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(
            sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                sql.Identifier(_LOGIN), sql.Literal(password)
            )
        )
    yield database, password
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


def _connect(ao: tuple[str, str]) -> psycopg.Connection[tuple[object, ...]]:
    database, password = ao
    return psycopg.connect(
        make_conninfo(_DSN or "", dbname=database, user=_LOGIN, password=password)
    )


def test_default_acme_has_no_auto_ontology_login_rows() -> None:
    """Only the variant loads 06_auto_ontology.sql; the default load is schema_only."""
    if not _DSN:
        pytest.skip("APP_TEST_POSTGRES_DSN is not set")
    database = f"acme_test_{uuid.uuid4().hex[:8]}"
    acme_load.load(_DSN, database)
    try:
        with psycopg.connect(make_conninfo(_DSN, dbname=database)) as conn:
            mapped = conn.execute(
                "SELECT count(*) FROM acme_admin.role_regions WHERE role_name = %s", (_LOGIN,)
            ).fetchone()
            # The login is cluster-wide and exists only once a variant load created it; a fresh
            # server has none, and has_database_privilege() errors on a missing role.
            connect = conn.execute(
                "SELECT has_database_privilege(oid, current_database(), 'CONNECT')"
                " FROM pg_roles WHERE rolname = %s",
                (_LOGIN,),
            ).fetchone()
        assert mapped == (0,)
        assert connect in (None, (False,))
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


def test_it_is_a_member_of_no_role_and_holds_no_monitoring_role(ao: tuple[str, str]) -> None:
    with _connect(ao) as conn:
        member_of = conn.execute(
            "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member"
            " WHERE r.rolname = current_user"
        ).fetchone()
        assert member_of == (0,)
        for role in ("pg_monitor", "pg_read_all_stats", "pg_read_all_data", "acme_reader"):
            held = conn.execute("SELECT pg_has_role(current_user, %s, 'USAGE')", (role,))
            assert held.fetchone() == (False,), role
        flags = conn.execute(
            "SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls FROM pg_roles"
            " WHERE rolname = current_user"
        ).fetchone()
        assert flags == (False, False, False, False)


def test_set_config_cannot_switch_it_to_another_role(ao: tuple[str, str]) -> None:
    with _connect(ao) as conn:
        conn.execute("SELECT set_config('statement_timeout', '5s', true)")  # F6: allowed
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT set_config('role', 'acme_compliance_analyst', false)")


def test_it_cannot_read_personal_or_free_text_columns(ao: tuple[str, str]) -> None:
    tables = json.loads(_SOURCES.read_text())["sources"][0]["tables"]
    hidden = [
        (table, column)
        for table, columns in tables.items()
        for column, spec in columns.items()
        if spec.get("tag") in {"pii", "free_text"}
    ]
    assert ("acme.complaints", "zip_code") in hidden
    with _connect(ao) as conn:
        for table, column in hidden:
            schema, name = table.split(".")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    sql.SQL("SELECT {} FROM {}.{} LIMIT 1").format(
                        sql.Identifier(column), sql.Identifier(schema), sql.Identifier(name)
                    )
                )
            conn.rollback()
        for table, columns in tables.items():
            schema, name = table.split(".")
            readable = [
                c for c, spec in columns.items() if spec.get("tag") not in {"pii", "free_text"}
            ]
            conn.execute(
                sql.SQL("SELECT {} FROM {}.{} LIMIT 1").format(
                    sql.SQL(", ").join(map(sql.Identifier, readable)),
                    sql.Identifier(schema),
                    sql.Identifier(name),
                )
            )


def test_it_is_read_only_and_sees_every_row(ao: tuple[str, str]) -> None:
    _, manifest = acme_load.checked_slice()
    with _connect(ao) as conn:
        count = conn.execute("SELECT count(*) FROM acme.complaints").fetchone()
        assert count == (manifest["rows"],)  # the variant's policy: every row may reach the model
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("UPDATE acme.regions SET name = name")
        conn.rollback()
        timeout = conn.execute("SHOW statement_timeout").fetchone()
        assert timeout == ("15s",)
