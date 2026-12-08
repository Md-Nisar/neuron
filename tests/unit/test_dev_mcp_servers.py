# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The coding-agent MCP servers in `.mcp.json` run pinned versions (security audit 2026-11-11)."""

from __future__ import annotations

import json
import re
from pathlib import Path

# name@1.2.3 or @scope/name@1.2.3: an exact version, never a tag such as `latest`
_PINNED = re.compile(r"^(@[\w.-]+/)?[\w.-]+@\d+\.\d+\.\d+$")


def _servers() -> dict[str, dict[str, object]]:
    servers = json.loads(Path(".mcp.json").read_text("utf-8"))["mcpServers"]
    assert isinstance(servers, dict)
    return servers


def test_every_npx_server_pins_an_exact_version() -> None:
    for name, server in _servers().items():
        if server.get("command") != "npx":
            continue
        args = [a for a in server["args"] if isinstance(a, str)]  # type: ignore[attr-defined]
        package = next(a for a in args if not a.startswith("-"))
        assert _PINNED.match(package), f"{name} runs {package}: pin an exact version"


def test_shadcn_server_reads_the_web_app() -> None:
    server = _servers()["shadcn"]
    assert server["args"] == ["-y", "shadcn@4.21.0", "mcp", "--cwd", "web"]
    assert Path("web/components.json").is_file()
