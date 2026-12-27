# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
"""Which document titles a persona may read, from the manifest `documents.py` wrote."""

import json
from functools import cache

from onboard import RUN
from personas import TOKEN_ROLES


@cache
def readable_titles(persona: str) -> frozenset[str]:
    manifest = json.loads((RUN / "docs" / "manifest.json").read_text())
    return frozenset(
        f
        for b in manifest.values()
        for f in b["files"]
        if b["readers"] == "everyone"
        or b["owner"] == persona
        or TOKEN_ROLES[persona][0] in b["readers"]
    )
