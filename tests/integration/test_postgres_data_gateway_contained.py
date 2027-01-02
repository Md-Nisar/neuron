"""The contained executor against Acme's database (ADR 0024 decision 7; DG-05.04): the child
answers as the gateway's own executor does."""

from __future__ import annotations

import os
import socket
import sys
from collections.abc import Iterator
from datetime import date
from urllib.parse import urlsplit

import psycopg
import pytest
from pydantic import SecretStr
from tests.integration.test_postgres_acme import acme  # noqa: F401 - the shared fixture
from tests.integration.test_postgres_data_gateway_executor import (
    _bypassing_the_validator,
    _source,
    _validated,
)

from neuron_agent.data_gateway import onboard
from neuron_agent.data_gateway.contained import ContainedExecutor
from neuron_agent.data_gateway.executor import (
    ExecutionFailed,
    ExecutionTimeout,
    Executor,
    NotHardened,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.postgres,
    pytest.mark.skipif(sys.platform != "linux", reason="the child is confined by Linux"),
]
ROLE = "acme_compliance_analyst"
# Every type the envelope tells apart, and two it shows as text.
TYPES = (
    "SELECT 1, 9007199254740993, 1.50::numeric, 'NaN'::numeric, 0.1::float8, 'Infinity'::float8,"
    " true, NULL, 'é\"\\n', date '2026-01-02', timestamp '2026-01-02 03:04:05.6',"
    " timestamptz '2026-01-02 03:04:05+00', interval '1 day', ARRAY[1, 2],"
    " '6b1b36cb-8b4c-4b3f-9d0e-0c8c1d7f1c11'::uuid, '10.0.0.1'::inet, '10.0.0.0/8'::cidr,"
    " '{\"a\": 1}'::jsonb, time '01:02:03', int4range(1, 5), '\\x00ff'::bytea, 'a'::\"char\""
)


@pytest.fixture
def both(acme: tuple[str, str]) -> Iterator[tuple[Executor, ContainedExecutor]]:  # noqa: F811
    database, password = acme
    source = _source(database)
    passwords = {login: SecretStr(password) for login in source.logins.values()}
    server = urlsplit(os.environ["APP_TEST_POSTGRES_DSN"])
    address = (server.hostname or "localhost", server.port or 5432)
    inside = ContainedExecutor(source, passwords, lambda: socket.create_connection(address, 5))
    yield Executor(source, passwords), inside
    inside.close()


def test_it_answers_as_the_gateways_own_executor_does(
    both: tuple[Executor, ContainedExecutor],
) -> None:
    direct, inside = both
    counts = _validated("SELECT region_id, COUNT(*) FROM acme.complaints GROUP BY 1 ORDER BY 1")
    assert inside.run(counts, role=ROLE, max_rows=50) == direct.run(counts, role=ROLE, max_rows=50)
    typed = _bypassing_the_validator(TYPES)
    ours, theirs = (e.run(typed, role=ROLE, max_rows=5) for e in (inside, direct))
    assert repr(ours.rows[0][:11]) == repr(theirs.rows[0][:11])
    assert ours.rows[0][11].isoformat() == theirs.rows[0][11].isoformat()
    assert ours.rows[0][12:] == tuple(str(v) for v in theirs.rows[0][12:])


def test_dates_python_cannot_hold_and_intervals_come_as_the_databases_own_text(
    both: tuple[Executor, ContainedExecutor],
) -> None:
    """`infinity`, often "still open", failed the whole question; a month counted as 30 days."""
    asked = _bypassing_the_validator(
        "SELECT date 'infinity', timestamp '-infinity', timestamptz 'infinity',"
        " date '0044-03-15 BC', age(date '2024-03-01', date '2024-02-01'),"
        " age(date '2026-12-31', date '2016-12-31'), date '2026-01-02'"
    )
    expected = ("infinity", "-infinity", "infinity", "0044-03-15 BC", "1 mon", "10 years")
    for executor in both:
        rows = executor.run(asked, role=ROLE, max_rows=5).rows
        assert rows == [(*expected, date(2026, 1, 2))]


def test_times_keep_the_databases_time_zone(
    acme: tuple[str, str],  # noqa: F811
    both: tuple[Executor, ContainedExecutor],
) -> None:
    with psycopg.connect(os.environ["APP_TEST_POSTGRES_DSN"], autocommit=True) as admin:
        admin.execute(f"ALTER DATABASE {acme[0]} SET timezone = 'America/New_York'")
    _, inside = both
    noon = _bypassing_the_validator("SELECT timestamptz '2026-01-02 12:00'")
    found = inside.run(noon, role=ROLE, max_rows=1).rows[0][0]
    assert found.isoformat() == "2026-01-02T12:00:00-05:00"


def test_a_kept_connection_of_one_login_does_not_block_another(
    both: tuple[Executor, ContainedExecutor],
) -> None:
    direct, inside = both
    one = _bypassing_the_validator("SELECT current_user::text")
    for role in [*direct._source.logins, *direct._source.logins]:
        assert inside.run(one, role=role, max_rows=1).rows == [(role,)]


def test_text_of_a_database_in_another_encoding(both: tuple[Executor, ContainedExecutor]) -> None:
    """Python loads the codec of a rarer encoding from a file, which the child cannot open."""
    direct, inside = both
    source = direct._source
    assert source.database is not None
    name = f"{source.database.dbname}_win"
    with psycopg.connect(os.environ["APP_TEST_POSTGRES_DSN"], autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {name} ENCODING 'WIN1250' LOCALE 'C' TEMPLATE template0")
        try:
            other = source.model_copy(
                update={"database": source.database.model_copy(update={"dbname": name})}
            )
            reader = ContainedExecutor(other, direct._passwords, inside._dial)
            with pytest.raises(ExecutionFailed) as failed:  # its tables are not there
                reader.run(_validated("SELECT 1"), role=ROLE, max_rows=1)
            assert isinstance(failed.value, NotHardened)  # it was read, and understood
            reader.close()
        finally:
            admin.execute(f"DROP DATABASE {name} WITH (FORCE)")


def test_it_cuts_and_refuses_as_the_gateways_own_executor_does(
    both: tuple[Executor, ContainedExecutor],
) -> None:
    _, inside = both
    many = _bypassing_the_validator("SELECT generate_series(1, 100)")
    cut = inside.run(many, role=ROLE, max_rows=10)
    assert (len(cut.rows), cut.truncated) == (10, True)
    wide = _bypassing_the_validator("SELECT repeat('x', 1000000)")
    assert inside.run(wide, role=ROLE, max_rows=10).truncated
    with pytest.raises(ExecutionFailed):
        inside.run(_bypassing_the_validator("DELETE FROM acme.complaints"), role=ROLE, max_rows=1)
    with pytest.raises(ExecutionTimeout):
        inside.run(_bypassing_the_validator("SELECT pg_sleep(60)"), role=ROLE, max_rows=1)
    # The same child is still good: these were the statements' failures, not its own.
    assert len(inside.run(many, role=ROLE, max_rows=10).rows) == 10


def test_the_checks_say_what_the_operators_commands_say(
    both: tuple[Executor, ContainedExecutor],
) -> None:
    direct, inside = both
    source = direct._source
    passwords = direct._passwords
    assert inside.check() == onboard.check(source, lambda _, login: passwords[login])
    assert inside.draft_tables("acme") == onboard.draft_tables(
        source, lambda _, login: passwords[login], "acme"
    )
