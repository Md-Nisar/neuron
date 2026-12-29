# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""`neuron-data-gateway`: run the gateway, `health` to probe a running one, `check-source` and
`draft-source` to prepare a source (DG-01.19), `draft-verified` to draft a verified query from an
`ask` answer (DG-04.04), or `rekey-sources` after a new key for workspaces' passwords (DG-05.05)."""

from __future__ import annotations

import argparse
import ipaddress
import json
import logging
import ssl
import sys
import urllib.request
from pathlib import Path

import psycopg
import uvicorn
from pydantic import ValidationError

from neuron_agent.config.data_gateway import (
    DataGatewaySettings,
    DraftVerifiedSettings,
    SourceCommandSettings,
    get_data_gateway_settings,
)
from neuron_agent.data_gateway import onboard, promote
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.audit import AnswerCheck
from neuron_agent.data_gateway.sources import SourceConfig, load_sources, load_undrafted
from neuron_agent.data_gateway.store import SourceStore
from neuron_agent.data_gateway.vault import Vault
from neuron_agent.observability.logging import configure_logging


def _probe_target(host: str) -> str:
    """Where to reach a server bound to `host`: loopback when it listens on every address."""
    try:
        return "127.0.0.1" if ipaddress.ip_address(host).is_unspecified else host
    except ValueError:
        return host


def healthy(host: str, port: int, *, tls: bool = False) -> bool:
    probe = _probe_target(host)
    scheme, context = "http", None
    if tls:
        # Liveness of this host's own server: its certificate names the gateway's host, not
        # the address probed, and nothing is sent that needs protecting.
        scheme, context = "https", ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # NOSONAR - a probe of itself, no data sent
    try:
        with urllib.request.urlopen(  # noqa: S310 # nosec B310 # NOSONAR - fixed URL to itself
            f"{scheme}://{probe}:{port}/health/live", timeout=2, context=context
        ) as reply:
            return bool(reply.status == 200)
    except OSError:
        return False


def draft_verified(args: argparse.Namespace, settings: DraftVerifiedSettings) -> int:
    """Print a draft verified query on stdout and notes on stderr; 2 when refused.

    No error prints a traceback: a DSN, a host or a database name in one is not the
    operator's terminal's business, so only the error's type is shown."""
    password = settings.audit_reader_password()
    if settings.audit_reader_dsn is None or password is None:
        return _refused(
            "set APP_DATA_GATEWAY_AUDIT_READER_DSN and the secret file _audit_reader_password"
        )
    verify_tls = settings.env in {"staging", "production"}
    if not verify_tls:
        print(
            f"note: APP_DATA_GATEWAY_ENV is {settings.env}: the audit database's certificate is"
            " not checked",
            file=sys.stderr,
        )
    try:
        check = AnswerCheck(settings.audit_reader_dsn, password, verify_tls=verify_tls)
    except ValueError as exc:  # our own message about the DSN, which names no value
        return _refused(str(exc))
    except Exception as exc:  # noqa: BLE001 - libpq's parse errors echo the DSN
        return _refused(f"the reader DSN is not valid ({type(exc).__name__})")
    try:
        # The operator's own file, read with the operator's own rights: no boundary is crossed,
        # and its content is only parsed as an envelope, never echoed.
        answer_file = Path(args.answer)
        reader = sys.stdin.buffer if args.answer == "-" else answer_file.open("rb")  # NOSONAR
        with reader:
            answer = reader.read(promote.MAX_ANSWER_BYTES + 1).decode("utf-8", errors="replace")
    except OSError as exc:
        return _refused(f"cannot read the answer ({type(exc).__name__})")
    try:
        sources = load_sources(settings.sources_file)
    except Exception as exc:  # noqa: BLE001
        return _refused(f"cannot load the sources file ({type(exc).__name__})")
    try:
        result = promote.run(
            source_id=args.source,
            question=args.question,
            answer=answer,
            query_id=args.id,
            allow_fixed_literals=args.allow_fixed_literals,
            sources=sources,
            ran=check.ran,
        )
    except promote.Refused as exc:
        return _refused(str(exc))
    except ValidationError:
        return _refused("the answer is not an ask envelope (JSON)")
    except psycopg.Error as exc:
        return _refused(f"cannot ask the audit ({type(exc).__name__})")
    except Exception as exc:  # noqa: BLE001
        return _refused(f"the draft failed ({type(exc).__name__})")
    print(json.dumps(result.entry, indent=2))
    for note in result.notes:
        print(f"note: {note}", file=sys.stderr)
    return 0


def rekey_sources(settings: DataGatewaySettings) -> int:
    """Encrypt workspaces' passwords again with the writing key; 1 when one does not open, 2 when
    refused. As in `draft_verified`, an error shows only its type."""
    logging.getLogger("psycopg.pool").disabled = True  # its warnings name the host and login
    try:
        password = settings.sources_password()
        if settings.sources_dsn is None or password is None or settings.sources_key_id is None:
            return _refused(
                "set APP_DATA_GATEWAY_SOURCES_DSN, APP_DATA_GATEWAY_SOURCES_KEY_ID and the secret"
                " file _sources_password"
            )
        vault = Vault(settings.sources_keys(), settings.sources_key_id)
        verify_tls = settings.env in {"staging", "production"}
        store = SourceStore(settings.sources_dsn, password, vault, verify_tls=verify_tls)
    except (psycopg.Error, OSError, UnicodeError) as exc:  # their text can echo the DSN or a key
        return _refused(f"the sources DSN or a key file is not valid ({type(exc).__name__})")
    except ValueError as exc:  # our own message, which names no value
        return _refused(str(exc))
    try:
        changed, unreadable = store.rekey()
    except Exception as exc:  # noqa: BLE001
        return _refused(f"stopped ({type(exc).__name__}): run it again to go on")
    finally:
        store.close()
    print(f"{changed} passwords encrypted again")
    for source_id in unreadable:
        print(f"FAIL {source_id}: its password does not open with any key given")
    return 1 if unreadable else 0


_UNVERIFIED = "staging and production need sslmode verify-full: no password was sent"


def _unverified(source: SourceConfig, settings: SourceCommandSettings) -> bool:
    """The server's own rule (`app._executors`): no password goes to an unverified database."""
    strict = settings.env in {"staging", "production"}
    return strict and source.database is not None and source.database.sslmode != "verify-full"


def check_source(args: argparse.Namespace, settings: SourceCommandSettings) -> int:
    """Print what is wrong with a source's database; 1 when something is, 2 when refused. As in
    `draft_verified`, an error shows only its type."""
    try:
        source = load_sources(settings.sources_file).get(args.source)
    except Exception as exc:  # noqa: BLE001
        return _refused(f"cannot load the sources file ({type(exc).__name__})")
    if source is None:
        return _refused("no such source in the sources file")
    if _unverified(source, settings):
        return _refused(_UNVERIFIED)
    report = onboard.check(source, settings.login_password)
    for problem in report.problems:
        print(f"FAIL {_plain(problem)}")
    for warning in report.warnings:
        print(f"WARN {_plain(warning)}")
    print(f"{len(report.problems)} problems, {len(report.warnings)} warnings")
    return 1 if report.problems else 0


def draft_source(args: argparse.Namespace, settings: SourceCommandSettings) -> int:
    """Print a draft of a source's `tables` on stdout and notes on stderr; 2 when refused."""
    if settings.sources_file is None:
        return _refused("set APP_DATA_GATEWAY_SOURCES_FILE")
    try:
        source = load_undrafted(settings.sources_file, args.source)
    except Exception as exc:  # noqa: BLE001
        return _refused(f"cannot load the source ({type(exc).__name__})")
    if source.database is None or not source.logins:
        return _refused("the source needs a database and its logins")
    if _unverified(source, settings):
        return _refused(_UNVERIFIED)
    try:
        tables, notes = onboard.draft_tables(source, settings.login_password, args.schema)
    except ValueError as exc:  # our own message, which names no host
        return _refused(str(exc))
    if not tables:
        return _refused("the source's data roles may read no table in that schema")
    print(json.dumps({"tables": tables}, indent=2))
    for note in notes:
        print(f"note: {_plain(note)}", file=sys.stderr)
    return 0


def _plain(text: str) -> str:
    """`text` with control characters escaped: names come from a database others may write to,
    and must not redraw the operator's terminal or forge a line."""
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


def _refused(reason: str) -> int:
    print(f"refused: {reason}", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="neuron-data-gateway")
    parser.add_argument(
        "command",
        nargs="?",
        choices=(
            "run",
            "health",
            "check-source",
            "draft-source",
            "draft-verified",
            "rekey-sources",
        ),
        default="run",
    )
    parser.add_argument("--source", help="the source's id, for every command on a source")
    parser.add_argument("--schema", help="draft-source: the database schema to draft tables from")
    draft = parser.add_argument_group("draft-verified (DG-04.04)")
    draft.add_argument("--question", help="the question the answer was given for")
    draft.add_argument("--answer", help="the envelope JSON ask returned, or - for stdin")
    draft.add_argument("--id", help="the draft's id (default: made from the question)")
    draft.add_argument(
        "--allow-fixed-literals",
        action="store_true",
        help="keep fixed strings after confirming each is a certified constant, not data",
    )
    args = parser.parse_args(argv)
    command = args.command
    if command == "draft-verified":
        if not (args.source and args.question and args.answer):
            parser.error("draft-verified needs --source, --question and --answer")
        raise SystemExit(draft_verified(args, DraftVerifiedSettings()))
    if command == "check-source":
        if not args.source:
            parser.error("check-source needs --source")
        raise SystemExit(check_source(args, SourceCommandSettings()))
    if command == "draft-source":
        if not (args.source and args.schema):
            parser.error("draft-source needs --source and --schema")
        raise SystemExit(draft_source(args, SourceCommandSettings()))
    settings = get_data_gateway_settings()
    if command == "rekey-sources":
        raise SystemExit(rekey_sources(settings))
    if command == "health":
        tls = settings.tls_cert_file is not None
        raise SystemExit(0 if healthy(settings.host, settings.port, tls=tls) else 1)
    configure_logging(
        level=settings.log_level,
        service=settings.name,
        version=settings.version,
        environment=settings.env,
    )
    # Exactly one process: the `jti` replay cache is in this process's memory (DG-01.05, #708
    # B1), so a second worker could accept a captured assertion again. An explicit worker count
    # makes uvicorn ignore `WEB_CONCURRENCY`.
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        workers=1,
        access_log=False,
        ssl_certfile=settings.tls_cert_file,
        ssl_keyfile=settings.tls_key_file,
    )
