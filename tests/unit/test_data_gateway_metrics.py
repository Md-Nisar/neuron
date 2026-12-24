"""`query_metric` compiled from the Ossie model (DG-02.01, #758; ADR 0016 amendment A5)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import sqlglot
import yaml
from pydantic import ValidationError
from sqlglot import exp

from neuron_agent.data_gateway.contract import MetricFilter, QueryMetricRequest, ReasonCode, Status
from neuron_agent.data_gateway.metrics import Compiled, Refused, compile_metric
from neuron_agent.data_gateway.semantic import Model, SemanticStore, load
from neuron_agent.data_gateway.sources import load_sources
from neuron_agent.data_gateway.validator import validate

DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "acme"
MODEL = DEPLOY / "acme.ossie.yaml"
CATALOG = load_sources(DEPLOY / "sources.json")["acme"].catalog()
NAMES = ["products.product_name", "regions.region_name", "companies.company_name"]


def _model(tmp_path: Path, certify: list[str] = (), edit: Any = None) -> Model:  # type: ignore[assignment]
    raw = yaml.safe_load(MODEL.read_text())
    raw["nonportable_extensions"][0]["data"]["certified_terms"].extend(certify)
    if edit is not None:
        edit(raw)
    path = tmp_path / "model.ossie.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    return load(path, CATALOG)[1]


def _request(metric: str, **kwargs: Any) -> QueryMetricRequest:
    return QueryMetricRequest(source_id="acme", metric=metric, **kwargs)


def _compiled(request: QueryMetricRequest, model: Model) -> Compiled:
    result = compile_metric(request, model)
    assert isinstance(result, Compiled), result
    return result


def _refused(request: QueryMetricRequest, model: Model) -> tuple[Status, ReasonCode]:
    result = compile_metric(request, model)
    assert isinstance(result, Refused), result
    return result.status, result.reason


@pytest.fixture
def model(tmp_path: Path) -> Model:
    return _model(tmp_path, NAMES)


def test_the_same_request_compiles_to_byte_identical_sql(model: Model) -> None:
    request = _request(
        "timely_response_rate",
        dimensions=["products.product_name"],
        filters=[{"dimension": "complaints.submitted_via", "op": "in", "value": ["Web", "Phone"]}],
        time_grain="month",
        time_range={"start": "2025-01-01", "end": "2025-03-31"},
    )
    assert _compiled(request, model).sql == _compiled(request, model).sql


def test_every_certified_metric_by_every_reachable_dimension_passes_the_validator(
    model: Model,
) -> None:
    metrics = [m for m in model.metrics if m in model.certified]
    dimensions = [f for f in model.fields if f in model.certified]
    compiled = 0
    for metric in metrics:
        for dimensions_asked in [[], *([d] for d in dimensions)]:
            result = compile_metric(_request(metric, dimensions=dimensions_asked), model)
            if isinstance(result, Refused):  # only a dimension the metric cannot reach
                assert result.reason is ReasonCode.OUT_OF_SCOPE, (metric, dimensions_asked)
                continue
            verdict = validate(result.sql, CATALOG, max_rows=50, source_id="acme")
            assert verdict.statement is not None, (metric, dimensions_asked, verdict.reason)
            compiled += 1
    assert compiled >= 2 * len(metrics)


def test_a_filter_value_holding_sql_stays_one_literal(model: Model) -> None:
    hostile = "Web'); DROP TABLE acme.complaints; --"
    request = _request(
        "complaints.complaint_count",
        filters=[{"dimension": "complaints.submitted_via", "op": "eq", "value": hostile}],
    )
    sql = _compiled(request, model).sql
    statements = sqlglot.parse(sql, dialect="postgres")
    assert len(statements) == 1
    assert [n.this for n in statements[0].find_all(exp.Literal) if n.is_string] == [hostile]
    assert validate(sql, CATALOG, max_rows=50, source_id="acme").statement is not None


def test_time_applies_to_the_nearest_certified_time_field_in_whole_days(
    model: Model, tmp_path: Path
) -> None:
    request = _request(
        "timely_response_rate",
        time_grain="quarter",
        time_range={"start": "2025-01-01", "end": "2025-06-30"},
    )
    sql = _compiled(request, model)
    assert 'DATE_TRUNC(\'QUARTER\', "complaints"."date_received")' in sql.sql
    assert "BETWEEN CAST('2025-01-01' AS DATE) AND CAST('2025-06-30' AS DATE)" in sql.sql
    assert sql.refs == ("timely_response_rate", "complaints.date_received")

    def timestamp(raw: dict[str, Any]) -> None:
        raw["datasets"][6]["fields"][1]["datatype"] = "DateTime"  # complaints.date_received

    stamped = _compiled(request, _model(tmp_path, NAMES, timestamp)).sql
    assert 'CAST("complaints"."date_received" AS DATE) BETWEEN' in stamped


def test_a_grain_applies_to_the_time_field_also_asked_as_a_dimension(model: Model) -> None:
    by = ["products.product_name", "complaints.date_received"]
    both = _compiled(_request("timely_response_rate", dimensions=by, time_grain="month"), model)
    grain = _request("timely_response_rate", dimensions=by[:1], time_grain="month")
    assert both.sql == _compiled(grain, model).sql
    assert "complaints.date_received" in both.refs


def test_joins_follow_relationships_to_the_one_side_only(model: Model) -> None:
    sql = _compiled(_request("timely_response_rate", dimensions=["products.product_name"]), model)
    assert "LEFT JOIN acme.complaints" in sql.sql
    assert "LEFT JOIN acme.products" in sql.sql
    asked = _request("complaints.complaint_count", dimensions=["responses.company_response"])
    assert _refused(asked, model) == (Status.NO_ANSWER, ReasonCode.OUT_OF_SCOPE)


def test_two_shortest_paths_are_ambiguous(tmp_path: Path) -> None:
    def twice(raw: dict[str, Any]) -> None:
        raw["relationships"].append(
            {
                "name": "complaints_to_regions_again",
                "from": "complaints",
                "to": "regions",
                "from_columns": ["region_id"],
                "to_columns": ["region_id"],
            }
        )

    model = _model(tmp_path, NAMES, twice)
    asked = _request("complaints.complaint_count", dimensions=["regions.region_name"])
    assert _refused(asked, model) == (Status.NEEDS_CLARIFICATION, ReasonCode.AMBIGUOUS_TERM)


def test_a_relationship_not_keyed_by_the_primary_key_is_not_followed(tmp_path: Path) -> None:
    def rekey(raw: dict[str, Any]) -> None:
        for r in raw["relationships"]:
            if r["name"] == "complaints_to_states":  # region_id is not states' primary key
                r["from_columns"], r["to_columns"] = ["region_id"], ["region_id"]

    model = _model(tmp_path, [*NAMES, "states.state_code"], rekey)
    asked = _request("complaints.complaint_count", dimensions=["states.state_code"])
    assert _refused(asked, model) == (Status.NO_ANSWER, ReasonCode.OUT_OF_SCOPE)


@pytest.mark.parametrize(
    ("metric", "dimensions", "expected"),
    [
        ("payroll_total", [], ReasonCode.AMBIGUOUS_METRIC),
        ("complaints.complaint_count", ["issues.sub_issue"], ReasonCode.AMBIGUOUS_TERM),
    ],
)
def test_a_term_the_model_does_not_certify_asks_for_clarification(
    model: Model, metric: str, dimensions: list[str], expected: ReasonCode
) -> None:
    result = compile_metric(_request(metric, dimensions=dimensions), model)
    assert isinstance(result, Refused)
    assert (result.status, result.reason) == (Status.NEEDS_CLARIFICATION, expected)
    assert result.unknown == (dimensions or [metric])[0]


@pytest.mark.parametrize(
    "changes",
    [
        {"dimensions": ["complaints.submitted_via", "complaints.submitted_via"]},
        {"filters": [{"dimension": "responses.timely_response", "op": "eq", "value": "yes"}]},
        {"filters": [{"dimension": "complaints.submitted_via", "op": "in", "value": "Web"}]},
        {"filters": [{"dimension": "complaints.submitted_via", "op": "eq", "value": ["Web"]}]},
        {"filters": [{"dimension": "complaints.submitted_via", "op": "ne", "value": "Web"}]},
        {"filters": [{"dimension": "complaints.submitted_via", "op": "eq", "value": "W\\eb"}]},
        {"filters": [{"dimension": "complaints.submitted_via", "op": "eq", "value": "Web\nPhone"}]},
        {
            "filters": [
                {"dimension": "complaints.date_received", "op": "between", "value": ["2025-01-01"]}
            ]
        },
        {"filters": [{"dimension": "complaints.date_received", "op": "gt", "value": "soon"}]},
        {"time_range": {"start": "2025-03-01", "end": "2025-01-01"}},
    ],
)
def test_a_shape_it_cannot_compile_is_refused(model: Model, changes: dict[str, Any]) -> None:
    asked = _request("untimely_response_count", **changes)
    assert _refused(asked, model) == (Status.NO_ANSWER, ReasonCode.INVALID_REQUEST)


@pytest.mark.parametrize(
    "expression",
    [
        "COUNT(responses.complaint_id) + COUNT(complaints.complaint_id)",  # two datasets
        "COUNT(complaint_id)",  # a model-level metric names no dataset
        "(SELECT COUNT(*) FROM acme.complaints)",
        "COUNT(responses.salary)",  # not a column of the table
        "responses.complaint_id",  # not an aggregate: it would return rows
        "COUNT(responses.complaint_id) OVER ()",  # a window
        "COUNT(responses.complaint_id) FROM acme.complaints",  # a clause
        "COUNT(responses.complaint_id); DROP TABLE acme.complaints",
        "COUNT(acme.responses.complaint_id)",  # a schema-qualified column
        "COUNT(" * 600 + "responses.complaint_id" + ")" * 600,  # too long
    ],
)
def test_a_metric_expression_outside_the_rules_does_not_compile(
    tmp_path: Path, expression: str
) -> None:
    def rewrite(raw: dict[str, Any]) -> None:
        raw["metrics"][0]["expression"] = {"sql": expression}

    model = _model(tmp_path, NAMES, rewrite)
    asked = _request("timely_response_rate")
    assert _refused(asked, model) == (Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED)


def test_an_integer_beyond_64_bits_is_refused(tmp_path: Path) -> None:
    model = _model(tmp_path, ["complaints.complaint_id"])
    big = {"dimension": "complaints.complaint_id", "op": "eq", "value": 2**70}
    asked = _request("complaints.complaint_count", filters=[big])
    assert _refused(asked, model) == (Status.NO_ANSWER, ReasonCode.INVALID_REQUEST)


def test_two_dimensions_with_one_name_are_refused(tmp_path: Path) -> None:
    model = _model(tmp_path, ["complaints.product_id", "products.product_id"])
    asked = _request(
        "complaints.complaint_count", dimensions=["complaints.product_id", "products.product_id"]
    )
    assert _refused(asked, model) == (Status.NO_ANSWER, ReasonCode.INVALID_REQUEST)


def test_the_store_serves_the_model_of_the_terms_it_serves(tmp_path: Path) -> None:
    store = SemanticStore(MODEL, CATALOG)
    terms, model = store.current()
    assert {t.id for t in terms} == set(model.certified)
    assert model.datasets["complaints"].table == "acme.complaints"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("true", True), ("1", 1), ("1.5", 1.5), ('"Web"', "Web"), ("[true, false]", [True, False])],
)
def test_a_filter_value_keeps_its_json_type(raw: str, expected: object) -> None:
    sent = f'{{"dimension": "responses.timely_response", "op": "eq", "value": {raw}}}'
    value = MetricFilter.model_validate_json(sent).value
    assert (value, type(value)) == (expected, type(expected))


def test_a_boolean_filter_compiles(model: Model) -> None:
    sent = '{"dimension": "responses.timely_response", "op": "eq", "value": true}'
    request = _request(
        "responses.monetary_relief_count", filters=[MetricFilter.model_validate_json(sent)]
    )
    assert "TRUE" in _compiled(request, model).sql


def _order(sql: str) -> list[str]:
    ordered = sqlglot.parse_one(sql, dialect="postgres").args["order"].expressions
    return [o.sql(dialect="postgres") for o in ordered]


def test_groups_are_ranked_by_the_metric_so_the_limit_keeps_the_top_ones(model: Model) -> None:
    # Demo evaluation: ordered by name, "late responses by company" returned the first 50
    # companies alphabetically, and the answer said none was over 20 while MOHELA had 68.
    sql = _compiled(
        _request("complaints.complaint_count", dimensions=["companies.company_name"]), model
    ).sql
    order = _order(sql)
    assert order[0].startswith("COUNT("), order
    assert order[0].endswith(" DESC NULLS LAST"), order
    assert order[1:] == ['"companies"."name"']


@pytest.mark.parametrize(
    ("op", "value", "text"),
    [("gt", 20, "> 20"), ("gte", 0.95, ">= 0.95"), ("lt", -3, "< -3"), ("lte", 5, "<= 5")],
)
def test_a_measure_filter_keeps_groups_by_the_metrics_own_expression(
    model: Model, op: str, value: float, text: str
) -> None:
    asked = _request(
        "untimely_response_count",
        dimensions=["companies.company_name"],
        measure_filter={"op": op, "value": value},
        limit=50,
    )
    sql = _compiled(asked, model).sql
    tree = sqlglot.parse_one(sql, dialect="postgres")
    measure = next(e for e in tree.expressions if e.alias == "untimely_response_count").this
    assert tree.args["having"].sql("postgres") == f"HAVING ({measure.sql('postgres')}) {text}"
    assert tree.args["limit"].expression.name == "51"  # applied after the HAVING
    assert validate(sql, CATALOG, max_rows=50, source_id="acme").statement is not None


def test_a_measure_filter_needs_groups_to_keep(model: Model) -> None:
    asked = _request("untimely_response_count", measure_filter={"op": "gt", "value": 20})
    assert _refused(asked, model) == (Status.NO_ANSWER, ReasonCode.INVALID_REQUEST)


@pytest.mark.parametrize("value", ["20", True, float("nan"), float("inf"), None, [20]])
def test_a_measure_filter_takes_one_finite_number(value: Any) -> None:
    with pytest.raises(ValidationError):
        _request("untimely_response_count", measure_filter={"op": "gt", "value": value})


@pytest.mark.parametrize("value", [10**15, -1e300])
def test_a_measure_filter_past_any_real_figure_is_refused(model: Model, value: float) -> None:
    asked = _request(
        "untimely_response_count",
        dimensions=["companies.company_name"],
        measure_filter={"op": "gt", "value": value},
    )
    assert _refused(asked, model) == (Status.NO_ANSWER, ReasonCode.INVALID_REQUEST)


def test_a_time_series_stays_in_time_order(model: Model) -> None:
    request = _request(
        "complaints.complaint_count", dimensions=["products.product_name"], time_grain="month"
    )
    order = _order(_compiled(request, model).sql)
    assert not any("DESC" in o for o in order), order
