"""EVAL-05 (DG-02.27): the frozen set, its trimmed hints, and what differs between its arms."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml
from scripts import build_eval05
from scripts.run_eval05 import summary, without_formats

from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import load_sources

_SHA256 = "187f31c65dcfeca54519a7ec2543617d345dd0ee0ee3af3356f22aab2a18dc0a"


def test_the_set_is_frozen_and_shares_no_database_with_an_earlier_one() -> None:
    raw = (build_eval05.OUT / "cases.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == _SHA256
    assert _SHA256 in (build_eval05.OUT / "README.md").read_text()
    cases = json.loads(raw)["cases"]
    assert len({c["bird_train_line"] for c in cases}) == len(cases) == 400
    assert sum(c["part"] == "target" for c in cases) == 250
    assert all(c["formats_compared"] for c in cases if c["part"] == "target")
    assert all(1 <= len(c["expected"]) <= 50 for c in cases)
    assert all(len(build_eval05.asked(c)) <= 1000 for c in cases)
    used = {
        s
        for name in ("eval02", "eval03", "eval04")
        for s in load_sources(build_eval05.OUT.parent / name / "sources.json")
    }
    sources = load_sources(build_eval05.OUT / "sources.json")
    assert {c["source_id"] for c in cases} == set(sources)
    assert not set(sources) & used


def test_the_arms_differ_only_in_their_formats(tmp_path: Path) -> None:
    for source in load_sources(build_eval05.OUT / "sources.json").values():
        assert source.semantic_model is not None
        full = yaml.safe_load(source.semantic_model.read_text())
        bare = yaml.safe_load(without_formats(source.semantic_model, tmp_path).read_text())
        data = full["nonportable_extensions"][0]["data"]
        assert set(data.pop("formats")) == set(data["certified_terms"])
        assert full == bare
        SemanticStore(source.semantic_model, source.catalog()).terms()


def test_a_hint_keeps_what_the_user_wrote_and_loses_how_it_is_stored() -> None:
    trimmed = build_eval05.trimmed
    hint = "female refers to gender = 'F'; in Phoenix refers to city = 'Phoenix'"
    assert trimmed("How many are female in Phoenix?", hint) == (
        "female refers to gender; in Phoenix refers to city = 'Phoenix'"
    )
    assert trimmed("In 2018?", "in 2018 refers to substr(day, -2) = '18'; x refers to a") == (
        "x refers to a"
    )
    assert trimmed("On 1 May 2012?", "date = 20120501; many refers to n > 100000") == (
        "date; many refers to n > 100000"
    )


def test_the_summary_pairs_the_arms_and_leaves_out_a_failed_call_from_both() -> None:
    labels = [
        *[("wrong", "correct")] * 6,
        ("correct", "wrong"),
        ("correct", "correct"),
        ("engine_error", "correct"),
    ]
    units = [
        {"id": str(n), "formats": arm, "label": label}
        for n, pair in enumerate(labels)
        for arm, label in zip(("off", "on"), pair, strict=True)
    ]
    assert summary(units) == {
        "questions": 8,
        "left_out": 1,
        "off": {"wrong": 6, "correct": 2},
        "on": {"correct": 7, "wrong": 1},
        "gained": 6,
        "lost": 1,
        "mcnemar_exact_p": 0.125,
        "became_wrong": 1,
        "stopped_being_wrong": 6,
        "wrong_rise_points": -62.5,
        "wrong_rise_upper_95_points": -22.02,
    }
