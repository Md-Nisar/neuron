"""Engine T4 in `ask`: the baseline decides, the value check runs, then Auto Ontology writes
(DG-03.02, #703). Its failures are errors, never refusals (F15)."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import pytest
from tests.security.test_data_gateway_ask import (
    ROLE,
    SOURCE,
    STORE,
    TEXAS,
    ByQuestion,
    FakeEngine,
    FakeExecutor,
    _by_region,
    _rows,
)

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.app import _engines
from neuron_agent.data_gateway.ask import ask
from neuron_agent.data_gateway.audit import Record
from neuron_agent.data_gateway.auto_ontology import AutoOntologyFailed
from neuron_agent.data_gateway.contract import AskRequest, QueryMetricRequest, ReasonCode, Status
from neuron_agent.data_gateway.engine import (
    T4,
    Context,
    EngineTimeout,
    Proposal,
    Refusal,
    evidence,
    one_budget,
)
from neuron_agent.data_gateway.executor import ExecutionFailed, Rows
from neuron_agent.data_gateway.query_metric import query_metric
from neuron_agent.data_gateway.sources import SourceConfig
from neuron_agent.data_gateway.validator import validate
from neuron_agent.data_gateway.valuecheck import (
    MAX_EVERY_LITERAL_LOOKUPS,
    Outcome,
    check_every_literal,
    neutral_names,
)

AO_SQL = "SELECT region_id, COUNT(*) FROM acme.complaints GROUP BY region_id"


class FakeWriter:
    def __init__(self, reply: str | None | Exception) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str, str]] = []
        self.timeouts: list[float | None] = []

    def write(
        self, question: str, evidence: str, target_db: str, *, timeout: float | None = None
    ) -> str | None:
        self.calls.append((question, evidence, target_db))
        self.timeouts.append(timeout)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def _ask(engine: T4 | FakeEngine, executor: FakeExecutor) -> tuple[dict, Record]:  # type: ignore[type-arg]
    record = Record(query_id="b" * 32, tool="ask")
    envelope = ask(
        AskRequest(source_id="acme", question="How many complaints by region?"),
        role=ROLE,
        source=SOURCE,
        engine=engine,
        executor=executor,  # type: ignore[arg-type]
        store=STORE,
        record=record,
    )
    return envelope.model_dump(mode="json", exclude_none=True), record


def test_the_sql_is_the_writers_and_the_terms_are_the_baselines() -> None:
    baseline = Proposal("SELECT 1", ("complaints.complaint_count",), ())
    writer = FakeWriter(AO_SQL)
    executor = FakeExecutor(_by_region)
    body, record = _ask(T4(FakeEngine(baseline), writer, "acme"), executor)
    assert body["status"] == "ok"
    catalog = SOURCE.catalog()
    first = validate(AO_SQL, catalog, max_rows=20, source_id="acme").sql
    assert first is not None
    expected = validate(neutral_names(first, catalog), catalog, max_rows=20, source_id="acme").sql
    assert executor.calls == [(expected, ROLE)]  # the writer's SQL, not the baseline's
    assert [r["id"] for r in body["explain"]["semantic_refs"]] == ["complaints.complaint_count"]
    assert body["engine"] == {"adapter": "t4", "version": "1"}
    assert (record.engine, record.engine_version) == ("t4", "1")
    question, said, target = writer.calls[0]
    assert (question, target) == ("How many complaints by region?", "acme")
    assert ROLE in said  # a caller line, no rows or values
    assert "SELECT" not in said


@pytest.mark.parametrize(
    "decision",
    [Refusal(ReasonCode.NOT_IN_DATA), Refusal(ReasonCode.AMBIGUOUS_TERM, ("t",))],
)
def test_when_the_baseline_refuses_auto_ontology_is_not_called(decision: Refusal) -> None:
    writer = FakeWriter(AO_SQL)
    body, _ = _ask(T4(FakeEngine(decision), writer, "acme"), FakeExecutor(_by_region))
    assert body["status"] in {"no_answer", "needs_clarification"}
    assert writer.calls == []


def test_the_value_check_runs_before_auto_ontology_is_called() -> None:
    writer = FakeWriter(AO_SQL)
    missing = Proposal("SELECT 1", (), (TEXAS,))
    executor = FakeExecutor(lambda sql: _rows(["state_code"]))  # no row holds TX
    body, _ = _ask(T4(FakeEngine(missing), writer, "acme"), executor)
    assert (body["status"], body["reason_code"]) == ("no_answer", "not_in_data")
    assert writer.calls == []


def test_no_sql_from_auto_ontology_is_not_in_data() -> None:
    body, _ = _ask(
        T4(FakeEngine(Proposal("SELECT 1", (), ())), FakeWriter(None), "acme"),
        FakeExecutor(_by_region),
    )
    assert (body["status"], body["reason_code"]) == ("no_answer", "not_in_data")


@pytest.mark.parametrize("failure", [AutoOntologyFailed("rate limited"), TimeoutError()])
def test_a_failed_auto_ontology_is_an_error_not_a_refusal(failure: Exception) -> None:
    executor = FakeExecutor(_by_region)
    body, _ = _ask(
        T4(FakeEngine(Proposal("SELECT 1", (), ())), FakeWriter(failure), "acme"), executor
    )
    assert (body["status"], body["reason_code"]) == ("error", "internal")
    assert executor.calls == []


def test_the_writers_sql_is_validated_like_any_other() -> None:
    executor = FakeExecutor(_by_region)
    writer = FakeWriter("DELETE FROM acme.complaints")
    body, _ = _ask(T4(FakeEngine(Proposal("SELECT 1", (), ())), writer, "acme"), executor)
    assert (body["status"], body["reason_code"]) == ("no_answer", "validation_failed")
    assert executor.calls == []


def test_evidence_names_the_role_and_the_date_only() -> None:
    from datetime import date

    from neuron_agent.data_gateway.engine import Context

    said = evidence(Context("acme", SOURCE.catalog(), (), ROLE, date(2026, 12, 6)))
    assert said.startswith("Today is 2026-12-06. Caller: data role acme_mortgage_lead.")


def _source(**changes: object) -> SourceConfig:
    data = json.loads(SOURCE.model_dump_json())
    data.update(changes)
    return SourceConfig.model_validate(data)


def test_only_a_sample_values_source_may_name_an_auto_ontology_database() -> None:
    with pytest.raises(ValueError, match="sample_values"):
        _source(auto_ontology_target_db="acme")
    assert _source(egress="sample_values", auto_ontology_target_db="acme")


def _settings(tmp_path: Path, **values: object) -> DataGatewaySettings:
    return DataGatewaySettings(_env_file=None, secrets_dir=tmp_path, **values)  # type: ignore[call-arg]


def test_t4_answers_only_on_the_sources_that_name_a_database(tmp_path: Path) -> None:
    (tmp_path / "_auto_ontology_api_key").write_text("tok")
    sources = {
        "acme": _source(egress="sample_values", auto_ontology_target_db="acme"),
        "other": _source(source_id="other"),
    }
    baseline = FakeEngine(Refusal(ReasonCode.NOT_IN_DATA))
    chosen = _engines(
        _settings(tmp_path, engine="t4", auto_ontology_url="http://ao.test"), sources, baseline
    )
    assert isinstance(chosen["acme"], T4)
    assert chosen["other"] is baseline
    assert _engines(_settings(tmp_path), sources, baseline) == dict.fromkeys(sources, baseline)
    assert _engines(_settings(tmp_path, engine="t4"), {"other": sources["other"]}, baseline) == {
        "other": baseline
    }


def test_t4_without_its_url_or_token_does_not_start(tmp_path: Path) -> None:
    sources = {"acme": _source(egress="sample_values", auto_ontology_target_db="acme")}
    settings = _settings(tmp_path, engine="t4")
    fake_engine = FakeEngine(Refusal(ReasonCode.INTERNAL))
    with pytest.raises(RuntimeError, match="AUTO_ONTOLOGY"):
        _engines(settings, sources, fake_engine)


# --- C7: every literal of T4's SQL (DG-03.03, #704) -------------------------------------------

VISIBLE = {"EAST", "Mortgage", "Servicemember", "Web"}  # what the caller's rows hold


def _lookups(sql: str) -> Rows:
    """Answers a lookup from VISIBLE: an exact `=`, or an `ILIKE` pattern."""
    import re

    if (m := re.search(r"ILIKE '((?:[^']|'')*)'", sql)) is not None:
        pattern = re.escape(m.group(1).replace("''", "'")).replace("%", ".*").replace("_", ".")
        hit = any(re.fullmatch(pattern, v, flags=re.I) for v in VISIBLE)
        return _rows(["1"], (1,)) if hit else _rows(["1"])
    if (m := re.search(r"= '((?:[^']|'')*)'", sql)) is not None and sql.startswith("SELECT 1"):
        return _rows(["1"], (1,)) if m.group(1).replace("''", "'") in VISIBLE else _rows(["1"])
    return _by_region(sql)


def _t4(sql: str) -> T4:
    return T4(FakeEngine(Proposal("SELECT 1", (), ())), FakeWriter(sql), "acme")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT CASE WHEN region_id = 'WEST' THEN 1 ELSE 0 END FROM acme.complaints",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id = 'EAST' OR tags = 'Older American'",
        "SELECT 'Wells Fargo & Company' AS secret, COUNT(*) FROM acme.complaints",
        "SELECT COUNT(*) FROM acme.complaints WHERE submitted_via NOT IN ('Web', 'Fax')",
        "SELECT COUNT(*) FROM acme.complaints WHERE submitted_via ILIKE '%postal%'",
        "SELECT COUNT(*) FROM acme.complaints WHERE date_received::text <> 'TX-secret-note'",
        # a number test passes the validator, but its digits could spell a value it has seen
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '^4111[0-9]+$'",
    ],
    ids=["case", "or", "selected", "not-in", "pattern", "any-column", "number-test"],
)
def test_a_string_the_caller_cannot_see_anywhere_in_t4s_sql_refuses(sql: str) -> None:
    executor = FakeExecutor(_lookups)
    body, _ = _ask(_t4(sql), executor)
    assert (body["status"], body["reason_code"]) == ("no_answer", "not_in_data")
    assert all(call.startswith("SELECT 1") for call, _ in executor.calls)  # only lookups ran


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id = 'EAST' OR tags = 'Servicemember'",
        "SELECT COUNT(*) FROM acme.complaints WHERE submitted_via ILIKE '%we%'",
        "SELECT DATE_TRUNC('month', date_received), COUNT(*) FROM acme.complaints"
        " WHERE date_received >= '2025-01-01' AND date_received < DATE '2025-04-01'"
        " + INTERVAL '1 month' GROUP BY 1",
        "SELECT TO_CHAR(date_received, 'YYYY-MM'), 'Q' || CAST(EXTRACT(QUARTER FROM"
        " date_received) AS INT) FROM acme.complaints",
        "SELECT COUNT(*) FILTER (WHERE date_received >= CURRENT_DATE - INTERVAL '7 days'),"
        " COUNT(*) FILTER (WHERE date_received < CURRENT_DATE - INTERVAL '7 days'"
        " AND date_received >= CURRENT_DATE - INTERVAL '1 day' - INTERVAL '2 weeks')"
        " FROM acme.complaints",
    ],
    ids=["visible", "pattern", "dates", "formats", "short-intervals"],
)
def test_t4s_sql_with_only_visible_or_harmless_strings_answers(sql: str) -> None:
    executor = FakeExecutor(_lookups)
    body, _ = _ask(_t4(sql), executor)
    assert body["status"] == "ok", body
    assert not executor.calls[-1][0].startswith("SELECT 1")  # the statement itself ran last


def test_a_lookup_that_fails_refuses_t4_as_an_error() -> None:
    def failing(sql: str) -> Rows | Exception:
        if sql.startswith("SELECT 1"):
            return ExecutionFailed("lookup failed")
        return _by_region(sql)

    executor = FakeExecutor(failing)
    sql = "SELECT 'EAST' AS r, COUNT(*) FROM acme.complaints"
    body, _ = _ask(_t4(sql), executor)
    assert (body["status"], body["reason_code"]) == ("error", "internal")


def test_too_many_lookups_refuses_t4_as_an_error() -> None:
    labels = ", ".join(f"'label {i}'" for i in range(9))
    sql = f"SELECT COUNT(*) FROM acme.complaints WHERE tags NOT IN ({labels})"  # noqa: S608
    seen: list[str] = []

    def lookups(statement: str) -> Rows:
        seen.append(statement)
        if not statement.startswith("SELECT 1"):
            return _by_region(statement)
        found = '"sub_products"' in statement  # every literal is held only in the last column
        return _rows(["1"], (1,)) if found else _rows(["1"])

    body, _ = _ask(_t4(sql), FakeExecutor(lookups))
    assert (body["status"], body["reason_code"]) == ("error", "internal")
    assert len(seen) == MAX_EVERY_LITERAL_LOOKUPS  # NOT IN is not a required condition: C7 only


def test_the_baseline_keeps_dg_01_18s_check_only() -> None:
    sql = "SELECT 'not visible' AS label, COUNT(*) FROM acme.complaints"
    body, _ = _ask(FakeEngine(Proposal(sql, (), ())), FakeExecutor(_lookups))  # type: ignore[arg-type]
    assert body["status"] == "ok"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT E'WEST secret' AS x FROM acme.complaints",
        "SELECT X'4142' FROM acme.complaints",
        "SELECT N'WEST' FROM acme.complaints",
        "SELECT B'101' FROM acme.complaints",
        "SELECT U&'d\\0061t' FROM acme.complaints",
    ],
    ids=["escape", "hex", "national", "bits", "unicode"],
)
def test_a_string_form_the_check_does_not_read_fails_closed(sql: str) -> None:
    executor = FakeExecutor(_lookups)
    body, _ = _ask(_t4(sql), executor)
    assert (body["status"], body["reason_code"]) == ("error", "internal")
    assert all(call.startswith("SELECT 1") for call, _ in executor.calls)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT CONCAT('W', 'E', 'S', 'T') FROM acme.complaints",
        "SELECT 'W' || 'E' || 'S' AS r FROM acme.complaints",
        "SELECT 'A' || 'B' || 'B' || 'A' AS r FROM acme.complaints",  # two letters as a code
        "SELECT COUNT(*) FROM acme.complaints WHERE date_received IN ("  # noqa: S608
        + ", ".join(["'2025-01-01'", "'2025-01-02'"] * 6)
        + ")",
        "SELECT COUNT(*) FROM acme.complaints WHERE date_received < CAST('2025-04-01' AS DATE)"
        " + INTERVAL '5 westsecret'",
        "SELECT COUNT(*) FROM acme.complaints WHERE date_received::text = '2025-13-45'",
    ],
    ids=["concat", "pipes", "binary", "binary-dates", "interval-word", "not-a-date"],
)
def test_values_spelled_in_harmless_looking_pieces_refuse(sql: str) -> None:
    body, _ = _ask(_t4(sql), FakeExecutor(_lookups))
    assert body["status"] in {"no_answer", "error"}, body


def test_names_it_writes_are_neutral_in_the_sql_shown() -> None:
    sql = (
        'WITH "WEST secret" AS (SELECT region_id FROM acme.complaints) '
        'SELECT w.region_id AS "Wells Fargo 4411", COUNT(*) AS "TX note" '
        'FROM "WEST secret" AS w GROUP BY w.region_id'
    )
    body, _ = _ask(_t4(sql), FakeExecutor(_lookups))
    assert body["status"] == "ok", body
    shown = body["explain"]["sql"]
    for secret in ("WEST", "Wells", "4411", "TX"):
        assert secret not in shown
    assert "region_id" in shown  # catalog names stay
    assert "acme" in shown


def _acme_sql() -> list[str]:
    path = Path(__file__).resolve().parents[1] / "fixtures/data_gateway/acme_questions"
    found = []
    for line in (path / "questions.jsonl").read_text().splitlines():
        q = json.loads(line)
        found += [q[k] for k in ("reference_sql", "alternative_sql") if q.get(k)]
        found += list(q.get("accepted_forms_sql") or [])
    return found


def test_every_acme_reference_query_passes_the_structural_rules() -> None:
    """Names, string forms and short strings: no right answer in Acme's set is refused by them
    (each literal is then looked up live; here every lookup finds a row)."""
    catalog = SOURCE.catalog()
    found = _rows(["1"], (1,))
    queries = _acme_sql()
    assert len(queries) > 100
    for sql in queries:
        first = validate(sql, catalog, max_rows=20, source_id="acme").sql
        assert first is not None, sql
        neutral = validate(neutral_names(first, catalog), catalog, max_rows=20, source_id="acme")
        assert neutral.sql is not None, sql
        outcome = check_every_literal(neutral.sql, catalog, lambda _s, _n: found)
        assert outcome is Outcome.FOUND, sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT CONCAT(' W', 'E ', ' S ', ' T') FROM acme.complaints",
        "SELECT TO_CHAR(date_received, '%W%E%S%T') FROM acme.complaints",
        "SELECT COUNT(*) FROM acme.complaints WHERE date_received::text <> '2024-01-01W10'",
        "SELECT COUNT(*) FROM acme.complaints WHERE date_received NOT IN ("  # noqa: S608
        + ", ".join(f"'2025-01-{d:02d}'" for d in range(1, 13))
        + ")",
    ],
    ids=["padded", "format-letters", "date-separator", "many-dates"],
)
def test_second_review_channels_refuse(sql: str) -> None:
    body, _ = _ask(_t4(sql), FakeExecutor(_lookups))
    assert body["status"] in {"no_answer", "error"}, body


def test_unquoted_names_fold_and_renames_never_collide() -> None:
    catalog = SOURCE.catalog()
    out = neutral_names("SELECT Region_ID AS a, 1 AS b, 2 AS c FROM acme.complaints", catalog)
    assert "Region_ID" in out  # a real column, folded, so not renamed
    assert {"n1", "n2", "n3"} <= set(re.findall(r"n\d+", out))


def test_a_refusal_on_the_words_is_audited_as_the_engines_and_t4_never_writes() -> None:
    writer = FakeWriter(AO_SQL)
    engine = T4(ByQuestion({"Regions?": Refusal(ReasonCode.OUT_OF_SCOPE)}), writer, "acme")
    record = Record(query_id="a" * 32, tool="ask")
    reply = ask(
        AskRequest(source_id="acme", question="precise", user_message="Regions?"),
        role=ROLE,
        source=SOURCE,
        engine=engine,
        executor=FakeExecutor(_by_region),  # type: ignore[arg-type]
        store=STORE,
        record=record,
    )
    assert (reply.status, reply.reason_code) == (Status.NO_ANSWER, ReasonCode.OUT_OF_SCOPE)
    assert (record.engine, record.engine_version) == ("t4", "1")
    assert writer.calls == []


def test_on_query_metric_t4_only_decides_on_the_words_and_never_writes() -> None:
    writer = FakeWriter(AO_SQL)
    engine = T4(ByQuestion({"Rank them.": Refusal(ReasonCode.OUT_OF_SCOPE)}), writer, "acme")
    request = QueryMetricRequest(
        source_id="acme", metric="complaints.complaint_count", user_message="Rank them."
    )
    reply = query_metric(
        request,
        role=ROLE,
        source=SOURCE,
        executor=FakeExecutor(_by_region),  # type: ignore[arg-type]
        store=STORE,
        record=Record(query_id="m" * 32, tool="query_metric"),
        engine=engine,
    )
    assert reply.reason_code == ReasonCode.OUT_OF_SCOPE
    assert writer.calls == []


def test_the_writer_gets_what_is_left_of_the_callers_wait() -> None:
    writer = FakeWriter(AO_SQL)
    engine = T4(FakeEngine(Proposal("SELECT 1", (), ())), writer, "acme")
    context = Context("acme", SOURCE.catalog(), (), ROLE, date(2026, 1, 1))
    engine.write("q", context)
    with one_budget(30.0):
        engine.write("q", context)
    assert writer.timeouts[0] is None
    assert writer.timeouts[1] is not None and 29.0 < writer.timeouts[1] <= 30.0
    with one_budget(0.0), pytest.raises(EngineTimeout):
        engine.write("q", context)
    assert len(writer.calls) == 2


def test_closing_t4_closes_its_writer() -> None:
    closed: list[bool] = []
    writer = FakeWriter(AO_SQL)
    writer.close = lambda: closed.append(True)  # type: ignore[attr-defined]
    T4(FakeEngine(Proposal("SELECT 1", (), ())), writer, "acme").close()
    assert closed == [True]
