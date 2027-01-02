"""The source registry, login passwords and readiness (DG-01.07, #684), without a database."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict
from pydantic import SecretStr, ValidationError
from structlog.testing import capture_logs
from tests.data_gateway_support import ACME, audit_ready, gateway

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway import main, onboard, validator
from neuron_agent.data_gateway.app import _executors, create_app
from neuron_agent.data_gateway.executor import (
    HARDENED_SECONDS,
    ExecutionTimeout,
    Executor,
    NotHardened,
)
from neuron_agent.data_gateway.sources import Egress, SourceConfig, load_sources

REGISTRY = Path(__file__).resolve().parents[2] / "deploy" / "acme" / "sources.json"
DATABASE = {"host": "db", "dbname": "acme"}


def _connected(**changes: Any) -> dict[str, Any]:
    return {
        "source_id": "acme",
        "title": "Acme",
        "description": "",
        "roles": {"analyst": "acme_analyst"},
        "database": DATABASE,
        "logins": {"acme_analyst": "acme_login_analyst"},
        "tables": {"acme.complaints": {"complaint_id": {"type": "bigint"}}},
        **changes,
    }


def _settings(**values: Any) -> DataGatewaySettings:
    return DataGatewaySettings(_env_file=None, **values)  # type: ignore[call-arg]


def test_the_shipped_acme_registry_loads_with_safe_defaults() -> None:
    acme = load_sources(REGISTRY)["acme"]
    assert acme.database is not None
    assert acme.database.sslmode == "verify-full"
    assert acme.egress is Egress.SCHEMA_ONLY
    assert set(acme.roles.values()) == set(acme.logins)
    complaints = acme.catalog().tables["acme.complaints"]
    assert complaints["zip_code"].tag is validator.Tag.PII


@pytest.mark.parametrize(
    "changes",
    [
        {"logins": {}},  # a data role with no login of its own
        {"roles": {}, "logins": {}},  # nothing could connect, so nothing would be checked
        {"tables": {}},
        {"tables": {"complaints": {"x": {"type": "int"}}}},  # unqualified table
        {"roles": {"analyst": "Acme Analyst"}},
        {"roles": {"lead.east": "acme_analyst"}},  # a dot makes a role scope ambiguous
        {"roles": {"": "acme_analyst"}},
        {"logins": {"acme_analyst": "login; DROP"}},
        {"database": {**DATABASE, "sslmode": "allow"}},
        {"statement_timeout_ms": 0},
        {"egress": "everything"},
        {"full_view": {"acme_other": []}},  # not a data role of the source
        {"full_view": {"acme_analyst": ["acme.pay"]}},  # not a table of the source
        {"password": "in the file"},
        {"source_id": "a__b"},  # secret files are `<source_id>__<login>`
        {"logins": {"acme_analyst": "b__c"}},
    ],
)
def test_incomplete_or_unsafe_sources_are_refused(changes: dict[str, Any]) -> None:
    connected = _connected(**changes)
    with pytest.raises(ValidationError):
        SourceConfig.model_validate(connected)


def test_a_role_is_taken_to_miss_rows_unless_the_file_says_it_sees_them_all() -> None:
    tables = {"acme.complaints": {"id": {"type": "int"}}, "acme.pay": {"id": {"type": "int"}}}
    full = {"acme_analyst": ["acme.complaints"]}
    source = SourceConfig.model_validate(_connected(tables=tables, full_view=full))
    assert not source.row_limited("acme_analyst", ["acme.complaints"])
    assert source.row_limited("acme_analyst", ["acme.complaints", "acme.pay"])
    assert source.row_limited("acme_other", ["acme.complaints"])
    assert SourceConfig.model_validate(_connected()).row_limited(
        "acme_analyst", ["acme.complaints"]
    )


def test_nobody_misses_rows_in_a_workspaces_own_database() -> None:
    """Everyone asks through one login, so "only the records you can see" would be untrue."""
    source = SourceConfig.model_construct(shared_login=True, full_view={})
    assert not source.row_limited("workspace", ["shop.orders"])


def test_passwords_come_only_from_secret_files(tmp_path: Path) -> None:
    (tmp_path / "acme__acme_login_analyst").write_text("from-file\n")
    (tmp_path / "acme__acme_login_empty").write_text("\n")
    settings = _settings(secrets_dir=tmp_path)
    password = settings.login_password("acme", "acme_login_analyst")
    assert password is not None
    assert password.get_secret_value() == "from-file"
    assert "from-file" not in repr(password)
    assert settings.login_password("acme", "acme_login_empty") is None
    assert settings.login_password("acme", "acme_login_other") is None
    assert _settings().login_password("acme", "acme_login_analyst") is None
    (tmp_path / "acme__acme_login_binary").write_bytes(
        b"\xff"
    )  # one source's fault: no start stops
    assert settings.login_password("acme", "acme_login_binary") is None


def test_a_source_without_a_password_leaves_the_others_working(tmp_path: Path) -> None:
    (tmp_path / "acme__acme_login_analyst").write_text("x")
    good = SourceConfig.model_validate(_connected())
    bad = SourceConfig.model_validate(_connected(source_id="shop"))
    settings = _settings(secrets_dir=tmp_path)
    with capture_logs() as logs:
        executors = _executors(settings, {"shop": bad, "acme": good})
    assert set(executors) == {"acme"}
    assert [entry["source_id"] for entry in logs] == ["shop"]
    # A gateway left with no source that works is not ready.
    app = create_app(settings, sources={"shop": bad})
    assert TestClient(app).get("/health/ready").status_code == 503


def test_each_source_checks_the_server_against_its_own_ca(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = _connected(database={**DATABASE, "ca_file": "certs/shop.crt"}, source_id="shop")
    registry = tmp_path / "sources.json"
    registry.write_text(json.dumps({"sources": [own, _connected()]}))
    sent: list[str] = []
    monkeypatch.setattr(psycopg, "connect", lambda conninfo, **_: sent.append(conninfo))
    for source in load_sources(registry).values():
        Executor(source, {"acme_login_analyst": SecretStr("x")})._connect("acme_login_analyst")
    shop, acme = (conninfo_to_dict(conninfo) for conninfo in sent)
    assert shop["sslrootcert"] == str(tmp_path / "certs" / "shop.crt")
    assert shop["sslmode"] == "verify-full"
    assert "sslrootcert" not in acme


@pytest.mark.parametrize("sslmode", ["disable", "require", "verify-ca"])
def test_production_sources_must_verify_the_database_certificate(
    sslmode: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("APP_DATA_GATEWAY_ENV", "production")
    (tmp_path / "acme__acme_login_analyst").write_text("x")
    source = SourceConfig.model_validate(_connected(database={**DATABASE, "sslmode": sslmode}))
    settings = _settings(
        **audit_ready(tmp_path),
        service_token="s" * 32,
        assertion_issuer="https://neuron.example.test",
        assertion_jwks_url="https://neuron.example.test/.well-known/jwks.json",
    )
    with pytest.raises(ValueError, match="certificate"):
        create_app(settings, sources={"acme": source})


def _statement(source_id: str = "acme") -> validator.ValidatedSql:
    catalog = SourceConfig.model_validate(_connected()).catalog()
    verdict = validator.validate(
        "SELECT complaint_id FROM acme.complaints", catalog, max_rows=5, source_id=source_id
    )
    assert verdict.statement is not None
    return verdict.statement


def test_only_the_validator_makes_validated_sql_for_one_source() -> None:
    with pytest.raises(TypeError):
        validator.ValidatedSql("DELETE FROM acme.complaints", "acme", b"forged")
    executor = Executor(
        SourceConfig.model_validate(_connected()), {"acme_login_analyst": SecretStr("x")}
    )
    altered = _statement()
    altered.sql = "DELETE FROM acme.complaints"
    for statement in ("SELECT 1", _statement("payroll"), altered):
        with pytest.raises(TypeError):
            executor.run(statement, role="acme_analyst", max_rows=1)  # type: ignore[arg-type]


class _Conn:
    """Records what the executor sends, in order."""

    def __init__(self, fail_on: str | None = None) -> None:
        self.sent: list[str] = []
        self.read_only = False
        self.autocommit = False
        self.closed = self.broken = False
        self.fail_on = fail_on

    def close(self) -> None:
        self.closed = True
        self.sent.append("CLOSE")

    def __enter__(self) -> _Conn:
        return self

    def __exit__(self, *_: object) -> None:
        self.sent.append("CLOSE")

    def execute(self, query: Any) -> None:
        text = query if isinstance(query, str) else query.as_string()
        self.sent.append(text)

    def cursor(self, name: str) -> _Conn:
        self.sent.append(f"CURSOR {name}")
        return self

    def fetchmany(self, size: int) -> list[tuple[int]]:
        return [(n,) for n in range(size)]

    description = [type("D", (), {"name": "complaint_id"})()]

    def rollback(self) -> None:
        self.sent.append("ROLLBACK")


def _recording(monkeypatch: pytest.MonkeyPatch, conn: _Conn) -> Executor:
    executor = Executor(
        SourceConfig.model_validate(_connected()), {"acme_login_analyst": SecretStr("x")}
    )
    monkeypatch.setattr(executor, "_connect", lambda login: conn)
    # Found hardened already: the catalog check runs against Postgres (integration tests).
    executor._hardened["acme_analyst"] = time.monotonic()
    original = conn.execute

    def execute(query: Any, prepare: bool | None = None) -> None:
        text = query if isinstance(query, str) else query.as_string()
        if text.startswith("SELECT q.* FROM (\n"):
            # The validated text, unchanged, inside the row guard.
            assert f"\n{_statement().sql}\n) AS q WHERE" in text
            assert "octet_length(ROW(q.*)::text) <=" in text
            conn.sent.append("STATEMENT")
            if conn.fail_on == "statement":
                raise psycopg.errors.QueryCanceled()
            return
        original(query)

    monkeypatch.setattr(conn, "execute", execute)
    return executor


def test_the_transaction_sequence_and_rollback_on_every_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = _Conn()
    rows = _recording(monkeypatch, conn).run(_statement(), role="acme_analyst", max_rows=3)
    assert conn.read_only
    assert conn.sent == [
        # The role and the settings in one command, before the statement.
        'SET LOCAL ROLE "acme_analyst"; SET LOCAL search_path = pg_catalog, pg_temp;'
        " SET LOCAL standard_conforming_strings = on; SET LOCAL statement_timeout = 10000",
        "CURSOR gateway",
        "STATEMENT",
        "CLOSE",  # the cursor
        "ROLLBACK",
        "DISCARD ALL",  # a fresh session's state; the connection is kept (DG-03)
    ]
    assert (len(rows.rows), rows.truncated) == (3, True)
    capped = _Conn()
    small = _recording(monkeypatch, capped).run(
        _statement(), role="acme_analyst", max_rows=50, max_bytes=3
    )
    assert small.truncated
    assert "ROLLBACK" in capped.sent
    slow = _Conn(fail_on="statement")
    recording = _recording(monkeypatch, slow)
    statement = _statement()
    with pytest.raises(ExecutionTimeout):
        recording.run(statement, role="acme_analyst", max_rows=3)
    assert slow.sent[-2:] == ["ROLLBACK", "DISCARD ALL"]


def test_a_role_found_hardened_is_checked_again_once_the_check_is_old(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = _recording(monkeypatch, _Conn())
    executor._hardened.clear()
    now, found, checks = [1000.0], [True], [0]

    def is_hardened(_: object) -> bool:
        checks[0] += 1
        return found[0]

    monkeypatch.setattr("neuron_agent.data_gateway.executor.time.monotonic", lambda: now[0])
    monkeypatch.setattr(executor, "_is_hardened", is_hardened)

    def run() -> object:
        return executor.run(_statement(), role="acme_analyst", max_rows=3)

    run()
    now[0] += HARDENED_SECONDS
    run()
    assert checks[0] == 1  # still trusted
    found[0] = False  # row security switched off since
    now[0] += 1
    with pytest.raises(NotHardened):
        run()
    with pytest.raises(NotHardened):
        run()  # and every statement after, until a check finds it enforced again
    assert checks[0] == 3
    found[0] = True
    run()
    assert checks[0] == 4


def test_an_executor_needs_a_database_and_every_password() -> None:
    with pytest.raises(ValueError):
        Executor(ACME, {})
    config = SourceConfig.model_validate(_connected())
    with pytest.raises(ValueError):
        Executor(config, {})


class _Reachable:
    def __init__(self, ok: bool) -> None:
        self.ok = ok

    def reachable(self) -> bool:
        return self.ok


@pytest.mark.parametrize(
    ("sources", "status"),
    [((True,), 200), ((False,), 503), ((False, True), 200), ((False, False), 503)],
)
def test_ready_while_any_source_answers(sources: tuple[bool, ...], status: int) -> None:
    executors = {f"s{n}": _Reachable(ok) for n, ok in enumerate(sources)}
    app = create_app(_settings(), sources={}, executors=executors)  # type: ignore[arg-type]
    assert TestClient(app).get("/health/ready").status_code == status
    assert gateway().get("/health/ready").status_code == 200  # no connected sources


def test_a_slow_source_does_not_hold_up_readiness() -> None:
    release = threading.Event()

    class _Slow(_Reachable):
        def reachable(self) -> bool:
            return not release.wait(10)

    app = create_app(
        _settings(),
        sources={},
        executors={"slow": _Slow(False), "good": _Reachable(True)},  # type: ignore[dict-item]
    )
    started = time.monotonic()
    try:
        assert TestClient(app).get("/health/ready").status_code == 200
        assert time.monotonic() - started < 5
    finally:
        release.set()


def test_probes_of_a_hung_source_do_not_wait_behind_each_other() -> None:
    release, started = threading.Event(), threading.Event()

    class _Hung(_Reachable):
        def reachable(self) -> bool:
            started.set()
            return release.wait(10)

    app = create_app(_settings(), sources={}, executors={"hung": _Hung(False)})  # type: ignore[dict-item]
    client = TestClient(app)
    first = threading.Thread(target=client.get, args=("/health/ready",))
    first.start()
    try:
        assert started.wait(5)
        began = time.monotonic()
        assert client.get("/health/ready").status_code == 503
        assert time.monotonic() - began < 5
    finally:
        release.set()
        first.join()


@pytest.mark.parametrize("command", [["check-source"], ["draft-source", "--schema", "public"]])
def test_production_commands_send_no_password_to_an_unverified_database(
    command: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _connected(database={**DATABASE, "sslmode": "require"})
    (tmp_path / "sources.json").write_text(json.dumps({"sources": [source]}))
    (tmp_path / "acme__acme_login_analyst").write_text("x")
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("APP_DATA_GATEWAY_ENV", "production")
    monkeypatch.setenv("APP_DATA_GATEWAY_SOURCES_FILE", str(tmp_path / "sources.json"))
    monkeypatch.setenv("APP_DATA_GATEWAY_SECRETS_DIR", str(tmp_path))
    sent: list[str] = []
    monkeypatch.setattr(psycopg, "connect", lambda conninfo, **_: sent.append(conninfo))
    with pytest.raises(SystemExit) as stopped:
        main.main([*command, "--source", "acme"])
    assert (stopped.value.code, sent) == (2, [])


def test_a_malformed_host_is_unreachable_not_an_error() -> None:
    source = SourceConfig.model_validate(_connected(database={**DATABASE, "host": "a..b"}))
    assert not Executor(source, {"acme_login_analyst": SecretStr("x")}).reachable()
    assert onboard.check(source, lambda *_: SecretStr("x")).problems


def test_only_the_auto_ontology_variant_of_acme_lets_samples_reach_the_model() -> None:
    """DG-03.04: Acme's default sources file stays schema_only with no Auto Ontology database;
    the variant that loads 06_auto_ontology.sql differs only in those two policy fields."""
    import json
    from pathlib import Path

    deploy = Path(__file__).resolve().parents[2] / "deploy" / "acme"
    default = json.loads((deploy / "sources.json").read_text())["sources"][0]
    variant = json.loads((deploy / "sources.auto_ontology.json").read_text())["sources"][0]
    assert default["egress"] == "schema_only"
    assert "auto_ontology_target_db" not in default
    assert variant.pop("egress") == "sample_values"
    assert variant.pop("auto_ontology_target_db") == "acme"
    default.pop("egress")
    assert variant == default
