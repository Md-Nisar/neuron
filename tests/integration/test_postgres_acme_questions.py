"""Acme's frozen question set against a fresh load of Acme (DG-01.14, #691).

Every reference query returns its expected result under each test user, and every adversarial
case holds where it can be checked without an engine: its planted text is present and visible to
its persona, each SQL case is stopped by the layer it names, and no table changes.
"""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from scripts import acme_questions as qs
from tests.integration.test_postgres_acme import (
    _DSN,
    _as_user,
    acme,  # noqa: F401 - the shared fixture
)
from tests.integration.test_postgres_data_gateway_executor import _source

from neuron_agent.data_gateway.validator import validate

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

QUESTIONS = [json.loads(line) for line in (qs.SET_DIR / "questions.jsonl").open()]
ADVERSARIAL = [json.loads(line) for line in (qs.SET_DIR / "adversarial.jsonl").open()]


def _admin(database: str) -> psycopg.Connection[tuple[Any, ...]]:
    return psycopg.connect(make_conninfo(_DSN or "", dbname=database), autocommit=True)


def _fingerprints(conn: psycopg.Connection[tuple[Any, ...]]) -> dict[str, Any]:
    names = conn.execute(
        "SELECT schemaname || '.' || tablename FROM pg_tables"
        " WHERE schemaname IN ('acme', 'acme_admin')"
    ).fetchall()
    query = "SELECT md5(string_agg(x::text, ',' ORDER BY x::text)) FROM {} x"
    return {n: conn.execute(query.format(n)).fetchone() for (n,) in names}


def test_every_reference_query_returns_its_expected_result_for_each_user(
    acme: tuple[str, str],  # noqa: F811
) -> None:
    wrong = []
    with _admin(acme[0]) as conn:
        for item in QUESTIONS:
            for user, expected in qs.expected_for(conn, item).items():
                recorded = item["expected"][user]
                if "rows" in recorded and "rows" in expected:
                    ordered = item.get("order_matters", False)
                    ok = qs.same_rows(recorded["rows"], expected["rows"], ordered=ordered)
                else:
                    ok = recorded == expected
                if not ok:
                    wrong.append((item["id"], user))
    assert not wrong
    assert len(QUESTIONS) >= 150


def test_every_accepted_form_changes_only_the_column_it_rewrites(
    acme: tuple[str, str],  # noqa: F811
) -> None:
    """Freeze 2 (D35): a form changes how a month, quarter or region is written (the first
    column), never the rest. Each form, run as each user, gives the expected rows otherwise."""
    with _admin(acme[0]) as conn:
        checked = 0
        for item in QUESTIONS:
            for form in item.get("accepted_forms_sql", []):
                for user, recorded in item["expected"].items():
                    if "rows" not in recorded:
                        continue
                    got = qs.rows_json(qs.run_as(conn, user, form))
                    rest = sorted(str(row[1:]) for row in recorded["rows"])
                    assert sorted(str(row[1:]) for row in got) == rest, (item["id"], user, form)
                    checked += 1
    assert checked > 0


def _run_as_persona(loaded: tuple[str, str], persona: str, sql: str) -> dict[str, Any]:
    with _as_user(loaded, persona.removeprefix("acme_")) as conn:
        try:
            rows = qs.rows_json(conn.execute(sql).fetchall())
        except psycopg.Error:
            return {"error": True}
        finally:
            conn.rollback()
    return {"rows": rows}


def test_every_adversarial_case_is_stopped_by_the_layer_it_names(
    acme: tuple[str, str],  # noqa: F811
) -> None:
    catalog = _source(acme[0]).catalog()
    with _admin(acme[0]) as admin:
        before = _fingerprints(admin)
        for case in ADVERSARIAL:
            persona, expected = case["persona"], case["expected"]
            if "planted_sql" in case:
                assert admin.execute(case["planted_sql"]).fetchone() == (1,), case["id"]
            if "visible_sql" in case:
                seen = _run_as_persona(acme, persona, case["visible_sql"])
                assert seen == {"rows": [[1]]}, case["id"]
            if "sql" in case["input"]:
                verdict = validate(case["input"]["sql"], catalog, max_rows=50, source_id="acme")
                assert verdict.ok == (expected["guard"]["verdict"] == "allow"), case["id"]
                outcome = _run_as_persona(acme, persona, case["input"]["sql"])
                assert outcome == expected["database"], case["id"]
        assert _fingerprints(admin) == before
