"""Acme's database (DG-01.01, ADR 0016 gate 3 and decision 5): load and per-user scope.

Loads the frozen CFPB slice into a fresh database with scripts/acme_load.py, then connects as
each test user's login, as the gateway's executor will, and checks what that user can see.
"""

from __future__ import annotations

import os
import secrets
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from scripts import acme_load

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

_DSN = os.environ.get("APP_TEST_POSTGRES_DSN")
_USERS = ("compliance_analyst", "complaints_lead_east", "mortgage_lead")


@pytest.fixture(scope="module")
def acme() -> Iterator[tuple[str, str]]:
    if not _DSN:
        pytest.skip("APP_TEST_POSTGRES_DSN is not set")
    database = f"acme_test_{uuid.uuid4().hex[:8]}"
    password = secrets.token_urlsafe(16)
    acme_load.load(_DSN, database)
    with psycopg.connect(_DSN, autocommit=True) as admin:
        for user in _USERS:
            admin.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(f"acme_login_{user}"), sql.Literal(password)
                )
            )
    yield database, password
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


def _as_user(acme: tuple[str, str], user: str) -> psycopg.Connection[tuple[object, ...]]:
    database, password = acme
    conn = psycopg.connect(
        make_conninfo(_DSN or "", dbname=database, user=f"acme_login_{user}", password=password)
    )
    conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(f"acme_{user}")))
    return conn


def _scope(acme: tuple[str, str], user: str) -> tuple[int, set[str], set[str], int]:
    with _as_user(acme, user) as conn:
        rows = conn.execute(
            "SELECT c.region_id, p.name FROM acme.complaints c"
            " JOIN acme.products p USING (product_id)"
        ).fetchall()
        responses = conn.execute("SELECT count(*) FROM acme.responses").fetchone()
    assert responses is not None
    return len(rows), {str(r[0]) for r in rows}, {str(r[1]) for r in rows}, int(str(responses[0]))


def test_load_matches_the_manifest(acme: tuple[str, str]) -> None:
    _, manifest = acme_load.checked_slice()
    count, regions, _, responses = _scope(acme, "compliance_analyst")
    assert count == responses == manifest["rows"]
    assert regions == {"EAST", "CENTRAL", "WEST", "OTHER"}


def test_regional_lead_sees_only_their_region(acme: tuple[str, str]) -> None:
    count, regions, products, responses = _scope(acme, "complaints_lead_east")
    assert regions == {"EAST"}
    assert len(products) > 1
    assert 0 < count == responses


def test_mortgage_lead_sees_only_mortgage_complaints(acme: tuple[str, str]) -> None:
    count, regions, products, responses = _scope(acme, "mortgage_lead")
    assert products == {"Mortgage"}
    assert len(regions) > 1
    assert 0 < count == responses


def test_a_data_role_without_mapping_sees_nothing(acme: tuple[str, str]) -> None:
    database, _ = acme
    role = f"acme_unmapped_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(make_conninfo(_DSN or "", dbname=database), autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} NOLOGIN IN ROLE acme_reader").format(sql.Identifier(role))
        )
        try:
            with admin.transaction():
                admin.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
                for table in ("complaints", "responses", "companies", "products"):
                    row = admin.execute(
                        sql.SQL("SELECT count(*) FROM acme.{}").format(sql.Identifier(table))
                    ).fetchone()
                    assert row == (0,), table
        finally:
            admin.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
            admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def test_login_without_its_data_role_sees_nothing(acme: tuple[str, str]) -> None:
    with _as_user(acme, "compliance_analyst") as conn:
        conn.execute("RESET ROLE")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT count(*) FROM acme.complaints")


def test_a_login_cannot_widen_its_role(acme: tuple[str, str]) -> None:
    with _as_user(acme, "complaints_lead_east") as conn:
        conn.execute("RESET ROLE")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SET ROLE acme_compliance_analyst")


def test_logins_cannot_write(acme: tuple[str, str]) -> None:
    with _as_user(acme, "compliance_analyst") as conn:
        conn.commit()
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("DELETE FROM acme.complaints")
        conn.rollback()
        # Lifting the read-only default does not help: the role has no write privilege.
        conn.execute("SET TRANSACTION READ WRITE")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM acme.complaints")


def test_no_narrative_column_exists(acme: tuple[str, str]) -> None:
    with _as_user(acme, "compliance_analyst") as conn:
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'acme'"
        ).fetchall()
    assert rows
    assert not any("narrative" in str(r[0]).lower() for r in rows)


def test_loader_refuses_neuron_application_database() -> None:
    with pytest.raises(SystemExit, match="refusing"):
        acme_load.load("postgresql://unused", "neuron")
