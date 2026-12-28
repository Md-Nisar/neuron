# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Input and tool policy enforcement."""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from collections.abc import Iterable
from urllib.parse import urlparse

from neuron_agent.errors.base import AuthorizationError, ValidationAppError
from neuron_agent.observability import metrics

HIGH_RISK_TOOL_NAMES = frozenset({"send_email", "write_file", "delete_record", "execute_payment"})

_ALLOWED_CONTROL_CHARS = frozenset({"\t", "\n", "\r"})

# Unicode tag characters mirror ASCII but show nothing, so they can carry an instruction the user
# cannot see and a model can read. Their one real use is the flags of England, Scotland and Wales:
# a black flag, the region in tags, a closing tag.
_TAGS = re.compile(
    "(\U0001f3f4\U000e0067\U000e0062(?:\U000e0065\U000e006e\U000e0067"
    "|\U000e0073\U000e0063\U000e0074|\U000e0077\U000e006c\U000e0073)\U000e007f)"
    "|[\U000e0000-\U000e007f]"
)


# Everything else a reader does not see: soft hyphens, zero-width and bidi marks, blank fillers,
# private-use characters and the supplementary variation selectors.
_INVISIBLE = re.compile(
    r"[\xad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b\u200e\u200f\u202a-\u202e"
    r"\u2060-\u206f\u2800\u3164\ufe00-\ufe0d\ufeff\uffa0\ufff0-\ufffb\U0001bca0-\U0001bca3"
    r"\U0001d173-\U0001d17a\U000e0080-\U000e0fff\ue000-\uf8ff\U000f0000-\U0010ffff]"
)
# Emoji, Persian and Indic text need these, at most two in a row; a longer run hides data.
_JOINERS = re.compile(r"([\u200c\u200d\ufe0e\ufe0f]{2})[\u200c\u200d\ufe0e\ufe0f]+")


_UNSAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9_.-]")
MAX_AUDITED_TOOL_NAME_CHARS = 64


def audit_tool_name(tool_name: str, known_tools: Iterable[str]) -> str:
    """Return a tool name safe to log: known names as is, a model-chosen one bounded."""
    if tool_name in set(known_tools):
        return tool_name
    return _UNSAFE_NAME_CHARS.sub("?", tool_name)[:MAX_AUDITED_TOOL_NAME_CHARS] or "?"


def remove_invisible_tags(text: str) -> str:
    """`text` without Unicode tag characters, except in the three flags that need them."""
    return _TAGS.sub(lambda match: match[1] or "", text)


def validate_user_message(message: str, *, max_chars: int) -> str:
    """Normalize and bound user-controlled text before it reaches the graph."""
    normalized = remove_invisible_tags(message).strip()
    if not normalized:
        metrics.record_policy_block("empty_message")
        raise ValidationAppError("message must not be empty")
    if len(normalized) > max_chars:
        metrics.record_policy_block("message_too_long")
        raise ValidationAppError(f"message exceeds {max_chars} characters")
    if any(
        unicodedata.category(char) == "Cc" and char not in _ALLOWED_CONTROL_CHARS
        for char in normalized
    ):
        metrics.record_policy_block("control_characters")
        raise ValidationAppError("message contains disallowed control characters")
    return normalized


def visible_text(text: str) -> str:
    """`text` with only what a reader sees, for text that is kept and steers later answers
    (ADR 0024): nobody can hide a direction in it from the people who read it."""
    text = re.sub("[\u2028\u2029]", "\n", remove_invisible_tags(text))
    return _JOINERS.sub(r"\1", _INVISIBLE.sub("", text)).strip()


def require_allowed_tool(tool_name: str, allowed_tools: Iterable[str]) -> None:
    """Enforce tool allow-list outside the model loop."""
    if tool_name not in set(allowed_tools):
        raise AuthorizationError(f"tool is not allowed: {tool_name}")
    if tool_name in HIGH_RISK_TOOL_NAMES:
        raise AuthorizationError(f"high-impact tool requires human approval: {tool_name}")


_NUMERIC_LABEL = re.compile(r"0[xX][0-9a-fA-F]*|[0-9]+")
_EMBEDDED_IPV4 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("2002::/16"))


_DENIED_IPV6 = (
    ipaddress.ip_network("3fff::/20"),  # documentation range; not in older tables
    ipaddress.ip_network("fec0::/10"),  # deprecated site-local range; `is_global` is true for it
)


def _parse_ipv4_label_form(host: str) -> ipaddress.IPv4Address | None:
    """Read inet_aton-style IPv4 (1-4 parts; decimal, 0x hex, 0 octal).

    None when the host is a name; a host whose last label is numeric must be a
    valid address, as browsers and resolvers treat it, or it is rejected.
    """
    labels = host.split(".")
    if not _NUMERIC_LABEL.fullmatch(labels[-1]):
        return None
    invalid = ValidationAppError("URL host is not a valid address")
    if len(labels) > 4 or not all(_NUMERIC_LABEL.fullmatch(label) for label in labels):
        raise invalid
    try:
        parts = [
            int(label, 16 if label[:2] in {"0x", "0X"} else 8 if label[0] == "0" else 10)
            for label in labels
        ]
    except ValueError:  # "0x" with no digits, or an octal label containing 8 or 9
        raise invalid from None
    *head, last = parts
    if any(part > 255 for part in head) or last >= 256 ** (4 - len(head)):
        raise invalid
    value = last
    for position, part in enumerate(head):
        value += part << (8 * (3 - position))
    return ipaddress.IPv4Address(value)


def reject_non_public_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    """Raise `AuthorizationError` unless `address` is a public unicast address."""
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        elif any(address in network for network in _EMBEDDED_IPV4):
            raise AuthorizationError("embedded IPv4 addresses are not allowed")
    if isinstance(address, ipaddress.IPv6Address) and any(address in n for n in _DENIED_IPV6):
        raise AuthorizationError("non-public network URLs are not allowed")
    if (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or not address.is_global
    ):
        raise AuthorizationError("non-public network URLs are not allowed")


def validate_safe_url(url: str, *, allow_http: bool = False) -> str:
    """Reject URLs whose literal host is local, private or otherwise non-public.

    Checks the text of the URL only: scheme https (http too only with ``allow_http``, for a
    caller that classifies a host and fetches nothing), no userinfo, no
    non-ASCII or percent-escaped host (IDN hosts must be passed as ``xn--``
    A-labels; nothing is normalised), no
    whitespace, control characters or backslashes, and a host that is not
    ``localhost``, ``*.local`` or a loopback, private, link-local, multicast,
    reserved, unspecified or shared-space IP address. IPv4 is read the way
    ``inet_aton`` reads it (decimal, hex, octal, short forms), IPv6 may be
    IPv4-mapped, and a trailing dot is ignored. Returns ``url`` unchanged.

    Only ASCII literal hosts are understood. Names such as ``.internal``,
    ``.lan`` or ``metadata.google.internal`` are not classified: that is the
    fetching tool's DNS re-check job.

    This helper does no DNS resolution, so it cannot see where a *name* leads.
    A tool that fetches a URL must therefore, after calling it: resolve once,
    reject any resolved address that fails the same checks, connect to the checked
    IP (not the name again), and re-validate every redirect target the same way,
    or not follow redirects at all. `security/egress.py` does this for every
    connection an HTTP client opens. See SECURITY.md.
    """
    if any(char.isspace() or char == "\\" or unicodedata.category(char) == "Cc" for char in url):
        raise ValidationAppError("URL contains disallowed characters")
    try:
        parsed = urlparse(url)
        parsed.port  # noqa: B018 - raises ValueError for a malformed port
        hostname = parsed.hostname
    except ValueError:
        raise ValidationAppError("URL is malformed") from None
    if parsed.scheme not in {"https", "http"}:
        raise ValidationAppError("URL scheme must be https")
    if "@" in parsed.netloc:
        raise ValidationAppError("URL must not include userinfo")
    if not hostname:
        raise ValidationAppError("URL must include a hostname")
    if not hostname.isascii() or "%" in hostname:
        raise ValidationAppError("URL host must be ASCII without percent-escapes")
    host = hostname.lower().rstrip(".")
    if not host:
        raise ValidationAppError("URL must include a hostname")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise AuthorizationError("local network URLs are not allowed")
    address: ipaddress.IPv4Address | ipaddress.IPv6Address | None
    if ":" in host:
        try:
            address = ipaddress.IPv6Address(host)
        except ValueError:
            raise ValidationAppError("URL host is not a valid address") from None
    else:
        address = _parse_ipv4_label_form(host)
    if address is not None:
        reject_non_public_address(address)
    if parsed.scheme != "https" and not allow_http:
        raise ValidationAppError("URL scheme must be https")
    return url
