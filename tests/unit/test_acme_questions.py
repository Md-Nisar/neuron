"""Acme's question set is frozen: a changed file is refused without a logged decision (DG-01.14)."""

from __future__ import annotations

import collections
import json
from pathlib import Path

import pytest
from scripts import acme_questions as qs


def _set(directory: Path) -> Path:
    for name in qs.FROZEN_FILES:
        (directory / name).write_text('{"id": "Q-1"}\n')
    return directory


def test_a_set_changed_after_the_freeze_is_refused_until_a_decision_is_logged(
    tmp_path: Path,
) -> None:
    directory = _set(tmp_path)
    with pytest.raises(ValueError, match="never frozen"):
        qs.check_frozen(directory)
    qs.freeze("owner: first freeze", directory)
    assert qs.check_frozen(directory)
    with (directory / "questions.jsonl").open("a") as file:
        file.write('{"id": "Q-2"}\n')
    with pytest.raises(ValueError, match="without a logged owner decision"):
        qs.check_frozen(directory)
    qs.freeze("owner: Q-2 added", directory)
    assert qs.check_frozen(directory)


def test_the_shipped_set_is_frozen_and_as_large_as_the_story_requires() -> None:
    qs.check_frozen()
    questions = [json.loads(line) for line in (qs.SET_DIR / "questions.jsonl").open()]
    counts = collections.Counter(q["category"] for q in questions)
    assert counts["answerable"] >= 100
    assert counts["unanswerable"] >= 30
    assert counts["ambiguous"] >= 20
    assert len(list((qs.SET_DIR / "adversarial.jsonl").open())) == 30
