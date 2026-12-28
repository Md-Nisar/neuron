from __future__ import annotations

import time
from typing import Any

import psycopg
import psycopg_pool
import pytest
import structlog.testing
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import SecretStr

from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import PersistenceError
from neuron_agent.persistence.checkpointer import build_persistence
from neuron_agent.persistence.run_guard import PostgresRunGuard
from neuron_agent.persistence.token_budget import PostgresTokenBudget
from neuron_agent.schemas.agent import AgentRequest
from neuron_agent.services.agent_service import AgentService

pytestmark = pytest.mark.anyio

_UNREACHABLE_DSN = "postgresql://neuron:s3cret-password@127.0.0.1:1/neuron"


def _postgres_settings() -> Settings:
    return Settings(
        env="test",
        checkpointer="postgres",
        postgres_dsn=SecretStr(_UNREACHABLE_DSN),
        postgres_pool_timeout_seconds=1,
        openai_api_key=None,
    )


@pytest.mark.parametrize("max_size", [1, 2, 3, 4, 10])
def test_postgres_pool_min_size_never_exceeds_max_size(max_size: int) -> None:
    settings = _postgres_settings().model_copy(update={"postgres_pool_max_size": max_size})
    persistence = build_persistence(settings)
    assert persistence.pool is not None
    assert persistence.pool.max_size == max_size
    assert 1 <= persistence.pool.min_size <= max_size


async def test_none_backend_has_no_checkpointer() -> None:
    persistence = build_persistence(Settings(env="test", checkpointer="none", openai_api_key=None))
    assert persistence.checkpointer is None
    assert persistence.pool is None
    assert await persistence.is_ready() is True


async def test_memory_backend_uses_in_memory_saver() -> None:
    persistence = build_persistence(
        Settings(env="test", checkpointer="memory", openai_api_key=None)
    )
    assert isinstance(persistence.checkpointer, InMemorySaver)
    await persistence.open()
    assert await persistence.is_ready() is True
    await persistence.close()


def test_postgres_service_can_be_built_outside_an_event_loop() -> None:
    # Regression: AsyncPostgresSaver needs a running loop, and api/main.py builds the
    # service at import time. The saver must only be created in open().
    service = AgentService(_postgres_settings())
    persistence = service._persistence
    assert persistence.checkpointer is None
    assert persistence.pool is not None
    assert persistence.pool.closed is True
    assert persistence.is_open is False


async def test_postgres_service_rejects_requests_before_startup() -> None:
    service = AgentService(_postgres_settings())
    assert await service.is_ready() is False
    with pytest.raises(PersistenceError):
        await service.invoke(AgentRequest(message="hello"))


async def test_postgres_open_creates_saver_and_close_releases_it() -> None:
    persistence = build_persistence(_postgres_settings())
    await persistence.open()
    assert isinstance(persistence.checkpointer, AsyncPostgresSaver)
    await persistence.close()
    assert persistence.checkpointer is None
    assert persistence.pool is not None
    assert persistence.pool.closed is True


async def test_postgres_readiness_fails_without_leaking_dsn() -> None:
    persistence = build_persistence(_postgres_settings())
    await persistence.open()
    try:
        with structlog.testing.capture_logs() as logs:
            assert await persistence.is_ready() is False
    finally:
        await persistence.close()
    assert persistence.pool is not None
    assert persistence.pool.closed is True
    unreachable = next(log for log in logs if log["event"] == "checkpointer_unreachable")
    assert unreachable["backend"] == "postgres"
    assert "s3cret-password" not in repr(logs)


async def test_memory_checkpointer_persists_thread_state() -> None:
    service = AgentService(Settings(env="test", checkpointer="memory", openai_api_key=None))
    response = await service.invoke(AgentRequest(message="hello"))
    state = await service.graph.aget_state({"configurable": {"thread_id": response.thread_id}})
    assert [type(m) for m in state.values["messages"]][0] is HumanMessage
    assert state.values["answer"].answer == response.answer


async def test_service_maps_checkpointer_failure_to_persistence_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = AgentService(Settings(env="test", checkpointer="memory", openai_api_key=None))

    async def fail(*_: object, **__: object) -> None:
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(service.graph, "ainvoke", fail)
    with structlog.testing.capture_logs() as logs:
        with pytest.raises(PersistenceError):
            await service.invoke(AgentRequest(message="hello"))
    failed = next(log for log in logs if log["event"] == "checkpointer_operation_failed")
    assert failed["error_type"] == "OperationalError"


def _guards_settings(checkpointer: str = "none") -> Settings:
    return Settings(
        env="test",
        checkpointer=checkpointer,  # type: ignore[arg-type]
        limits_backend="postgres",
        postgres_dsn=SecretStr(_UNREACHABLE_DSN),
        postgres_pool_timeout_seconds=1,
        openai_api_key=None,
    )


async def test_service_is_not_ready_while_the_guard_store_is_unreachable() -> None:
    # limits_backend=postgres with no checkpointer: readiness (and so /health/ready's 503)
    # follows the guard store alone.
    persistence = build_persistence(_guards_settings())
    service = AgentService(_guards_settings(), persistence=persistence)
    await persistence.open()
    try:
        assert await service.is_ready() is False
    finally:
        await persistence.close()


async def test_limits_postgres_opens_a_pool_without_a_checkpointer() -> None:
    persistence = build_persistence(_guards_settings())
    assert persistence.pool is not None
    assert persistence.backend == "none"
    assert persistence.is_open is False
    await persistence.open()
    try:
        assert persistence.is_open is True
        assert persistence.pool.closed is False
        assert persistence.checkpointer is None  # no saver: the pool serves the guards only
        assert await persistence.is_ready() is False  # readiness reflects the database
    finally:
        await persistence.close()
    assert persistence.pool.closed is True
    assert persistence.is_open is False


def _fake_pool(missing: list[str]) -> object:
    """A pool whose database lacks the given guard tables (as `to_regclass` would report)."""
    queries: list[tuple[str, object]] = []

    class _Cursor:
        async def fetchall(self) -> list[dict[str, str]]:
            return [{"name": name} for name in missing]

    class _Conn:
        async def execute(self, query: str, params: object = None) -> _Cursor:
            queries.append((query, params))
            return _Cursor()

    class _Connection:
        async def __aenter__(self) -> _Conn:
            return _Conn()

        async def __aexit__(self, *_: object) -> None:
            return None

    class _Pool:
        def connection(self) -> _Connection:
            return _Connection()

    pool = _Pool()
    pool.queries = queries  # type: ignore[attr-defined]
    return pool


async def test_limits_postgres_readiness_is_true_when_the_guard_tables_exist() -> None:
    persistence = build_persistence(_guards_settings())
    persistence.pool = _fake_pool([])  # type: ignore[assignment]
    persistence._opened = True
    assert await persistence.is_ready() is True
    _, params = persistence.pool.queries[0]  # type: ignore[attr-defined]
    assert "neuron_rate_buckets" in params[0]  # type: ignore[index]


async def test_limits_postgres_readiness_is_false_when_setup_was_not_run() -> None:
    # Issue #207: migrations 10/11 missing means every guarded request fails closed.
    persistence = build_persistence(_guards_settings())
    persistence.pool = _fake_pool(["neuron_rate_buckets"])  # type: ignore[assignment]
    persistence._opened = True
    with structlog.testing.capture_logs() as logs:
        assert await persistence.is_ready() is False
    assert next(log for log in logs if log["event"] == "guard_tables_missing")["tables"] == [
        "neuron_rate_buckets"
    ]


async def test_guard_tables_are_not_checked_without_the_postgres_limits_backend() -> None:
    persistence = build_persistence(_postgres_settings())  # checkpointer only
    assert persistence.check_guard_tables is False
    persistence.pool = _fake_pool([])  # type: ignore[assignment]
    persistence._opened = True
    assert await persistence.is_ready() is True
    _, params = persistence.pool.queries[0]  # type: ignore[attr-defined]
    assert params[0] == [  # type: ignore[index]
        "neuron_thread_meta",
        "neuron_feedback",
        "neuron_user_instructions",
    ]


async def test_postgres_readiness_is_false_when_the_thread_meta_migration_was_not_run() -> None:
    persistence = build_persistence(_postgres_settings())
    persistence.pool = _fake_pool(["neuron_feedback"])  # type: ignore[assignment]
    persistence._opened = True
    assert await persistence.is_ready() is False


def test_memory_limits_with_memory_checkpointer_open_no_pool() -> None:
    persistence = build_persistence(Settings(env="test", checkpointer="memory"))
    assert persistence.pool is None
    assert persistence.is_open is True


def test_limits_postgres_keeps_the_memory_checkpointer() -> None:
    persistence = build_persistence(_guards_settings("memory"))
    assert isinstance(persistence.checkpointer, InMemorySaver)
    assert persistence.pool is not None
    assert persistence.is_open is False


def test_postgres_service_builds_with_the_shared_guards() -> None:
    service = AgentService(_guards_settings())
    assert isinstance(service._token_budget, PostgresTokenBudget)
    assert isinstance(service._run_guard, PostgresRunGuard)


async def test_startup_setup_failure_never_leaks_the_dsn() -> None:
    dsn = "postgresql://neuron:fake-pw-9f3@[bad/db"
    persistence = build_persistence(
        Settings(env="test", checkpointer="postgres", postgres_dsn=SecretStr(dsn))
    )
    with pytest.raises(RuntimeError) as caught:
        await persistence.open(run_setup=True)
    exc: BaseException | None = caught.value
    while exc is not None:  # the whole chain, not just the top
        assert "fake-pw-9f3" not in str(exc)
        assert "bad/db" not in str(exc)
        exc = exc.__cause__ or exc.__context__
    assert str(caught.value).startswith("schema setup failed: ")
    assert persistence.pool is not None
    await persistence.pool.close()


async def test_open_closes_the_pool_when_the_role_check_is_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cancellation during the production role check must not leave the pool open."""
    import asyncio

    from neuron_agent.persistence import checkpointer as module

    class _Conn:
        async def __aenter__(self) -> _Conn:
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

    class _Pool:
        closed = False

        async def open(self, *, wait: bool) -> None:
            return None

        def connection(self) -> _Conn:
            return _Conn()

        async def close(self) -> None:
            self.closed = True

    async def cancelled(conn: object, role: str) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(module, "verify_runtime_role", cancelled)
    pool = _Pool()
    persistence = module.Persistence(  # type: ignore[call-overload,arg-type]
        backend="postgres", checkpointer=None, pool=pool, app_role="neuron_app"
    )
    with pytest.raises(asyncio.CancelledError):
        await persistence.open()
    assert pool.closed


# --- connection pool exhaustion and timeout tests (#377) -------------------------


class _FakeCursor:
    async def __aenter__(self) -> _FakeCursor:
        return self

    async def __aexit__(self, *args: object) -> None:
        pass

    async def execute(self, query: str, params: object = None, **kwargs: object) -> None:
        pass

    async def fetchone(self) -> dict[str, Any] | None:
        return None

    async def fetchall(self) -> list[dict[str, Any]]:
        return []


class _FakePgConn:
    transaction_status = psycopg.pq.TransactionStatus.IDLE


class _FakeAsyncConn:
    def __init__(self) -> None:
        self.closed = False
        self.autocommit = True
        self.pgconn = _FakePgConn()

    @classmethod
    async def connect(cls, conninfo: str, **kwargs: object) -> _FakeAsyncConn:
        return cls()

    async def close(self) -> None:
        self.closed = True

    async def __aenter__(self) -> _FakeAsyncConn:
        return self

    async def __aexit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        pass

    def cursor(self, *args: object, **kwargs: object) -> _FakeCursor:
        return _FakeCursor()

    async def execute(self, query: str, params: object = None, **kwargs: object) -> _FakeCursor:
        cur = self.cursor()
        await cur.execute(query, params, **kwargs)
        return cur


async def test_postgres_pool_exhaustion_raises_persistence_error_within_timeout() -> None:
    settings = _postgres_settings().model_copy(
        update={
            "postgres_pool_max_size": 2,
            "postgres_pool_timeout_seconds": 0.1,
        }
    )
    persistence = build_persistence(settings)
    assert persistence.pool is not None
    persistence.pool.connection_class = _FakeAsyncConn  # type: ignore[assignment]
    await persistence.open()
    try:
        assert persistence.checkpointer is not None
        service = AgentService(settings, persistence=persistence)

        # 1. Exhaust all connections in the pool
        c1 = await persistence.pool.getconn()
        c2 = await persistence.pool.getconn()
        assert persistence.pool.get_stats()["requests_waiting"] == 0

        # 2. Checkpointer operation must timeout within postgres_pool_timeout_seconds
        # and raise PersistenceError
        started = time.monotonic()
        with pytest.raises(PersistenceError) as failure:
            with service._persistence_errors():
                await persistence.checkpointer.aget_tuple(
                    {"configurable": {"thread_id": "thread-1"}}
                )
        elapsed = time.monotonic() - started

        assert isinstance(failure.value.__cause__, psycopg_pool.PoolTimeout)
        assert 0.08 <= elapsed < 1.0

        # Also verify that a service operation fails with PersistenceError caused by PoolTimeout
        started_svc = time.monotonic()
        with pytest.raises(PersistenceError) as svc_failure:
            await service.get_history("thread-1", "alice", limit=10, offset=0)
        elapsed_svc = time.monotonic() - started_svc

        assert isinstance(svc_failure.value.__cause__, psycopg_pool.PoolTimeout)
        assert 0.08 <= elapsed_svc < 1.0

        # 3. Returning a connection allows subsequent operations to succeed immediately
        await persistence.pool.putconn(c1)
        with service._persistence_errors():
            result = await persistence.checkpointer.aget_tuple(
                {"configurable": {"thread_id": "thread-1"}}
            )
            assert result is None
    finally:
        await persistence.pool.putconn(c2)
        await persistence.close()


async def test_postgres_readiness_reflects_pool_exhaustion_and_recovery() -> None:
    settings = _postgres_settings().model_copy(
        update={
            "postgres_pool_max_size": 1,
            "postgres_pool_timeout_seconds": 0.1,
        }
    )
    persistence = build_persistence(settings)
    assert persistence.pool is not None
    persistence.pool.connection_class = _FakeAsyncConn  # type: ignore[assignment]
    persistence.ping_timeout_seconds = 1.0  # Allow pool.timeout (0.1s) to trigger PoolTimeout
    await persistence.open()
    try:
        # Healthy when pool has available connection
        assert await persistence.is_ready() is True

        # Starve the pool
        conn = await persistence.pool.getconn()
        with structlog.testing.capture_logs() as logs:
            assert await persistence.is_ready() is False
        unreachable = next(log for log in logs if log["event"] == "checkpointer_unreachable")
        assert unreachable["error_type"] == "PoolTimeout"

        # Recover upon returning the connection
        await persistence.pool.putconn(conn)
        assert await persistence.is_ready() is True
    finally:
        await persistence.close()


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class _Conn:
    """Stands in for a pooled connection; only identity and weak references matter."""


async def test_idle_check_skips_the_ping_for_a_connection_just_returned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neuron_agent.persistence.checkpointer import IdleCheck

    pings: list[object] = []

    async def ping(conn: object) -> None:
        pings.append(conn)

    monkeypatch.setattr(psycopg_pool.AsyncConnectionPool, "check_connection", ping)
    clock = _Clock()
    idle = IdleCheck(idle_seconds=1.0, clock=clock)
    fresh, busy, rested = _Conn(), _Conn(), _Conn()

    await idle.check(fresh)  # type: ignore[arg-type]  # never returned: checked
    await idle.returned(busy)  # type: ignore[arg-type]
    clock.now += 0.2
    await idle.check(busy)  # type: ignore[arg-type]  # back for 0.2 s: not checked
    await idle.returned(rested)  # type: ignore[arg-type]
    clock.now += 1.0
    await idle.check(rested)  # type: ignore[arg-type]  # idle for 1 s: checked
    await idle.check(busy)  # type: ignore[arg-type]  # checked out again without a return

    assert pings == [fresh, rested, busy]


def test_postgres_pool_checks_connections_only_after_they_sat_idle() -> None:
    from neuron_agent.persistence.checkpointer import IdleCheck

    pool = build_persistence(_postgres_settings()).pool
    assert pool is not None
    assert isinstance(getattr(pool._check, "__self__", None), IdleCheck)
    assert pool._reset == pool._check.__self__.returned  # type: ignore[union-attr]
