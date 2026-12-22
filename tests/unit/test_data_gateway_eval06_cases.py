"""EVAL-06 (DG-02.27's retest): the frozen set, and that it repeats nothing EVAL-05 asked."""

from __future__ import annotations

import hashlib
import json

from scripts import build_eval05, build_eval06

_SHA256 = "e4eaa7cdf105c61a495e7d50342c6864e3e129b848f407e1d1c3585677508965"


def test_the_set_is_frozen_and_repeats_no_question_already_asked() -> None:
    raw = (build_eval06.OUT / "cases.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == _SHA256
    assert _SHA256 in (build_eval06.OUT / "README.md").read_text()
    cases = json.loads(raw)["cases"]
    asked = json.loads((build_eval05.OUT / "cases.json").read_text())["cases"]
    assert build_eval06.unasked(cases, asked) == cases
    assert not {c["bird_train_line"] for c in cases} & {c["bird_train_line"] for c in asked}
    target = [c for c in cases if c["part"] == "target"]
    assert (len(cases), len(target)) == (800, 200)
    assert all(c["formats_compared"] for c in target)


def test_a_question_asked_in_other_letters_or_with_the_same_query_is_left_out() -> None:
    def case(question: str, gold: str, source: str = "bird_a") -> dict[str, str]:
        return {"question": question, "gold_sql": gold, "source_id": source}

    asked = [case("How many?", "SELECT 1")]
    new = case("Which one?", "SELECT 2")
    pool = [case("how  many", "SELECT 3"), case("Count them.", "SELECT 1"), new, dict(new)]
    pool.append(case("How many?", "SELECT 1", "bird_not_in_eval05"))
    assert build_eval06.unasked(pool, asked) == [new]
