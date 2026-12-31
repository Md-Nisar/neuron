"""Workspaces' own sources through the whole gateway (ADR 0024; DG-05.07): the store, the confined
child, a TLS server and PostgreSQL."""

from __future__ import annotations

import contextlib
import json
import socket
import ssl
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
import pytest
import structlog
from fastapi.testclient import TestClient
from psycopg import sql
from pydantic import SecretStr
from tests.data_gateway_support import (
    ACME,
    ALL_TOOLS,
    DELETION_PUBLIC_PEM,
    ISSUER,
    SERVICE_TOKEN,
    StaticKeys,
    deletion,
    headers,
    user,
)
from tests.integration.test_postgres_data_gateway_onboard import (  # noqa: F401 - the fixture
    _DSN,
    _PASSWORD,
    Shop,
    shop,
)
from tests.integration.test_postgres_data_gateway_shared_login import plain  # noqa: F401
from tests.integration.test_postgres_data_gateway_store import (  # noqa: F401 - the fixture
    A,
    Database,
    database,
)
from tests.security.test_data_gateway_audit import Memory
from tests.security.test_data_gateway_contained import _certificate

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway import contained, workspaces
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.auth import Verifier, Workspace
from neuron_agent.data_gateway.destination import Destination
from neuron_agent.data_gateway.engine import Baseline
from neuron_agent.data_gateway.executor import ExecutionBusy
from neuron_agent.data_gateway.store import SourceStore
from neuron_agent.data_gateway.workspaces import WorkspaceSources
from neuron_agent.security.workspaces import WorkspaceMembership

pytestmark = [
    pytest.mark.integration,
    pytest.mark.postgres,
    pytest.mark.skipif(sys.platform != "linux", reason="the child is confined by Linux"),
]
HOST = "db.customer.test"
OURS = WorkspaceMembership(uuid.uuid4(), "member", member_key="b" * 64)
THEIRS = WorkspaceMembership(uuid.uuid4(), "owner", member_key="c" * 64)
TABLES = {
    "public.orders": {
        "id": {"type": "integer"},
        "region": {"type": "text", "tag": "category"},
        "note": {"type": "text", "tag": "free_text"},
    }
}


@pytest.fixture
def server(tmp_path: Path) -> Iterator[tuple[int, str]]:
    """PostgreSQL behind TLS as `HOST`: the port, and the CA's certificate."""
    certificate, key = _certificate(tmp_path, HOST)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    postgres = urlsplit(_DSN)
    address = (postgres.hostname or "localhost", postgres.port or 5432)

    def one(conn: socket.socket) -> None:
        with conn, contextlib.suppress(OSError):
            conn.recv(8)  # SSLRequest
            conn.sendall(b"S")
            # A TLS connection is not for two threads at once, so one thread carries both ways.
            with (
                context.wrap_socket(conn, server_side=True) as secure,
                socket.create_connection(address) as inner,
            ):
                secure.settimeout(0.01)
                inner.settimeout(0.01)
                while True:
                    for a, b in ((secure, inner), (inner, secure)):
                        with contextlib.suppress(TimeoutError):
                            data = a.recv(65536)
                            if not data:
                                return
                            b.sendall(data)

    with socket.create_server(("127.0.0.1", 0)) as listener:

        def serve() -> None:
            with contextlib.suppress(OSError):
                while True:
                    threading.Thread(target=one, args=(listener.accept()[0],), daemon=True).start()

        threading.Thread(target=serve, daemon=True).start()
        yield listener.getsockname()[1], certificate.read_text()
        listener.shutdown(socket.SHUT_RDWR)


class Gateway:
    """The app with a model that always proposes `sql`, and one source of our company's."""

    def __init__(self, store: SourceStore, database: Database) -> None:  # noqa: F811
        self.store, self.database = store, database
        self.sql = "SELECT id, region FROM public.orders"
        self.prompts: list[str] = []
        self.before_reply: Callable[[], object] = lambda: None
        self.reply: Callable[[], str] | None = None  # instead of `sql`
        self.audit = Memory()
        self.sources = WorkspaceSources(store)
        self.settings = DataGatewaySettings(_env_file=None)  # type: ignore[call-arg]
        self.client = TestClient(
            create_app(
                self.settings,
                verifier=Verifier(
                    service_token=SERVICE_TOKEN,
                    issuer=ISSUER,
                    keys=StaticKeys(),
                    deletion_key=DELETION_PUBLIC_PEM,
                ),
                sources={"acme": ACME},
                audit_sink=self.audit,
                engine=Baseline(self._complete),
                workspaces=self.sources,
            ),
            raise_server_exceptions=False,
        )
        self.source_id = ""
        self.add_for: Callable[[Workspace], str] = lambda _: ""  # a source that is on

    def _complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        self.before_reply()
        if self.reply is not None:
            return self.reply()
        return json.dumps({"action": "sql", "sql": self.sql, "terms": [], "values": []})

    def change(self, what: str, *values: object) -> None:
        self.database.admin(
            f"UPDATE gateway_sources.sources SET {what}, version = version + 1"  # noqa: S608
            " WHERE source_id = %s",
            *values,
            self.source_id,
        )

    def post(
        self,
        tool: str,
        body: dict[str, object],
        company: WorkspaceMembership = OURS,
        scopes: set[str] = ALL_TOOLS,
    ) -> dict[str, Any]:
        sent = headers(scopes, company=company, for_workspace=True)
        return self.client.post(f"/v1/{tool}", json=body, headers=sent).json()  # type: ignore[no-any-return]

    def ask(self, company: WorkspaceMembership = OURS, **more: object) -> dict[str, Any]:
        body = {"source_id": self.source_id, "question": "Which orders are there?", **more}
        return self.post("ask", body, company)

    def delete_all(self, company: uuid.UUID) -> dict[str, Any]:
        path, sent = "/v1/delete_workspace_sources", deletion(company)
        found: dict[str, Any] = self.client.post(path, json={}, headers=sent).json()
        return {k: v for k, v in found.items() if v is not None and k != "contract_version"}

    def rows(self) -> str:
        with psycopg.connect(self.database.admin_dsn) as conn:
            return str(conn.execute("SELECT s::text FROM gateway_sources.sources s").fetchall())

    def listed(self, company: WorkspaceMembership = OURS) -> list[str]:
        found = self.post("list_sources", {}, company, {*user("acme_mortgage_lead")})
        return [source["source_id"] for source in found["sources"]]


@pytest.fixture
def gateway(
    plain: Shop,  # noqa: F811
    database: Database,  # noqa: F811
    server: tuple[int, str],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Gateway]:
    port, ca = server
    monkeypatch.setattr(
        Destination, "dial", lambda _: socket.create_connection(("127.0.0.1", port), 5)
    )
    monkeypatch.setattr(contained, "_resting", contained._Resting())
    plain.admin("GRANT SELECT (note) ON orders TO {login}")
    made = Gateway(database.store({"k1": A}, "k1"), database)

    def add_for(owner: Workspace) -> str:
        source_id = made.store.add(
            owner,
            title="Shop",
            host=HOST,
            port=5432,
            dbname=plain.database,
            username=plain.login,
            ca_pem=ca,
            password=SecretStr(_PASSWORD),
            most=10,
        )
        assert source_id is not None
        database.admin(
            "UPDATE gateway_sources.sources SET state = 'on', tables = %s::jsonb,"
            " version = version + 1 WHERE source_id = %s",
            json.dumps(TABLES),
            source_id,
        )
        return source_id

    made.add_for = add_for
    made.source_id = add_for(Workspace(company_id=str(OURS.workspace_id), role="owner"))
    yield made
    made.sources.close()


def test_a_company_gets_an_answer_from_its_own_database(
    gateway: Gateway,
    plain: Shop,  # noqa: F811
) -> None:
    with structlog.testing.capture_logs() as logs:
        answer = gateway.ask()
    assert answer["status"] == "ok", answer
    assert answer["result"]["rows"] == [[1, "EAST"]]
    assert answer["explain"]["trust"] == "exploratory"
    assert answer["governance"]["executed_as"] == "workspace"
    assert answer["governance"]["row_limited"] is False  # everyone in it sees the same rows
    record = gateway.audit.records[-1]
    assert (record.role, record.source_id) == ("workspace", gateway.source_id)
    assert record.workspace_id == str(OURS.workspace_id)
    everything = f"{answer} {gateway.prompts} {gateway.audit.records} {logs}"
    for hidden in (plain.login, plain.database, HOST, _PASSWORD):
        assert hidden not in everything
    prompt = gateway.prompts[-1]
    assert "already limits" not in prompt and "note" not in prompt.split("Certified")[0]


def test_the_stored_spelling_is_taken_from_the_companys_own_rows(gateway: Gateway) -> None:
    gateway.sql = "SELECT COUNT(*) FROM public.orders WHERE region = 'easts'"
    gateway.settings.workspace_match_spelling = False
    assert gateway.ask()["reason_code"] == "not_in_data"
    gateway.settings.workspace_match_spelling = True  # the default
    answer = gateway.ask()
    assert answer["result"]["rows"] == [[1]]
    assert "'EAST'" in answer["explain"]["sql"]
    assert "EAST" not in str(gateway.prompts)  # the model that writes SQL is shown no value


def test_a_companys_full_name_is_taken_from_the_companys_own_rows(
    gateway: Gateway,
    plain: Shop,  # noqa: F811
) -> None:
    plain.admin("UPDATE public.orders SET region = 'EAST Holdings, Inc' WHERE id = 1")
    gateway.sql = "SELECT COUNT(*) FROM public.orders WHERE region = 'East'"
    gateway.settings.workspace_match_names = False
    assert gateway.ask()["reason_code"] == "not_in_data"
    gateway.settings.workspace_match_names = True  # the default
    assert "'EAST Holdings, Inc'" in gateway.ask()["explain"]["sql"]


def test_only_a_listed_columns_values_go_to_the_model(
    gateway: Gateway,
    plain: Shop,  # noqa: F811
) -> None:
    text = {"type": "text", "tag": "category"}
    listed = {**text, "listed": True}
    plain.admin("UPDATE public.orders SET note = E'a \"quoted\"\\nnote\\u2028'")

    gateway.settings.workspace_list_values = True

    def prompt(region: dict[str, object], note: dict[str, object]) -> str:
        columns = {"id": {"type": "integer"}, "region": region, "note": note}
        gateway.change("tables = %s::jsonb", json.dumps({"public.orders": columns}))
        assert gateway.ask()["status"] == "ok"
        return gateway.prompts[-1]

    assert "EAST" not in (without := prompt(text, text)) and "-- every value" not in without
    seen = prompt(listed, text)
    assert 'region text  -- every value: ["EAST"]' in seen and "quoted" not in seen
    assert '["a \\"quoted\\"\\nnote\\u2028"]' in prompt(text, listed)  # cannot end its own line

    gateway.settings.workspace_list_values = False
    assert prompt(listed, text) == without
    gateway.settings.workspace_list_values = True

    plain.admin(
        "INSERT INTO public.orders (id, region)"
        " SELECT 1000 + n, 'region ' || n FROM generate_series(1, 1000) n"
    )
    assert prompt(listed, text) == without  # 1001 values: a part would be taken for all


def test_listed_values_are_audited_when_kept_and_a_busy_database_says_so(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    region = {"type": "text", "tag": "category", "listed": True}
    gateway.settings.workspace_list_values = True
    gateway.change("tables = %s::jsonb", json.dumps({"public.orders": {"region": region}}))
    gateway.sql = "SELECT 1"
    for _ in range(2):  # the second time from memory
        gateway.ask()
        assert "EAST" in gateway.prompts[-1]
        assert gateway.audit.records[-1].tables == ("public.orders",)

    def busy(*_: object, **__: object) -> None:
        raise ExecutionBusy

    monkeypatch.setattr("neuron_agent.data_gateway.workspaces.valuecheck.every_value", busy)
    gateway.change("title = 'Other'")
    assert gateway.ask()["reason_code"] == "timeout"


@pytest.mark.parametrize(
    ("kind", "newest", "period", "outside"),
    [
        ("date", "'2025-12-31'", "\"order\" >= '2018-01-01' AND \"order\" < '2019-01-01'", True),
        ("date", "'2025-12-31'", 'EXTRACT(YEAR FROM "order") = 2026', True),
        (
            "date",
            "'2025-12-31'",
            "\"order\" = '2025-12-30'",
            False,
        ),  # a quiet day before the newest
        (
            "timestamp with time zone",
            "'2025-12-31 10:00Z'",
            "DATE_TRUNC('month', \"order\") = '2026-02-01'",
            True,
        ),
        (
            "timestamp with time zone",
            "now() - interval '1 day'",
            '"order" >= CURRENT_DATE + 1',
            False,
        ),
    ],
)
def test_a_period_outside_the_companys_own_rows_is_not_answered_with_zero(
    gateway: Gateway,
    plain: Shop,  # noqa: F811
    kind: str,
    newest: str,
    period: str,
    outside: bool,
) -> None:
    columns = {"id": {"type": "integer"}, "order": {"type": kind}}
    plain.admin(
        f"ALTER TABLE public.orders ADD \"order\" {kind} DEFAULT '2025-01-01'",
        f'INSERT INTO public.orders (id, "order") VALUES (2, {newest})',  # noqa: S608
    )
    gateway.change("tables = %s::jsonb", json.dumps({"public.orders": columns}))
    gateway.sql = f"SELECT COUNT(*) FROM public.orders WHERE {period}"  # noqa: S608
    gateway.settings.workspace_check_dates = False
    assert gateway.ask()["result"]["rows"] == [[0]]
    gateway.settings.workspace_check_dates = True  # the default
    assert gateway.ask().get("reason_code") == ("not_in_data" if outside else None)


def test_a_value_in_another_column_is_asked_for_once_more(gateway: Gateway) -> None:
    gateway.change(
        "tables = %s::jsonb",
        json.dumps(
            {
                "public.orders": {
                    "id": {"type": "integer"},
                    "region": {"type": "text", "tag": "category"},
                    "note": {"type": "text", "tag": "category"},
                }
            }
        ),
    )
    gateway.sql = "SELECT COUNT(*) FROM public.orders WHERE note = 'easts'"
    gateway.settings.workspace_other_columns = False
    assert gateway.ask()["reason_code"] == "not_in_data"
    assert len(gateway.prompts) == 1
    gateway.settings.workspace_other_columns = True  # the default
    gateway.before_reply = lambda: setattr(
        gateway,
        "sql",
        gateway.sql if len(gateway.prompts) == 2 else gateway.sql.replace("note", "region"),
    )
    assert gateway.ask()["result"]["rows"] == [[1]]
    assert "public.orders.region" in gateway.prompts[-1]
    assert "EAST" not in str(gateway.prompts)


def test_a_refused_question_is_asked_once_more_when_the_data_holds_its_words(
    gateway: Gateway,
) -> None:
    refusal = '{"action": "refuse", "reason": "not_in_data"}'
    answer = json.dumps(
        {
            "action": "sql",
            "sql": "SELECT COUNT(*) FROM public.orders WHERE region = 'east'",
            "terms": [],
            "values": [],
        }
    )
    gateway.reply = lambda: refusal if len(gateway.prompts) % 2 else answer
    question = "How many orders in the east?"
    gateway.settings.workspace_question_words = False
    assert gateway.ask(question=question)["reason_code"] == "not_in_data"
    assert len(gateway.prompts) == 1
    gateway.prompts.clear()
    gateway.settings.workspace_question_words = True  # the default
    assert gateway.ask(question=question)["result"]["rows"] == [[1]]
    assert 'public.orders.region: "east"' in gateway.prompts[-1]
    assert "EAST" not in str(gateway.prompts)


@pytest.mark.parametrize(
    "rejected",
    [
        "SELECT region, COUNT(*) AS n FROM public.orders",  # by the database, in the child
        "SELECT AGE(CURRENT_DATE) AS n FROM public.orders",  # by the validator
    ],
)
def test_a_companys_rejected_sql_is_put_right_once(gateway: Gateway, rejected: str) -> None:
    right = "SELECT COUNT(*) AS n FROM public.orders"
    gateway.sql = rejected
    refused = gateway.ask()
    assert refused["status"] != "ok"
    assert len(gateway.prompts) == 2
    assert "The only functions allowed are: SUM, COUNT" in gateway.prompts[1]
    gateway.before_reply = lambda: setattr(
        gateway, "sql", right if len(gateway.prompts) % 2 == 0 else rejected
    )
    assert gateway.ask()["status"] == "ok"
    assert len(gateway.prompts) == 4


def test_only_the_company_sees_it_and_no_operator_source(gateway: Gateway) -> None:
    assert gateway.listed() == [gateway.source_id]
    assert gateway.listed(THEIRS) == []
    unknown = {**gateway.ask(THEIRS), "query_id": ""}
    kept, gateway.source_id = gateway.source_id, "ws_" + "0" * 32
    assert {**gateway.ask(THEIRS), "query_id": ""} == unknown
    assert unknown["reason_code"] == "source_forbidden"
    gateway.source_id = kept
    for tool, more in (("search_semantics", {"query": "x"}), ("query_metric", {"metric": "m"})):
        body = {"source_id": gateway.source_id, **more}
        assert gateway.post(tool, body)["status"] == "disabled"
        assert gateway.post(tool, body, THEIRS)["reason_code"] == "source_forbidden"
    acme = {"source_id": "acme", "question": "q"}
    refused = gateway.post("ask", acme, scopes=user("acme_mortgage_lead"))
    assert refused["reason_code"] == "source_forbidden"
    # And an operator's caller does not reach the company's.
    operator = {
        "source_id": gateway.source_id,
        "question": "q",
    }
    sent = headers(user("acme_mortgage_lead"))
    reply = gateway.client.post("/v1/ask", json=operator, headers=sent).json()
    assert reply["reason_code"] == "source_forbidden"


def test_a_change_works_at_the_next_call(gateway: Gateway) -> None:
    assert gateway.ask()["status"] == "ok"
    gateway.change("state = 'off'")
    assert gateway.ask()["status"] == "disabled"
    assert gateway.listed() == []
    gateway.change(
        "state = 'on', tables = %s::jsonb",
        json.dumps({"public.orders": {"id": {"type": "integer"}}}),
    )
    assert gateway.ask()["status"] == "no_answer"  # `region` is no longer shown
    gateway.change("tables = %s::jsonb", json.dumps(TABLES))
    assert gateway.ask()["status"] == "ok"
    gateway.change("host = 'other.customer.test'")  # not where the password may go
    assert gateway.ask()["status"] == "error"
    gateway.change("host = %s", HOST)
    assert gateway.ask()["status"] == "ok"
    assert gateway.store.delete(Workspace(company_id=str(OURS.workspace_id)), gateway.source_id)
    assert gateway.ask()["reason_code"] == "source_forbidden"
    assert not gateway.sources._kept


@pytest.mark.parametrize("change", ["state = 'off'", "title = 'Other'", None])
def test_a_running_question_runs_nothing_after_a_change(
    gateway: Gateway, change: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert gateway.ask()["status"] == "ok"
    ran: list[str] = []
    ask = contained._Child.ask

    def counted(self: contained._Child, operation: str, *args: Any) -> Any:
        ran.append(operation)
        return ask(self, operation, *args)

    monkeypatch.setattr(contained._Child, "ask", counted)

    def now() -> None:
        if change is not None:
            gateway.change(change)
        else:
            gateway.store.delete(Workspace(company_id=str(OURS.workspace_id)), gateway.source_id)

    gateway.before_reply = now  # while the model writes the SQL
    assert gateway.ask()["status"] == "error"
    assert ran == []


def test_the_check_on_the_users_words_is_made_again_after_a_change(gateway: Gateway) -> None:
    def calls() -> int:
        before = len(gateway.prompts)
        assert gateway.ask(user_message="orders please")["status"] == "ok"
        return len(gateway.prompts) - before

    assert calls() == 2
    assert calls() == 1  # the verdict was kept
    gateway.change("title = 'Shop 2'")
    assert calls() == 2


def test_a_column_whose_type_changed_is_hidden(
    gateway: Gateway,
    plain: Shop,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(workspaces, "TYPES_SECONDS", 0.0)
    gateway.sql = "SELECT id FROM public.orders"
    assert gateway.ask()["status"] == "ok"
    plain.admin("ALTER TABLE orders ALTER id TYPE text")
    assert gateway.ask()["status"] == "no_answer"
    assert "  id " not in gateway.prompts[-1]
    gateway.sql = "SELECT region FROM public.orders"
    assert gateway.ask()["status"] == "ok"
    plain.admin("DROP TABLE orders")
    assert gateway.ask()["status"] == "disabled"


def test_a_login_with_a_dot_and_a_database_with_capitals_work(
    gateway: Gateway,
    plain: Shop,  # noqa: F811
) -> None:
    login, name = f"{plain.login}.ref", f"{plain.database}-Main"
    with psycopg.connect(_DSN, autocommit=True) as admin:
        for old, new, kind in (
            (plain.login, login, "ROLE"),
            (plain.database, name, "DATABASE"),
        ):
            admin.execute(
                sql.SQL("ALTER " + kind + " {} RENAME TO {}").format(  # type: ignore[arg-type]
                    sql.Identifier(old), sql.Identifier(new)
                )
            )
        # A renamed login keeps a SCRAM password.
        plain.login, plain.database = login, name
        try:
            stored = gateway.store.get(
                Workspace(company_id=str(OURS.workspace_id)), gateway.source_id
            )
            assert stored is not None
            gateway.source_id = gateway.store.add(
                Workspace(company_id=str(OURS.workspace_id)),
                title="Shop",
                host=HOST,
                port=5432,
                dbname=name,
                username=login,
                ca_pem=stored.ca_pem,
                password=SecretStr(_PASSWORD),
                most=10,
            )
            gateway.change("state = 'on', tables = %s::jsonb", json.dumps(TABLES))
            assert gateway.ask()["status"] == "ok"
        finally:
            gateway.sources.close()
            for new, old, kind in (
                (login, login.removesuffix(".ref"), "ROLE"),
                (name, name.removesuffix("-Main"), "DATABASE"),
            ):
                admin.execute(
                    sql.SQL("ALTER " + kind + " {} RENAME TO {}").format(  # type: ignore[arg-type]
                        sql.Identifier(new), sql.Identifier(old)
                    )
                )


def test_a_store_that_is_down_stops_only_workspace_sources(gateway: Gateway) -> None:
    gateway.store.close()
    assert gateway.ask()["status"] == "error"
    assert gateway.post("list_sources", {})["status"] == "error"
    reply = gateway.client.post(
        "/v1/list_sources", json={}, headers=headers(user("acme_mortgage_lead"))
    ).json()
    assert [source["source_id"] for source in reply["sources"]] == ["acme"]


def test_readiness_never_connects_to_a_workspaces_source(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    def dialled(_: Destination) -> socket.socket:
        raise AssertionError

    monkeypatch.setattr(Destination, "dial", dialled)
    assert gateway.client.get("/health/ready").status_code == 200
    assert not gateway.sources._kept


def test_an_unused_source_keeps_no_password_in_memory(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workspaces, "KEPT_SECONDS", 2.0)
    assert gateway.ask()["status"] == "ok"
    executor = gateway.sources._kept[gateway.source_id].executor
    gateway.ask(THEIRS)  # another company's question does not close it
    assert not executor._closed
    time.sleep(3.5)
    assert executor._closed and not gateway.sources._kept
    assert gateway.sources._sweeper is None
    assert gateway.ask()["status"] == "ok"


def test_a_row_that_cannot_be_used_is_an_error_with_a_log(gateway: Gateway) -> None:
    gateway.change("tables = '{}'")
    with structlog.testing.capture_logs() as logs:
        assert gateway.ask()["status"] == "error"
    assert [e["event"] for e in logs if e["log_level"] == "error"] == [
        "data_gateway_source_unusable"
    ]


def test_a_year_the_sql_leaves_out_is_refused_unless_switched_off(gateway: Gateway) -> None:
    """#1020, A14: on by default for the databases that companies connect."""
    gateway.sql = "SELECT COUNT(*) FROM public.orders"
    question = "How many orders were there in 2025?"
    assert gateway.ask(question=question)["reason_code"] == "validation_failed"
    gateway.settings.workspace_check_years = False
    assert gateway.ask(question=question)["status"] == "ok"
