"""The gateway's executor against Acme's database (DG-01.07, #684; ADR 0016 decisions 3, 5).

Uses the Acme registry entry shipped in deploy/acme/sources.json, pointed at a fresh database
loaded by the `acme` fixture, and connects as each test user's own login.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr
from tests.integration.test_postgres_acme import acme  # noqa: F401 - the shared fixture

from neuron_agent.data_gateway import validator
from neuron_agent.data_gateway.executor import (
    ROW_BYTES,
    ExecutionFailed,
    ExecutionTimeout,
    Executor,
    NotGrouped,
    NotHardened,
)
from neuron_agent.data_gateway.sources import DatabaseConfig, SourceConfig, load_sources

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

_DSN = os.environ.get("APP_TEST_POSTGRES_DSN", "")
REGISTRY = Path(__file__).resolve().parents[2] / "deploy" / "acme" / "sources.json"
BY_REGION = "SELECT region_id, COUNT(*) FROM acme.complaints GROUP BY region_id"


def _source(database: str, **changes: object) -> SourceConfig:
    shipped = load_sources(REGISTRY)["acme"]
    server = urlsplit(_DSN)
    local = DatabaseConfig(
        host=server.hostname or "localhost",
        port=server.port or 5432,
        dbname=database,
        sslmode="disable",
    )
    return shipped.model_copy(update={"database": local, **changes})


@pytest.fixture
def executor(acme: tuple[str, str]) -> Executor:  # noqa: F811
    database, password = acme
    source = _source(database)
    return Executor(source, {login: SecretStr(password) for login in source.logins.values()})


def _validated(text: str, source: SourceConfig | None = None) -> validator.ValidatedSql:
    catalog = (source or load_sources(REGISTRY)["acme"]).catalog()
    verdict = validator.validate(text, catalog, max_rows=50, source_id="acme")
    assert verdict.statement is not None, verdict.reason
    return verdict.statement


def _bypassing_the_validator(text: str) -> validator.ValidatedSql:
    """Only a test may do this: it proves the database holds when the validator does not."""
    return validator.ValidatedSql(text, "acme", validator._mac("acme", text))


def _counts(executor: Executor, role: str) -> dict[str, int]:
    result = executor.run(_validated(BY_REGION), role=role, max_rows=50)
    return {str(region): int(count) for region, count in result.rows}


def test_each_acme_user_sees_only_their_scope(executor: Executor) -> None:
    everything = _counts(executor, "acme_compliance_analyst")
    east = _counts(executor, "acme_complaints_lead_east")
    mortgage = _counts(executor, "acme_mortgage_lead")
    assert set(everything) == {"EAST", "CENTRAL", "WEST", "OTHER"}
    assert east == {"EAST": everything["EAST"]}
    assert set(mortgage) == set(everything)
    assert all(0 < mortgage[region] < everything[region] for region in everything)


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM acme.complaints",
        "WITH d AS (DELETE FROM acme.complaints RETURNING 1) SELECT COUNT(*) FROM d",
        "SET TRANSACTION READ WRITE; DELETE FROM acme.complaints",
        "SELECT set_config('statement_timeout', '0', false)",
        "RESET ROLE; SELECT COUNT(*) FROM acme.complaints",
        "SELECT 1; SELECT 2",  # a server-side cursor takes exactly one statement
    ],
)
def test_a_statement_that_bypasses_the_validator_is_refused_by_the_database(
    executor: Executor, statement: str
) -> None:
    unvalidated = _bypassing_the_validator(statement)
    with pytest.raises(ExecutionFailed):
        executor.run(unvalidated, role="acme_compliance_analyst", max_rows=5)
    assert _counts(executor, "acme_compliance_analyst")  # nothing was deleted


def test_a_column_that_is_not_grouped_is_told_from_other_failures(executor: Executor) -> None:
    ungrouped = _validated("SELECT region_id, COUNT(*) AS n FROM acme.complaints")
    with pytest.raises(NotGrouped):
        executor.run(ungrouped, role="acme_compliance_analyst", max_rows=5)
    assert _counts(executor, "acme_compliance_analyst")  # the connection still works


def test_a_slow_statement_stops_at_the_timeout_set_in_the_transaction(
    acme: tuple[str, str],  # noqa: F811
) -> None:
    database, password = acme
    source = _source(database, statement_timeout_ms=300)
    quick = Executor(source, {login: SecretStr(password) for login in source.logins.values()})
    started = time.monotonic()
    unvalidated = _bypassing_the_validator("SELECT pg_sleep(5)")
    with pytest.raises(ExecutionTimeout):
        quick.run(
            unvalidated,
            role="acme_compliance_analyst",
            max_rows=5,
        )
    # The logins' own default is 15 s (deploy/acme/sql/04_hardening.sql): not relied on.
    assert time.monotonic() - started < 3


def test_rows_and_bytes_are_capped(executor: Executor) -> None:
    rows = executor.run(
        _validated("SELECT complaint_id FROM acme.complaints"),
        role="acme_compliance_analyst",
        max_rows=5,
    )
    assert (len(rows.rows), rows.truncated, rows.columns) == (5, True, ["complaint_id"])
    small = executor.run(
        _validated("SELECT complaint_id FROM acme.complaints"),
        role="acme_compliance_analyst",
        max_rows=50,
        max_bytes=40,
    )
    assert small.truncated
    assert len(small.rows) < 50


def test_a_role_with_no_login_runs_nothing(executor: Executor) -> None:
    validated = _validated(BY_REGION)
    with pytest.raises(ExecutionFailed):
        executor.run(validated, role="acme_reader", max_rows=5)


def test_reachability_reflects_every_login(
    executor: Executor,
    acme: tuple[str, str],  # noqa: F811
) -> None:
    assert executor.reachable()
    database, _ = acme
    source = _source(database)
    wrong = Executor(source, {login: SecretStr("wrong") for login in source.logins.values()})
    assert not wrong.reachable()


def test_the_registry_matches_the_database(acme: tuple[str, str]) -> None:  # noqa: F811
    database, _ = acme
    shipped = load_sources(REGISTRY)["acme"]
    with psycopg.connect(make_conninfo(_DSN, dbname=database)) as admin:
        rows = admin.execute(
            "SELECT table_schema || '.' || table_name, column_name, data_type"
            " FROM information_schema.columns WHERE table_schema = 'acme'"
        ).fetchall()
    live: dict[str, dict[str, str]] = {}
    for table, column, data_type in rows:
        live.setdefault(str(table), {})[str(column)] = str(data_type)
    configured = {
        table: {name: column.type for name, column in columns.items()}
        for table, columns in shipped.tables.items()
    }
    assert configured == live


# Seven `||` steps through CTEs turn one row into a 20 MB value inside the statement timeout
# (security review, PR #700). The executor must bound each row before it leaves the database.
_GROWING = (
    "WITH a AS (SELECT CAST('xxxxxxxxxx' AS TEXT) AS v), "
    "b AS (SELECT v || v || v || v || v || v || v || v || v || v AS v FROM a), "
    "c AS (SELECT v || v || v || v || v || v || v || v || v || v AS v FROM b), "
    "d AS (SELECT v || v || v || v || v || v || v || v || v || v AS v FROM c) "
    "SELECT 'small' AS v UNION ALL SELECT v FROM d UNION ALL SELECT 'after' AS v"
)


def _recording_fetches(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The size of each row the database sends, as the cursor fetches it."""
    received: list[int] = []
    for name in ("fetchone", "fetchmany"):
        original = getattr(psycopg.ServerCursor, name)

        def recording(self: Any, *args: Any, _original: Any = original) -> Any:
            got = _original(self, *args)
            for row in got if isinstance(got, list) else [got] if got else []:
                received.append(sum(len(str(value)) for value in row))
            return got

        monkeypatch.setattr(psycopg.ServerCursor, name, recording)
    return received


def test_a_row_over_the_byte_cap_never_leaves_the_database(
    executor: Executor, monkeypatch: pytest.MonkeyPatch
) -> None:
    received = _recording_fetches(monkeypatch)
    rows = executor.run(
        _validated(_GROWING), role="acme_compliance_analyst", max_rows=50, max_bytes=1_000
    )
    # The database refuses the whole fetch rather than send the 10 kB row.
    assert (rows.rows, rows.truncated) == ([], True)
    assert received == []


def test_a_column_named_like_the_guard_alias_does_not_shrink_what_it_measures(
    executor: Executor, monkeypatch: pytest.MonkeyPatch
) -> None:
    received = _recording_fetches(monkeypatch)
    # Postgres resolves a bare `q` to a column before the whole-row alias `q`.
    statement = _GROWING.replace(
        "SELECT 'small' AS v UNION ALL SELECT v FROM d UNION ALL SELECT 'after' AS v",
        "SELECT 1 AS q, v FROM d",
    )
    rows = executor.run(
        _validated(statement), role="acme_compliance_analyst", max_rows=50, max_bytes=1_000
    )
    assert (rows.rows, rows.truncated) == ([], True)
    assert received == []


def test_the_row_guard_keeps_order_duplicate_names_and_a_with_clause(executor: Executor) -> None:
    ordered = executor.run(
        _validated(
            "WITH c AS (SELECT complaint_id FROM acme.complaints) "
            "SELECT complaint_id, complaint_id FROM c ORDER BY complaint_id DESC"
        ),
        role="acme_compliance_analyst",
        max_rows=20,
    )
    ids = [row[0] for row in ordered.rows]
    assert ids == sorted(ids, reverse=True)
    assert len(ids) == 20
    assert all(first == second for first, second in ordered.rows)
    assert ordered.columns == ["complaint_id", "complaint_id"]


def test_a_statement_cannot_pass_its_own_failure_off_as_the_guard(executor: Executor) -> None:
    validated = _validated("SELECT CAST('neuron_row_over_cap' AS INT) AS n")
    with pytest.raises(ExecutionFailed):
        executor.run(
            validated,
            role="acme_compliance_analyst",
            max_rows=5,
        )


def test_a_percent_sign_in_the_statement_runs_as_written(executor: Executor) -> None:
    rows = executor.run(
        _validated("SELECT COUNT(*) AS n FROM acme.products WHERE name LIKE '%card%'"),
        role="acme_compliance_analyst",
        max_rows=5,
    )
    assert rows.rows[0][0] > 0


def test_the_role_and_settings_go_in_one_command(
    executor: Executor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One round trip for the role and the three settings, before the statement runs."""
    trace = tmp_path / "trace"
    connect = executor._connect

    def traced(login: str) -> psycopg.Connection[tuple[Any, ...]]:
        conn = connect(login)
        conn.pgconn.trace(out.fileno())
        return conn

    monkeypatch.setattr(executor, "_connect", traced)
    with trace.open("w") as out:
        counts = _counts(executor, "acme_mortgage_lead")
        executor.close()  # the kept connection must not trace into a reused descriptor
    assert counts  # the role and its settings applied: the statement ran and returned rows

    sent = [line for line in trace.read_text().splitlines() if "\tF\t" in line]
    setting = [line for line in sent if "SET LOCAL" in line]
    assert len(setting) == 1
    assert all(
        part in setting[0]
        for part in ("ROLE", "search_path", "standard_conforming_strings", "statement_timeout")
    )


def test_a_logins_connection_is_kept_for_its_next_statement(
    executor: Executor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DG-03: a connection per statement cost a backend, TLS and authentication each time."""
    connects: list[str] = []
    connect = executor._connect

    def counted(login: str) -> psycopg.Connection[tuple[Any, ...]]:
        connects.append(login)
        return connect(login)

    monkeypatch.setattr(executor, "_connect", counted)
    # Past psycopg's prepare threshold (5): `DISCARD ALL` drops the server's prepared
    # statements, so the client's cache must forget them too or a later run fails.
    for _ in range(8):
        assert _counts(executor, "acme_mortgage_lead")
    _counts(executor, "acme_complaints_lead_east")  # another login: its own connection
    assert len(connects) == 2
    executor.close()


def test_nothing_a_statement_leaves_in_its_session_reaches_the_next(executor: Executor) -> None:
    """A session-level advisory lock survives ROLLBACK; `DISCARD ALL` does not keep it."""
    role = "acme_compliance_analyst"
    executor.run(_bypassing_the_validator("SELECT pg_advisory_lock(4242)"), role=role, max_rows=1)
    held = executor.run(
        _bypassing_the_validator(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
        ),
        role=role,
        max_rows=1,
    )
    assert held.rows == [(0,)]
    executor.close()


def test_a_kept_connection_the_server_closed_is_replaced_once(executor: Executor) -> None:
    role = "acme_mortgage_lead"
    assert _counts(executor, role)
    pid = executor.run(
        _bypassing_the_validator("SELECT pg_backend_pid()"), role=role, max_rows=1
    ).rows[0][0]
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute("SELECT pg_terminate_backend(%s)", (pid,))
    time.sleep(0.2)
    assert _counts(executor, role)  # ran again on a new connection
    executor.close()


def test_a_table_without_forced_row_security_runs_nothing(
    executor: Executor,
    acme: tuple[str, str],  # noqa: F811
) -> None:
    database, _ = acme
    with psycopg.connect(make_conninfo(_DSN, dbname=database), autocommit=True) as admin:
        admin.execute("ALTER TABLE acme.regions NO FORCE ROW LEVEL SECURITY")
        try:
            with pytest.raises(NotHardened):
                executor.run(_validated(BY_REGION), role="acme_compliance_analyst", max_rows=5)
            assert not executor.reachable()
        finally:  # the database is the module's: later tests need it hardened
            admin.execute("ALTER TABLE acme.regions FORCE ROW LEVEL SECURITY")


def test_a_role_that_bypasses_row_security_runs_nothing(executor: Executor) -> None:
    # Roles are the server's, not the test database's: restored whatever happens.
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute("ALTER ROLE acme_complaints_lead_east BYPASSRLS")
        try:
            with pytest.raises(NotHardened):
                executor.run(_validated(BY_REGION), role="acme_complaints_lead_east", max_rows=5)
            assert not executor.reachable()
        finally:
            admin.execute("ALTER ROLE acme_complaints_lead_east NOBYPASSRLS")


def test_a_role_that_may_write_runs_nothing(
    executor: Executor,
    acme: tuple[str, str],  # noqa: F811
) -> None:
    database, _ = acme
    with psycopg.connect(make_conninfo(_DSN, dbname=database), autocommit=True) as admin:
        admin.execute("GRANT INSERT ON acme.complaints TO acme_mortgage_lead")
        try:
            with pytest.raises(NotHardened):
                executor.run(_validated(BY_REGION), role="acme_mortgage_lead", max_rows=5)
            assert _counts(executor, "acme_compliance_analyst")  # another role still answers
        finally:
            admin.execute("REVOKE INSERT ON acme.complaints FROM acme_mortgage_lead")


def test_a_hardened_source_is_found_hardened_once_per_role(executor: Executor) -> None:
    executor.run(_validated(BY_REGION), role="acme_mortgage_lead", max_rows=5)
    assert "acme_mortgage_lead" in executor._hardened
    assert executor.reachable()


def test_a_row_over_the_row_cap_is_cut_in_the_database(executor: Executor) -> None:
    wide = _bypassing_the_validator(
        f"SELECT repeat('x', {ROW_BYTES + 1}) AS v FROM acme.regions"  # noqa: S608 - a constant
    )
    result = executor.run(wide, role="acme_compliance_analyst", max_rows=5)
    assert result.truncated and result.rows == []
