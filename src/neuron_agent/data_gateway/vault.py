# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Encrypts the passwords of workspaces' databases (ADR 0024 decision 2; DG-05.05).

AES-256-GCM with a random nonce. Each value is bound to its source, its owner and where it is
sent: change any of them and it does not open. So a row copied to another company, or pointed
at another server, gives nothing. One key writes; the others only read, until
`neuron-data-gateway rekey-sources` has encrypted everything again.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

_NONCE_BYTES = 12
_KEY = re.compile(r"[0-9a-f]{64}")
KEY_ID = re.compile(r"[a-z0-9]{1,32}")


class Unreadable(Exception):
    """The password cannot be opened. Says no more: the reason could guide an attacker."""


@dataclass(frozen=True)
class Binding:
    """What a password belongs to, and the only place it may be sent."""

    source_id: str
    owner: str = field(repr=False)
    host: str = field(repr=False)
    port: int
    dbname: str = field(repr=False)
    username: str = field(repr=False)
    ca_pem: str | None = field(repr=False)

    def bytes(self, key_id: str) -> bytes:
        values = (self.source_id, self.owner, self.host, self.port, self.dbname, self.username)
        # JSON keeps the fields apart, whatever they hold.
        return json.dumps(["neuron.gateway-source.v1", key_id, *values, self.ca_pem]).encode()


class Vault:
    def __init__(self, keys: Mapping[str, SecretStr], writing: str) -> None:
        """`keys` by ID, each 32 random bytes as 64 lower-case hex digits; `writing` is the ID of
        the one that encrypts. Raises `ValueError`, naming no key, if any is unusable."""
        if writing not in keys:
            raise ValueError("the key that encrypts source passwords is missing")
        self._keys: dict[str, AESGCM] = {}
        for key_id, key in keys.items():
            if not KEY_ID.fullmatch(key_id) or not _KEY.fullmatch(key.get_secret_value()):
                raise ValueError("a source password key must be 64 lower-case hex digits")
            self._keys[key_id] = AESGCM(bytes.fromhex(key.get_secret_value()))
        self.writing = writing

    def seal(self, password: SecretStr, binding: Binding) -> tuple[str, bytes]:
        """The writing key's ID, and the encrypted password."""
        nonce = secrets.token_bytes(_NONCE_BYTES)
        try:
            text = password.get_secret_value().encode()
        except UnicodeEncodeError:  # it holds the whole password
            raise ValueError("the password is not valid text") from None
        sealed = self._keys[self.writing].encrypt(nonce, text, binding.bytes(self.writing))
        return self.writing, nonce + sealed

    def open(self, key_id: str, sealed: bytes, binding: Binding) -> SecretStr:
        key = self._keys.get(key_id)
        if key is None or len(sealed) <= _NONCE_BYTES:
            raise Unreadable
        try:
            text = key.decrypt(sealed[:_NONCE_BYTES], sealed[_NONCE_BYTES:], binding.bytes(key_id))
        except InvalidTag:
            raise Unreadable from None
        return SecretStr(text.decode())
