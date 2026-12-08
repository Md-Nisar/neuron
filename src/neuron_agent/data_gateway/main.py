# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""`neuron-data-gateway`: run the gateway, or `health` to probe a running one."""

from __future__ import annotations

import argparse
import ipaddress
import urllib.request

import uvicorn

from neuron_agent.config.data_gateway import get_data_gateway_settings
from neuron_agent.data_gateway.app import create_app
from neuron_agent.observability.logging import configure_logging


def _probe_target(host: str) -> str:
    """Where to reach a server bound to `host`: loopback when it listens on every address."""
    try:
        return "127.0.0.1" if ipaddress.ip_address(host).is_unspecified else host
    except ValueError:
        return host


def healthy(host: str, port: int) -> bool:
    probe = _probe_target(host)
    try:
        with urllib.request.urlopen(f"http://{probe}:{port}/health/live", timeout=2) as reply:  # noqa: S310 # nosec B310 # NOSONAR - fixed http URL to itself
            return bool(reply.status == 200)
    except OSError:
        return False


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="neuron-data-gateway")
    parser.add_argument("command", nargs="?", choices=("run", "health"), default="run")
    command = parser.parse_args(argv).command
    settings = get_data_gateway_settings()
    if command == "health":
        raise SystemExit(0 if healthy(settings.host, settings.port) else 1)
    configure_logging(
        level=settings.log_level,
        service=settings.name,
        version=settings.version,
        environment=settings.env,
    )
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, access_log=False)
