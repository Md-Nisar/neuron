"""The script the web app gives for a read-only login, run on PostgreSQL (ADR 0024; DG-05.11)."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from tests.integration.test_postgres_data_gateway_onboard import _DSN, _PASSWORD, Shop
from tests.integration.test_postgres_data_gateway_onboard import shop as shop  # the fixture

from neuron_agent.data_gateway.executor import login_not_read_only

pytestmark = [pytest.mark.integration, pytest.mark.postgres]
SCRIPT = Path(__file__).parents[2] / "web/src/features/datasources/readOnlyLogin.sql"


def test_the_script_makes_a_login_the_gateway_accepts(shop: Shop) -> None:
    name = f"{shop.login}_made"
    script = SCRIPT.read_text(encoding="utf-8")
    shop.admin("CREATE TABLE items (id integer)", "INSERT INTO items VALUES (7)")
    database = make_conninfo(_DSN, dbname=shop.database)
    with psycopg.connect(database, autocommit=True) as admin:
        with pytest.raises(psycopg.errors.SyntaxError):  # no login gets a published password
            admin.execute(script.encode())
        admin.execute(
            script.replace("neuron_reader", name)
            .replace("PASSWORD <password>", f"PASSWORD '{_PASSWORD}'")
            .encode()
        )
        try:
            with psycopg.connect(database, user=name, password=_PASSWORD, autocommit=True) as conn:
                assert login_not_read_only(conn) == {}
                assert conn.execute("SELECT id FROM items").fetchall() == [(7,)]
                conn.execute("SET default_transaction_read_only = off")
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute("INSERT INTO items VALUES (8)")
        finally:
            admin.execute(f"DROP OWNED BY {name}; DROP ROLE {name}".encode())
