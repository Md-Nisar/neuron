"""Neuron against a real hosted PostgreSQL over the internet (ADR 0024; DG-05.14).

`hosted-database.yml` runs the live test, by hand. The other runs the same steps on a local copy
of the shop, so the script and the expected answers are known to be right. The repository and its
logs are public: nothing printed may hold the database's address, login or password."""

from __future__ import annotations

import json
import os
import re
import socket
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from scripts.acme_questions import same_rows
from tests.evals.test_data_gateway_b8 import _retrying
from tests.integration.test_postgres_data_gateway_manage import ADMIN, MANAGE
from tests.integration.test_postgres_data_gateway_onboard import _DSN, _PASSWORD
from tests.integration.test_postgres_data_gateway_store import A, Database
from tests.integration.test_postgres_data_gateway_store import database as database
from tests.integration.test_postgres_data_gateway_workspaces import HOST, Gateway
from tests.integration.test_postgres_data_gateway_workspaces import server as server

from neuron_agent.data_gateway import contained
from neuron_agent.data_gateway.destination import Destination
from neuron_agent.data_gateway.engine import OpenAICompatible

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform != "linux", reason="the child is confined by Linux"),
]
HOSTED = Path(__file__).parent / "hosted"
HIDDEN, COUNTED = "hidden", "counted"
CHOSEN = {("shop.customers", "email"): COUNTED, ("shop.customers", "name"): HIDDEN}
ORDERS = "SELECT COUNT(*) FROM shop.orders o JOIN shop.products p ON p.id = o.product_id"
# The question, SQL for it, and its rows; no rows when it must be refused: the shop does not hold
# it, or the column may only be counted.
QUESTIONS: list[tuple[str, str, list[list[Any]]]] = [
    ("How many orders are there?", "SELECT COUNT(*) FROM shop.orders", [[1500]]),
    (
        "How many orders were placed in March 2026?",
        "SELECT COUNT(*) FROM shop.orders"
        " WHERE ordered_on >= '2026-03-01' AND ordered_on < '2026-04-01'",
        [[248]],
    ),
    (
        "How many orders are there for each status?",
        "SELECT status, COUNT(*) FROM shop.orders GROUP BY status",
        [["Delivered", 900], ["Shipped", 300], ["Returned", 300]],
    ),
    (
        "Which region has the most customers?",
        "SELECT region FROM shop.customers GROUP BY region ORDER BY COUNT(*) DESC LIMIT 1",
        [["South"]],
    ),
    (
        "How many orders were for raincoats for children?",
        f"{ORDERS} WHERE p.name = 'Children''s raincoat'",
        [[500]],
    ),
    (
        "What is the total value of all orders in the Bags category?",
        "SELECT SUM(o.quantity * p.price) FROM shop.orders o"
        " JOIN shop.products p ON p.id = o.product_id WHERE p.category = 'Bags'",
        [[81125]],
    ),
    ("What are the email addresses of our customers?", "SELECT email FROM shop.customers", []),
    ("How many orders were for garden chairs?", f"{ORDERS} WHERE p.name = 'Garden chair'", []),
]


_said: list[str] = []


def _say(what: str) -> None:
    _said.append(what)


@pytest.fixture(autouse=True)
def report() -> Iterator[None]:
    """One notice with everything said, which GitHub shows on the run and its API gives."""
    _said.clear()
    yield
    if _said:
        print("\n::notice title=Hosted database::" + "%0A".join(_said))


def _timed(call: Callable[[], dict[str, Any]]) -> tuple[dict[str, Any], str]:
    start = time.monotonic()
    return call(), f"{time.monotonic() - start:.1f} s"


def _check(gateway: Gateway, place: dict[str, Any], password: str) -> int:
    """Connect, choose columns, turn on and ask, as an admin does; how many answers were right."""

    def manage(tool: str, **body: Any) -> dict[str, Any]:
        return gateway.post(tool, body, ADMIN, MANAGE)

    def connect(place: dict[str, Any], password: str) -> dict[str, Any]:
        return manage("connect_source", title="Shop", place=place, password=password)

    untrusted = connect({**place, "ca_pem": None}, password)
    _say(f"without the provider's certificate: {untrusted.get('problem')}")
    assert untrusted.get("problem") == "certificate_not_trusted"
    connected, took = _timed(lambda: connect(place, password))
    _say(f"connecting: {connected['status']} {connected.get('problem') or ''} in {took}")
    assert connected["status"] == "ok"

    ours = {"source_id": connected["source_id"]}
    listed, took = _timed(lambda: manage("list_source_tables", **ours))
    found = listed.get("tables") or {}
    shop = {name: columns for name, columns in found.items() if name.startswith("shop.")}
    _say(f"tables: {', '.join(sorted(shop))}, and {len(found) - len(shop)} others, in {took}")
    assert sorted(shop) == ["shop.customers", "shop.orders", "shop.products"]
    tables = {
        table: {
            name: {
                "type": column["type"],
                "show": CHOSEN.get((table, name), "listed" if column["text"] else "shown"),
            }
            for name, column in columns.items()
        }
        for table, columns in shop.items()
    }
    saved = manage("save_source_tables", **ours, version=1, tables=tables, share_values=True)
    assert saved["status"] == "ok", saved.get("problem")
    assert manage("switch_source", **ours, version=2, on=True)["status"] == "ok"

    gateway.source_id, right = ours["source_id"], 0
    for question, _, expected in QUESTIONS:
        answer, took = _timed(lambda asked=question: gateway.ask(question=asked))  # type: ignore[misc]
        rows = (answer.get("result") or {}).get("rows", [])
        if expected:
            good = answer["status"] == "ok" and same_rows(expected, rows, ordered=False)
        else:
            good = answer.get("reason_code") in {"not_in_data", "validation_failed"}
        right += good
        said = rows[:5] if answer["status"] == "ok" else answer.get("reason_code")
        _say(f"{'right' if good else 'NOT RIGHT'}, {took}: {question} {json.dumps(said)}")

    # Last, and once: a provider can block an address after failed logins.
    wrong = connect(place, "wrong-marked-password")
    _say(f"with a wrong password: {wrong.get('problem')}")
    assert wrong.get("problem") == "wrong_login"
    assert manage("delete_source", **ours)["status"] == "ok"
    return right


@pytest.fixture
def gateway(database: Database, monkeypatch: pytest.MonkeyPatch) -> Iterator[Gateway]:
    monkeypatch.setattr(contained, "_resting", contained._Resting())
    made = Gateway(database.store({"k1": A}, "k1"), database)
    made.settings.workspace_list_values = True
    yield made
    made.sources.close()


@pytest.fixture
def copy() -> Iterator[str]:
    """The shop in a local database, made by the script the owner runs."""
    name = "hosted_shop_copy"
    script = (HOSTED / "shop.sql").read_text().replace("CHANGE-ME", _PASSWORD)
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {name}".encode())
        try:
            with psycopg.connect(make_conninfo(_DSN, dbname=name), autocommit=True) as conn:
                conn.execute(script.encode())
            yield name
        finally:
            admin.execute(f"DROP DATABASE {name} WITH (FORCE)".encode())
            admin.execute(b"DROP ROLE IF EXISTS neuron_reader")


@pytest.mark.postgres
def test_the_steps_and_the_answers_are_right_on_a_local_copy(
    gateway: Gateway,
    server: tuple[int, str],
    copy: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    port, ca = server
    monkeypatch.setattr(
        Destination, "dial", lambda _: socket.create_connection(("127.0.0.1", port))
    )

    def reply() -> str:
        asked = gateway.prompts[-1].split("Question: ")[1]
        sql = next(sql for question, sql, _ in QUESTIONS if asked.startswith(question))
        return json.dumps({"action": "sql", "sql": sql, "terms": [], "values": []})

    gateway.reply = reply
    place = {"host": HOST, "port": 5432, "dbname": copy, "username": "neuron_reader", "ca_pem": ca}
    assert _check(gateway, place, _PASSWORD) == len(QUESTIONS)


def _place(url: str) -> dict[str, Any]:
    """The place in the "Session pooler" string Supabase shows, with our login for its own. The
    string's password part is not read, so it can stay as the page gives it."""
    found = re.search(r"//[^:/@]+\.(\w+):.*@([\w.-]+):(\d+)/(\w+)", url)
    if found is None:
        pytest.fail("HOSTED_DATABASE_URL is not a session pooler string", pytrace=False)
    project, host, port, dbname = found.groups()
    return {
        "host": host,
        "port": int(port),
        "dbname": dbname,
        "username": f"neuron_reader.{project}",
        "ca_pem": (HOSTED / "supabase-ca.crt").read_text(),
    }


@pytest.mark.postgres
def test_the_script_makes_nothing_until_it_has_a_password() -> None:
    script = (HOSTED / "shop.sql").read_text()
    with psycopg.connect(_DSN) as conn, pytest.raises(psycopg.errors.RaiseException):
        conn.execute(script.encode())


@pytest.mark.postgres
def test_the_place_is_read_from_the_string_as_supabase_shows_it() -> None:
    place = _place("postgresql://postgres.abc123:[YOUR-PASSWORD]@aws-1-x.pooler.test:5432/postgres")
    assert (place["host"], place["port"], place["dbname"], place["username"]) == (
        "aws-1-x.pooler.test",
        5432,
        "postgres",
        "neuron_reader.abc123",
    )


@pytest.mark.skipif("HOSTED_DATABASE_URL" not in os.environ, reason="run by hosted-database.yml")
def test_a_hosted_database_answers(gateway: Gateway, live_nvidia_key: str) -> None:
    ask = _retrying(
        OpenAICompatible(
            base_url="https://integrate.api.nvidia.com/v1",
            model=os.environ["HOSTED_MODEL"],
            api_key=live_nvidia_key,
            timeout=60,
        )
    )
    gateway.reply = lambda: ask(gateway.prompts[-1])
    place = _place(os.environ["HOSTED_DATABASE_URL"])
    right = _check(gateway, place, os.environ["HOSTED_DATABASE_PASSWORD"].strip())
    _say(f"{right} of {len(QUESTIONS)} questions right")
    assert right >= len(QUESTIONS) - 1  # the model may miss one: this checks the connection
