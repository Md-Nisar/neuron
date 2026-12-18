"""Acme's model in the form Auto Ontology 1.4.0 imports (DG-03.04, #705; #835)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from scripts.ossie_for_auto_ontology import convert

MODEL = Path(__file__).resolve().parents[2] / "deploy" / "acme" / "acme.ossie.yaml"


def _model() -> dict[str, object]:
    loaded = yaml.safe_load(MODEL.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_it_keeps_ossie_0_3_without_neurons_extension() -> None:
    model = _model()
    out = convert(model, "acme")
    assert str(out["version"]).startswith("0.3.")  # the 1.4.0 importer reads only 0.3.x
    assert "nonportable_extensions" not in out
    assert model["nonportable_extensions"]  # Neuron's own model is untouched


def test_sources_name_the_database_and_expressions_stay_as_written() -> None:
    model = _model()
    out = convert(model, "acme")
    datasets = out["datasets"]
    assert isinstance(datasets, list)
    assert {d["source"] for d in datasets} >= {"acme.acme.complaints", "acme.acme.responses"}
    fields = [f for d in datasets for f in d["fields"]]
    for item in [*fields, *out["metrics"]]:  # type: ignore[misc]
        assert set(item["expression"]) == {"sql"}
        assert item["expression"]["sql"]
    assert out["metrics"] == model["metrics"]


def test_no_extension_reaches_the_copy_at_any_level() -> None:
    model = _model()
    extension = [{"vendor_name": "neuron", "data": {"certified": True}}]
    model["datasets"][0]["nonportable_extensions"] = extension  # type: ignore[index]
    model["datasets"][0]["fields"][0]["nonportable_extensions"] = extension  # type: ignore[index]
    assert "nonportable_extensions" not in yaml.safe_dump(convert(model, "acme"))


def test_the_excluded_columns_stay_out() -> None:
    text = yaml.safe_dump(convert(_model(), "acme"))
    assert "zip_code" not in text
    assert "company_public_response" not in text


def test_a_source_that_is_not_schema_table_is_refused() -> None:
    model = _model()
    model["datasets"][0]["source"] = "acme.acme.regions"  # type: ignore[index]
    with pytest.raises(ValueError, match="schema.table"):
        convert(model, "acme")
