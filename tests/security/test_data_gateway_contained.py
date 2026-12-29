"""A customer's server is hostile (ADR 0024 decision 7; DG-05.04): what it can do to the gateway,
and what code running in the child could do if the server took it over."""

from __future__ import annotations

import contextlib
import json
import os
import platform
import re
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from pydantic import SecretStr

from neuron_agent.data_gateway import contained, sandbox
from neuron_agent.data_gateway.contained import ContainedExecutor
from neuron_agent.data_gateway.executor import ExecutionBusy, ExecutionFailed, ExecutionTimeout
from neuron_agent.data_gateway.sources import SourceConfig
from neuron_agent.data_gateway.validator import ValidatedSql, validate

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the child is confined by Linux")

type Behaviour = Callable[[socket.socket], None]


def _message(kind: bytes, body: bytes = b"") -> bytes:
    return kind + struct.pack("!I", len(body) + 4) + body


def _greet(conn: socket.socket) -> None:
    """Accept any login, as a PostgreSQL 16 server that is ready for a query."""
    conn.recv(struct.unpack("!I", conn.recv(4))[0] - 4)
    settings = {"server_version": "16.0", "client_encoding": "UTF8"}
    conn.sendall(
        _message(b"R", struct.pack("!I", 0))
        + b"".join(_message(b"S", f"{k}\0{v}\0".encode()) for k, v in settings.items())
        + _message(b"K", struct.pack("!II", 1, 1))
        + _message(b"Z", b"I")
    )


def _silent(conn: socket.socket) -> None:
    _greet(conn)
    while conn.recv(65536):
        pass


def _never_greets(conn: socket.socket) -> None:
    while conn.recv(65536):
        pass


def _drips(conn: socket.socket) -> None:
    _greet(conn)
    conn.recv(65536)
    for byte in _message(b"N", b"x" * 100_000):
        conn.sendall(bytes([byte]))
        time.sleep(0.05)


def _floods(conn: socket.socket) -> None:
    _greet(conn)
    conn.recv(65536)
    conn.sendall(
        _message(b"T", struct.pack("!H", 1) + b"a\0" + struct.pack("!IHIhih", 0, 0, 25, -1, -1, 0))
    )
    row = _message(b"D", struct.pack("!HI", 1, 1 << 20) + b"x" * (1 << 20))
    while True:
        conn.sendall(row)


@contextlib.contextmanager
def _server(behaviour: Behaviour) -> Iterator[int]:
    with socket.create_server(("127.0.0.1", 0)) as listener:

        def one(conn: socket.socket) -> None:
            with conn, contextlib.suppress(OSError, struct.error):  # the child was killed
                behaviour(conn)

        def serve() -> None:
            with contextlib.suppress(OSError):
                while True:
                    threading.Thread(target=one, args=(listener.accept()[0],), daemon=True).start()

        threading.Thread(target=serve, daemon=True).start()
        yield listener.getsockname()[1]
        listener.shutdown(socket.SHUT_RDWR)


def _source(**database: object) -> SourceConfig:
    return SourceConfig.model_validate(
        {
            "source_id": "shop",
            "title": "Shop",
            "description": "",
            "roles": {"all": "reader"},
            "logins": {"reader": "reader"},
            "statement_timeout_ms": 1000,
            "database": {
                "host": "db.customer.test",
                "dbname": "shop",
                "sslmode": "disable",
                **database,
            },
            "tables": {"public.orders": {"id": {"type": "integer"}}},
        }
    )


def _statement(source: SourceConfig) -> ValidatedSql:
    verdict = validate(
        "SELECT id FROM public.orders", source.catalog(), max_rows=10, source_id="shop"
    )
    assert verdict.statement is not None
    return verdict.statement


@contextlib.contextmanager
def _executor(port: int, passwords: str = "p") -> Iterator[ContainedExecutor]:
    executor = ContainedExecutor(
        _source(),
        {"reader": SecretStr(passwords)},
        lambda: socket.create_connection(("127.0.0.1", port), 5),
    )
    try:
        yield executor
    finally:
        executor.close()


def _children() -> list[str]:
    listed = Path(f"/proc/self/task/{os.getpid()}/children")
    everyone = {t.name for t in Path("/proc/self/task").iterdir()}
    found = []
    for task in everyone:
        with contextlib.suppress(OSError):
            found += (listed.parents[1] / task / "children").read_text().split()
    return found


@pytest.fixture(autouse=True)
def _short_overhead(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contained, "_OVERHEAD_SECONDS", 3.0)


@pytest.mark.parametrize(
    ("behaviour", "operation"),
    [
        (_silent, "run"),
        (_never_greets, "run"),
        (_drips, "run"),
        (_silent, "check"),
        (_silent, "draft_tables"),
    ],
)
def test_a_server_that_does_not_answer_ends_at_the_deadline(
    behaviour: Behaviour, operation: str
) -> None:
    source = _source()
    calls: dict[str, Callable[[ContainedExecutor], object]] = {
        "run": lambda e: e.run(_statement(source), role="reader", max_rows=10),
        "check": lambda e: e.check(),
        "draft_tables": lambda e: e.draft_tables("public"),
    }
    before = len(_children())
    with _server(behaviour) as port, _executor(port) as executor:
        started = time.monotonic()
        with pytest.raises(ExecutionTimeout):
            calls[operation](executor)
        assert time.monotonic() - started < 6
        assert len(_children()) == before


def test_a_server_that_sends_endless_data_is_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str] = []
    monkeypatch.setattr(contained.log, "warning", lambda *_, **more: said.append(more["error"]))
    peak = Path("/proc/self/clear_refs")
    with contextlib.suppress(OSError):
        peak.write_text("5")  # resets the peak below
    before = _peak_kb()
    with _server(_floods) as port, _executor(port) as executor:
        with pytest.raises(ExecutionFailed):
            executor.run(_statement(_source()), role="reader", max_rows=10)
    assert said == ["too_much_data"]
    assert _peak_kb() - before < 64 * 1024


def _peak_kb() -> int:
    status = Path("/proc/self/status").read_text()
    return int(status.split("VmHWM:")[1].split()[0])


def _certificate(folder: Path, name: str, days: int = 1) -> tuple[Path, Path]:
    """A self-signed certificate for `name`, which is its own CA, and its key."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    signed = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=9))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    certificate, private = folder / f"{name}.pem", folder / f"{name}.key"
    certificate.write_bytes(signed.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return certificate, private


@pytest.mark.parametrize(
    ("served", "trusted", "days", "accepted"),
    [
        ("db.customer.test", "db.customer.test", 1, True),
        ("db.customer.test", None, 1, True),  # by a public CA: none was pasted
        ("other.customer.test", "other.customer.test", 1, False),  # trusted, for another name
        ("db.customer.test", "other.customer.test", 1, False),  # the right name, not trusted
        ("db.customer.test", "db.customer.test", -1, False),  # expired
    ],
)
def test_the_confined_child_still_checks_the_servers_certificate(
    served: str,
    trusted: str | None,
    days: int,
    accepted: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made = {name: _certificate(tmp_path, name, days) for name in {served, trusted or served}}
    monkeypatch.setattr(contained.certifi, "contents", made[served][0].read_text)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*made[served])
    greeted = threading.Event()

    def behave(conn: socket.socket) -> None:
        conn.recv(8)  # SSLRequest
        conn.sendall(b"S")
        with context.wrap_socket(conn, server_side=True) as secure:
            if secure.recv(1):
                greeted.set()

    source = _source(sslmode="verify-full")
    with _server(behave) as port:
        executor = ContainedExecutor(
            source,
            {"reader": SecretStr("p")},
            lambda: socket.create_connection(("127.0.0.1", port), 5),
            None if trusted is None else made[trusted][0].read_text(),
        )
        with pytest.raises(ExecutionFailed):
            executor.run(_statement(source), role="reader", max_rows=10)
        executor.close()
    assert greeted.is_set() == accepted


def test_nothing_but_the_forms_values_reaches_the_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".pgpass").write_text("*:*:*:*:planted")
    (tmp_path / ".pgpass").chmod(0o600)
    (tmp_path / ".postgresql").mkdir()
    (tmp_path / ".postgresql" / "postgresql.crt").write_text("planted")
    for name, value in {
        "HOME": str(tmp_path),
        "PGHOSTADDR": "203.0.113.1",
        "PGSERVICE": "planted",
        "PGOPTIONS": "-c role=planted",
        "PGPASSWORD": "planted",
        "PGSSLCERT": str(tmp_path / ".postgresql" / "postgresql.crt"),
    }.items():
        monkeypatch.setenv(name, value)
    seen: list[bytes] = []

    def behave(conn: socket.socket) -> None:
        seen.append(conn.recv(4096))
        conn.sendall(_message(b"R", struct.pack("!I", 3)))  # asks for the password as text
        seen.append(conn.recv(4096))

    with _server(behave) as port, _executor(port, "typed") as executor:
        with pytest.raises(ExecutionFailed):
            executor.run(_statement(_source()), role="reader", max_rows=10)
    assert seen[1] == _message(b"p", b"typed\0")
    assert b"reader" in seen[0] and b"planted" not in seen[0]


@pytest.mark.parametrize("password", ["", "\0", "\0after"])
def test_an_empty_password_is_refused(password: str) -> None:
    with pytest.raises(ValueError, match="empty"), _executor(9, password):
        pass


@pytest.mark.parametrize("sslmode", ["disable", "require", "verify-ca"])
def test_a_workspaces_database_always_needs_verified_tls(sslmode: str) -> None:
    source = _source(sslmode=sslmode).model_copy(update={"shared_login": True})
    with pytest.raises(ValueError, match="verify-full"):
        ContainedExecutor(source, {"reader": SecretStr("p")}, socket.socket)


def test_other_sources_answer_while_a_server_hangs() -> None:
    with (
        _server(_never_greets) as hanging,
        _server(lambda conn: conn.close()) as closing,
        _executor(hanging) as stuck,
        _executor(closing) as other,
    ):
        waiting = threading.Thread(target=lambda: _swallow(stuck))
        waiting.start()
        time.sleep(0.2)
        with pytest.raises(ExecutionFailed) as failed:  # its own server's answer, not a timeout
            other.run(_statement(_source()), role="reader", max_rows=10)
        assert not isinstance(failed.value, ExecutionTimeout)
        assert waiting.is_alive()
        waiting.join()


def _swallow(executor: ContainedExecutor) -> None:
    with contextlib.suppress(ExecutionFailed):
        executor.run(_statement(_source()), role="reader", max_rows=10)


def test_an_idle_child_gives_way_to_another_source_and_a_busy_one_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(contained, "MAX_CHILDREN", 1)
    monkeypatch.setattr(contained, "_WAIT_FOR_CHILD", 0.5)
    with (
        _server(lambda conn: conn.close()) as closing,
        _server(_never_greets) as hanging,
        _executor(closing) as first,
        _executor(hanging) as second,
        _executor(closing) as third,
    ):
        _swallow(first)
        idle = _children()
        waiting = threading.Thread(target=lambda: _swallow(second))
        waiting.start()
        time.sleep(1.5)
        assert waiting.is_alive()
        assert not set(idle) & set(_children())
        with pytest.raises(ExecutionBusy):
            third.run(_statement(_source()), role="reader", max_rows=10)
        waiting.join()


@contextlib.contextmanager
def _workspace(source_id: str, port: int, owner: str) -> Iterator[ContainedExecutor]:
    executor = ContainedExecutor(
        _source().model_copy(update={"source_id": source_id}),
        {"reader": SecretStr("p")},
        lambda: socket.create_connection(("127.0.0.1", port), 5),
        owner=owner,
    )
    try:
        yield executor
    finally:
        executor.close()


def _types(executor: ContainedExecutor) -> None:
    with contextlib.suppress(ExecutionFailed):
        executor.column_types()


def _late(executor: ContainedExecutor) -> None:
    with pytest.raises(ExecutionTimeout):
        executor.column_types()


@pytest.fixture
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contained, "_resting", contained._Resting())
    monkeypatch.setattr(contained, "_LATE_SECONDS", 1.0)
    monkeypatch.setattr(contained, "_OVERHEAD_SECONDS", 1.0)


@pytest.mark.usefixtures("_fresh")
def test_four_hostile_sources_do_not_keep_the_others_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """Measured before this (DG-05.04): they held every child, and the others were "busy"."""
    monkeypatch.setattr(contained, "_WAIT_FOR_CHILD", 0.5)
    with (
        _server(_never_greets) as hanging,
        _server(lambda conn: conn.close()) as closing,
        contextlib.ExitStack() as opened,
    ):
        hostile = [
            opened.enter_context(_workspace(f"bad{n}", hanging, f"bad{n}")) for n in range(4)
        ]
        threads = [threading.Thread(target=_types, args=(e,)) for e in hostile for _ in range(3)]
        for thread in threads:
            thread.start()
        time.sleep(0.8)
        good = opened.enter_context(_workspace("good", closing, "good"))
        with pytest.raises(ExecutionFailed) as failed:  # its own server's answer
            good.column_types()
        assert not isinstance(failed.value, ExecutionBusy | ExecutionTimeout)
        assert contained._pool._running.total() <= contained.MAX_CHILDREN
        for thread in threads:
            thread.join()
        for executor in hostile:  # and now each is left alone, without starting a child
            started = time.monotonic()
            with pytest.raises(ExecutionBusy):
                executor.column_types()
            assert time.monotonic() - started < 0.1


@pytest.mark.usefixtures("_fresh")
def test_a_late_server_is_left_alone_longer_each_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Also when it answers in time in between, as one that hangs only statements would."""
    monkeypatch.setattr(contained, "_FIRST_REST", 0.5)
    with (
        _server(_never_greets) as hanging,
        _server(lambda conn: conn.close()) as closing,
        _workspace("shop", hanging, "a") as late,
        _workspace("again", closing, "a") as quick,  # the same server, added again
        _workspace("other", closing, "b") as other,  # another company's
    ):
        _late(late)
        for executor in (late, quick):
            with pytest.raises(ExecutionBusy):
                executor.column_types()
        with pytest.raises(ExecutionFailed) as failed:
            other.column_types()
        assert not isinstance(failed.value, ExecutionBusy)
        time.sleep(0.6)
        _types(quick)
        _late(late)
        time.sleep(0.6)
        with pytest.raises(ExecutionBusy):  # twice as long
            late.column_types()


def test_two_late_calls_at_once_count_once_and_an_hour_forgives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resting = contained._Resting()
    resting.late("s")
    resting.late("s")
    assert resting._servers["s"][0] == 1
    now = time.monotonic()
    monkeypatch.setattr(contained.time, "monotonic", lambda: now + 3700)
    resting.late("s")
    assert resting._servers["s"][0] == 1


def test_one_owners_sources_share_its_places(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contained, "_WAIT_FOR_CHILD", 0.0)
    pool = contained._Pool()
    for owner in ("a", "a"):
        pool.reserve(owner)
    with pytest.raises(ExecutionBusy):
        pool.reserve("a")
    pool.reserve("b")
    pool.reserve("c")  # half are taken: from here each owner gets one
    with pytest.raises(ExecutionBusy):
        pool.reserve("b")
    for owner in ("d", "e", "f", "g"):
        pool.reserve(owner)
    with pytest.raises(ExecutionBusy):
        pool.reserve("h")
    pool.release("a")
    pool.reserve("h")


def test_an_idle_child_ends_by_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contained, "IDLE_SECONDS", 0.3)
    before = len(_children())
    with _server(lambda conn: conn.close()) as port, _executor(port) as executor:
        _swallow(executor)
        assert len(_children()) == before + 1
        time.sleep(1)
        assert len(_children()) == before


def test_nothing_is_left_after_a_hundred_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stand-in that fails at once: starting the real child a hundred times takes a minute."""
    monkeypatch.setattr(contained, "_COMMAND", ["/bin/sh", "-c", "exec sleep 60"])
    monkeypatch.setattr(contained, "_OVERHEAD_SECONDS", -0.98)
    children, threads = len(_children()), threading.active_count()
    descriptors = len(os.listdir("/proc/self/fd"))
    with _executor(9) as executor:
        for _ in range(100):
            with pytest.raises(ExecutionTimeout):
                executor.run(_statement(_source()), role="reader", max_rows=10)
    time.sleep(0.5)
    assert len(_children()) == children
    assert threading.active_count() <= threads
    assert len(os.listdir("/proc/self/fd")) <= descriptors + 1
    assert contained._pool._running.total() == 0


def _of(rows: object) -> bytes:
    return json.dumps({"ok": {"columns": ["a"], "rows": rows, "truncated": False}}).encode() + b"\n"


_REPLIES = {
    "not JSON": b"hello\n",
    "a pickle": b"\x80\x04\x95\x05\x00.\n",
    "no newline": b'{"ok": {}}',
    "not an object": b"[1]\n",
    "no result": b"{}\n",
    "nested deep": b"[" * 100_000 + b"\n",
    "too long": b'"' + b"x" * (contained.MAX_REPLY + 1) + b'"\n',
    "more rows than asked": _of([["b"]] * 11),
    "a row of another width": _of([[]]),
    "an unknown type": _of([[["eval", "1"]]]),
    "a type that is a list": _of([[[[], "1"]]]),
    "more text than asked": _of([["x" * (contained.MAX_BYTES + 1)]]),
    "an error that is a list": b'{"error": []}\n',
    "a bad number": _of([[["Decimal", "x"]]]),
}


@pytest.mark.parametrize("reply", _REPLIES.values(), ids=_REPLIES.keys())
def test_a_malformed_reply_is_an_error_and_ends_the_child(
    reply: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "reply").write_bytes(reply)
    script = f"read a; echo '{{\"ok\": {{}}}}'; read b; cat {tmp_path / 'reply'}"
    monkeypatch.setattr(contained, "_COMMAND", ["/bin/sh", "-c", script])
    before = len(_children())
    with _executor(9) as executor:
        with pytest.raises(ExecutionFailed):
            executor.run(_statement(_source()), role="reader", max_rows=10)
        assert len(_children()) == before


def test_nothing_runs_when_the_child_cannot_be_confined(monkeypatch: pytest.MonkeyPatch) -> None:
    reached = threading.Event()
    code = (
        "from neuron_agent.data_gateway import sandbox, child\n"
        "def refuse(port): raise sandbox.Unconfined('no Landlock')\n"
        "sandbox.confine = refuse\n"
        "child.main()\n"
    )
    monkeypatch.setattr(contained, "_COMMAND", [sys.executable, "-I", "-c", code])
    with _server(lambda conn: reached.set()) as port, _executor(port) as executor:
        with pytest.raises(ExecutionFailed):
            executor.run(_statement(_source()), role="reader", max_rows=10)
    assert not reached.is_set()


# --- Code running in the child -----------------------------------------------------------


def _attack(attempt: str, port: int = 1, **environment: str) -> Any:
    """What `attempt`, an expression, gives once confined: its value, or its error's name."""
    code = f"""
import ctypes, fcntl, json, os, socket, sys, tempfile
from neuron_agent.data_gateway import sandbox
libc = ctypes.CDLL(None, use_errno=True)
def call(*a):
    result = libc.syscall(*a)
    return result if result >= 0 else os.strerror(ctypes.get_errno())
def connect(port, *kind):
    with socket.socket(*kind) as s:
        s.settimeout(3); s.connect(("127.0.0.1", port)); return "connected"
parent, port, mine = os.getppid(), {port}, tempfile.NamedTemporaryFile()
if "--free" not in sys.argv: sandbox.confine(port)
try: result = {attempt}
except BaseException as exc: result = type(exc).__name__
print(json.dumps(result if isinstance(result, (str, int, type(None))) else "done"))
"""
    found = {}
    for free in ([], ["--free"]):
        done = subprocess.run(  # noqa: S603 - this test's own code
            [sys.executable, "-I", "-c", code, *free],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        found[bool(free)] = json.loads(done.stdout) if done.stdout else f"exit {done.returncode}"
    return found[False], found[True]


@pytest.mark.parametrize(
    "path",
    ["/etc/passwd", "/proc/{parent}/environ", "/proc/{parent}/mem", "/proc/self/environ", "{key}"],
)
def test_it_reads_no_file(path: str, tmp_path: Path) -> None:
    key = tmp_path / "key"
    key.write_text("secret")
    attempt = f"open(f{path.replace('{key}', str(key))!r}, 'rb').read(0) and None"
    confined, free = _attack(attempt)
    assert confined == "PermissionError"
    # Ubuntu refuses another process's memory without the sandbox too (Yama's `ptrace_scope`).
    assert free == "done" or path.endswith("/mem")


def test_it_writes_and_lists_nothing(tmp_path: Path) -> None:
    assert _attack(f"open({str(tmp_path / 'new')!r}, 'w').close()")[0] == "PermissionError"
    assert _attack("os.listdir('/')")[0] == "PermissionError"


def test_it_connects_to_its_relay_and_nothing_else() -> None:
    with _server(_never_greets) as relay, _server(_never_greets) as other:
        assert _attack(f"connect({relay})", relay) == ("connected", "connected")
        assert _attack(f"connect({other})", relay) == ("PermissionError", "connected")


@pytest.mark.parametrize(
    "attempt",
    [
        "socket.socket(socket.AF_INET, socket.SOCK_DGRAM)",
        "socket.socket(socket.AF_INET6, socket.SOCK_STREAM)",
        "socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)",
        "socket.socket(socket.AF_NETLINK, socket.SOCK_RAW)",
        "socket.socket(socket.AF_INET, socket.SOCK_STREAM, 262)",  # MPTCP, which Landlock lets by
        "socket.socket().sendto(b'x', 0x20000000, ('127.0.0.1', 1))",  # TCP fast open
        "socket.socket().sendmsg([b'x'], [], 0x20000000, ('127.0.0.1', 1))",
        "socket.socket().bind(('127.0.0.1', 0))",
        "os.fork() or os._exit(0)",
        "os.execv('/bin/true', ['true'])",
        "os.kill(parent, 0)",
        "os.pidfd_open(parent)",
        # Its user is the gateway's, so without the filter each of these would work.
        "fcntl.fcntl(socket.socket(), 8, parent)",  # F_SETOWN
        "fcntl.fcntl(socket.socket(), 10, 9)",  # F_SETSIG
        "fcntl.ioctl(socket.socket(), 0x8901, b'\\1\\0\\0\\0')",  # FIOSETOWN
        "os.sched_setaffinity(parent, os.sched_getaffinity(0))",
        "os.setpriority(os.PRIO_PROCESS, parent, 0)",
        "os.memfd_create('more')",  # memory that no limit of the process counts
        "os.chmod(mine.name, 0o600)",
        "os.utime(mine.name)",
    ],
)
def test_other_ways_out_are_refused(attempt: str) -> None:
    confined, free = _attack(attempt)
    assert confined == "PermissionError"
    assert free != "PermissionError"


@pytest.mark.skipif(platform.machine() != "x86_64", reason="system call numbers")
@pytest.mark.parametrize(
    "number", [101, 310, 311, 425, 321, 272, 29, 250, 452, 470], ids=lambda n: f"syscall-{n}"
)
def test_system_calls_that_reach_other_processes_are_refused(number: int) -> None:
    assert _attack(f"call({number}, 0, 0, 0, 0, 0, 0)")[0] == "Operation not permitted"


@pytest.mark.skipif(platform.machine() != "x86_64", reason="x32 exists on x86-64 only")
def test_the_other_numbering_of_system_calls_ends_the_process() -> None:
    assert _attack("call(0x40000000 | 41, 2, 2, 0)")[0] == "exit -31"  # SIGSYS


def test_its_memory_is_capped() -> None:
    assert _attack("len(bytearray(2 << 30))")[0] == "MemoryError"


def test_it_goes_first_when_memory_runs_out_and_leaves_no_dump() -> None:
    read = "open('/proc/self/oom_score_adj')"
    held = f"(lambda f: (sandbox.confine({{port}}), int(f.read()))[1])({read})"
    # Opened before the limits: the second `confine` of `_attack` is the unconfined run's.
    assert _attack(held.replace("{port}", "1"))[1] == 1000
    assert _attack("libc.prctl(3)")[0] == 0  # PR_GET_DUMPABLE


def test_it_cannot_undo_any_of_it() -> None:
    assert _attack("sandbox.confine(2) or open('/etc/passwd')")[0] != "done"


def test_the_child_gets_no_environment_and_no_other_descriptor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The real start command, with a program that reports what it was given."""
    monkeypatch.setenv("APP_DATA_GATEWAY_SERVICE_TOKEN", "service-token")
    out = tmp_path / "seen"
    code = (
        "import json, os, sys; first = json.loads(sys.stdin.readline());"
        " fds = [os.readlink(f'/proc/self/fd/{n}') for n in os.listdir('/proc/self/fd')"
        " if os.path.exists(f'/proc/self/fd/{n}')];"
        f" open({str(out)!r}, 'w').write(json.dumps([dict(os.environ), fds, first]))"
    )
    monkeypatch.setattr(contained, "_COMMAND", [sys.executable, "-I", "-c", code])
    held = tmp_path / "key"
    held.write_text("x")
    with held.open() as file, _executor(9, "one-password") as executor:
        os.set_inheritable(file.fileno(), True)
        with pytest.raises(ExecutionFailed):
            executor.run(_statement(_source()), role="reader", max_rows=10)
    environment, descriptors, first = json.loads(out.read_text())
    assert "service-token" not in json.dumps(environment)
    assert not [k for k in environment if k.startswith("APP_")]
    assert not [d for d in descriptors if not d.startswith(("pipe:", "/dev/null", "/proc"))]
    assert first["passwords"] == {"reader": "one-password"}


def test_only_validated_sql_of_this_source_is_sent() -> None:
    other = validate(
        "SELECT id FROM public.orders", _source().catalog(), max_rows=10, source_id="other"
    )
    with _executor(9) as executor:
        assert other.statement is not None
        with pytest.raises(TypeError):
            executor.run(other.statement, role="reader", max_rows=10)
        with pytest.raises(TypeError):
            executor.run("SELECT 1", role="reader", max_rows=10)  # type: ignore[arg-type]


def test_only_the_child_may_take_sql_as_already_validated() -> None:
    package = Path(sandbox.__file__).parents[1]
    users = {p.name for p in package.rglob("*.py") if re.search(r"\breceived\(", p.read_text())}
    assert users == {"child.py", "validator.py"}


def test_relays_listen_only_on_their_own_ports() -> None:
    """Landlock limits the child to a port, on any address: it must be one nobody else uses."""
    relays = [contained._Relay(socket.socket, 1) for _ in range(contained.MAX_CHILDREN)]
    try:
        assert len({relay.port for relay in relays}) == contained.MAX_CHILDREN
        assert all(relay.port in contained.RELAY_PORTS for relay in relays)
    finally:
        for relay in relays:
            relay.close()


def test_readiness_has_nothing_to_call() -> None:
    """Readiness asks `Executor.reachable`, which connects. A contained source has no such call."""
    assert not hasattr(ContainedExecutor, "reachable")
