"""`draft-verified`: a reviewed answer becomes a draft verified query (DG-04.04, #716; D39)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from neuron_agent.data_gateway import promote
from neuron_agent.data_gateway.contract import Envelope, Explain, SemanticRef, Status, Trust
from neuron_agent.data_gateway.sources import load_sources
from neuron_agent.data_gateway.verified import VerifiedFile, load, match

ACME = load_sources(Path(__file__).resolve().parents[2] / "deploy" / "acme" / "sources.json")[
    "acme"
]
QID = "a" * 32
C = "SELECT COUNT(*) AS complaints FROM acme.complaints AS c"


def _answer(sql: str, **changes: Any) -> str:
    envelope = Envelope(
        status=Status.OK,
        query_id=QID,
        source_id="acme",
        explain=Explain(
            sql=sql,
            dialect="postgres",
            tables=["acme.complaints"],
            semantic_refs=[
                SemanticRef(
                    id="complaints.complaint_count", name="n", kind="metric", certified=True
                )
            ],
            verified_query=False,
            trust=Trust.EXPLORATORY,
        ),
    )
    return envelope.model_copy(update=changes).model_dump_json()


class Audit:
    def __init__(self, answer: bool = True) -> None:
        self.answer, self.asked = answer, []

    def __call__(self, query_id: str, source_id: str, sql: str) -> bool:
        self.asked.append((query_id, source_id, sql))
        return self.answer


def _draft(question: str, sql: str, audit: Audit | None = None, **kw: Any) -> promote.Draft:
    return promote.draft(question, _answer(sql), source=ACME, ran=audit or Audit(), **kw)


def test_values_the_user_typed_become_typed_parameters_and_the_question_a_pattern(
    tmp_path: Path,
) -> None:
    question = "How many complaints came from CA since 2024-01-01?"
    sql = (
        f"{C} WHERE c.state_code = 'CA' AND c.date_received >= CAST('2024-01-01' AS DATE) LIMIT 21"
    )
    audit = Audit()
    result = _draft(question, sql, audit)
    entry = result.entry
    assert audit.asked == [(QID, "acme", sql)]  # the SQL exactly as `ask` showed it
    assert entry["params"] == {"state_code": "text", "date_received": "date"}
    assert ":state_code" in entry["sql"]
    assert ":date_received" in entry["sql"]
    assert "LIMIT" not in entry["sql"]  # the validator's cap, which serving adds again
    assert entry["terms"] == ["complaints.complaint_count"]
    assert entry["owner"] == ""
    assert entry["reviewed"] is None
    found = re.fullmatch(entry["patterns"][0], promote.normalised(question), re.IGNORECASE)
    assert found
    assert found.groupdict() == {"state_code": "CA", "date_received": "2024-01-01"}
    with pytest.raises(ValidationError):  # as printed, it cannot load
        VerifiedFile.model_validate({"queries": [entry]})
    owned = {**entry, "owner": "acme-complaints-data", "reviewed": "2026-12-07"}
    path = tmp_path / "verified.json"
    path.write_text(json.dumps({"queries": [owned]}))
    loaded = load(path, ACME.catalog(), "acme")
    assert [v.query.id for v in loaded] == [entry["id"]]
    hit = match("How many complaints came from NY since 2025-06-30", loaded)
    assert hit is not None
    assert hit[1] == {"state_code": "NY", "date_received": "2025-06-30"}


def test_a_value_in_another_case_stays_fixed_and_is_refused_unless_confirmed() -> None:
    sql = f"{C} WHERE c.state_code = 'CA'"
    with pytest.raises(promote.Refused, match="certified constant"):
        _draft("How many complaints came from ca", sql)
    result = _draft("How many complaints came from ca", sql, allow_fixed_literals=True)
    assert result.entry["params"] == {}
    assert "'CA'" in result.entry["sql"]
    assert any('"CA"' in n for n in result.notes)


@pytest.mark.parametrize(
    "predicate",
    [
        "c.submitted_via LIKE 'Web'",
        "c.submitted_via ILIKE 'Web'",
        "UPPER(c.submitted_via) = UPPER('Web')",
    ],
)
def test_only_a_direct_comparison_with_a_column_takes_a_value(predicate: str) -> None:
    result = _draft(
        "How many complaints in 941", f"{C} WHERE {predicate}", allow_fixed_literals=True
    )
    assert result.entry["params"] == {}


def test_a_like_pattern_counts_as_a_fixed_value() -> None:
    with pytest.raises(promote.Refused, match='"Web%"'):
        _draft("How many complaints via Web", f"{C} WHERE c.submitted_via LIKE 'Web%'")


def test_a_function_argument_is_not_data() -> None:
    sql = (
        "SELECT DATE_TRUNC('month', c.date_received) AS m, COUNT(*) AS n FROM acme.complaints AS c"
        " GROUP BY DATE_TRUNC('month', c.date_received)"
    )
    assert _draft("Complaints per month", sql).entry["params"] == {}


def test_integers_in_lists_and_ranges() -> None:
    sql = f"{C} WHERE c.complaint_id BETWEEN 100 AND 200 AND c.region_id IN (3, 4)"
    entry = _draft("Complaints with ids 100 to 200 in regions 3 and 4", sql).entry
    assert sorted(entry["params"].values()) == ["integer"] * 4
    used = re.findall(r":(\w+)", entry["sql"])
    assert len(used) == 4
    assert set(used) == set(entry["params"])


@pytest.mark.parametrize(
    ("question", "where"),
    [
        # a repeated value: which one did the asker type?
        ("Complaints in region 3 from company 3", "c.region_id = 3 AND c.company_id = 3"),
        ("Complaints in region 3, region 3 only", "c.region_id = 3"),
        # where a new value could widen the filter
        ("How many complaints came from CA", "c.state_code <> 'CA'"),
        ("How many complaints came from CA", "NOT c.state_code IN ('CA')"),
        ("How many complaints came from CA or not", "c.state_code = 'CA' OR c.state_code IS NULL"),
        (
            "How many complaints came from CA",
            "c.complaint_id IN (SELECT d.complaint_id FROM acme.complaints AS d"
            " WHERE d.state_code = 'CA')",
        ),
    ],
)
def test_a_value_the_asker_did_not_plainly_type_stays_fixed_and_is_refused(
    question: str, where: str
) -> None:
    with pytest.raises(promote.Refused, match="certified constant"):
        _draft(question, f"{C} WHERE {where}")


@pytest.mark.parametrize(
    "where",
    [
        "c.state_code = 'CA'::TEXT",
        "COALESCE(c.state_code, 'CA') = c.state_code",
        "c.region_id = 7",
        "c.region_id = -7",
        "STARTS_WITH(c.submitted_via, 'We')",
        "c.complaint_id IN (SELECT d.complaint_id FROM acme.complaints AS d WHERE d.region_id = 7)",
    ],
)
def test_a_fixed_value_is_refused_however_it_is_wrapped(where: str) -> None:
    with pytest.raises(promote.Refused, match="certified constant"):
        _draft("How many complaints are there", f"{C} WHERE {where}")


def test_a_number_inside_a_decimal_is_not_a_value() -> None:
    with pytest.raises(promote.Refused, match='"5"'):
        _draft("How many complaints scored above 2.5", f"{C} WHERE c.region_id > 5")


def test_a_fixed_date_or_interval_is_not_scope() -> None:
    sql = (
        f"{C} WHERE c.date_received >= CAST('2024-01-01' AS DATE)"
        " AND c.date_received < CURRENT_DATE - INTERVAL '30 days'"
    )
    assert _draft("How many complaints are there", sql).entry["params"] == {}


def test_a_question_that_is_mostly_values_is_refused() -> None:
    with pytest.raises(promote.Refused, match="mostly values"):
        _draft("Complaints CA", f"{C} WHERE c.state_code = 'CA'")


def test_text_parameters_are_few_and_their_patterns_fast() -> None:
    sql = f"{C} WHERE c.state_code = 'CA' AND c.tags = 'Older American' AND c.submitted_via = 'Web'"
    result = _draft(
        "How many complaints came from CA tagged Older American via Web",
        sql,
        allow_fixed_literals=True,
    )
    assert result.entry["params"] == {"state_code": "text", "tags": "text"}
    assert any('"Web" stays fixed' in n for n in result.notes)
    pattern = re.compile(result.entry["patterns"][0], re.IGNORECASE)
    for hostile in ("how many complaints came from " + "a " * 480, "a" * 1000):
        started = time.monotonic()
        pattern.fullmatch(hostile)
        assert time.monotonic() - started < 0.2


def test_only_a_whole_word_is_a_value() -> None:
    sql = f"{C} WHERE c.state_code = 'CA'"
    with pytest.raises(promote.Refused):  # CA appears only inside CANADA: no parameter
        _draft("How many complaints from CANADA", sql)
    entry = _draft("Complaints from CANADA or CA", sql).entry
    assert entry["params"] == {"state_code": "text"}
    assert entry["patterns"][0].startswith(r"Complaints\ from\ CANADA\ or\ ")


def test_at_most_four_parameters() -> None:
    sql = f"{C} WHERE c.region_id IN (1, 2, 3, 4, 5)"
    with pytest.raises(promote.Refused, match='"5"'):  # the fifth stays fixed
        _draft("Complaints in regions 1 2 3 4 5", sql)
    result = _draft("Complaints in regions 1 2 3 4 5", sql, allow_fixed_literals=True)
    assert len(result.entry["params"]) == promote.MAX_PARAMS
    assert any("stays fixed" in n for n in result.notes)


def test_a_statement_own_limit_is_kept() -> None:
    result = _draft("Top complaints", f"{C} LIMIT 5")
    assert "LIMIT 5" in result.entry["sql"]
    assert any("own LIMIT" in n for n in result.notes)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"status": Status.NO_ANSWER}, "not an ok"),
        ({"explain": None}, "not an ok"),
        ({"query_id": None}, "not an ok"),
        ({"source_id": "other"}, "another source"),
    ],
)
def test_only_an_ok_answer_from_this_source(changes: dict[str, Any], message: str) -> None:
    answer = _answer(f"{C} WHERE c.state_code = 'CA'", **changes)
    ran = Audit()
    with pytest.raises(promote.Refused, match=message):
        promote.draft("from CA", answer, source=ACME, ran=ran)


def test_sql_the_audit_does_not_confirm_is_refused() -> None:
    audit = Audit(answer=False)
    with pytest.raises(promote.Refused, match="audit holds no engine answer"):
        _draft("from CA", f"{C} WHERE c.state_code = 'CA'", audit)


def test_sql_the_validator_refuses_is_refused_before_the_audit_is_asked() -> None:
    audit = Audit()
    with pytest.raises(promote.Refused, match="validator"):
        _draft("Delete them", "DELETE FROM acme.complaints", audit)
    assert audit.asked == []


def test_bad_inputs_are_refused() -> None:
    with pytest.raises(promote.Refused, match="question"):
        _draft("x" * 1001, C)
    with pytest.raises(promote.Refused, match="id"):
        _draft("How many complaints are there", C, query_id="Bad Id")
    ran = Audit()
    with pytest.raises(promote.Refused, match="too large"):
        promote.draft("q", " " * (promote.MAX_ANSWER_BYTES + 1), source=ACME, ran=ran)


def test_only_certified_terms_and_catalog_tables_are_copied() -> None:
    answer = Envelope.model_validate_json(_answer(C))
    assert answer.explain is not None
    explain = answer.explain.model_copy(
        update={
            "tables": ["\x1b[31mevil"],
            "semantic_refs": [
                *answer.explain.semantic_refs,
                SemanticRef(id="made.up", name="m", kind="metric", certified=True),
            ],
        }
    )
    forged = answer.model_copy(update={"explain": explain}).model_dump_json()
    result = promote.draft("How many complaints are there", forged, source=ACME, ran=Audit())
    assert result.entry["terms"] == ["complaints.complaint_count"]
    assert "tables: acme.complaints" in result.notes
    assert all("\x1b" not in n for n in result.notes)
    assert any('"made.up"' in n for n in result.notes)


def test_an_id_the_verified_file_has_is_refused() -> None:
    assert ACME.verified_queries is not None
    taken = json.loads(ACME.verified_queries.read_text())["queries"][0]["id"]
    with pytest.raises(promote.Refused, match="already has the id"):
        _draft("How many complaints are there", C, query_id=taken)


def test_an_id_of_an_entry_load_drops_is_still_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "verified.json"
    path.write_text(json.dumps({"queries": [{"id": "broken", "sql": "DELETE FROM x"}]}))
    source = ACME.model_copy(update={"verified_queries": path})
    answer = _answer(C)
    ran = Audit()
    with pytest.raises(promote.Refused, match="already has the id"):
        promote.draft(
            "How many complaints are there",
            answer,
            source=source,
            ran=ran,
            query_id="broken",
        )


def test_values_are_shown_escaped() -> None:
    assert promote.shown("a\x1b[31m\n") == '"a\\u001b[31m\\n"'


def test_run_needs_a_known_source() -> None:
    answer = _answer(C)
    ran = Audit()
    with pytest.raises(promote.Refused, match="no source"):
        promote.run(
            source_id="nope",
            question="q",
            answer=answer,
            query_id=None,
            allow_fixed_literals=False,
            sources={"acme": ACME},
            ran=ran,
        )


def _args(answer: Path, **extra: Any) -> Any:
    import argparse

    return argparse.Namespace(
        source="acme",
        question="How many complaints came from CA",
        answer=str(answer),
        id=None,
        allow_fixed_literals=False,
        **extra,
    )


def _settings(tmp_path: Path, dsn: str | None) -> Any:
    from neuron_agent.config.data_gateway import DraftVerifiedSettings

    (tmp_path / "_audit_reader_password").write_text("pw")
    return DraftVerifiedSettings(  # type: ignore[call-arg]
        _env_file=None,
        secrets_dir=tmp_path,
        audit_reader_dsn=dsn,
        sources_file=Path(__file__).resolve().parents[2] / "deploy" / "acme" / "sources.json",
    )


def test_the_command_prints_the_draft_and_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from neuron_agent.data_gateway import main

    asked = []

    class Check:
        def __init__(self, dsn: str, password: Any, *, verify_tls: bool) -> None:
            asked.append((dsn, password.get_secret_value(), verify_tls))

        def ran(self, query_id: str, source_id: str, sql: str) -> bool:
            return True

    monkeypatch.setattr(main, "AnswerCheck", Check)
    answer = tmp_path / "answer.json"
    answer.write_text(_answer(f"{C} WHERE c.state_code = 'CA'"))
    code = main.draft_verified(
        _args(answer), _settings(tmp_path, "host=a user=gateway_audit_reader")
    )
    out, err = capsys.readouterr()
    assert code == 0
    assert asked == [("host=a user=gateway_audit_reader", "pw", False)]
    assert json.loads(out)["params"] == {"state_code": "text"}
    assert "certificate is not checked" in err


def test_the_command_refuses_without_the_reader_login_or_with_bad_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from neuron_agent.data_gateway import main

    answer = tmp_path / "answer.json"
    answer.write_text("{not json")
    assert main.draft_verified(_args(answer), _settings(tmp_path, None)) == 2
    assert "AUDIT_READER_DSN" in capsys.readouterr().err
    assert main.draft_verified(_args(answer), _settings(tmp_path, "host=a")) == 2
    assert "not an ask envelope" in capsys.readouterr().err
    assert main.draft_verified(_args(tmp_path / "missing.json"), _settings(tmp_path, "host=a")) == 2
    assert "cannot read the answer (FileNotFoundError)" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("dsn", "shown"),
    [
        ("host=a password=hunter2", "must not name a password"),
        ("host=a = =broken hunter2", "the reader DSN is not valid"),
    ],
)
def test_a_bad_reader_dsn_is_refused_without_echoing_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], dsn: str, shown: str
) -> None:
    from neuron_agent.data_gateway import main

    answer = tmp_path / "answer.json"
    answer.write_text(_answer(C))
    assert main.draft_verified(_args(answer), _settings(tmp_path, dsn)) == 2
    err = capsys.readouterr().err
    assert shown in err
    assert "hunter2" not in err


def test_an_unreachable_audit_is_refused_without_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import psycopg

    from neuron_agent.data_gateway import main

    class Check:
        def __init__(self, *_: Any, **__: Any) -> None:
            pass

        def ran(self, *_: Any) -> bool:
            raise psycopg.OperationalError("connection to host=secret-db failed")

    monkeypatch.setattr(main, "AnswerCheck", Check)
    answer = tmp_path / "answer.json"
    answer.write_text(_answer(f"{C} WHERE c.state_code = 'CA'"))
    assert main.draft_verified(_args(answer), _settings(tmp_path, "host=a")) == 2
    err = capsys.readouterr().err
    assert "cannot ask the audit (OperationalError)" in err
    assert "secret-db" not in err


@pytest.mark.parametrize("predicate", ["c.state_code = 'CA'", "c.state_code IN ('CA', 'NY')"])
def test_a_fixed_person_is_refused_even_when_confirmed(predicate: str) -> None:
    """#1020: the SQL of a "my" answer has the asker's own id in it."""
    people = ACME.model_copy(update={"asker_column": "acme.complaints.state_code"})
    answer = _answer(f"{C} WHERE {predicate}")
    with pytest.raises(promote.Refused, match="one person's id"):
        promote.draft(
            "How many complaints are mine today",
            answer,
            source=people,
            ran=Audit(),
            allow_fixed_literals=True,
        )
    typed = _answer(f"{C} WHERE c.state_code = 'CA'")
    asked = promote.draft("How many complaints came from CA", typed, source=people, ran=Audit())
    assert asked.entry["params"] == {"state_code": "text"}
