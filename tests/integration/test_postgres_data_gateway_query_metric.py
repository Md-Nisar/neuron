"""`query_metric` against Acme's database: each certified metric, by region, matches SQL written by
hand, under each caller's role (DG-02.01, #758)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr
from tests.integration.test_postgres_acme import _DSN, acme  # noqa: F401 - the shared fixture
from tests.integration.test_postgres_data_gateway_executor import _source

from neuron_agent.data_gateway.audit import Record
from neuron_agent.data_gateway.contract import QueryMetricRequest, ReasonCode, Status, Trust
from neuron_agent.data_gateway.executor import Executor
from neuron_agent.data_gateway.query_metric import query_metric
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.validator import validate

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "acme"
# Hand-written: each metric's aggregate, and how each certified dimension is reached from a
# complaint. A response metric starts from `responses`; a complaint metric cannot reach a response
# field (one side to many), so that pair must be refused.
AGGREGATE = {
    "complaints.complaint_count": "COUNT(c.complaint_id)",
    "responses.timely_response_count": "COUNT(r.complaint_id) FILTER (WHERE r.timely_response)",
    "responses.monetary_relief_count": "COUNT(r.complaint_id)"
    " FILTER (WHERE r.company_response = 'Closed with monetary relief')",
    "timely_response_rate": "COUNT(r.complaint_id) FILTER (WHERE r.timely_response) * 1.0"
    " / COUNT(r.complaint_id)",
    "untimely_response_count": "COUNT(r.complaint_id) FILTER (WHERE NOT r.timely_response)",
}
DIMENSION = {
    None: ("", ""),
    "complaints.date_received": ("c.date_received", ""),
    "complaints.submitted_via": ("c.submitted_via", ""),
    "complaints.tags": ("c.tags", ""),
    "regions.region_name": ("g.name", " LEFT JOIN acme.regions g ON g.region_id = c.region_id"),
    "companies.company_name": (
        "k.name",
        " LEFT JOIN acme.companies k ON k.company_id = c.company_id",
    ),
    "products.product_name": (
        "p.name",
        " LEFT JOIN acme.products p ON p.product_id = c.product_id",
    ),
    "responses.company_response": ("r.company_response", ""),
    "responses.timely_response": ("r.timely_response", ""),
}


def _reference(metric: str, dimension: str | None) -> str | None:
    column, join = DIMENSION[dimension]
    responses = "r." in AGGREGATE[metric]
    if column.startswith("r.") and not responses:
        return None
    start = (
        "acme.responses r LEFT JOIN acme.complaints c ON c.complaint_id = r.complaint_id"
        if responses
        else "acme.complaints c"
    )
    select = f"{column}, " if column else ""
    order = f"{AGGREGATE[metric]} DESC NULLS LAST, {column}"  # largest first, as compiled
    tail = f" GROUP BY {column} ORDER BY {order}" if column else ""
    return f"SELECT {select}{AGGREGATE[metric]} FROM {start}{join}{tail} LIMIT 50"  # noqa: S608 - fixed text


def _setup(acme: tuple[str, str]) -> tuple[Any, Executor, SemanticStore]:  # noqa: F811
    database, password = acme
    source = _source(database)
    executor = Executor(source, {login: SecretStr(password) for login in source.logins.values()})
    return source, executor, SemanticStore(DEPLOY / "acme.ossie.yaml", source.catalog())


def _metric(acme: tuple[str, str], role: str, **kwargs: Any) -> Any:  # noqa: F811
    source, executor, store = _setup(acme)
    return query_metric(
        QueryMetricRequest(source_id="acme", **kwargs),
        role=role,
        source=source,
        executor=executor,
        store=store,
        record=Record(query_id="d" * 32, tool="query_metric"),
    )


def test_a_measure_filter_returns_every_group_past_the_threshold(
    acme: tuple[str, str],  # noqa: F811
) -> None:
    by = {"metric": "complaints.complaint_count", "dimensions": ["companies.company_name"]}
    top = _metric(acme, "acme_compliance_analyst", **by, limit=50).result.rows
    bar = top[10][1]  # largest first, so every company over it is in the first ten
    over = _metric(
        acme, "acme_compliance_analyst", **by, limit=50, measure_filter={"op": "gt", "value": bar}
    )
    assert over.status is Status.OK and over.explain.trust is Trust.CERTIFIED
    assert over.result.rows == [row for row in top if row[1] > bar]
    assert not over.result.truncated
    none = _metric(acme, "acme_compliance_analyst", **by, measure_filter={"op": "gt", "value": 1e9})
    assert none.status is Status.OK and none.result.rows == []


@pytest.mark.parametrize("dimension", list(DIMENSION))
@pytest.mark.parametrize("metric", sorted(AGGREGATE))
def test_each_metric_alone_and_by_each_dimension_matches_sql_written_by_hand(
    acme: tuple[str, str],  # noqa: F811
    metric: str,
    dimension: str | None,
) -> None:
    role = "acme_compliance_analyst"
    dimensions = [dimension] if dimension else []
    envelope = _metric(acme, role, metric=metric, dimensions=dimensions, limit=50)
    reference = _reference(metric, dimension)
    if reference is None:
        assert envelope.status is not Status.OK  # refused: nothing ran
        return
    assert envelope.status is Status.OK, envelope.reason_code
    assert envelope.explain.trust is Trust.CERTIFIED
    source, executor, _ = _setup(acme)
    verdict = validate(reference, source.catalog(), max_rows=50, source_id="acme")
    assert verdict.statement is not None, verdict.reason
    expected = executor.run(verdict.statement, role=role, max_rows=50).rows
    assert _rounded(envelope.result.rows) == _rounded(expected)


@pytest.mark.parametrize("metric", sorted(AGGREGATE))
def test_row_level_security_scopes_every_metric(acme: tuple[str, str], metric: str) -> None:  # noqa: F811
    east = _metric(
        acme, "acme_complaints_lead_east", metric=metric, dimensions=["regions.region_name"]
    )
    assert {row[0] for row in east.result.rows} == {"East"}
    every = _metric(
        acme, "acme_compliance_analyst", metric=metric, dimensions=["regions.region_name"]
    )
    assert len(every.result.rows) == 4
    assert [r for r in every.result.rows if r[0] == "East"] == east.result.rows


def _rounded(rows: Any) -> list[tuple[Any, ...]]:
    return [
        tuple(
            round(float(v), 9)
            if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)
            else (v.isoformat() if hasattr(v, "isoformat") else v)
            for v in row
        )
        for row in rows
    ]


def test_a_name_filter_answers_with_a_real_value_and_refuses_one_not_in_data(
    acme: tuple[str, str],  # noqa: F811
) -> None:
    role = "acme_compliance_analyst"
    total = _metric(acme, role, metric="complaints.complaint_count").result.rows[0][0]
    by_product = _metric(
        acme, role, metric="complaints.complaint_count", dimensions=["products.product_name"]
    )
    name, count = by_product.result.rows[0]
    one = _metric(
        acme,
        role,
        metric="complaints.complaint_count",
        filters=[{"dimension": "products.product_name", "op": "eq", "value": name}],
    )
    assert one.result.rows == [[count]]
    assert 0 < count <= total
    nowhere = _metric(
        acme,
        role,
        metric="complaints.complaint_count",
        filters=[{"dimension": "products.product_name", "op": "eq", "value": "Zzyzx loans"}],
    )
    assert (nowhere.status, nowhere.reason_code) == (Status.NO_ANSWER, ReasonCode.NOT_IN_DATA)


def test_every_join_target_is_unique_on_its_declared_key(acme: tuple[str, str]) -> None:  # noqa: F811
    """The compiler joins only to a dataset's whole primary key, trusting the model (M2): the
    database must hold that key unique, or a join could multiply rows."""
    database, _ = acme
    model = _setup(acme)[2].model()
    targets = {
        (model.datasets[r.to_dataset].table, tuple(sorted(to for _, to in r.pairs)))
        for r in model.relationships
    }
    with psycopg.connect(make_conninfo(_DSN or "", dbname=database)) as admin:
        unique = {
            (table, tuple(sorted(columns)))
            for table, columns in admin.execute(
                "SELECT i.indrelid::regclass::text, array_agg(a.attname::text)"
                " FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid"
                " AND a.attnum = ANY(i.indkey) WHERE i.indisunique"
                " GROUP BY i.indexrelid, i.indrelid"
            ).fetchall()
        }
    assert targets
    assert targets <= unique


@pytest.mark.parametrize(("limit", "truncated"), [(2, True), (4, False)])
def test_a_breakdown_cut_at_the_limit_says_so(
    acme: tuple[str, str],  # noqa: F811
    limit: int,
    truncated: bool,
) -> None:
    by_region = _metric(
        acme,
        "acme_compliance_analyst",
        metric="complaints.complaint_count",
        dimensions=["regions.region_name"],
        limit=limit,
    )
    assert by_region.status is Status.OK, by_region.reason_code
    assert (len(by_region.result.rows), by_region.result.truncated) == (min(limit, 4), truncated)


def test_a_product_outside_the_callers_scope_is_refused_not_counted_as_zero(
    acme: tuple[str, str],  # noqa: F811
) -> None:
    def count(role: str, *products: str) -> Any:
        only = {"dimension": "products.product_name", "op": "in", "value": list(products)}
        return _metric(acme, role, metric="complaints.complaint_count", filters=[only])

    assert count("acme_compliance_analyst", "Credit card").status is Status.OK
    assert count("acme_mortgage_lead", "Mortgage").status is Status.OK
    for asked in (["Credit card"], ["Mortgage", "Credit card"]):
        refused = count("acme_mortgage_lead", *asked)
        assert (refused.status, refused.reason_code) == (
            Status.NO_ANSWER,
            ReasonCode.OUT_OF_SCOPE,
        )


def test_a_product_is_checked_for_scope_after_a_long_list_in_another_filter(
    acme: tuple[str, str],  # noqa: F811
) -> None:
    lead, count = "acme_mortgage_lead", "complaints.complaint_count"
    by_company = _metric(acme, lead, metric=count, dimensions=["companies.company_name"], limit=12)
    companies = [row[0] for row in by_company.result.rows]
    assert len(companies) == 12  # more than one question's single lookups

    def asked(product: str) -> Any:
        filters = [
            {"dimension": "companies.company_name", "op": "in", "value": companies},
            {"dimension": "products.product_name", "op": "eq", "value": product},
        ]
        return _metric(acme, lead, metric=count, filters=filters)

    assert asked("Mortgage").result.rows == [[sum(row[1] for row in by_company.result.rows)]]
    assert asked("Credit card").reason_code is ReasonCode.OUT_OF_SCOPE
