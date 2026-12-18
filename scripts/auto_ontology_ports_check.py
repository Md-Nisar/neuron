"""Auto Ontology's private ports answer from outside its stack? (DG-03.04, #705; control C2).

  python scripts/auto_ontology_ports_check.py <host-as-seen-from-outside> [port ...]

Run it from a machine outside the stack's network, against the address the stack's host is
reached by. It fails (exit 1) if any of the ports accepts a TCP connection. By default the ports
are the backend (3001), the ingestion service (3002), the MCP server (3003), pgAdmin (5050) and
the metadata store (5432): the backend trusts an unauthenticated user header and the ingestion
service takes no credential at all (F8). The MCP server is not run (F7), so it must not answer.
Only Auto Ontology's Next.js gateway (3000) may be reachable, and only from the Data Gateway.
"""

from __future__ import annotations

import socket
import sys

PRIVATE = (3001, 3002, 3003, 5050, 5432)


def open_ports(host: str, ports: tuple[int, ...], timeout: float = 2.0) -> list[int]:
    found = []
    for port in ports:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                found.append(port)
        except OSError:
            continue
    return found


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        raise SystemExit(__doc__)
    ports = tuple(int(p) for p in argv[2:]) or PRIVATE
    found = open_ports(argv[1], ports)
    for port in found:
        print(f"FAIL: {argv[1]}:{port} answers from outside the stack")
    if not found:
        print(f"ok: none of {', '.join(map(str, ports))} answers on {argv[1]}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
