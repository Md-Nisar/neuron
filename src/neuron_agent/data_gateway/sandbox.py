# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Takes this process's own rights away, for the child that talks to a customer's server
(ADR 0024 decision 7; DG-05.04).

The gateway's container runs without privileges, so it cannot start a child as another user. The
child drops what it does not need instead, and cannot take it back:

- Landlock: it opens no file, the gateway's keys and `/proc` entries included, and connects over
  TCP to one port only, the gateway's own relay. Landlock cannot name the address, so `contained.py`
  keeps a few ports for relays, on which no other service may listen.
- seccomp: no new process or program, no reading, signalling or slowing of another process, no
  change to a file's mode or owner, and no socket but plain TCP over IPv4. Landlock alone leaves
  all of these open, since the child runs as the gateway's own user.
- Resource limits: memory, CPU time, descriptors, and no core dump, which would hold the password.
  If the container still runs out of memory, the kernel ends the child before the gateway.

`confine` raises when any part is unavailable, so the child never runs without it. It needs Linux
6.7 (Landlock ABI 4) on x86-64 or arm64. Both calls bind the calling thread, and those it starts
later, so it must run while the process has one thread.
"""

from __future__ import annotations

import ctypes
import os
import platform
import struct
import sys
from typing import NamedTuple

MEMORY_BYTES = 768 * 1024 * 1024
DESCRIPTORS = 64
CPU_SECONDS = 60


class Unconfined(Exception):
    """This system cannot confine the process."""


_SET_DUMPABLE, _NO_NEW_PRIVS, _SET_SECCOMP, _FILTER_MODE = 4, 38, 22, 2
_LANDLOCK_CREATE, _LANDLOCK_ADD_RULE, _LANDLOCK_RESTRICT = 444, 445, 446  # every architecture
_LANDLOCK_ABI = 4  # the first with TCP rules
_FS_RIGHTS = {4: (1 << 15) - 1, 5: (1 << 16) - 1}  # all the ABI knows: denied, as no rule adds any
_TCP_BIND, _TCP_CONNECT = 1, 2
_RULE_NET_PORT = 2

_AF_INET, _SOCK_STREAM, _IPPROTO_TCP = 2, 1, 6
_MSG_FASTOPEN = 0x20000000  # connects without `connect`, so past Landlock's port rule
_F_SETOWN, _F_SETSIG, _F_SETOWN_EX = 8, 10, 15  # make the kernel signal another process
_FIOSETOWN, _SIOCSPGRP = 0x8901, 0x8902  # the same


class _Calls(NamedTuple):
    """One architecture's system call numbers, from the kernel's `unistd` headers."""

    audit: int
    socket: int
    sendto: int
    sendmsg: int
    fcntl: int
    ioctl: int
    refused: tuple[int, ...]


# Every call from this number on is refused: newer than those reviewed here. 452 is `fchmodat2`.
_FIRST_UNREVIEWED = 452
# In order: other sockets; new processes and programs; signals; reading another process; handles
# on one; its scheduling; file modes, owners, times and attributes, which Landlock leaves open;
# System V and POSIX message queues and memory; kernel keys; io_uring, BPF, perf and userfaultfd;
# mounts, namespaces and other processes' limits; memory that no limit counts; watching files.
_CALLS = {
    "x86_64": _Calls(
        audit=0xC000003E,
        socket=41,
        sendto=44,
        sendmsg=46,
        fcntl=72,
        ioctl=16,
        refused=(
            *(53, 49, 50, 307),
            *(56, 57, 58, 435, 59, 322),
            *(62, 200, 234, 129, 297),
            *(101, 310, 311, 312),
            *(434, 424, 438, 440, 448),
            *(203, 144, 142, 314, 141, 251, 256, 279),
            *(90, 91, 268, 92, 93, 94, 260, 132, 235, 261, 280, 188, 189, 190, 197, 198, 199),
            *(29, 30, 31, 64, 65, 220, 66, 68, 69, 70, 71, 240, 241, 242, 243, 244, 245),
            *(248, 249, 250),
            *(425, 426, 427, 321, 298, 323),
            *(165, 166, 155, 272, 308, 161, 302),
            *(319, 447, 254, 300, 301),
        ),
    ),
    "aarch64": _Calls(
        audit=0xC00000B7,
        socket=198,
        sendto=206,
        sendmsg=211,
        fcntl=25,
        ioctl=29,
        refused=(
            *(199, 200, 201, 269),
            *(220, 435, 221, 281),
            *(129, 130, 131, 138, 240),
            *(117, 270, 271, 272),
            *(434, 424, 438, 440, 448),
            *(122, 119, 118, 274, 140, 30, 238, 239),
            *(52, 53, 54, 55, 88, 5, 6, 7, 14, 15, 16),
            *(194, 196, 195, 190, 193, 192, 191, 186, 189, 188, 187, 180, 181, 182, 183, 184, 185),
            *(217, 218, 219),
            *(425, 426, 427, 280, 241, 282),
            *(40, 39, 41, 97, 268, 51, 261),
            *(279, 447, 27, 262, 263),
        ),
    ),
}

# Classic BPF, as seccomp reads it: load a word of the call's data, compare, jump, return.
_LOAD, _JUMP_EQUAL, _JUMP_AT_LEAST, _JUMP_ANY_BIT, _AND, _RETURN = 0x20, 0x15, 0x35, 0x45, 0x54, 6
_KILL, _ALLOW, _REFUSE = 0x80000000, 0x7FFF0000, 0x00050000 | 1  # EPERM
_NUMBER, _ARCHITECTURE = 0, 4


def _argument(index: int) -> int:
    """The offset of an argument's low 32 bits, which is all the kernel reads of an `int`."""
    return 16 + 8 * index


def _filter(calls: _Calls) -> list[tuple[int, int, int, int]]:
    program = [
        (_LOAD, 0, 0, _ARCHITECTURE),
        (_JUMP_EQUAL, 1, 0, calls.audit),
        (_RETURN, 0, 0, _KILL),
        (_LOAD, 0, 0, _NUMBER),
        (_JUMP_AT_LEAST, 0, 1, 0x40000000),  # x32: the same calls under other numbers
        (_RETURN, 0, 0, _KILL),
        (_JUMP_AT_LEAST, 0, 1, _FIRST_UNREVIEWED),
        (_RETURN, 0, 0, _REFUSE),
    ]
    for number in calls.refused:
        program += [(_JUMP_EQUAL, 0, 1, number), (_RETURN, 0, 0, _REFUSE)]
    for number, argument, jump, values in (
        (calls.sendto, 3, _JUMP_ANY_BIT, (_MSG_FASTOPEN,)),
        (calls.sendmsg, 2, _JUMP_ANY_BIT, (_MSG_FASTOPEN,)),
        (calls.fcntl, 1, _JUMP_EQUAL, (_F_SETOWN, _F_SETSIG, _F_SETOWN_EX)),
        (calls.ioctl, 1, _JUMP_EQUAL, (_FIOSETOWN, _SIOCSPGRP)),
    ):
        program += [
            (_JUMP_EQUAL, 0, 2 * len(values) + 2, number),
            (_LOAD, 0, 0, _argument(argument)),
        ]
        for value in values:
            program += [(jump, 0, 1, value), (_RETURN, 0, 0, _REFUSE)]
        program.append((_RETURN, 0, 0, _ALLOW))
    program += [
        (_JUMP_EQUAL, 1, 0, calls.socket),
        (_RETURN, 0, 0, _ALLOW),
        (_LOAD, 0, 0, _argument(0)),
        (_JUMP_EQUAL, 0, 6, _AF_INET),
        (_LOAD, 0, 0, _argument(1)),
        (_AND, 0, 0, 0xF),  # without SOCK_CLOEXEC and SOCK_NONBLOCK
        (_JUMP_EQUAL, 0, 3, _SOCK_STREAM),
        (_LOAD, 0, 0, _argument(2)),
        (_JUMP_EQUAL, 2, 0, 0),
        (_JUMP_EQUAL, 1, 0, _IPPROTO_TCP),
        (_RETURN, 0, 0, _REFUSE),
        (_RETURN, 0, 0, _ALLOW),
    ]
    return program


def confine(port: int) -> None:
    """Keep only what a PostgreSQL client needs: open descriptors, and TCP to `port`."""
    if sys.platform != "linux":
        raise Unconfined("not Linux")
    import resource

    machine = platform.machine()
    if machine not in _CALLS or sys.byteorder != "little":
        raise Unconfined("unsupported processor")
    if len(os.listdir("/proc/self/task")) != 1:
        raise Unconfined("more than one thread")
    with open("/proc/self/oom_score_adj", "w") as score:
        score.write("1000")
    for limit, value in (
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_AS, MEMORY_BYTES),
        (resource.RLIMIT_CPU, CPU_SECONDS),
        (resource.RLIMIT_NOFILE, DESCRIPTORS),
        (resource.RLIMIT_FSIZE, 0),
    ):
        resource.setrlimit(limit, (value, value))
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long

    def call(what: str, result: int) -> int:
        if result < 0:
            raise Unconfined(f"{what}: {os.strerror(ctypes.get_errno())}")
        return result

    # A core dump sent to a program ignores the size limit above.
    call("dumpable", libc.prctl(_SET_DUMPABLE, 0, 0, 0, 0))
    call("no_new_privs", libc.prctl(_NO_NEW_PRIVS, 1, 0, 0, 0))
    abi = libc.syscall(_LANDLOCK_CREATE, None, ctypes.c_size_t(0), 1)
    if abi < _LANDLOCK_ABI:
        raise Unconfined("Landlock is missing or too old")
    rights = struct.pack("QQ", _FS_RIGHTS[min(abi, 5)], _TCP_BIND | _TCP_CONNECT)
    ruleset = call(
        "landlock_create_ruleset",
        libc.syscall(_LANDLOCK_CREATE, rights, ctypes.c_size_t(len(rights)), 0),
    )
    rule = struct.pack("QQ", _TCP_CONNECT, port)
    call("landlock_add_rule", libc.syscall(_LANDLOCK_ADD_RULE, ruleset, _RULE_NET_PORT, rule, 0))
    call("landlock_restrict_self", libc.syscall(_LANDLOCK_RESTRICT, ruleset, 0))
    os.close(ruleset)

    program = _filter(_CALLS[machine])
    code = ctypes.create_string_buffer(b"".join(struct.pack("HBBI", *step) for step in program))
    # struct sock_fprog: a length, padding, and a pointer.
    header = struct.pack("HxxxxxxP", len(program), ctypes.addressof(code))
    call("seccomp", libc.prctl(_SET_SECCOMP, _FILTER_MODE, header, 0, 0))
