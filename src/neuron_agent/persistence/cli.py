# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Operator commands for thread persistence.

python -m neuron_agent.persistence.cli setup [--rotate-identity-key]
python -m neuron_agent.persistence.cli prune [--older-than-days N]
python -m neuron_agent.persistence.cli reindex start|status|cancel
python -m neuron_agent.persistence.cli feedback-report
python -m neuron_agent.persistence.cli audit-log verify [--anchor SEQ:HASH]
python -m neuron_agent.persistence.cli audit-log prune --older-than-days N
python -m neuron_agent.persistence.cli workspace create --name N --owner-subject S --owner-name N
python -m neuron_agent.persistence.cli workspace suspend|resume --id ID

All are operator-only: there is no HTTP route for any (SECURITY.md). `setup` and `reindex`
connect as the migrator role (`APP_POSTGRES_MIGRATION_DSN`) and `prune` as the app role
(`APP_POSTGRES_DSN`), ADR 0008 decision 15. `reindex` moves the knowledge index to the
`APP_KNOWLEDGE_REINDEX_EMBEDDING_*` model (RAG-09.04, ADR 0014). `feedback-report` connects as
the app role and prints, as JSON, the chunk IDs cited by thumbs-down answers (RAG-09.07).
`audit-log` connects as the migrator role, the log's owner (ADR 0021), and so does `workspace`,
which creates, suspends or resumes a company (ADR 0023). With `APP_AUDIT_LOG_ENABLED`,
all commands but `audit-log` write their own audit events to it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from collections.abc import Coroutine
from datetime import timedelta
from typing import Any

import psycopg
from psycopg.rows import dict_row

from neuron_agent.config.settings import Settings, get_settings
from neuron_agent.observability.logging import configure_logging
from neuron_agent.persistence import audit_log, migrations, reindex
from neuron_agent.persistence.checkpointer import (
    Persistence,
    build_persistence,
    knowledge_profile,
    knowledge_reindex_profile,
)
from neuron_agent.persistence.create_workspace import CreateWorkspaceError, create_workspace
from neuron_agent.persistence.deleted_workspaces import delete_due_workspaces
from neuron_agent.persistence.feedback_report import negative_feedback_report
from neuron_agent.persistence.removed_members import delete_removed_members_data
from neuron_agent.persistence.retention import prune_threads
from neuron_agent.persistence.startup_checks import StartupCheckError
from neuron_agent.persistence.workspace_status import (
    WorkspaceStatusError,
    change_workspace_status,
    set_owner,
)


class SetupError(Exception):
    """A setup failure whose message is fixed text, safe to print."""


def _migration_dsn(settings: Settings) -> str:
    """The only reader of `postgres_migration_dsn` (a test enforces it).

    Staging and production use it alone; development and test fall back to the runtime DSN.
    """
    dsn = settings.postgres_migration_dsn
    if (dsn is None or not dsn.get_secret_value()) and settings.env in {"staging", "production"}:
        raise SetupError("APP_POSTGRES_MIGRATION_DSN is required in staging and production")
    if dsn is None or not dsn.get_secret_value():
        dsn = settings.postgres_dsn
    if dsn is None or not dsn.get_secret_value():
        raise SetupError("no database configured: set APP_POSTGRES_MIGRATION_DSN")
    return dsn.get_secret_value()


def _describe(exc: Exception) -> str:
    """Name a failure without its text: driver messages can echo hosts and credentials."""
    if isinstance(
        exc,
        SetupError
        | migrations.LockWaitTimeout
        | migrations.IdentityKeyMismatch
        | reindex.ReindexError
        | CreateWorkspaceError
        | WorkspaceStatusError,
    ):
        return str(exc)
    if isinstance(exc, StartupCheckError):
        return f"{exc.code}: {exc}"
    sqlstate = getattr(exc, "sqlstate", None) if isinstance(exc, psycopg.Error) else None
    return type(exc).__name__ + (f" (SQLSTATE {sqlstate})" if sqlstate else "")


async def _recorded[T](settings: Settings, dsn: str, work: Coroutine[Any, Any, T]) -> T:
    """Run `work`, then write the audit events it emitted to the audit log, when that is on.

    `work` is done by then, so a failure to write is reported, not raised.
    """
    if not settings.audit_log_enabled:
        return await work
    with audit_log.queued() as events:
        try:
            return await work
        finally:
            try:
                async with await _connect(dsn) as conn:
                    await audit_log.write_all(conn, events)
            except psycopg.Error as exc:
                print(f"audit log not written: {_describe(exc)}", file=sys.stderr)


async def _connect(dsn: str) -> psycopg.AsyncConnection[dict[str, Any]]:
    return await psycopg.AsyncConnection.connect(dsn, autocommit=True, row_factory=dict_row)


async def _verify_audit_log(dsn: str, anchor: audit_log.Anchor | None) -> audit_log.Verdict:
    async with await _connect(dsn) as conn:
        return await audit_log.verify(conn, anchor)


async def _prune_audit_log(dsn: str, older_than_days: int) -> int:
    async with await _connect(dsn) as conn:
        if (await audit_log.verify(conn)).problem is not None:
            raise SetupError("the log does not verify, and pruning it could delete the evidence")
        return await audit_log.prune(conn, older_than=timedelta(days=older_than_days))


def _audit_log(
    settings: Settings, action: str, *, anchor: audit_log.Anchor | None, days: int | None
) -> None:
    try:
        dsn = _migration_dsn(settings)
        if days is not None:  # `prune` only, which requires it
            print(f"audit log: {asyncio.run(_prune_audit_log(dsn, days))} entries pruned")
            return
        verdict = asyncio.run(_verify_audit_log(dsn, anchor))
    except Exception as exc:
        print(f"audit-log {action} failed: {_describe(exc)}", file=sys.stderr)
        raise SystemExit(1) from None
    if verdict.problem is not None:
        print(f"audit log NOT intact: {verdict.problem}", file=sys.stderr)
        raise SystemExit(2)
    print(
        f"audit log intact: {verdict.entries} entries after {verdict.base.seq} pruned,"
        f" anchor {verdict.head}"
    )


def _setup(settings: Settings, *, rotate_identity_key: bool) -> None:
    key = settings.identity_hash_key
    try:
        if rotate_identity_key and (key is None or not key.get_secret_value()):
            raise SetupError("--rotate-identity-key needs APP_IDENTITY_HASH_KEY")
        dsn = _migration_dsn(settings)
        applied = asyncio.run(
            _recorded(
                settings,
                dsn,
                migrations.run_setup(
                    dsn,
                    app_role=settings.postgres_app_role,
                    # Production and company workspaces must have the split; staging may run one
                    # role (decision 17).
                    require_app_role=settings.env == "production" or settings.workspaces_enabled,
                    identity_hash_key=key.get_secret_value() if key else None,
                    rotate_identity_key=rotate_identity_key,
                    memory_store=settings.memory_enabled,
                    knowledge=settings.knowledge_enabled,
                    knowledge_profile=knowledge_profile(settings),
                    worker_role=settings.postgres_worker_role,
                    knowledge_reindex_profile=knowledge_reindex_profile(settings),
                ),
            )
        )
    except Exception as exc:
        # No traceback and no exception text: either could carry the DSN.
        print(f"setup failed: {_describe(exc)}", file=sys.stderr)
        raise SystemExit(1) from None
    print(f"setup complete: applied migrations {applied or 'none'}")


def _reindex(settings: Settings, action: str) -> None:
    try:
        if not settings.knowledge_enabled:
            raise SetupError("the knowledge engine is off: set APP_KNOWLEDGE_ENABLED")
        dsn = _migration_dsn(settings)
        if action == "start":
            target = knowledge_reindex_profile(settings)
            if target is None:
                raise SetupError("set APP_KNOWLEDGE_REINDEX_EMBEDDING_* to the target model")
            new = asyncio.run(
                _recorded(
                    settings,
                    dsn,
                    reindex.start(
                        dsn,
                        target,
                        settings.knowledge_reindex_embedding_locality,
                        settings.knowledge_processing_policy,
                    ),
                )
            )
            print(f"re-index started: profile {new} is building")
        elif action == "status":
            progress = asyncio.run(reindex.status(dsn))
            if progress.profile_id is None:
                print(f"no re-index running; active profile {progress.active}")
            else:
                print(
                    f"profile {progress.profile_id} building (active {progress.active}):"
                    f" {progress.covered}/{progress.chunks} chunks embedded,"
                    f" {progress.bases} bases, {progress.jobs} jobs queued or running"
                )
        else:
            cancelled = asyncio.run(_recorded(settings, dsn, reindex.cancel(dsn)))
            print("no re-index running" if cancelled is None else f"profile {cancelled} retired")
    except Exception as exc:
        print(f"reindex {action} failed: {_describe(exc)}", file=sys.stderr)
        raise SystemExit(1) from None


async def _create_workspace(
    settings: Settings, dsn: str, args: argparse.Namespace
) -> tuple[uuid.UUID, list[str]]:
    issuer, key = settings.auth_issuer, settings.identity_hash_key
    if issuer is None or key is None:
        raise SetupError("set APP_AUTH_ISSUER and APP_IDENTITY_HASH_KEY as the API has them")
    async with await _connect(dsn) as conn:
        return await create_workspace(
            conn,
            name=args.name,
            issuer=issuer,
            subject=args.owner_subject,
            display_name=args.owner_name,
            identity_hash_key=key.get_secret_value(),
            confirmed=args.confirm,
        )


async def _change_workspace_status(dsn: str, args: argparse.Namespace) -> None:
    async with await _connect(dsn) as conn:
        if args.action == "set-owner":
            await set_owner(conn, args.id, args.member_id)
        else:
            await change_workspace_status(conn, args.id, args.action)


def _workspace(settings: Settings, args: argparse.Namespace) -> None:
    try:
        if not settings.workspaces_enabled:
            raise SetupError("company workspaces are off: set APP_WORKSPACES_ENABLED")
        dsn = _migration_dsn(settings)
        if args.action != "create":
            asyncio.run(_recorded(settings, dsn, _change_workspace_status(dsn, args)))
            print(f"workspace {args.action}: done")
            return
        created, ending = asyncio.run(
            _recorded(settings, dsn, _create_workspace(settings, dsn, args))
        )
    except Exception as exc:
        print(f"workspace {args.action} failed: {_describe(exc)}", file=sys.stderr)
        raise SystemExit(1) from None
    print(f"workspace created: {created}")
    if ending:
        print("role grants on personal bases that stopped working:", *ending, sep="\n")


async def _prune(older_than_days: int) -> None:
    settings = get_settings()
    persistence = build_persistence(settings)
    await persistence.open()
    # One step's failure must not keep the others from deleting what is due; it is still raised.
    try:
        await _prune_expired(settings, persistence, older_than_days)
    finally:
        try:
            await delete_removed_members_data(persistence)
        finally:
            try:
                from neuron_agent.services.data_sources import company_deleter

                await delete_due_workspaces(persistence, company_deleter(settings))
            finally:
                await persistence.close()


async def _prune_expired(
    settings: Settings, persistence: Persistence, older_than_days: int
) -> None:
    if persistence.store is not None and settings.memory_ttl_days:
        from neuron_agent.memory.store import MemoryStore, memory_id_key

        await MemoryStore(
            persistence.store,
            id_key=memory_id_key(settings),
            max_items=settings.memory_max_items,
            max_chars=settings.memory_max_chars,
            ttl_days=settings.memory_ttl_days,
        ).purge_expired()
    run_guard = None
    if persistence.pool is not None and settings.limits_backend == "postgres":
        from neuron_agent.persistence.run_guard import PostgresRunGuard

        run_guard = PostgresRunGuard(
            persistence.pool,
            max_concurrent_streams=settings.max_concurrent_streams,
            max_concurrent_runs_per_user=settings.max_concurrent_runs_per_user,
            run_timeout_seconds=settings.run_timeout_seconds,
        )
    await prune_threads(
        persistence,
        older_than=timedelta(days=older_than_days),
        delete_leases=settings.limits_backend == "postgres",
        ledger_window_seconds=(
            settings.user_token_budget_window_seconds
            if settings.limits_backend == "postgres"
            else None
        ),
        rate_bucket_idle_seconds=(
            settings.rate_limit_burst
            * settings.rate_limit_window_seconds
            / settings.rate_limit_requests_per_window
            if settings.limits_backend == "postgres"
            else None
        ),
        run_guard=run_guard,
    )


def _print_feedback_report(settings: Settings) -> None:
    try:
        if settings.checkpointer != "postgres":
            raise SetupError("feedback-report needs APP_CHECKPOINTER=postgres")
        report = asyncio.run(_feedback_report(settings))
    except Exception as exc:
        print(f"feedback-report failed: {_describe(exc)}", file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(report, indent=2))


async def _feedback_report(settings: Settings) -> dict[str, object]:
    persistence = build_persistence(settings)
    await persistence.open()
    try:
        return await negative_feedback_report(persistence)
    finally:
        await persistence.close()


def _check_arguments(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Exit with a usage error for options that do not go with the command."""
    if args.older_than_days is not None and args.older_than_days < 1:
        parser.error("--older-than-days must be at least 1")
    if args.rotate_identity_key and args.command != "setup":
        parser.error("--rotate-identity-key applies to setup only")
    pruning_log = (args.command, args.action) == ("audit-log", "prune")
    if args.older_than_days is not None and args.command != "prune" and not pruning_log:
        parser.error("--older-than-days applies to prune only")
    if pruning_log and args.older_than_days is None:
        parser.error("audit-log prune needs --older-than-days")
    actions = {"reindex": {"start", "status", "cancel"}, "audit-log": {"verify", "prune"}}
    actions |= {"workspace": {"create", "suspend", "resume", "set-owner"}}
    if args.action not in actions.get(args.command, {None}):
        parser.error(
            "reindex needs start, status or cancel, audit-log verify or prune,"
            " workspace create, suspend, resume or set-owner; the other commands take none"
        )
    if args.anchor is not None and (args.command, args.action) != ("audit-log", "verify"):
        parser.error("--anchor applies to audit-log verify only")
    named = [args.name, args.owner_subject, args.owner_name]
    creating = args.action == "create"
    if creating and None in named:
        parser.error("workspace create needs --name, --owner-subject and --owner-name")
    if not creating and (args.confirm or named != [None] * 3):
        parser.error("--name, --owner-subject, --owner-name and --confirm are for create only")
    if (args.id is None) == (args.action in {"suspend", "resume", "set-owner"}):
        parser.error("--id goes with workspace suspend, resume and set-owner, which need it")
    if (args.member_id is None) == (args.action == "set-owner"):
        parser.error("--member-id goes with workspace set-owner, which needs it")


def main(argv: list[str] | None = None) -> None:
    """Run a persistence maintenance command."""
    parser = argparse.ArgumentParser(prog="neuron-persistence")
    parser.add_argument(
        "command",
        choices=["setup", "prune", "reindex", "feedback-report", "audit-log", "workspace"],
        help="setup: create/migrate the schema; prune: delete threads past retention;"
        " reindex: move the knowledge index to a new embedding model;"
        " feedback-report: chunk IDs cited by thumbs-down answers;"
        " audit-log: check or shorten the tamper-evident audit log;"
        " workspace: create, suspend or resume a company, or name an owner",
    )
    parser.add_argument(
        "action",
        nargs="?",
        choices=[
            *("start", "status", "cancel", "verify", "prune"),
            *("create", "suspend", "resume", "set-owner"),
        ],
        help="reindex: start, status or cancel; audit-log: verify or prune;"
        " workspace: create, suspend, resume or set-owner",
    )
    parser.add_argument(
        "--older-than-days",
        type=int,
        default=None,
        help="prune threads inactive for longer than this (default: APP_THREAD_RETENTION_DAYS);"
        " audit-log prune: delete entries older than this (required)",
    )
    parser.add_argument(
        "--rotate-identity-key",
        action="store_true",
        help="setup: replace the stored APP_IDENTITY_HASH_KEY check value (orphans threads)",
    )
    parser.add_argument(
        "--anchor",
        type=audit_log.Anchor.parse,
        default=None,
        help="audit-log verify: SEQ:HASH from an earlier verify or an audit_log_anchor log line",
    )
    parser.add_argument(
        "--id", type=uuid.UUID, help="workspace suspend, resume, set-owner: the company's ID"
    )
    parser.add_argument(
        "--member-id", type=uuid.UUID, help="workspace set-owner: the `member_id` of the new owner"
    )
    parser.add_argument("--name", help="workspace create: the company's name")
    parser.add_argument(
        "--owner-subject", help="workspace create: the first owner's `sub` at the login provider"
    )
    parser.add_argument("--owner-name", help="workspace create: the name members see for the owner")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="workspace create: go ahead although role sharing of personal bases will stop",
    )
    args = parser.parse_args(argv)
    # Validate before any side effects (logging configuration, database connections).
    _check_arguments(parser, args)
    settings = get_settings()
    configure_logging(
        level=settings.log_level,
        service=settings.name,
        version=settings.version,
        environment=settings.env,
    )
    if args.command == "setup":
        _setup(settings, rotate_identity_key=args.rotate_identity_key)
    elif args.command == "reindex":
        _reindex(settings, args.action)
    elif args.command == "workspace":
        _workspace(settings, args)
    elif args.command == "audit-log":
        _audit_log(settings, args.action, anchor=args.anchor, days=args.older_than_days)
    elif args.command == "prune":
        try:
            asyncio.run(_prune(args.older_than_days or settings.thread_retention_days))
        except Exception as exc:
            # Same rule as setup: no traceback and no exception text, which can carry the DSN.
            print(f"prune failed: {_describe(exc)}", file=sys.stderr)
            raise SystemExit(1) from None
    elif args.command == "feedback-report":
        _print_feedback_report(settings)


if __name__ == "__main__":
    main()
