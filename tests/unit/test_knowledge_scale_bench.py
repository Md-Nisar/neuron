# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The scale benchmark measures what RAG-14.02 asks (scripts/knowledge_scale_bench.py).

The script needs numpy, which the project does not install, so its constants are read from the
source instead of importing it.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from neuron_agent.config.settings import Settings
from neuron_agent.knowledge import retrieval

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "knowledge_scale_bench.py"


def _constants() -> dict[str, Any]:
    tree = ast.parse(SCRIPT.read_text("utf-8"))
    out: dict[str, Any] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                try:
                    out[target.id] = ast.literal_eval(node.value)
                except ValueError:
                    continue
    return out


def test_the_edge_base_sits_exactly_at_the_exact_scan_threshold() -> None:
    edge = _constants()["BASES"]["edge"]
    assert edge == Settings(env="test").knowledge_exact_scan_max_chunks


def test_the_sweep_covers_the_story_settings() -> None:
    constants = _constants()
    assert constants["EF_SEARCH"] == (40, 100, 200, 400)
    assert constants["IN_FLIGHT"] == (8, 32)


def test_the_sweep_can_find_the_app_ef_search_setting() -> None:
    # The sweep swaps this text; if the app's wording changes, the sweep would measure nothing.
    assert _constants()["DEFAULT_EF"] in retrieval._ANN_SETTINGS
    assert "sweep" in SCRIPT.read_text("utf-8").split("def main")[1]
