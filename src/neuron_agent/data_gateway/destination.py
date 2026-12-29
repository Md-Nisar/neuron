# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Where a customer's database may be (ADR 0024 decision 6; DG-05.03).

The customer types the host, so it must not lead to anything the gateway can reach and they
cannot. The name is resolved for every connection, every address it has is checked, and the
connection goes to a checked address, never to the name again.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass

from neuron_agent.errors.base import AuthorizationError
from neuron_agent.security.input_policy import reject_non_public_address

type Network = ipaddress.IPv4Network | ipaddress.IPv6Network

_LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
# The last label has a letter first, so no form of an IP address is a name.
_NAME = re.compile(rf"(?=.{{1,253}}\Z)({_LABEL}\.)*[a-z]([a-z0-9-]{{0,61}}[a-z0-9])?")
_AZURE_PLATFORM = ipaddress.ip_network("168.63.129.16/32")  # in public space; inside every Azure VM
_CONNECT_TIMEOUT = 5.0
_MOST_ADDRESSES = 3  # tried in turn, so a name with many cannot hold a relay's thread


@dataclass(frozen=True)
class Destination:
    host: str
    port: int
    # The operator's own systems on public addresses.
    refused: tuple[Network, ...] = ()
    allow_private: bool = False  # local tests only

    def __post_init__(self) -> None:
        if _NAME.fullmatch(self.host) is None:
            raise ValueError("the host must be one DNS name, in lower case")
        if not self.allow_private and ("." not in self.host or self.host.endswith(".localhost")):
            raise ValueError("the host must be a public DNS name")

    def addresses(self) -> list[str]:
        """The name's addresses now. Raises `AuthorizationError` if any of them is refused."""
        answers = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        found = list(dict.fromkeys(str(answer[4][0]) for answer in answers))
        for text in found:
            address = ipaddress.ip_address(text)
            if not self.allow_private:
                reject_non_public_address(address)
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
                address = address.ipv4_mapped
            if any(address in network for network in (_AZURE_PLATFORM, *self.refused)):
                raise AuthorizationError("the address is on a refuse list")
        return found

    def dial(self) -> socket.socket:
        failed: OSError = OSError("the name has no address")
        for address in self.addresses()[:_MOST_ADDRESSES]:
            try:
                return socket.create_connection((address, self.port), _CONNECT_TIMEOUT)
            except OSError as exc:
                failed = exc
        raise failed
