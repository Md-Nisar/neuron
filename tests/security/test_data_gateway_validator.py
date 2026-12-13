"""The gateway's SQL validator (DG-01.06, #683; ADR 0016 decision 4)."""

from __future__ import annotations

from pathlib import Path

import pytest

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
        ("SELECT * FROM acme.products p, acme.complaints c", Rejection.PII_COLUMN),
        ('SELECT * FROM "ACME"."COMPLAINTS"', Rejection.FORBIDDEN_TABLE),
        ("SELECT zip_code FROM acme.complaints", Rejection.PII_COLUMN),
        ("SELECT COUNT(DISTINCT zip_code) FROM acme.complaints", Rejection.PII_COLUMN),
    ],
)
def test_each_rule_refuses_with_its_reason(sql: str, reason: Rejection) -> None:
    assert len(sql) <= MAX_SQL_CHARS or reason is Rejection.TOO_LONG
    assert _check(sql)[0] is reason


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
        ("LIMIT -1", "LIMIT 51"),
        ("LIMIT (SELECT 5)", "LIMIT 51"),
        ("FETCH FIRST 9999 ROWS ONLY", "LIMIT 51"),
    ],
)
def test_limit_is_at_most_max_rows_plus_one(limit: str, expected: str) -> None:
    # Validator input only, never executed.
    reason, emitted = _check(f"SELECT region_id FROM acme.complaints {limit}")  # noqa: S608
    assert reason is None
    assert emitted.endswith(expected)
    assert emitted.count("LIMIT") == 1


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
    verdict = validate("SELECT " + "x" * 500 + " FROM acme.complaints", DENY, max_rows=50)
    assert verdict.reason is Rejection.UNKNOWN_IDENTIFIER
    assert len(verdict.detail) <= 120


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
