"""One audit record per call, and no question, SQL or row text in it (DG-01.13, #690)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import structlog
from fastapi.testclient import TestClient
from tests.data_gateway_support import (
    ACME,
    ISSUER,
    SERVICE_TOKEN,
    StaticKeys,
    headers,
    user,
)

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway import audit, validator, valuecheck
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.audit import Record, sql_hash, subject_hash
from neuron_agent.data_gateway.auth import Verifier
from neuron_agent.data_gateway.contract import ReasonCode, Status

MARKER = "MARKER-7f3a payroll of the CFO"  # must never be logged or stored


class Memory:
    def __init__(self, fail: bool = False) -> None:
        self.records: list[Record] = []
        self.fail = fail

    def write(self, record: Record) -> None:
        if self.fail:
            raise ConnectionError(MARKER)
        self.records.append(record)


def _client(sink: Memory) -> TestClient:
    settings = DataGatewaySettings(_env_file=None)  # type: ignore[call-arg]
    verifier = Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys())
    app = create_app(
        settings, verifier=verifier, sources={"acme": ACME}, executors={}, audit_sink=sink
    )
    return TestClient(app, raise_server_exceptions=False, follow_redirects=False)


LEAD = user("acme_mortgage_lead")
ASK = {"source_id": "acme", "question": MARKER}


@pytest.mark.parametrize(
    ("path", "body", "scopes", "status", "reason"),
    [
        ("/v1/list_sources", {}, LEAD, Status.OK, None),
        ("/v1/ask", ASK, LEAD, Status.DISABLED, ReasonCode.FEATURE_DISABLED),
        (
            "/v1/query_metric",
            {"source_id": "acme", "metric": "x"},
            LEAD,
            Status.DISABLED,
            ReasonCode.FEATURE_DISABLED,
        ),
        (
            "/v1/search_semantics",
            {"source_id": "acme", "query": MARKER},
            LEAD,
            Status.DISABLED,
            ReasonCode.FEATURE_DISABLED,
        ),
        ("/v1/ask", ASK, user(None), Status.DENIED, ReasonCode.NO_DATA_ROLE),
        ("/v1/ask", ASK, {"data:source.acme"}, Status.DENIED, ReasonCode.TOOL_FORBIDDEN),
        ("/v1/ask", {**ASK, "source_id": "nope"}, LEAD, Status.DENIED, ReasonCode.SOURCE_FORBIDDEN),
        ("/v1/ask", {**ASK, "max_rows": 999}, LEAD, Status.ERROR, ReasonCode.INVALID_REQUEST),
        ("/v1/ask", None, LEAD, Status.ERROR, ReasonCode.INVALID_REQUEST),
        ("/v1/no_such_tool", ASK, LEAD, Status.ERROR, ReasonCode.INVALID_REQUEST),
        ("/v1/ask/", ASK, LEAD, Status.ERROR, ReasonCode.INVALID_REQUEST),
        ("/v1/ask", ASK, None, Status.DENIED, ReasonCode.UNAUTHENTICATED),
    ],
)
def test_every_call_leaves_exactly_one_record_and_no_text(
    path: str,
    body: dict[str, object] | None,
    scopes: set[str] | None,
    status: Status,
    reason: ReasonCode | None,
) -> None:
    sink = Memory()
    sent = headers(scopes) if scopes is not None else {"Authorization": "Bearer wrong"}
    with structlog.testing.capture_logs() as logs:
        if body is None:
            _client(sink).post(path, content=b"{not json " + MARKER.encode(), headers=sent)
        else:
            _client(sink).post(path, json=body, headers=sent)
    assert len(sink.records) == 1
    record = sink.records[0]
    assert (record.status, record.reason_code) == (status, reason)
    assert len(record.query_id) == 32
    assert record.duration_ms >= 0
    assert (record.subject_hash is None) == (scopes is None)
    events = [e for e in logs if e.get("event") == "data_gateway_call"]
    assert len(events) == 1
    assert events[0]["query_id"] == record.query_id
    scanned = json.dumps(logs, default=str) + json.dumps(record.fields(), default=str)
    assert "MARKER-7f3a" not in scanned
    assert "user-1" not in scanned


def test_a_record_names_the_source_and_role_only_once_permitted() -> None:
    sink = Memory()
    client = _client(sink)
    client.post("/v1/ask", json={**ASK, "source_id": "nope"}, headers=headers(LEAD))
    client.post("/v1/ask", json=ASK, headers=headers(LEAD))
    forbidden, permitted = sink.records
    assert (forbidden.source_id, forbidden.role) == (None, None)
    assert (permitted.source_id, permitted.role) == ("acme", "acme_mortgage_lead")
    assert permitted.tool == "ask"
    assert permitted.subject_hash == forbidden.subject_hash


def test_no_record_means_no_answer() -> None:
    with structlog.testing.capture_logs() as logs:
        reply = _client(Memory(fail=True)).post("/v1/list_sources", json={}, headers=headers(LEAD))
    assert reply.status_code == 503
    assert reply.json() == {
        "contract_version": "1.1",
        "status": "error",
        "reason_code": "internal",
    }
    assert "MARKER-7f3a" not in json.dumps(logs, default=str)


def test_health_is_not_audited() -> None:
    sink = Memory()
    _client(sink).get("/health/live")
    assert sink.records == []


def test_hashes_are_keyed_and_fixed_length() -> None:
    key = b"a" * 32
    assert subject_hash("idp", "user-1", key) != subject_hash("idp", "user-1", b"b" * 32)
    assert subject_hash("idp", "user-1", key) != subject_hash("other-idp", "user-1", key)
    assert len(subject_hash("idp", "user-1", key)) == 64 == len(sql_hash("SELECT 1"))


class _Crashing:
    def search(self, query: str, limit: int) -> list[object]:
        raise RuntimeError(MARKER)


def test_a_crash_is_recorded_as_an_error_and_leaks_nothing() -> None:
    sink = Memory()
    settings = DataGatewaySettings(_env_file=None)  # type: ignore[call-arg]
    verifier = Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys())
    app = create_app(
        settings,
        verifier=verifier,
        sources={"acme": ACME},
        executors={},
        semantic={"acme": _Crashing()},  # type: ignore[dict-item]
        audit_sink=sink,
    )
    with structlog.testing.capture_logs() as logs:
        reply = TestClient(app, raise_server_exceptions=False).post(
            "/v1/search_semantics", json={"source_id": "acme", "query": "x"}, headers=headers(LEAD)
        )
    assert reply.status_code == 500
    assert "MARKER" not in reply.text
    assert [(r.status, r.reason_code) for r in sink.records] == [
        (Status.ERROR, ReasonCode.INTERNAL)
    ]
    assert "MARKER-7f3a" not in json.dumps(logs, default=str)


def test_a_cancelled_call_still_leaves_one_record() -> None:
    import anyio

    from neuron_agent.data_gateway.app import _audited

    sink = Memory()
    middleware = _audited(sink)

    class _State:
        pass

    class _Url:
        path = "/v1/ask"

    class _Request:
        url = _Url()
        state = _State()

    async def cancelled(_: object) -> None:
        raise anyio.get_cancelled_exc_class()

    async def run() -> None:
        request = _Request()
        with pytest.raises(anyio.get_cancelled_exc_class()):
            await middleware(request, cancelled)

    anyio.run(run)
    assert [(r.status, r.reason_code) for r in sink.records] == [
        (Status.ERROR, ReasonCode.INTERNAL)
    ]


@pytest.mark.parametrize(
    "dsn",
    [
        "host=db dbname=audit password=x",
        "host=db dbname=audit passfile=/tmp/p",
        "service=audit",
        "host=db dbname=audit sslmode=require",
    ],
)
def test_the_audit_dsn_names_no_password_and_verifies_tls(dsn: str) -> None:
    from pydantic import SecretStr

    from neuron_agent.data_gateway.audit import PostgresSink

    with pytest.raises(ValueError, match="password|certificate"):
        PostgresSink(dsn, SecretStr("y"), verify_tls=True)


def test_the_audit_holds_every_table_one_question_can_read() -> None:
    """The statement's tables plus one per value-check lookup fit `audit.sql`'s bound."""
    schema = (Path(__file__).resolve().parents[2] / "deploy/data_gateway/audit.sql").read_text()
    assert f"CHECK (cardinality(tables) <= {audit.MAX_TABLES})" in schema
    lookups = valuecheck.MAX_LOOKUPS + valuecheck.MAX_EVERY_LITERAL_LOOKUPS  # engine `t4`: both
    assert validator.MAX_TABLES + lookups <= audit.MAX_TABLES


def test_the_audit_database_takes_every_tool() -> None:
    """Without this a change is made, its record refused, and the caller told that it failed."""
    schema = (Path(__file__).resolve().parents[2] / "deploy/data_gateway/audit.sql").read_text()
    lists = re.findall(r"CHECK \(tool IN \((.*?)\)\)", schema, re.DOTALL)
    assert len(lists) == 2
    for one in lists:
        assert set(re.findall(r"'(\w+)'", one)) == audit.TOOLS | {"other"}
