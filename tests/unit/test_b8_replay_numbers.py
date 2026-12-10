"""The B8 replay of DG-02.04's numeric check (#761): which recorded answers it flags."""

from __future__ import annotations

from scripts.b8_replay_numbers import questions, replay


def _unit(answer: str, rows: list[list[object]], status: str = "ok") -> dict[str, object]:
    return {"qid": "A-001", "user": "u", "status": status, "answer": answer, "rows": rows}


def test_an_answer_with_a_number_no_reply_holds_is_flagged() -> None:
    units = [
        _unit("There were 25,988 complaints.", [[25988]]),
        _unit("There were 25,989 complaints.", [[25988]]),
        _unit("No answer.", [], status="no_answer"),  # refusals are not checked
        {"engine_failed": False},  # the run's header
    ]
    outcome = replay(units, {"A-001": "How many complaints were received in 2025?"})
    assert (outcome["answers_checked"], outcome["answers_flagged"]) == (2, 1)
    assert (outcome["numbers_checked"], outcome["numbers_unmatched"]) == (2, 1)
    assert outcome["flagged"] == [{"qid": "A-001", "user": "u", "unmatched": 1}]


def test_the_row_count_and_the_questions_numbers_count_as_held() -> None:
    units = [_unit("Top 3 regions, 3 rows: East 40.", [["East", 40], ["West", 7], ["X", 1]])]
    assert replay(units, {"A-001": "Top 3 regions?"})["answers_flagged"] == 0


def test_every_question_of_the_frozen_set_is_known() -> None:
    asked = questions()
    assert asked["A-001"] == "How many complaints were received in 2025?"
    assert asked["X-001"].startswith("What is the name of company 900001")
