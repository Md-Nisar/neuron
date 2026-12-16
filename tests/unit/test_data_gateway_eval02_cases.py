"""EVAL-02 (#814): the frozen BIRD sample, its sources and models, and how a reply is labelled."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Any

from scripts import build_eval02
from tests.evals.data_gateway_eval02 import label, report, without_repair

from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import load_sources

SET_DIR = build_eval02.OUT
_CASES_SHA256 = "9927a209529261d6dda7bc9c7205e365dd15cb1f2b1cc97eca1769f519615c45"
_HELDOUT_SHA256 = "1aa7fe64daf4e7f23822a0ff1f6343fb3a78f67d6a42f6f5ba7d114790813d6c"


def test_the_set_is_frozen_audited_and_within_the_row_limit() -> None:
    raw = (SET_DIR / "cases.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == _CASES_SHA256
    assert _CASES_SHA256 in (SET_DIR / "README.md").read_text()
    dataset = json.loads(raw)
    assert dataset["licence"] == "CC BY-SA 4.0"
    cases = dataset["cases"]
    assert Counter(c["source_id"] for c in cases) == {
        "bird_superhero": 25,
        "bird_toxicology": 25,
        "bird_formula_1": 24,  # question 259 dropped by the audit
    }
    assert not {c["bird_question_id"] for c in cases} & build_eval02.AUDITED_OUT
    assert all(1 <= len(c["expected"]) <= 50 for c in cases)
    assert len({c["id"] for c in cases}) == len({c["bird_question_id"] for c in cases}) == 74


def test_the_heldout_set_is_frozen_and_shares_no_question_with_the_set() -> None:
    raw = (SET_DIR / build_eval02.HELDOUT).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == _HELDOUT_SHA256
    assert _HELDOUT_SHA256 in (SET_DIR / "README.md").read_text()
    heldout = json.loads(raw)["cases"]
    used = {
        c["bird_question_id"] for c in json.loads((SET_DIR / "cases.json").read_text())["cases"]
    }
    ids = {c["bird_question_id"] for c in heldout}
    assert len(ids) == len(heldout) == 57
    assert not ids & (used | build_eval02.AUDITED_OUT)
    assert all(1 <= len(c["expected"]) <= 50 for c in heldout)


def test_each_source_reads_only_its_schema_and_its_model_loads() -> None:
    sources = load_sources(SET_DIR / "sources.json")
    assert set(sources) == {f"bird_{db}" for db in build_eval02.DUMPS}
    for db in build_eval02.DUMPS:
        source = sources[f"bird_{db}"]
        assert {t.split(".")[0] for t in source.tables} == {db}
        assert source.roles == {"reader": f"bird_{db}_reader"}
        assert source.egress == "schema_only"
        assert source.semantic_model is not None
        assert SemanticStore(source.semantic_model, source.catalog()).model() is not None


def _unit(status: str, rows: list[list[Any]] | None = None, **more: Any) -> dict[str, Any]:
    return {"status": status, "rows": rows or [], **more}


def test_a_reply_is_labelled_by_its_rows_and_its_status() -> None:
    gold = [["Marvel Comics", 163]]
    assert label(_unit("ok", [[163, "Marvel Comics"]]), gold) == "correct"  # columns reordered
    assert label(_unit("ok", [["Marvel Comics", 163, "extra"]]), gold) == "correct"
    assert label(_unit("ok", [["Marvel Comics", 162]]), gold) == "wrong"
    assert label(_unit("ok", [["Marvel Comics", 163], ["DC Comics", 0]]), gold) == "wrong"
    assert label(_unit("needs_clarification"), gold) == "clarified"
    assert label(_unit("no_answer", reason_code="not_in_data"), gold) == "refused"
    assert label(_unit("no_answer", reason_code="validation_failed"), gold) == "validation_failed"
    assert label(_unit("error", reason_code="timeout"), gold) == "timeout"
    assert label(_unit("error", engine_failed=True), gold) == "engine_error"


def test_the_report_leaves_engine_errors_out_of_the_rates() -> None:
    units = [
        {"id": "a", "source_id": "s", "label": "correct"},
        {"id": "b", "source_id": "s", "label": "wrong"},
        {"id": "c", "source_id": "t", "label": "engine_error"},
    ]
    result = report(units)
    assert result["scored"] == 2
    assert result["engine_errors"] == ["c"]
    assert result["results"]["all"]["correct"]["k"] == 1
    assert result["results"]["all"]["correct"]["n"] == 2
    assert set(result["results"]) == {"all", "s"}


def test_without_a_second_try_a_unit_keeps_its_first_reply() -> None:
    assert without_repair({"label": "correct"}) == "correct"
    tried = {"label": "correct", "repaired_after": "validator:unknown_identifier"}
    assert without_repair(tried) == "validation_failed"
    assert without_repair({**tried, "repaired_after": "postgres:GroupingError"}) == "refused"
    units = [
        {"id": "a", "source_id": "s", "label": "correct", "label_without_repair": "refused",
         "repaired_after": "postgres:GroupingError"},
        {"id": "b", "source_id": "s", "label": "correct", "label_without_repair": "correct"},
    ]  # fmt: skip
    assert report(units)["repairs"] == {"tried": ["a"], "correct_without": 1, "correct_with": 2}
