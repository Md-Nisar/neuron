"""EVAL-07: the frozen set, its audit, and what the prepared models may differ in."""

from __future__ import annotations

import hashlib
import json

import yaml  # type: ignore[import-untyped]
from scripts import build_eval05, build_eval07
from scripts.build_eval06 import keys
from scripts.run_eval07 import ARMS, summary

from neuron_agent.data_gateway.semantic import load
from neuron_agent.data_gateway.sources import load_sources

_SHA256 = "27292da707e43c4d48ca7cd63c03bcffae3749ce7e6877bf682c6e3881469fbc"
OUT = build_eval07.OUT


def _cases(name: str) -> list[dict[str, str]]:
    cases: list[dict[str, str]] = json.loads((OUT / name).read_text(encoding="utf-8"))["cases"]
    return cases


def test_the_set_is_frozen_and_shares_no_question_with_practice_or_earlier_sets() -> None:
    assert hashlib.sha256((OUT / "cases.json").read_bytes()).hexdigest() == _SHA256
    assert _SHA256 in (OUT / "README.md").read_text(encoding="utf-8")
    cases, practice = _cases("cases.json"), _cases("practice.json")
    assert (len(cases), len(practice)) == (116, 60)
    assert not {k for c in cases for k in keys(c)} & {k for c in practice for k in keys(c)}
    assert not {c["bird_train_line"] for c in cases} & build_eval07.SEEN
    earlier = {
        c["source_id"]
        for name in ("eval05", "eval06")
        for c in json.loads((build_eval05.OUT.parent / name / "cases.json").read_text())["cases"]
    }
    assert not {c["source_id"] for c in cases} & earlier


def test_the_audit_names_questions_of_the_set() -> None:
    left_out = json.loads((OUT / "audit.json").read_text(encoding="utf-8"))["left_out"]
    assert set(left_out) <= {c["id"] for c in _cases("cases.json")}
    assert (len(left_out), {x["why"] for x in left_out.values()}) == (34, {"key", "unclear"})


def test_the_prepared_models_load_and_change_no_table_or_column() -> None:
    def shape(name: str) -> list[tuple[str, list[str]]]:
        model = yaml.safe_load((OUT / name).read_text(encoding="utf-8"))
        return [(d["source"], [f["name"] for f in d["fields"]]) for d in model["datasets"]]

    for source in load_sources(OUT / "sources.json").values():
        assert source.semantic_model is not None
        bare = source.semantic_model
        prepared = bare.with_name(bare.name.replace(".bare.", ".prepared."))
        assert load(bare, source.catalog())[0] == ()
        assert load(prepared, source.catalog())[0]
        assert shape(bare.name) == shape(prepared.name)


def test_the_summary_compares_only_questions_every_arm_answered() -> None:
    def units(number: int, *labels: str) -> list[dict[str, str]]:
        return [
            {"id": str(number), "arm": a, "label": x} for a, x in zip(ARMS, labels, strict=True)
        ]

    found = summary(
        units(1, "wrong", "correct", "correct")
        + units(2, "correct", "refused", "correct")
        + units(3, "refused", "correct", "wrong")
        + units(4, "engine_error", "correct", "correct")
    )
    assert (found["questions"], found["left_out"]) == (3, 1)
    assert (found["gained"], found["lost"]) == (2, 1)
    assert found["prepared"]["correct"] == 2
