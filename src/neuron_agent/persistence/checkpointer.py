# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Checkpointer construction and lifecycle, selected by `APP_CHECKPOINTER` (ADR 0005)."""

from __future__ import annotations

import asyncio
import functools
import time
import weakref
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import psycopg
import structlog
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.store.postgres import AsyncPostgresStore
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from neuron_agent.config.settings import Settings
from neuron_agent.observability import metrics
from neuron_agent.persistence import migrations
from neuron_agent.persistence.audit_log import AuditLogWriter
from neuron_agent.persistence.dsn_redaction import install_dsn_redaction
from neuron_agent.persistence.feedback import FeedbackStore, InMemoryFeedback, PostgresFeedback
from neuron_agent.persistence.instructions import (
    InMemoryUserInstructions,
    PostgresUserInstructions,
    UserInstructions,
)
from neuron_agent.persistence.migrations import KnowledgeProfile, identity_check_value
from neuron_agent.persistence.roles import verify_runtime_role
from neuron_agent.persistence.startup_checks import (
    DATABASE_CHECK_FAILED,
    StartupCheckError,
    knowledge_problem,
    verify_audit_log,
    verify_bases_policy,
    verify_identity_key,
    verify_knowledge,
    verify_store,
    verify_tls,
)
from neuron_agent.persistence.thread_meta import (
    InMemoryThreadTitles,
    PostgresThreadTitles,
    ThreadTitles,
)

logger = structlog.get_logger(__name__)

# Types stored in graph state that the checkpoint serializer may rebuild on load.
_ALLOWED_MSGPACK_MODULES = [("neuron_agent.schemas.agent", "AgentAnswer")]

# Checkpointer operations that are timed, and the latency above which one is logged.
_INSTRUMENTED_OPERATIONS = ("aget_tuple", "aput", "aput_writes", "adelete_thread")
SLOW_CHECKPOINT_MS = 250.0

# A connection back in the pool for less than this is handed out without the `SELECT 1` check
# (DB-07): a busy pool reuses connections within milliseconds, and the check cost one round trip
# on every checkout. One idle longer, or never returned, is still checked, so the pool recovers
# after a database restart.
_CHECK_IDLE_SECONDS = 1.0

# Warm connections kept open, capped at `APP_POSTGRES_POOL_MAX_SIZE` (the psycopg_pool default).
_POOL_MIN_SIZE = 4


def instrument_checkpointer(
    checkpointer: BaseCheckpointSaver[Any], backend: str
) -> BaseCheckpointSaver[Any]:
    """Time the saver's async read/write operations and log slow or failed ones.

    Methods are wrapped on the instance, so the object remains the original saver class
    (LangGraph type checks still hold) and every other method stays untouched. Logs carry
    the operation, backend, duration and error type: never keys, values or the DSN.
    """
    for operation in _INSTRUMENTED_OPERATIONS:
        original = getattr(checkpointer, operation)
        setattr(checkpointer, operation, _timed(original, operation, backend))
    return checkpointer


def _timed(
    func: Callable[..., Awaitable[Any]], operation: str, backend: str
) -> Callable[..., Awaitable[Any]]:
    @functools.wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        started = time.monotonic()
        try:
            result = await func(*args, **kwargs)
        except Exception as exc:
            metrics.record_checkpoint(
                time.monotonic() - started, outcome="error", error_type=type(exc).__name__
            )
            logger.warning(
                "checkpoint_operation_failed",
                operation=operation,
                backend=backend,
                error_type=type(exc).__name__,
                duration_ms=round((time.monotonic() - started) * 1000, 2),
            )
            raise
        metrics.record_checkpoint(time.monotonic() - started, outcome="success", error_type=None)
        duration_ms = round((time.monotonic() - started) * 1000, 2)
        if duration_ms >= SLOW_CHECKPOINT_MS:
            logger.warning(
                "checkpoint_operation_slow",
                operation=operation,
                backend=backend,
                duration_ms=duration_ms,
            )
        return result

    return wrapper


# Names (of the given array) that are not relations on the search path: one cheap round trip.
_MISSING_TABLES_SQL = "SELECT n AS name FROM unnest(%s::text[]) AS n WHERE to_regclass(n) IS NULL"


@dataclass
class Persistence:
    """The configured checkpointer plus the connection pool it owns, if any.

    The Postgres saver binds to the running event loop, so it is created in `open()`
    (called from the FastAPI lifespan) rather than at import time.

    With `APP_LIMITS_BACKEND=postgres` the pool also serves the guards (ADR 0008 decision 8),
    including when the checkpointer is `memory` or `none`; then `backend` stays that of the
    checkpointer and no Postgres saver is created.
    """

    backend: str
    checkpointer: BaseCheckpointSaver[Any] | None
    pool: AsyncConnectionPool[Any] | None = None
    ping_timeout_seconds: float = 2.0
    serde: JsonPlusSerializer | None = field(default=None, repr=False)
    # Set in production, and with workspaces on: `open()` then refuses a runtime role that is not
    # this least-privilege one.
    app_role: str | None = None
    # Set in staging and production (the identity check also with workspaces on): `open()` refuses
    # a connection without TLS, and an identity key whose check value differs from the one `setup`
    # recorded (ADR 0008 decisions 15, 16).
    require_tls: bool = False
    identity_check: str | None = field(default=None, repr=False)
    # Set in staging and production with memory on: `open()` refuses a database whose `store`
    # table is missing or not usable by this role.
    check_store: bool = False
    # Knowledge Engine (ADR 0014): readiness needs the `vector` extension and `knowledge`
    # schema; in staging and production `open()` refuses a database without them.
    knowledge_enabled: bool = False
    check_knowledge: bool = False
    knowledge_profile: KnowledgeProfile | None = None
    knowledge_reindex_profile: KnowledgeProfile | None = None
    # Set with `APP_LIMITS_BACKEND=postgres`: readiness also needs the guard tables, because the
    # guards fail closed on every request when `setup` has not created them.
    check_guard_tables: bool = False
    # Per-user memory (ADR 0009): `InMemoryStore` without a database, `AsyncPostgresStore` on the
    # pool (made in `open()`) with one. None while memory is off.
    memory_enabled: bool = False
    store: BaseStore | None = field(default=None, repr=False)
    # Tamper-evident audit log (ADR 0021): audit events also go to Postgres while this is open.
    # With `check_audit_log` (staging and production) `open()` refuses a database without it.
    audit_log_enabled: bool = False
    check_audit_log: bool = False
    # Company workspaces (ADR 0023): readiness needs their tables.
    workspaces_enabled: bool = False
    _audit_log: AuditLogWriter | None = field(default=None, init=False, repr=False)
    _opened: bool = field(default=False, init=False, repr=False)
    _thread_titles: ThreadTitles | None = field(default=None, init=False, repr=False)
    _feedback: FeedbackStore | None = field(default=None, init=False, repr=False)
    _instructions: UserInstructions | None = field(default=None, init=False, repr=False)

    @property
    def feedback(self) -> FeedbackStore:
        """Answer ratings: Postgres beside a Postgres checkpointer, else process memory."""
        if self._feedback is None:
            self._feedback = (
                PostgresFeedback(self.pool)
                if self.backend == "postgres" and self.pool is not None
                else InMemoryFeedback()
            )
        return self._feedback

    @property
    def thread_titles(self) -> ThreadTitles:
        """Conversation titles: Postgres beside a Postgres checkpointer, else process memory."""
        if self._thread_titles is None:
            self._thread_titles = (
                PostgresThreadTitles(self.pool)
                if self.backend == "postgres" and self.pool is not None
                else InMemoryThreadTitles()
            )
        return self._thread_titles

    @property
    def instructions(self) -> UserInstructions:
        """Standing instructions: Postgres beside a Postgres checkpointer, else process memory."""
        if self._instructions is None:
            self._instructions = (
                PostgresUserInstructions(self.pool)
                if self.backend == "postgres" and self.pool is not None
                else InMemoryUserInstructions()
            )
        return self._instructions

    @property
    def is_open(self) -> bool:
        """Whether the pool is open and the checkpointer usable (true without a database)."""
        return self.pool is None or self._opened

    async def open(self, *, run_setup: bool = False) -> None:
        """Open the connection pool, create the saver, and optionally create the schema."""
        if self.pool is None:
            return
        await self.pool.open(wait=False)
        if (
            self.app_role is not None
            or self.require_tls
            or self.identity_check is not None
            or self.check_store
            or self.check_knowledge
            or self.check_audit_log
        ):
            await self._run_startup_checks()
        if self.backend == "postgres":
            self.checkpointer = instrument_checkpointer(
                AsyncPostgresSaver(self.pool, serde=self.serde), self.backend
            )
            if run_setup:
                await setup_schema(self)
        if self.memory_enabled:
            self.store = AsyncPostgresStore(self.pool)
        if self.audit_log_enabled:
            self._audit_log = AuditLogWriter(self.pool)
            self._audit_log.start()
        self._opened = True
        metrics.observe_pool_waiting(self._pool_waiting)
        logger.info("checkpointer_opened", backend=self.backend)

    async def _run_startup_checks(self) -> None:
        """Refuse start-up on the first failed check: log its code once, close the pool, raise."""
        assert self.pool is not None  # nosec B101
        failure: StartupCheckError | None = None
        try:
            async with self.pool.connection() as conn:
                if self.require_tls:
                    await verify_tls(conn)
                if self.app_role is not None:
                    await verify_runtime_role(conn, self.app_role)
                if self.identity_check is not None:
                    await verify_identity_key(conn, self.identity_check)
                if self.check_store:
                    await verify_store(conn)
                if self.check_knowledge:
                    await verify_knowledge(conn, least_privilege=self.app_role is not None)
                    await verify_bases_policy(
                        conn,
                        least_privilege=self.app_role is not None,
                        need_worker=self.workspaces_enabled,
                    )
                if self.check_audit_log:
                    await verify_audit_log(conn, append_only=self.app_role is not None)
        except StartupCheckError as exc:
            failure = exc
        except psycopg.Error as exc:
            failure = StartupCheckError(
                f"the database could not be checked: {type(exc).__name__}", DATABASE_CHECK_FAILED
            )
        except BaseException:
            # Cancellation or an unexpected error must not leave a half-open pool behind.
            await self.pool.close()
            raise
        if failure is not None:
            await self.pool.close()
            logger.error("database_startup_check_failed", error_code=failure.code)
            # Raised outside the handler: a driver error must not stay in `__context__`.
            raise failure

    async def close(self) -> None:
        """Close the connection pool, if any."""
        if self.pool is None:
            return
        if self._audit_log is not None:
            await self._audit_log.close()
            self._audit_log = None
        await self.pool.close()
        self._opened = False
        metrics.observe_pool_waiting(None)
        if self.backend == "postgres":
            self.checkpointer = None
        if self.memory_enabled:
            self.store = None
        logger.info("checkpointer_closed", backend=self.backend)

    def _pool_waiting(self) -> int:
        assert self.pool is not None  # nosec B101
        return self.pool.get_stats()["requests_waiting"]

    async def is_ready(self) -> bool:
        """Return whether the backing store is reachable (always true without a database)."""
        if self.pool is None:
            return True
        if not self.is_open:
            return False
        missing: list[str] = []
        knowledge: str | None = None
        tables = [
            *(migrations.GUARD_TABLES if self.check_guard_tables else ()),
            *((migrations.STORE_TABLE,) if self.memory_enabled else ()),
            *(migrations.USER_CONTENT_TABLES if self.backend == "postgres" else ()),
            *((migrations.AUDIT_LOG_TABLE,) if self.audit_log_enabled else ()),
            *(migrations.WORKSPACE_TABLES if self.workspaces_enabled else ()),
        ]
        try:
            async with asyncio.timeout(self.ping_timeout_seconds), self.pool.connection() as conn:
                if not tables:
                    await conn.execute("SELECT 1")
                else:
                    cursor = await conn.execute(_MISSING_TABLES_SQL, [tables])
                    missing = [row["name"] for row in await cursor.fetchall()]
                if self.knowledge_enabled:
                    knowledge = await knowledge_problem(conn)
        except (TimeoutError, psycopg.Error) as exc:
            logger.warning(
                "checkpointer_unreachable", backend=self.backend, error_type=type(exc).__name__
            )
            return False
        if missing:
            logger.warning("guard_tables_missing", backend=self.backend, tables=missing)
            return False
        if knowledge is not None:
            logger.warning("knowledge_check_failed", error_code=knowledge)
            return False
        return True


def knowledge_profile(settings: Settings) -> KnowledgeProfile:
    """The active model as settings describe it; `setup` seeds profile 1 from it and refuses
    settings with no model for the active profile."""
    return KnowledgeProfile(
        provider=settings.knowledge_embedding_provider,
        model=settings.knowledge_embedding_model,
        dimensions=settings.knowledge_embedding_dimensions,
    )


def knowledge_reindex_profile(settings: Settings) -> KnowledgeProfile | None:
    """The re-index model (RAG-09.04), or None when no re-index model is set."""
    reindex = settings.knowledge_reindex_settings()
    return None if reindex is None else knowledge_profile(reindex)


class IdleCheck:
    """Pool hooks that check a connection on checkout only after it sat idle (DB-07)."""

    def __init__(
        self,
        idle_seconds: float = _CHECK_IDLE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._idle_seconds = idle_seconds
        self._clock = clock
        self._returned: weakref.WeakKeyDictionary[psycopg.AsyncConnection[Any], float] = (
            weakref.WeakKeyDictionary()
        )

    async def returned(self, conn: psycopg.AsyncConnection[Any]) -> None:
        self._returned[conn] = self._clock()

    async def check(self, conn: psycopg.AsyncConnection[Any]) -> None:
        returned_at = self._returned.pop(conn, None)
        if returned_at is None or self._clock() - returned_at >= self._idle_seconds:
            await AsyncConnectionPool.check_connection(conn)


def build_persistence(settings: Settings) -> Persistence:
    """Build (but do not open) the checkpointer selected by settings."""
    serde = JsonPlusSerializer(allowed_msgpack_modules=_ALLOWED_MSGPACK_MODULES)
    backend = settings.checkpointer
    saver: BaseCheckpointSaver[Any] | None = None
    if backend == "memory":
        saver = instrument_checkpointer(InMemorySaver(serde=serde), "memory")
    elif backend != "postgres":
        backend = "none"
    if backend != "postgres" and settings.limits_backend != "postgres":
        return Persistence(
            backend=backend,
            checkpointer=saver,
            memory_enabled=settings.memory_enabled,
            store=InMemoryStore() if settings.memory_enabled else None,
        )

    # Settings validation guarantees a DSN when either backend is postgres.
    assert settings.postgres_dsn is not None  # nosec B101
    dsn = settings.postgres_dsn.get_secret_value()
    # psycopg_pool logs the driver's error text, which can echo the DSN (issue #204).
    install_dsn_redaction(dsn)
    idle = IdleCheck()
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        conninfo=settings.postgres_dsn.get_secret_value(),
        # psycopg_pool defaults min_size to 4, which is invalid when max_size is below it.
        min_size=min(_POOL_MIN_SIZE, settings.postgres_pool_max_size),
        max_size=settings.postgres_pool_max_size,
        timeout=settings.postgres_pool_timeout_seconds,
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
        # Validate idle connections on checkout so the pool recovers after a database restart.
        check=idle.check,
        reset=idle.returned,
        open=False,
    )
    hardened = settings.env in {"staging", "production"}
    return Persistence(
        backend=backend,
        checkpointer=saver,
        pool=pool,
        ping_timeout_seconds=min(2.0, settings.postgres_pool_timeout_seconds),
        check_guard_tables=settings.limits_backend == "postgres",
        memory_enabled=settings.memory_enabled,
        check_store=hardened and settings.memory_enabled,
        knowledge_enabled=settings.knowledge_enabled,
        check_knowledge=(hardened or settings.workspaces_enabled) and settings.knowledge_enabled,
        knowledge_profile=knowledge_profile(settings),
        knowledge_reindex_profile=knowledge_reindex_profile(settings),
        audit_log_enabled=settings.audit_log_enabled,
        check_audit_log=hardened and settings.audit_log_enabled,
        serde=serde,
        workspaces_enabled=settings.workspaces_enabled,
        # Row-level security keeps companies apart, so with them on every environment needs it.
        app_role=(
            settings.postgres_app_role
            if settings.env == "production" or settings.workspaces_enabled
            else None
        ),
        require_tls=hardened,
        identity_check=(
            identity_check_value(settings.identity_hash_key.get_secret_value())
            if (hardened or settings.workspaces_enabled) and settings.identity_hash_key is not None
            else None
        ),
    )


async def setup_schema(persistence: Persistence) -> None:
    """Create or migrate the schema on a direct connection (development start-up only).

    Staging and production run `persistence.cli setup` as a deploy step instead (ADR 0008
    decision 7); settings refuse start-up setup there.
    """
    if isinstance(persistence.checkpointer, AsyncPostgresSaver):
        assert persistence.pool is not None  # nosec B101
        conninfo = persistence.pool.conninfo
        assert isinstance(conninfo, str)  # nosec B101
        failure: str | None = None
        try:
            await migrations.run_setup(
                conninfo,
                memory_store=persistence.memory_enabled,
                knowledge=persistence.knowledge_enabled,
                knowledge_profile=persistence.knowledge_profile,
                knowledge_reindex_profile=persistence.knowledge_reindex_profile,
            )
        except Exception as exc:
            # Driver messages can echo DSN fragments; keep only the class name. Raised
            # outside the handler so the original is not left in `__context__` either.
            failure = type(exc).__name__
        if failure is not None:
            raise RuntimeError(f"schema setup failed: {failure}")
        logger.info("checkpointer_schema_ready", backend=persistence.backend)
