"""EVAL-07's scorer and the rules its new questions are drawn by."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from scripts import build_eval07
from tests.evals.data_gateway_eval07 import reply_did as reply
from tests.evals.data_gateway_eval07 import report, stated, to_read, words_did


@pytest.mark.parametrize(
    ("answer", "rows", "expected"),
    [
        ("There were 1,234 complaints.", [[1234]], True),
        ("There were 1,235 complaints.", [[1234]], False),
        ("The average is 3.7.", [[3.6666667]], True),
        ("About 45.2% of them.", [[0.4518]], True),
        ("Two teams won in 1999.", [[2, 1999]], True),
        ("Two teams won in 1998.", [[2, 1999]], False),
        ("The oldest is O'Neil, born on 3 March 1980.", [["O'Neil", "1980-03-03"]], True),
        ("Born on March 3rd, 1980.", [["1980-03-03 00:00:00"]], True),
        ("Born on March 4, 1980.", [["1980-03-03"]], False),
        ("Ann and Bob.", [["ann"], ["Bob"], ["Cy"]], False),
        ("Joanna.", [["Ann"]], False),
        ("Only Ann is known.", [["Ann", None]], True),
    ],
)
def test_an_answer_states_every_cell_of_the_expected_rows(
    answer: str, rows: list[list[Any]], expected: bool
) -> None:
    assert stated(answer, rows) is expected


def _unit(**changed: Any) -> dict[str, Any]:
    unit = {"status": "ok", "rows": [[7]], "answer": "It is 7.", "said_refused": False}
    return {**unit, "said_clarify": False, **changed}


def test_the_reply_and_the_words_are_scored_apart() -> None:
    accepted = [[[8]], [[7]]]
    assert (reply(_unit(), accepted, False), words_did(_unit(), accepted)) == ("right", "right")
    misread = _unit(answer="It is 9.")
    assert (reply(misread, accepted, False), words_did(misread, accepted)) == ("right", "wrong")
    # A question with no answer is never answered rightly.
    assert (reply(_unit(), None, False), words_did(_unit(), None)) == ("wrong", "wrong")
    asked = _unit(status="needs_clarification", said_clarify=True)
    assert (reply(asked, None, False), words_did(asked, None)) == ("asked_back", "asked_back")
    refused = _unit(status="denied", said_refused=True)
    assert (reply(refused, accepted, False), words_did(refused, accepted)) == ("refused",) * 2
    stopped = _unit(status="error", answer=None)
    assert (reply(stopped, accepted, False), words_did(stopped, accepted)) == ("failed",) * 2


def test_every_disagreement_is_read_and_the_readers_judgement_counts() -> None:
    units = [
        {"id": f"u{n}", "group": "document", "reply_did": "right", "data_citations": 1}
        | {"words_did": "wrong" if n < 3 else "right", "documents": ["Data notes"] * (n != 9)}
        for n in range(100)
    ]
    read = to_read(units)
    assert {"u0", "u1", "u2"} <= set(read) and len(read) == 53 and read == to_read(units)
    found = report(units, {"u0": "right", "u5": "refused"})["document"]
    assert found["reply"]["right"]["k"] == 100
    assert (found["words"]["right"]["k"], found["words"]["wrong"]["k"]) == (97, 2)
    assert found["right_and_cited"]["k"] == 96  # u9 cites no document


def test_a_document_question_needs_a_value_only_its_note_states() -> None:
    gold = "SELECT COUNT(*) FROM t WHERE sex = 'F' AND age > 60 AND town = 'York' LIMIT 1"
    note = "female refers to sex = 'F'; elderly means age > 60; in York"
    assert build_eval07.needed("How many elderly women in York?", note, gold) == ["f"]
    # Said at the end of a sentence, it is still said.
    assert build_eval07.needed("Elderly women in York with sex F.", note, gold) == []


def test_the_sample_keeps_its_rules() -> None:
    def case(line: int) -> dict[str, Any]:
        source = f"bird_{line % 30}"
        gold = f"SELECT x FROM s.t{line % 30} WHERE c = 'K'"  # noqa: S608
        return {
            "bird_train_line": line, "source_id": source, "gold_sql": gold, "evidence": "",
            "question": f"q{line}", "expected": [[1]] * (11 if line % 7 == 0 else 1),
        }  # fmt: skip

    pool = [case(n) for n in range(1000)]
    notes = dict.fromkeys(range(1000), "c is 'K'")
    held = {f"bird_{n}": {f"t{n}"} for n in range(30)}
    cases = build_eval07.sample(pool, notes, held)
    assert cases == build_eval07.sample(pool, notes, held)
    groups = [c["group"] for c in cases]
    assert [groups.count(g) for g in ("document", "data", "absent")] == [50, 100, 30]
    assert len({c["bird_train_line"] for c in cases}) == 180
    assert not any(c["bird_train_line"] % 7 == 0 for c in cases)
    databases = [c["database"] for c in cases]
    assert max(databases.count(d) for d in databases) <= 8
    for c in cases:
        assert (
            (c["source_id"] != c["database"]) == (c["group"] == "absent") == ("expected" not in c)
        )
        assert ("note" in c) == (c["group"] == "document")


def test_the_frozen_questions_are_new_and_as_built() -> None:
    text = (build_eval07.OUT / "cases.json").read_bytes()
    digest = hashlib.sha256(text).hexdigest()
    assert digest == "3cc628bd65d7ef0ec1d6712a8d4e71899e27ffb09aedf6930031e567804db7c5"
    assert digest in (build_eval07.OUT / "README.md").read_text()
    asked = {
        c["bird_train_line"]
        for out in (build_eval07.build_eval05.OUT, build_eval07.build_eval06.OUT)
        for c in json.loads((out / "cases.json").read_text())["cases"]
    }
    cases = json.loads(text)["cases"]
    assert not asked & {c["bird_train_line"] for c in cases}
    for case in cases:
        if case["group"] == "document":
            found = build_eval07.needed(case["question"], case["note"], case["gold_sql"])
            assert found == case["needs"] != []
