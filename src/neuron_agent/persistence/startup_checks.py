# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Database start-up checks for staging and production (ADR 0008 decisions 15 and 16).

Every failure is a `StartupCheckError` with a stable `code` and fixed text: never a DSN, host,
password, role name from a driver message, or key. The process refuses to start on any of them
(the same behaviour as a too-privileged role), and logs the code once.
"""

from __future__ import annotations

from typing import Any

import psycopg

# Stable codes, documented in OPERATIONS.md (Thread Persistence). Never rename one.
ROLE_NOT_APP_USER = "role_not_app_user"
ROLE_TOO_PRIVILEGED = "role_too_privileged"
TLS_REQUIRED = "tls_required"
IDENTITY_KEY_MISMATCH = "identity_key_mismatch"
IDENTITY_KEY_UNRECORDED = "identity_key_unrecorded"
IDENTITY_CHECK_UNSAFE = "identity_check_unsafe"
STORE_MISSING = "store_missing"
STORE_NO_ACCESS = "store_no_access"
DATABASE_CHECK_FAILED = "database_check_failed"
VECTOR_EXTENSION_MISSING = "vector_extension_missing"
KNOWLEDGE_SCHEMA_MISSING = "knowledge_schema_missing"
KNOWLEDGE_SCHEMA_UNTRUSTED = "knowledge_schema_untrusted"
KNOWLEDGE_PROFILE_MISMATCH = "knowledge_profile_mismatch"
AUDIT_LOG_MISSING = "audit_log_missing"
AUDIT_LOG_WRITABLE = "audit_log_writable"


class StartupCheckError(Exception):
    """A start-up check failed. `code` is stable; the text is fixed and safe to print."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


async def verify_tls(conn: psycopg.AsyncConnection[Any]) -> None:
    """Refuse a connection that is not TLS, as the server sees it (`pg_stat_ssl`).

    A role may read its own backend's row. Behind a transaction pooler this describes the
    pooler's connection to Postgres, not the client's to the pooler.
    """
    cursor = await conn.execute("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()")
    row = await cursor.fetchone()
    if row is None or row["ssl"] is not True:
        raise StartupCheckError(
            "the database connection does not use TLS; use sslmode=verify-full (or require)",
            TLS_REQUIRED,
        )


async def verify_identity_key(conn: psycopg.AsyncConnection[Any], check_value: str) -> None:
    """Refuse a key that differs from the one `setup` recorded in `neuron_meta`.

    The app role cannot read `neuron_meta`; the SECURITY DEFINER function from migration
    `identity_status_function` answers match, mismatch or unset for the candidate only.
    """
    status: str | None
    try:
        # Whatever the session's search_path resolves must be the migrator's SECURITY DEFINER
        # function, not one the app role created in an earlier schema.
        cursor = await conn.execute(
            "SELECT CASE WHEN EXISTS (SELECT 1 FROM pg_proc p"
            " WHERE p.oid = to_regprocedure('neuron_identity_status(text)')"
            " AND p.prosecdef AND pg_get_userbyid(p.proowner) <> current_user)"
            " THEN neuron_identity_status(%s) ELSE 'unsafe' END AS status",
            (check_value,),
        )
    except psycopg.errors.UndefinedFunction:
        # `setup` has not run migration 12 yet: nothing is recorded.
        status = "unset"
    else:
        row = await cursor.fetchone()
        status = row["status"] if row else None
    if status == "match":
        return
    if status == "unsafe":
        raise StartupCheckError(
            "the identity check function is not the migrator's SECURITY DEFINER function",
            IDENTITY_CHECK_UNSAFE,
        )
    if status == "unset":
        raise StartupCheckError(
            "no identity key check value is recorded; run setup with APP_IDENTITY_HASH_KEY",
            IDENTITY_KEY_UNRECORDED,
        )
    raise StartupCheckError(
        "APP_IDENTITY_HASH_KEY differs from the key this database was set up with",
        IDENTITY_KEY_MISMATCH,
    )


async def verify_store(conn: psycopg.AsyncConnection[Any]) -> None:
    """Refuse start-up with memory on when the `store` table is missing or this role cannot use it.

    Readiness would report the missing table too, but a replica that cannot serve memory should
    not start and replace one that can.
    """
    cursor = await conn.execute(
        "SELECT to_regclass('store') IS NOT NULL AS present,"
        " COALESCE(has_table_privilege(current_user, to_regclass('store'),"
        " 'SELECT,INSERT,UPDATE,DELETE'), false) AS usable"
    )
    row = await cursor.fetchone()
    if row is None or not row["present"]:
        raise StartupCheckError(
            "memory is enabled but the store table does not exist; "
            "run setup with APP_MEMORY_ENABLED=true",
            STORE_MISSING,
        )
    if not row["usable"]:
        raise StartupCheckError(
            "the database role cannot read and write the memory store; run setup to grant it",
            STORE_NO_ACCESS,
        )


async def verify_audit_log(conn: psycopg.AsyncConnection[Any], *, append_only: bool) -> None:
    """Refuse start-up with the audit log on when this role cannot append to it.

    With `append_only` (production, where the roles are split), also refuse a role that can
    read or change the log: whoever takes over the app could then rewrite what it recorded.
    """
    cursor = await conn.execute(
        "SELECT coalesce(has_function_privilege(current_user,"
        " to_regprocedure('neuron_audit_append(text[])')::oid, 'EXECUTE'), false) AS can_append,"
        " coalesce(bool_or(has_table_privilege(current_user, to_regclass(t)::oid,"
        " 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')), false) AS writable"
        " FROM unnest(ARRAY['neuron_audit_log', 'neuron_audit_head']) AS t"
    )
    row = await cursor.fetchone()
    if row is None or not row["can_append"]:
        raise StartupCheckError(
            "the audit log is enabled but this role cannot append to it; run setup",
            AUDIT_LOG_MISSING,
        )
    if append_only and row["writable"]:
        raise StartupCheckError(
            "the runtime database role can read or change the audit log; run setup to revoke it",
            AUDIT_LOG_WRITABLE,
        )


# Catalog reads, allowed to any role: whether the extension and schema of migration 17 exist.
KNOWLEDGE_CHECK_SQL = (
    "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') AS vector,"
    " to_regnamespace('knowledge') IS NOT NULL AS schema,"
    " COALESCE(has_schema_privilege(current_user, to_regnamespace('knowledge')::oid, 'CREATE'),"
    " false) AS can_create"
)


async def knowledge_problem(conn: psycopg.AsyncConnection[Any]) -> str | None:
    """The stable code of what knowledge is missing (extension first), or None."""
    return _knowledge_code(await _knowledge_row(conn))


async def _knowledge_row(conn: psycopg.AsyncConnection[Any]) -> Any:
    cursor = await conn.execute(KNOWLEDGE_CHECK_SQL)
    return await cursor.fetchone()


def _knowledge_code(row: Any) -> str | None:
    if row is None or not row["vector"]:
        return VECTOR_EXTENSION_MISSING
    if not row["schema"]:
        return KNOWLEDGE_SCHEMA_MISSING
    return None


async def verify_knowledge(
    conn: psycopg.AsyncConnection[Any], *, least_privilege: bool = False
) -> None:
    """Refuse start-up with knowledge on when the `vector` extension or `knowledge` schema is
    missing, so a database without pgvector fails here and not at the first search.

    With `least_privilege` (production, where the runtime role is checked too), also refuse a
    runtime role that can create objects in the schema: as its owner, a member of the owner or
    through a grant, it could plant tables or functions beside the knowledge tables.
    """
    row = await _knowledge_row(conn)
    code = _knowledge_code(row)
    if code is None and least_privilege and row["can_create"]:
        raise StartupCheckError(
            "the runtime database role can create objects in the knowledge schema; "
            "make the migration role its owner and revoke CREATE from other roles",
            KNOWLEDGE_SCHEMA_UNTRUSTED,
        )
    if code == VECTOR_EXTENSION_MISSING:
        raise StartupCheckError(
            "knowledge is enabled but the vector extension is not installed; create it as a "
            "superuser, then run setup with APP_KNOWLEDGE_ENABLED=true",
            code,
        )
    if code == KNOWLEDGE_SCHEMA_MISSING:
        raise StartupCheckError(
            "knowledge is enabled but the knowledge schema does not exist; "
            "run setup with APP_KNOWLEDGE_ENABLED=true",
            code,
        )


# RLS on `knowledge.bases` (migration 41): whether `workspace_scope` is exactly as setup makes it,
# which one role `worker_all_rows` names, and how many policies there are. Catalog reads, allowed
# to any role.
BASES_POLICY_SQL = """
SELECT c.relrowsecurity AS rls, c.relforcerowsecurity AS forced,
    pg_has_role(current_user, c.relowner, 'MEMBER') AS owner_member,
    pg_get_userbyid(c.relowner) = current_user AS owned,
    (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) AS policies,
    EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid
        AND p.polname = 'workspace_scope' AND p.polcmd = '*' AND p.polpermissive
        AND p.polroles = ARRAY[0::oid]
        AND pg_get_expr(p.polqual, p.polrelid) = %(scope)s
        AND pg_get_expr(p.polwithcheck, p.polrelid) = %(scope)s) AS scope_policy,
    w.rolname::text AS worker,
    coalesce(pg_has_role(current_user, w.oid, 'MEMBER'), false) AS worker_member
FROM pg_class c
LEFT JOIN pg_policy a ON a.polrelid = c.oid
    AND a.polname = 'worker_all_rows' AND a.polcmd = '*' AND a.polpermissive
    AND cardinality(a.polroles) = 1
    AND pg_get_expr(a.polqual, a.polrelid) = 'true'
    AND pg_get_expr(a.polwithcheck, a.polrelid) = 'true'
LEFT JOIN pg_roles w ON w.oid = ANY (a.polroles)
WHERE c.oid = to_regclass('knowledge.bases')
"""
# Migration 41's policy as PostgreSQL 16 deparses it (see `_KB_SCOPE_EXPR` in `migrations.py`).
_WORKSPACE_SCOPE_EXPR = (
    "((workspace_id IS NULL) OR (workspace_id ="
    " (NULLIF(current_setting('neuron.workspace_id'::text, true), ''::text))::uuid))"
)


async def bases_policy(conn: psycopg.AsyncConnection[Any]) -> Any:
    cursor = await conn.execute(BASES_POLICY_SQL, {"scope": _WORKSPACE_SCOPE_EXPR})
    return await cursor.fetchone()


async def verify_bases_policy(
    conn: psycopg.AsyncConnection[Any],
    *,
    owner: bool = False,
    worker_role: str | None = None,
    least_privilege: bool = False,
    need_worker: bool = False,
) -> None:
    """Refuse `knowledge.bases` whose row-level security is not as setup made it (ADR 0023
    decision 5): on, not forced (that would hide companies' bases from the migrator's jobs), with
    `workspace_scope` and at most `worker_all_rows`, for one role.

    Setup checks as `owner`, and that the policy names `worker_role` when it has one. The API
    checks with `least_privilege` that RLS binds it: it belongs to neither the owner nor the
    worker role. `need_worker`: without the worker's policy, its jobs would take companies' bases
    for deleted ones.
    """
    row = await bases_policy(conn)
    if (
        row is None
        or not row["rls"]
        or row["forced"]
        or not row["scope_policy"]
        or row["policies"] != 1 + int(row["worker"] is not None)
        or (need_worker and row["worker"] is None)
        or (worker_role is not None and row["worker"] != worker_role)
        or (owner and not row["owned"])
        or (least_privilege and (row["owner_member"] or row["worker_member"]))
    ):
        raise StartupCheckError(
            "row-level security on knowledge.bases is not as setup made it (enabled, owned by the "
            "migration role, its only policies workspace_scope and the worker's worker_all_rows), "
            "or the app role belongs to the owner or the worker role",
            KNOWLEDGE_SCHEMA_UNTRUSTED,
        )
