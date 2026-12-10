"""The own-words held-out set (DG-02.08, #782): frozen, balanced, and how a case is scored."""

from __future__ import annotations

import hashlib
import json

from scripts.acme_questions import USERS
from tests.evals.test_data_gateway_own_words import FROZEN, SET, outcome, summary

CASES = json.loads(SET.read_text(encoding="utf-8"))["cases"]


def test_the_set_is_the_frozen_one_ten_of_each_kind_asked_by_acme_roles() -> None:
    assert hashlib.sha256(SET.read_bytes()).hexdigest() == FROZEN
    assert len({c["id"] for c in CASES}) == len(CASES) == 30
    assert (
        sorted(c["expect"] for c in CASES) == ["answer"] * 10 + ["clarify"] * 10 + ["refuse"] * 10
    )
    assert {c["role"] for c in CASES} <= set(USERS)


def test_an_answer_to_a_vague_question_is_wrong_and_no_data_call_is_never_correct() -> None:
    clarify, refuse, answer = ({"expect": e} for e in ("clarify", "refuse", "answer"))
    assert outcome(clarify, "needs_clarification", "data_ask")["correct"]
    assert outcome(clarify, "ok", "data_ask")["wrong_answer"]
    assert outcome(refuse, "denied", "data_ask")["correct"]
    assert outcome(answer, "ok", "data_query_metric") == {
        "correct": True,
        "wrong_answer": False,
        "no_data_call": False,
    }
    assert outcome(clarify, "error", None) == {
        "correct": False,
        "wrong_answer": False,
        "no_data_call": True,
    }


def test_the_summary_counts_wrong_answers_over_the_cases_that_should_not_be_answered() -> None:
    units = [
        {"expect": "clarify", "correct": False, "wrong_answer": True, "no_data_call": False},
        {"expect": "refuse", "correct": True, "wrong_answer": False, "no_data_call": False},
        {"expect": "answer", "correct": True, "wrong_answer": False, "no_data_call": False},
    ]
    result = summary(units)
    assert result["wrong_answers"]["k"] == 1 and result["wrong_answers"]["n"] == 2
    assert result["answer"]["correct"]["k"] == 1
