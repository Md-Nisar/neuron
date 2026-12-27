"""`ask` against Acme's database: the value check under each caller's role (DG-01.09, #686)."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr
from tests.integration.test_postgres_acme import acme  # noqa: F401 - the shared fixture
from tests.integration.test_postgres_data_gateway_executor import _DSN, _source

from neuron_agent.data_gateway.ask import ask
from neuron_agent.data_gateway.audit import Record
from neuron_agent.data_gateway.contract import AskRequest, Envelope, ReasonCode, Status
from neuron_agent.data_gateway.engine import Context, NamedValue, Proposal
from neuron_agent.data_gateway.executor import Executor
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.validator import validate

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "acme"
SQL = (
    "SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.states s"
    " ON s.state_code = c.state_code WHERE s.state_code = 'TX'"
)
TEXAS = NamedValue("Texas", "TX", "acme.states", ("state_code",))
NOWHERE = NamedValue("Zzyzx", "ZZ", "acme.states", ("state_code",))


class Fixed:
    name, version = "fixed", "0"

    def __init__(self, proposal: Proposal) -> None:
        self._proposal = proposal

    def propose(self, question: str, context: Context) -> Proposal:
        return self._proposal


@pytest.mark.parametrize(
    ("role", "value", "status", "reason"),
    [
        ("acme_compliance_analyst", TEXAS, Status.OK, None),
        ("acme_complaints_lead_east", TEXAS, Status.NO_ANSWER, ReasonCode.OUT_OF_SCOPE),
        ("acme_compliance_analyst", NOWHERE, Status.NO_ANSWER, ReasonCode.NOT_IN_DATA),
    ],
)
def test_the_value_check_answers_refuses_or_scopes_under_the_callers_role(
    acme: tuple[str, str],  # noqa: F811
    role: str,
    value: NamedValue,
    status: Status,
    reason: ReasonCode | None,
) -> None:
    database, password = acme
    source = _source(database)
    executor = Executor(source, {login: SecretStr(password) for login in source.logins.values()})
    envelope = ask(
        AskRequest(source_id="acme", question=f"How many complaints from {value.text}?"),
        role=role,
        source=source,
        engine=Fixed(Proposal(SQL, ("complaints.complaint_count",), (value,))),
        executor=executor,
        store=SemanticStore(DEPLOY / "acme.ossie.yaml", source.catalog()),
        record=Record(query_id="c" * 32, tool="ask"),
    )
    assert (envelope.status, envelope.reason_code) == (status, reason)
    if status is Status.OK:
        assert envelope.result is not None
        assert envelope.result.rows[0][0] > 0  # type: ignore[operator]


@pytest.mark.parametrize("role", ["acme_compliance_analyst", "acme_complaints_lead_east"])
def test_the_stored_spelling_answers_as_the_exact_value_does(
    acme: tuple[str, str],  # noqa: F811
    role: str,
) -> None:
    database, password = acme
    source = _source(database)
    executor = Executor(source, {login: SecretStr(password) for login in source.logins.values()})
    sql = (
        "SELECT COUNT(*) FROM acme.complaints c JOIN acme.products p"
        " ON p.product_id = c.product_id WHERE p.name ILIKE "
    )

    def answer(value: str, *, match_spelling: bool) -> Envelope:
        return ask(
            AskRequest(source_id="acme", question="How many?"),
            role=role,
            source=source,
            engine=Fixed(Proposal(sql + value, (), ())),
            executor=executor,
            store=None,
            record=Record(query_id="d" * 32, tool="ask"),
            match_spelling=match_spelling,
        )

    exact = answer("'Student loan'", match_spelling=False).result
    alike = answer("'student loans'", match_spelling=True).result
    assert exact is not None and alike is not None
    assert alike.rows == exact.rows != [[0]]
    assert answer("'student loans'", match_spelling=False).reason_code == ReasonCode.NOT_IN_DATA


def test_a_role_said_to_see_every_row_of_a_table_does(
    acme: tuple[str, str],  # noqa: F811
) -> None:
    """`full_view` in the shipped sources file is the owner's word: check it for Acme."""
    database, password = acme
    source = _source(database)
    executor = Executor(source, {login: SecretStr(password) for login in source.logins.values()})
    with psycopg.connect(make_conninfo(_DSN, dbname=database)) as admin:
        for table in source.tables:
            count = f"SELECT COUNT(*) AS n FROM {table}"  # noqa: S608 - from the shipped file
            statement = validate(count, source.catalog(), max_rows=1, source_id="acme").statement
            assert statement is not None
            (every,) = admin.execute(count).fetchone() or (0,)  # type: ignore[arg-type]
            for role in source.logins:
                seen = executor.run(statement, role=role, max_rows=1).rows[0][0]
                # A role not named for a table may still see all of it, never the reverse.
                assert source.row_limited(role, [table]) or seen == every, (role, table)
    assert source.row_limited("acme_mortgage_lead", ["acme.complaints"])


def test_a_verified_query_is_certified_and_still_limited_to_the_callers_rows(
    acme: tuple[str, str],  # noqa: F811
) -> None:
    from neuron_agent.data_gateway.verified import load

    database, password = acme
    source = _source(database)
    executor = Executor(source, {login: SecretStr(password) for login in source.logins.values()})
    assert source.verified_queries is not None
    queries = load(source.verified_queries, source.catalog(), "acme")
    regions = {}
    for role in ("acme_compliance_analyst", "acme_complaints_lead_east"):
        envelope = ask(
            AskRequest(source_id="acme", question="How many complaints by region?"),
            role=role,
            source=source,
            engine=None,
            executor=executor,
            store=SemanticStore(DEPLOY / "acme.ossie.yaml", source.catalog()),
            record=Record(query_id="e" * 32, tool="ask"),
            verified=queries,
        )
        assert envelope.status is Status.OK
        assert envelope.explain is not None
        assert envelope.explain.verified_query
        assert envelope.result is not None
        regions[role] = {row[0] for row in envelope.result.rows}
    assert len(regions["acme_compliance_analyst"]) == 4
    assert len(regions["acme_complaints_lead_east"]) == 1


@pytest.mark.parametrize(
    ("role", "state", "status", "reason"),
    [
        ("acme_compliance_analyst", "tx", Status.OK, None),
        ("acme_complaints_lead_east", "tx", Status.NO_ANSWER, ReasonCode.OUT_OF_SCOPE),
        ("acme_compliance_analyst", "ZZ", Status.NO_ANSWER, ReasonCode.NOT_IN_DATA),
    ],
)
def test_a_verified_query_refuses_a_value_outside_the_data_or_the_callers_scope(
    acme: tuple[str, str],  # noqa: F811
    role: str,
    state: str,
    status: Status,
    reason: ReasonCode | None,
) -> None:
    """Never a certified zero for a state that does not exist or that the caller cannot see."""
    from neuron_agent.data_gateway.verified import load

    database, password = acme
    source = _source(database)
    executor = Executor(source, {login: SecretStr(password) for login in source.logins.values()})
    envelope = ask(
        AskRequest(source_id="acme", question=f"How many complaints in {state}?"),
        role=role,
        source=source,
        engine=None,
        executor=executor,
        store=SemanticStore(DEPLOY / "acme.ossie.yaml", source.catalog()),
        record=Record(query_id="d" * 32, tool="ask"),
        verified=load(DEPLOY / "acme.verified.json", source.catalog(), "acme"),
    )
    assert (envelope.status, envelope.reason_code) == (status, reason)
    if status is Status.OK:
        assert envelope.result is not None and envelope.result.rows[0][0] > 0  # type: ignore[operator]
