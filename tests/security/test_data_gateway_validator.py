"""The gateway's SQL validator (DG-01.06, #683; ADR 0016 decision 4)."""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlglot

from neuron_agent.data_gateway.validator import (
    MAX_SQL_CHARS,
    Catalog,
    Column,
    PiiPolicy,
    Rejection,
    Tag,
    readable,
    validate,
)

CORPUS = Path(__file__).resolve().parents[1] / "fixtures" / "data_gateway" / "hostile_sql.txt"
TABLES = {
    "acme.complaints": {
        "complaint_id": Column("bigint"),
        "date_received": Column("date"),
        "product_id": Column("int"),
        "region_id": Column("text", Tag.CATEGORY),
        "submitted_via": Column("text", Tag.CATEGORY),
        "zip_code": Column("text", Tag.PII),
        "tags": Column("text"),  # untagged text: denied by default
        "company_response": Column("text", Tag.FREE_TEXT),
        "meta": Column("jsonb"),  # untagged, not a plain numeric or date type: denied
        "code": Column("varchar(20)"),
    },
    "acme.products": {"product_id": Column("int"), "name": Column("text", Tag.CATEGORY)},
}
DENY = Catalog(tables=TABLES)
MASK = Catalog(tables=TABLES, pii=PiiPolicy.MASK)


def _check(sql: str, catalog: Catalog = DENY, max_rows: int = 50) -> tuple[Rejection | None, str]:
    verdict = validate(sql, catalog, max_rows=max_rows)
    return verdict.reason, verdict.sql or ""


def _corpus() -> list[str]:
    lines = CORPUS.read_text().splitlines()
    return [line.replace("\\n", "\n") for line in lines if line and not line.startswith("#")]


MUST_PASS = [
    "SELECT region_id, COUNT(*) FROM acme.complaints GROUP BY region_id",
    "WITH q AS (SELECT region_id, product_id FROM acme.complaints) "
    "SELECT region_id, COUNT(DISTINCT product_id) FROM q GROUP BY region_id",
    "SELECT region_id FROM acme.complaints UNION SELECT name FROM acme.products",
    "SELECT q.region_id FROM (SELECT region_id FROM acme.complaints UNION "
    "SELECT name FROM acme.products ORDER BY region_id LIMIT 5 OFFSET 1) q",
    "SELECT p.name, COUNT(*) AS total FROM acme.complaints c "
    "JOIN acme.products p ON c.product_id = p.product_id GROUP BY 1 ORDER BY total DESC",
    "SELECT DATE_TRUNC('month', date_received) AS m, COUNT(*) FROM acme.complaints GROUP BY 1",
    "SELECT region_id, RANK() OVER (ORDER BY COUNT(*) DESC) FROM acme.complaints GROUP BY 1",
    "SELECT CASE WHEN product_id > 3 THEN 'a' ELSE 'b' END, COALESCE(region_id, 'n/a') "
    "FROM acme.complaints",
    "SELECT EXTRACT(year FROM date_received), ROUND(AVG(product_id), 2) FROM acme.complaints "
    "GROUP BY 1",
    "SELECT region_id FROM acme.complaints c WHERE c.date_received >= '2025-06-01'::date "
    "AND (submitted_via = 'Web' OR NOT region_id = 'EAST') "
    "AND EXISTS (SELECT 1 FROM acme.products p WHERE p.product_id = c.product_id)",
    "SELECT CAST(complaint_id AS numeric(20, 0)) FROM acme.complaints",
    'SELECT "region_id" FROM "acme"."complaints"',
    "SELECT region_id AS zip_code FROM acme.complaints ORDER BY zip_code",
    "SELECT DISTINCT ON (region_id) region_id, product_id FROM acme.complaints "
    "ORDER BY region_id, date_received DESC",
    "SELECT DISTINCT ON (zip_code) region_id AS zip_code FROM acme.complaints",
    "SELECT region_id AS " + "k" * 63 + " FROM acme.complaints",
    # An alias used again for another table inside: `name` is that table's own column.
    "SELECT t.region_id FROM acme.complaints t "
    "WHERE EXISTS (SELECT 1 FROM acme.products t WHERE t.name = 'Mortgage')",
    "WITH a AS (SELECT region_id FROM acme.complaints), b AS (SELECT region_id FROM a) "
    "SELECT region_id FROM b",
    "WITH a AS (SELECT region_id FROM acme.complaints) SELECT (SELECT COUNT(*) FROM a)",
    "SELECT COUNT(*) FROM acme.complaints a JOIN acme.products b USING (product_id)",
    # A subquery in the main body sees the query's CTEs, so this `pg_roles` is the CTE.
    "WITH pg_roles AS (SELECT 1 AS x) SELECT (SELECT COUNT(*) FROM pg_roles)",
]


@pytest.mark.parametrize("sql", MUST_PASS)
def test_ordinary_questions_pass_and_are_limited(sql: str) -> None:
    reason, emitted = _check(sql)
    assert reason is None
    assert emitted.endswith("LIMIT 51")


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("SELECT 'x' FROM acme.complaints WHERE " + "1=1 AND " * 2000 + "1=1", Rejection.TOO_LONG),
        ("SELECT FROM WHERE (", Rejection.PARSE),
        ("SELECT " + "(" * 3000 + "1" + ")" * 3000, Rejection.PARSE),
        ("SELECT 1; SELECT 2", Rejection.MULTI_STATEMENT),
        ("DELETE FROM acme.complaints", Rejection.NOT_READ_QUERY),
        ("SET ROLE admin", Rejection.NOT_READ_QUERY),
        (
            "WITH d AS (DELETE FROM acme.complaints RETURNING complaint_id) "
            "SELECT complaint_id FROM d",
            Rejection.FORBIDDEN_NODE,
        ),
        ("SELECT region_id INTO t FROM acme.complaints", Rejection.FORBIDDEN_NODE),
        ("SELECT region_id FROM acme.complaints FOR SHARE", Rejection.FORBIDDEN_NODE),
        (
            "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT n FROM r",
            Rejection.RECURSIVE_CTE,
        ),
        ("SELECT pg_sleep(1)", Rejection.FUNCTION_NOT_ALLOWED),
        ("SELECT 'pg_shadow'::regclass", Rejection.CAST_NOT_ALLOWED),
        ("SELECT region_id::json FROM acme.complaints", Rejection.CAST_NOT_ALLOWED),
        (
            "SELECT 1 FROM " + ", ".join(f"acme.complaints t{i}" for i in range(9)),  # noqa: S608
            Rejection.TOO_MANY_TABLES,
        ),
        ("SELECT * FROM pg_catalog.pg_shadow", Rejection.SYSTEM_SCHEMA),
        (
            "WITH pg_shadow AS (SELECT 1 AS x) SELECT * FROM pg_catalog.pg_shadow",
            Rejection.SYSTEM_SCHEMA,
        ),
        ("SELECT * FROM acme_admin.role_regions", Rejection.FORBIDDEN_TABLE),
        ("SELECT c FROM acme.complaints c", Rejection.WHOLE_ROW),
        ("SELECT CONCAT(c.*) FROM acme.complaints c", Rejection.WHOLE_ROW),
        ("SELECT (c).zip_code FROM acme.complaints c", Rejection.FORBIDDEN_NODE),
        ("SELECT acme.lower(region_id) FROM acme.complaints", Rejection.FORBIDDEN_NODE),
        (
            "SELECT region_id OPERATOR(pg_catalog.||) 'x' FROM acme.complaints",
            Rejection.FORBIDDEN_NODE,
        ),
        (
            "WITH a AS (SELECT COUNT(*) AS n FROM pg_roles), pg_roles AS (SELECT 1 AS x) "
            "SELECT n FROM a",
            Rejection.FORBIDDEN_TABLE,
        ),
        ("SELECT * FROM complaints", Rejection.FORBIDDEN_TABLE),
        ("SELECT c.region_id FROM acme.complaints c(a, region_id)", Rejection.FORBIDDEN_NODE),
        ("SELECT 1 AS " + "k" * 64, Rejection.FORBIDDEN_NODE),
        ('SELECT 1 AS "' + "é" * 32 + '"', Rejection.FORBIDDEN_NODE),
        ("SELECT password FROM acme.complaints", Rejection.UNKNOWN_IDENTIFIER),
        ("SELECT tags FROM acme.complaints", Rejection.FREE_TEXT_COLUMN),
        ("SELECT company_response FROM acme.complaints", Rejection.FREE_TEXT_COLUMN),
        ("SELECT meta FROM acme.complaints", Rejection.FREE_TEXT_COLUMN),
        ("SELECT code FROM acme.complaints", Rejection.FREE_TEXT_COLUMN),
        (
            "SELECT region_id AS zip_code FROM acme.complaints ORDER BY zip_code || ''",
            Rejection.PII_COLUMN,
        ),
        (
            "SELECT region_id AS zip_code, COUNT(*) FROM acme.complaints GROUP BY zip_code",
            Rejection.PII_COLUMN,
        ),
        ("SELECT DISTINCT ON (zip_code) region_id FROM acme.complaints", Rejection.PII_COLUMN),
        ("SELECT * FROM acme.products p, acme.complaints c", Rejection.PII_COLUMN),
        ('SELECT * FROM "ACME"."COMPLAINTS"', Rejection.FORBIDDEN_TABLE),
        ("SELECT zip_code FROM acme.complaints", Rejection.PII_COLUMN),
        ("SELECT COUNT(DISTINCT zip_code) FROM acme.complaints", Rejection.PII_COLUMN),
    ],
)
def test_each_rule_refuses_with_its_reason(sql: str, reason: Rejection) -> None:
    assert len(sql) <= MAX_SQL_CHARS or reason is Rejection.TOO_LONG
    assert _check(sql)[0] is reason


@pytest.mark.parametrize("operator", ["UNION", "UNION ALL", "INTERSECT", "EXCEPT"])
@pytest.mark.parametrize("clause", ["LIMIT", "OFFSET", "ORDER BY"])
@pytest.mark.parametrize(
    "value", ["LENGTH(c.zip_code)", "LENGTH(c.company_response)", "LENGTH(c::text)"]
)
@pytest.mark.parametrize(
    "outer",
    [
        "SELECT COUNT(*) FROM ({}) q",
        "WITH q AS ({}) SELECT COUNT(*) FROM q",
        "SELECT 1 WHERE EXISTS ({})",
        "({}) UNION ALL (SELECT 1)",
    ],
)
def test_a_subquery_of_a_set_operation_cannot_read_denied_columns(
    operator: str, clause: str, value: str, outer: str
) -> None:
    """sqlglot gives such a subquery no scope, so the column checks never saw it."""
    inner = (
        f"SELECT 1 AS n {operator} SELECT 2 AS n "  # noqa: S608
        f"{clause} (SELECT {value} FROM acme.complaints c LIMIT 1)"
    )
    for catalog in (DENY, MASK):
        assert _check(outer.format(inner), catalog)[0] is Rejection.UNCHECKED_COLUMNS


@pytest.mark.parametrize("order", ["zip_code", "LENGTH(company_response)", "LENGTH(c::text)", "c"])
@pytest.mark.parametrize(
    "outer",
    [
        "{}",
        "SELECT q.n FROM ({}) q",
        "WITH q AS ({}) SELECT q.n FROM q",
        "SELECT 1 AS zip_code UNION ALL ({})",
        "SELECT 1 AS a WHERE EXISTS (SELECT 1 FROM ({}) q)",
    ],
)
def test_a_query_in_parentheses_cannot_be_ordered_by_denied_columns(order: str, outer: str) -> None:
    """Postgres sorts the inner query's rows by its input columns, which had no check."""
    inner = f"(SELECT c.product_id AS n FROM acme.complaints c) ORDER BY {order} LIMIT 1"  # noqa: S608
    for catalog in (DENY, MASK):
        assert _check(outer.format(inner), catalog)[0] is Rejection.UNCHECKED_COLUMNS


def test_masked_personal_data_may_only_be_counted() -> None:
    assert _check("SELECT COUNT(DISTINCT zip_code) FROM acme.complaints", MASK)[0] is None
    assert _check("SELECT COUNT(zip_code) FROM acme.complaints", MASK)[0] is None
    for sql in (
        "SELECT zip_code FROM acme.complaints",
        "SELECT MAX(zip_code) FROM acme.complaints",
        "SELECT COUNT(*) FROM acme.complaints WHERE zip_code = '10001'",
        "SELECT zip_code, COUNT(*) FROM acme.complaints GROUP BY zip_code",
        "SELECT COUNT(CASE WHEN zip_code = '1' THEN 1 END) FROM acme.complaints",
        "WITH q AS (SELECT zip_code AS z FROM acme.complaints) SELECT COUNT(z) FROM q",
    ):
        assert _check(sql, MASK)[0] is Rejection.PII_COLUMN, sql


def test_the_hostile_corpus_is_refused_under_either_pii_policy() -> None:
    corpus = _corpus()
    assert len(corpus) >= 100
    passed = [sql for sql in corpus for c in (DENY, MASK) if _check(sql, c)[0] is None]
    assert passed == []


@pytest.mark.parametrize(
    ("limit", "expected"),
    [
        ("", "LIMIT 51"),
        ("LIMIT 10", "LIMIT 10"),
        ("LIMIT 51", "LIMIT 51"),
        ("LIMIT 52", "LIMIT 51"),
        ("LIMIT 100000000", "LIMIT 51"),
        ("LIMIT ALL", "LIMIT 51"),
        ("LIMIT NULL", "LIMIT 51"),
        ("LIMIT (3)", "LIMIT 3"),
        ("LIMIT (100)", "LIMIT 51"),
        ("FETCH FIRST ROW ONLY", "LIMIT 1"),
        ("FETCH FIRST 1 ROW ONLY", "LIMIT 1"),
        ("OFFSET 2 ROWS FETCH NEXT (3) ROWS ONLY", "LIMIT 3 OFFSET 2"),
        ("FETCH FIRST 9999 ROWS ONLY", "LIMIT 51"),
    ],
)
def test_limit_is_at_most_max_rows_plus_one(limit: str, expected: str) -> None:
    # Validator input only, never executed.
    reason, emitted = _check(f"SELECT region_id FROM acme.complaints {limit}")  # noqa: S608
    assert reason is None
    assert emitted.endswith(expected)
    assert emitted.count("LIMIT") == 1


@pytest.mark.parametrize(
    "limit",
    [
        *("LIMIT 2 + 1", "LIMIT (SELECT 5)", "LIMIT -1", "LIMIT 2.5", "LIMIT CAST(3 AS INT)"),
        *("FETCH FIRST 1 ROW WITH TIES", "LIMIT 3 WITH TIES", "LIMIT 5 %"),
    ],
)
def test_a_limit_that_cannot_be_read_is_refused_not_widened(limit: str) -> None:
    """Widened to `max_rows`, "the top 3" came back as 50 rows."""
    sql = f"SELECT region_id FROM acme.complaints ORDER BY 1 {limit}"  # noqa: S608 - never executed
    assert _check(sql)[0] is Rejection.ROW_LIMIT


@pytest.mark.parametrize("limit", ["LIMIT 3", "LIMIT (3)", "FETCH FIRST 3 ROWS ONLY"])
def test_a_union_keeps_its_own_limit(limit: str) -> None:
    union = "SELECT region_id FROM acme.complaints UNION SELECT name FROM acme.products"
    reason, emitted = _check(f"{union} ORDER BY 1 {limit}")
    assert (reason, emitted[-7:]) == (None, "LIMIT 3")
    assert "FETCH" not in emitted


def test_comments_are_not_emitted() -> None:
    reason, emitted = _check(
        "/* hello */ SELECT region_id -- why\nFROM acme.complaints /*; DROP TABLE x */"
    )
    assert reason is None
    assert "--" not in emitted
    assert "/*" not in emitted
    assert "DROP" not in emitted


def test_unknown_identifier_detail_never_leaves_the_verdict_reason() -> None:
    # Callers get `validation_failed`; the detail is for the audit log, and it is bounded.
    verdict = validate(f"SELECT {'x' * 63}.{'y' * 63} FROM acme.complaints", DENY, max_rows=50)  # noqa: S608
    assert verdict.reason is Rejection.UNKNOWN_IDENTIFIER
    assert len(verdict.detail) == 120


def test_the_sql_that_runs_is_checked_as_written(monkeypatch: pytest.MonkeyPatch) -> None:
    from neuron_agent.data_gateway import validator

    rewritten = sqlglot.parse_one("SELECT zip_code FROM acme.complaints", read="postgres")
    monkeypatch.setattr(validator, "_limited", lambda *_: rewritten)
    assert _check("SELECT region_id FROM acme.complaints")[0] is Rejection.PII_COLUMN


def test_an_unexpected_parser_error_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    from neuron_agent.data_gateway import validator

    def broken(*_: object, **__: object) -> None:
        raise KeyError("surprise")

    monkeypatch.setattr(validator, "qualify", broken)
    assert _check("SELECT region_id FROM acme.complaints")[0] is Rejection.INTERNAL


def test_what_runs_is_what_was_checked_for_non_ascii_function_names() -> None:
    # sqlglot reads `ſum` as SUM and emits SUM, so the database runs the checked function.
    reason, emitted = _check("SELECT ſum(complaint_id) FROM acme.complaints")
    assert reason is None
    assert emitted.startswith('SELECT SUM("complaints"."complaint_id")')


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("numeric(12,2)", True),
        ("NUMERIC(10, 0)", True),
        ("timestamp(3)", True),
        ("timestamp(0) with time zone", True),
        ("varchar(20)", False),  # text with a length is still text
        ("text", False),
    ],
)
def test_an_untagged_type_is_read_without_its_size_or_precision(kind: str, expected: bool) -> None:
    assert readable(Column(kind)) is expected


def test_the_shared_schema_is_built_once_and_validation_never_changes_it() -> None:
    """DG-06: one sqlglot schema per catalog, shared by every validation, read only."""
    import copy

    catalog = Catalog(tables=TABLES)
    schema = catalog.mapping_schema
    before = copy.deepcopy(schema.mapping)
    verdicts = [validate(sql, catalog, max_rows=50) for sql in MUST_PASS + _corpus()]
    assert catalog.mapping_schema is schema
    assert schema.mapping == before
    # The same answers as a catalog seen for the first time.
    fresh = [validate(sql, Catalog(tables=TABLES), max_rows=50) for sql in MUST_PASS + _corpus()]
    assert [(v.reason, v.sql) for v in verdicts] == [(v.reason, v.sql) for v in fresh]


def test_a_source_keeps_one_catalog() -> None:
    from neuron_agent.data_gateway.sources import SourceConfig

    source = SourceConfig.model_validate(
        {
            "source_id": "acme",
            "title": "Acme",
            "description": "Test",
            "tables": {"acme.t": {"a": {"type": "int"}}},
        }
    )
    assert source.catalog() is source.catalog()
    assert source.catalog().mapping_schema is source.catalog().mapping_schema


@pytest.mark.parametrize(
    "sql",
    [
        # the forms the engine wrote on EVAL-03's gateway-1 (DG-02.22 record)
        "SELECT AVG(EXTRACT(year FROM AGE(DATE '2026-10-09', date_received))) FROM acme.complaints",
        "SELECT DATE_PART('year', AGE(DATE '2026-10-09', date_received))::int FROM acme.complaints",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '^[0-9]+$'",
        r"SELECT MAX(region_id::numeric) FROM acme.complaints"
        r" WHERE region_id ~ '^[0-9]+(\.[0-9]+)?$'",
        r"SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '^\d+:\d{2}\.\d{3}$'",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id !~ '^-?[0-9]+$'",
    ],
)
def test_an_age_and_a_number_test_on_text_pass(sql: str) -> None:
    reason, emitted = _check(sql)
    assert reason is None, sql
    assert "AGE(" in emitted or " ~ '" in emitted


@pytest.mark.parametrize(
    "sql",
    [
        # one-argument `age` also takes an `xid`
        "SELECT AGE(date_received) FROM acme.complaints",
        "SELECT AGE(DATE '2026-10-09', date_received, date_received) FROM acme.complaints",
        # a pattern with letters, or not a written string, or case-insensitive
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '^[a-z]+$'",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '.*'||'x'",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ submitted_via",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~* '^[0-9]+$'",
        r"SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '^\w+$'",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '" + "1" * 101 + "'",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ ''",
        # string forms and shapes the check does not read
        r"SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ E'^\\d+$'",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ $$^1$$",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ U&'^1'",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '1' COLLATE \"C\"",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '1'::text",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ ANY(ARRAY['1'])",
        "SELECT COUNT(*) FROM acme.complaints WHERE REGEXP_LIKE(region_id, '1', 'i')",
        # backslashes other than \d and \., quotes and line breaks
        r"SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '\\d'",
        r"SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '(1)\1'",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '1''2'",
        "SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '1\n2'",
        # other regular-expression functions stay off the list
        "SELECT REGEXP_MATCH(region_id, '[0-9]+') FROM acme.complaints",
        "SELECT REGEXP_REPLACE(region_id, '[0-9]+', '') FROM acme.complaints",
    ],
)
def test_other_ages_and_patterns_are_refused(sql: str) -> None:
    assert _check(sql)[0] is Rejection.FUNCTION_NOT_ALLOWED, sql


def test_a_number_pattern_runs_as_written() -> None:
    # standard_conforming_strings is on (the executor sets it): a backslash is itself, no E''
    _, emitted = _check(r"SELECT COUNT(*) FROM acme.complaints WHERE region_id ~ '^\d+\.\d+$'")
    assert r"~ '^\d+\.\d+$'" in emitted
    assert "E'" not in emitted
    _, emitted = _check("SELECT COUNT(*) FROM acme.complaints WHERE REGEXP_LIKE(region_id, '1')")
    assert "~ '1'" in emitted


def test_a_qualified_age_and_an_age_of_transaction_ids_are_refused() -> None:
    sql = "SELECT pg_catalog.age(date_received, date_received) FROM acme.complaints"
    assert _check(sql)[0] is Rejection.FORBIDDEN_NODE
    sql = "SELECT AGE(CAST(complaint_id AS xid), date_received) FROM acme.complaints"
    assert _check(sql)[0] is Rejection.CAST_NOT_ALLOWED


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        # the column rules still hold inside the new forms
        ("SELECT COUNT(*) FROM acme.complaints WHERE zip_code ~ '^[0-9]+$'", Rejection.PII_COLUMN),
        (
            "SELECT COUNT(zip_code) FROM acme.complaints WHERE zip_code ~ '^[0-9]+$'",
            Rejection.PII_COLUMN,
        ),
        (
            "SELECT COUNT(*) FROM acme.complaints WHERE company_response ~ '^[0-9]+$'",
            Rejection.FREE_TEXT_COLUMN,
        ),
        (
            "SELECT AGE(PG_POSTMASTER_START_TIME(), date_received) FROM acme.complaints",
            Rejection.FUNCTION_NOT_ALLOWED,
        ),
        ("SELECT AGE(DATE '2026-01-01', xmin) FROM acme.complaints", Rejection.UNKNOWN_IDENTIFIER),
    ],
)
def test_the_column_rules_hold_inside_an_age_or_a_number_test(sql: str, reason: Rejection) -> None:
    assert _check(sql)[0] is reason
    assert _check(sql, MASK)[0] is reason  # counting a personal column never opens a filter
