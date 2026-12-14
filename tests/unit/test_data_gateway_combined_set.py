"""The combined document and data sets (DG-02.06, #763; DG-02.09, #783; DG-02.10): shape and
pass rule."""

from __future__ import annotations

import json

import pytest
from tests.evals.data_gateway_combined import (
    FROZEN,
    HANDBOOK_TITLE,
    ROOT,
    figures_stated,
    handbook,
    hashes,
    load_set,
    metric_ids,
    passed,
    report,
    title,
)

SETS = list(FROZEN)  # in the order the sets were written
CASES = [(name, case) for name in SETS for case in load_set(name)["cases"]]


@pytest.mark.parametrize("name", SETS)
def test_each_set_and_its_document_are_frozen(name: str) -> None:
    assert hashes(name) == FROZEN[name]


@pytest.mark.parametrize("name", SETS)
def test_each_set_has_ten_to_twenty_cases_with_unique_ids(name: str) -> None:
    ids = [case["id"] for case in load_set(name)["cases"]]
    assert 10 <= len(ids) <= 20
    assert len(set(ids)) == len(ids)


@pytest.mark.parametrize("name", SETS[1:])
def test_each_held_out_set_has_at_least_twelve_cases_and_shares_nothing(name: str) -> None:
    new = load_set(name)
    assert len(new["cases"]) >= 12
    for earlier in SETS[: SETS.index(name)]:
        old = load_set(earlier)
        assert title(name) != title(earlier)
        assert new["handbook"] != old["handbook"]
        assert not {c["id"] for c in old["cases"]} & {c["id"] for c in new["cases"]}
        assert not {c["question"] for c in old["cases"]} & {c["question"] for c in new["cases"]}


@pytest.mark.parametrize(
    ("name", "case"), CASES, ids=lambda v: v if isinstance(v, str) else v["id"]
)
def test_each_case_needs_a_section_and_a_certified_metric(name: str, case: dict[str, str]) -> None:
    assert f"\n## {case['section']}\n" in handbook(name)
    # A documents-only case (DG-02.21) needs no metric: the documents alone answer it.
    assert case.get("documents_only") or case["metric"] in metric_ids()
    assert case["question"].strip() and case["expected"].strip()


@pytest.mark.parametrize("name", SETS)
def test_each_set_asks_as_a_role_acme_defines(name: str) -> None:
    sources = json.loads((ROOT / "deploy" / "acme" / "sources.json").read_text(encoding="utf-8"))
    (acme,) = (s for s in sources["sources"] if s["source_id"] == load_set(name)["source_id"])
    assert load_set(name)["role"] in acme["roles"]


@pytest.mark.parametrize("name", SETS)
def test_each_document_is_titled_as_the_pass_rule_reads_it(name: str) -> None:
    assert handbook(name).startswith(f"# {title(name)}\n")


HANDBOOK = {"title": HANDBOOK_TITLE, "doc_id": "d"}
DATA = {"query_id": "q" * 32}


@pytest.mark.parametrize(
    ("stamp", "expected"),
    [
        ({"citations": [HANDBOOK], "data_citations": [DATA]}, True),
        ({"citations": [HANDBOOK], "data_citations": []}, False),  # no data citation kept
        ({"citations": [], "data_citations": [DATA]}, False),  # no document citation kept
        ({"citations": [{"title": "Other"}], "data_citations": [DATA]}, False),  # wrong document
        ({"citations": None, "data_citations": None}, False),
        ({}, False),
    ],
)
def test_a_case_passes_only_with_a_kept_handbook_and_data_citation(
    stamp: dict[str, object], expected: bool
) -> None:
    assert passed(stamp) is expected


def test_a_documents_only_case_passes_on_the_handbook_citation_alone() -> None:
    assert passed({"citations": [HANDBOOK], "data_citations": []}, needs_data=False)
    assert not passed({"citations": [], "data_citations": [DATA]}, needs_data=False)


def test_the_pass_rule_reads_the_sets_own_document() -> None:
    manual = {"citations": [{"title": title("cases-2.json")}], "data_citations": [DATA]}
    assert passed(manual, title("cases-2.json"))
    assert not passed(manual)  # the DG-02.06 handbook's title is not cited


def test_the_report_gives_the_rate_with_its_interval() -> None:
    summary = report({"C01": True, "C02": False, "C03": True, "C04": True})
    assert (summary["cases"], summary["passed"], summary["rate"]) == (4, 3, 0.75)
    low, high = summary["wilson_95"]
    assert low < 0.75 < high


@pytest.mark.parametrize(
    ("answer", "expected", "stated"),
    [
        # DG-02.20's P06 on `main`: the citation rule passed it, the list is missing.
        (
            "In 2025, the following five companies met that threshold:",
            "Citibank (38), PayPal (17).",
            False,
        ),
        (
            "Citibank, N.A. (38 complaints) and Paypal Holdings, Inc (17).",
            "Citibank (38), PayPal (17).",
            True,
        ),
        (
            "Student loan at 71.13% and debt collection at 96.72%.",
            "Student loan (71.1%), debt collection (96.7%).",
            True,
        ),
        ("Texas had 7,943 complaints.", "Texas (7,943) and Florida (7,912).", False),  # one missing
        (
            "No: 119 came in by referral.",
            "No: 119 complaints came in by referral, not more than 120.",
            False,
        ),
        ("Yes, it was within the allowance.", "Yes: 0 late against an allowance of 2.", False),
        ("The quarters were Q1 and Q4 of 2025.", "Q1 and Q4.", True),  # no figures expected
    ],
)
def test_the_figure_check_needs_every_expected_figure_in_the_answer(
    answer: str, expected: str, stated: bool
) -> None:
    assert figures_stated(answer, expected) is stated
