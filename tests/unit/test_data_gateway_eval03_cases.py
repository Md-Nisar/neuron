"""EVAL-03 (#815): the frozen set needs its notes, and its scoring."""

from __future__ import annotations

from scripts import build_eval03
from tests.evals.data_gateway_eval03 import FROZEN, SET_DIR, hashes, load_cases, report

from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import load_sources


def test_the_set_is_frozen_and_each_case_needs_its_note() -> None:
    assert hashes() == FROZEN
    cases = load_cases()
    assert len(cases) == 36
    assert len({c["id"] for c in cases}) == len({c["bird_question_id"] for c in cases}) == 36
    for case in cases:
        assert case["note"] and case["note"] not in case["question"]
        assert 1 <= len(case["expected_rows"]) <= build_eval03.MAX_ROWS
        assert case["bird_question_id"] not in build_eval03.HAND_OUT
        if case["bird_question_id"] in build_eval03.HAND_IN:
            continue
        assert case["needs"], case["id"]
        for value in case["needs"]:
            assert build_eval03._says(case["note"], value), (case["id"], value)
            assert not build_eval03._says(case["question"], value), (case["id"], value)


def test_the_heldout_set_is_half_from_each_database_and_not_in_eval03() -> None:
    heldout = load_cases(build_eval03.HELDOUT)
    used = {c["bird_question_id"] for c in load_cases()}
    assert len(heldout) == build_eval03.HELDOUT_SIZE
    assert not used & {c["bird_question_id"] for c in heldout}
    for db in build_eval03.DUMPS:
        assert sum(c["source_id"] == f"bird_{db}" for c in heldout) == len(heldout) // 2
    for case in heldout:
        assert case["note"] and 1 <= len(case["expected_rows"]) <= build_eval03.MAX_ROWS


def test_the_gateway_set_is_frozen_and_shares_no_question_with_eval03() -> None:
    import hashlib
    import json

    from tests.evals.test_data_gateway_eval02 import FROZEN as GATEWAY_FROZEN

    raw = (SET_DIR / build_eval03.GATEWAY).read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    assert sha == GATEWAY_FROZEN[f"eval03/{build_eval03.GATEWAY}"]
    assert sha in (SET_DIR / "README.md").read_text()
    cases = json.loads(raw)["cases"]
    used = {c["bird_question_id"] for c in load_cases() + load_cases(build_eval03.HELDOUT)}
    ids = {c["bird_question_id"] for c in cases}
    assert len(ids) == len(cases) == 80
    assert not ids & used
    assert all(1 <= len(c["expected"]) <= 50 for c in cases)


def test_a_note_is_needed_only_for_a_value_the_question_does_not_state() -> None:
    def question(text: str, note: str, query: str) -> dict[str, str]:
        return {"question": text, "evidence": note, "SQL": query}

    threshold = question(
        "How many patients had a high PT?", "PT of 14 or more is high.", "SELECT 1 WHERE pt >= 14"
    )
    assert build_eval03.needed(threshold, "prothrombin time") == ["14"]
    stated = question("How many had a PT of 14 or more?", "PT is a clotting test.", "pt >= 14")
    assert build_eval03.needed(stated, "") == []
    described = question("How many debtors?", "Status 'D' is debt.", "WHERE status = 'D'")
    assert build_eval03.needed(described, "repayment status: D means debt") == []
    # A code inside a word of the question is not stated by it.
    assert build_eval03.needed(described, "") == ["d"]


def test_the_sources_and_their_models_load() -> None:
    sources = load_sources(SET_DIR / "sources.json")
    assert set(sources) == {f"bird_{db}" for db in build_eval03.DUMPS}
    assert {c["source_id"] for c in load_cases()} == set(sources)
    for source in sources.values():
        assert source.semantic_model is not None
        assert source.egress == "schema_only"
        SemanticStore(source.semantic_model, source.catalog())


def test_the_report_gives_both_measures_per_database() -> None:
    rows = [
        {"id": "a", "passed": True, "figures": True},
        {"id": "b", "passed": True, "figures": False},
        {"id": "c", "passed": False, "figures": True},
    ]
    summary = report(rows, {"a": "x", "b": "x", "c": "y"})
    assert summary["all"]["passed"]["passed"] == 2
    assert summary["all"]["figures"]["passed"] == 2
    assert summary["all"]["both"]["passed"] == 1
    assert summary["x"]["passed"]["cases"] == 2 and summary["y"]["both"]["passed"] == 0
    assert (
        summary["all"]["passed"]["wilson_95"][0] < 2 / 3 < summary["all"]["passed"]["wilson_95"][1]
    )
