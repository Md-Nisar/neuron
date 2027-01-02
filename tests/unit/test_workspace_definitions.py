# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""A workspace's definitions as the engine's terms (ADR 0024 decision 17; DG-05.30)."""

from types import SimpleNamespace
from typing import Any, cast

from neuron_agent.data_gateway.workspaces import definitions


def test_no_definition_is_lost_to_another_with_a_like_name() -> None:
    names = ["Definition 2", "छुट्टी", "No-show", "No show", "No show 4"]
    stored = cast(Any, SimpleNamespace(definitions=[{"name": n, "text": n} for n in names]))
    terms = definitions(stored)
    assert [t.name for t in terms] == names
    assert len({t.id for t in terms}) == len(names)
    assert not any(t.certified for t in terms)
