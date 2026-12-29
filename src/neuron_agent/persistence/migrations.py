# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""neuron's own schema migrations, recorded in `neuron_migrations` (ADR 0008 decision 7).

LangGraph's `AsyncPostgresSaver.setup()` owns the checkpoint tables. Everything neuron adds
on top is an ordered `Migration` here, applied after LangGraph's `setup()` by `run_setup`.

Compatibility rule (expand/contract): a release's migrations must leave the previous release
working. Add tables, nullable columns and concurrent indexes, or relax a `NOT NULL`; remove
or rename only in a later release, as a migration with `contract_release` naming the release
whose image stopped using the old shape. There are no down-migrations: rollback is
redeploying the previous image. `tests/unit/test_migrations_policy.py` enforces the rule.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import time
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass

import psycopg
import structlog
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.store.postgres import AsyncPostgresStore
from procrastinate.schema import SchemaManager
from psycopg import sql
from psycopg.rows import dict_row

from neuron_agent.observability.audit import audit
from neuron_agent.persistence.roles import AppRoleError, role_problems
from neuron_agent.persistence.startup_checks import (
    KNOWLEDGE_PROFILE_MISMATCH,
    KNOWLEDGE_SCHEMA_MISSING,
    KNOWLEDGE_SCHEMA_UNTRUSTED,
    VECTOR_EXTENSION_MISSING,
    StartupCheckError,
    bases_policy,
    verify_bases_policy,
)

_DROP_INDEX = "DROP INDEX CONCURRENTLY IF EXISTS {}"

_GRANT_DML = "GRANT SELECT, INSERT, UPDATE, DELETE ON {} TO {}"

logger = structlog.get_logger(__name__)

# The Procrastinate release whose schema migration 25 installs (pinned in `pyproject.toml`).
PROCRASTINATE_VERSION = "3.10.0"

# DDL waits at most this long for a lock, so a migration behind live traffic fails the
# deploy instead of queueing every request behind it.
DEFAULT_LOCK_TIMEOUT_MS = 5000
# `CREATE INDEX CONCURRENTLY` also waits for every older transaction to finish, and
# `lock_timeout` covers those waits, so the 5 s above would fail the deploy (and leave an
# INVALID index) whenever a session sits idle in a transaction. Concurrent migrations run
# under this longer bound instead: 10 minutes, long enough for a slow transaction to end,
# short enough that a stuck one still fails the deploy rather than hanging it.
CONCURRENT_LOCK_TIMEOUT_MS = 600_000
# How long a second `setup` waits for the first to finish before giving up.
LOCK_WAIT_SECONDS = 300.0
# Session-level advisory lock on the direct (never pooled) migration connection: "neuron".
_ADVISORY_LOCK_KEY = 0x6E6575726F6E

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS neuron_migrations (
    version integer PRIMARY KEY,
    name text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
)
"""


# The check value is an HMAC of this fixed label under `APP_IDENTITY_HASH_KEY` (ADR 0008
# decision 16): it identifies the key without revealing it.
_IDENTITY_LABEL = b"neuron.identity-key-check.v1"
_IDENTITY_META_KEY = "identity_key_check"

# What the app role may do on each table (ADR 0008 decision 15). Bookkeeping tables get
# nothing: only the migrator reads them, and `neuron_meta` holds a check value that is an
# offline oracle for a weak identity key, so the app role does not read it either. Leases are
# never updated, only claimed, released and swept.
_DML = frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"})
_APP_PRIVILEGES: dict[str, frozenset[str]] = {
    "checkpoints": _DML,
    "checkpoint_blobs": _DML,
    "checkpoint_writes": _DML,
    "neuron_run_leases": frozenset({"SELECT", "INSERT", "DELETE"}),
    "neuron_token_ledger": _DML,
    "neuron_rate_buckets": _DML,
    # Conversation titles (ADR 0011); present from migration 13 on any database.
    "neuron_thread_meta": _DML,
    # Answer ratings (ADR 0011); present from migration 15.
    "neuron_feedback": _DML,
    # Settled reservation ids are only inserted (idempotent settle) and swept by retention.
    "neuron_token_settlements": frozenset({"SELECT", "INSERT", "DELETE"}),
    "neuron_meta": frozenset(),
    # The audit log (ADR 0021): the app role appends through `neuron_audit_append` only.
    "neuron_audit_log": frozenset(),
    "neuron_audit_head": frozenset(),
    # Companies and their members (ADR 0023): read on every request. The app role may also
    # add, change and remove members and carry out a company's deletion
    # (`table_grant_statements`), and nothing else.
    "neuron_workspaces": frozenset({"SELECT"}),
    "neuron_workspace_members": frozenset({"SELECT", "DELETE"}),
    # Invitation links (WS-03.03): made by the app role, which may then only use or revoke them.
    # The retention job deletes both with their company.
    "neuron_workspace_invitations": frozenset({"SELECT", "DELETE"}),
    # Who typed a password for a company's data source, never the password (ADR 0024).
    "neuron_workspace_source_passwords": frozenset({"SELECT", "DELETE"}),
    # Who may have a data source of their own, by owner key (ADR 0024).
    "neuron_personal_sources": _DML,
    "neuron_migrations": frozenset(),
    "checkpoint_migrations": frozenset(),
    # LangGraph's `AsyncPostgresStore` tables, created only when memory is enabled (ADR 0009).
    "store": _DML,
    "store_migrations": frozenset(),
}
# The table per-user memory lives in; readiness needs it when memory is on.
STORE_TABLE = "store"
# The one function the app role may run: it answers whether a candidate check value matches the
# one in `neuron_meta` without letting the role read that table (migration 12).
_IDENTITY_FUNCTION = "neuron_identity_status"
# How the app role adds to the audit log, which it cannot otherwise reach (migration 39).
AUDIT_LOG_TABLE = "neuron_audit_log"
_AUDIT_FUNCTION = "neuron_audit_append"
# In `table_grant_statements`'s `present` once migration 49 has added them to `neuron_workspaces`.
_DELETION_COLUMNS = "neuron_workspaces.deleted_at"
# The full-text candidate search the app role runs instead of querying chunks (migration 33).
# The `kb_scope` filter is the policy's own expression; `$1`..`$4` are its arguments.
SEARCH_TEXT_SIGNATURE = "knowledge.search_text(uuid[], regconfig, text, integer)"
SEARCH_TEXT_FUNCTION = "knowledge.search_text(kbs uuid[], cfg regconfig, q text, n integer)"
# A query of common words alone matches nearly every chunk, and ranking them all took seconds;
# at most 10,000 matches are ranked, so such a query's text ranking draws on a subset (dense
# search still covers the whole base in hybrid mode).
SEARCH_TEXT_QUERY = (
    "SELECT m.chunk_id FROM (SELECT c.chunk_id, c.tsv FROM knowledge.chunks c"
    " JOIN knowledge.documents d ON d.doc_id = c.doc_id AND d.kb_id = c.kb_id"
    " JOIN knowledge.bases b ON b.kb_id = d.kb_id"
    " WHERE c.kb_id = ANY ($1)"
    " AND c.kb_id = ANY (string_to_array(current_setting('neuron.kb_ids', true), ',')::uuid[])"
    " AND b.deleted_at IS NULL AND d.deleted_at IS NULL AND d.status = 'ready'"
    " AND c.tsv @@ websearch_to_tsquery($2, $3) LIMIT 10000) m"
    " ORDER BY ts_rank_cd(m.tsv, websearch_to_tsquery($2, $3)) DESC, m.chunk_id LIMIT $4"
)
# The tables the guards (run leases, token budget, rate limiter) read and write, derived from the
# grants above so a new guard table is picked up by readiness without another list.
THREAD_META_TABLE = "neuron_thread_meta"
FEEDBACK_TABLE = "neuron_feedback"
# Tables of per-user content the API reads and writes; readiness needs them on Postgres.
USER_CONTENT_TABLES = (THREAD_META_TABLE, FEEDBACK_TABLE)
# Companies and their members (ADR 0023).
WORKSPACE_TABLES = (
    "neuron_workspaces",
    "neuron_workspace_members",
    "neuron_workspace_invitations",
    "neuron_workspace_source_passwords",
    "neuron_personal_sources",
)
GUARD_TABLES = tuple(
    sorted(
        t
        for t, grants in _APP_PRIVILEGES.items()
        if grants and t.startswith("neuron_") and t not in USER_CONTENT_TABLES + WORKSPACE_TABLES
    )
)
_CHECKED_PRIVILEGES = (*sorted(_DML), "TRUNCATE", "REFERENCES", "TRIGGER")


class LockWaitTimeout(TimeoutError):
    """Another `setup` held the advisory lock for the whole wait. The text is fixed."""


class IdentityKeyMismatch(Exception):
    """The database holds a different identity key check value. The text is fixed and safe."""


def identity_check_value(identity_hash_key: str) -> str:
    """HMAC-SHA256 of a fixed label under the key: stored in `neuron_meta`, never the key."""
    return hmac.new(identity_hash_key.encode("utf-8"), _IDENTITY_LABEL, hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class Migration:
    """One schema change.

    `concurrent` migrations hold a single `CREATE INDEX CONCURRENTLY` statement and run
    outside a transaction; others run in one transaction together with their record.
    `index` names an index the migration builds, so an `INVALID` leftover can be rebuilt.
    `contract_release` marks a contract step (see the module docstring).
    `feature` names the setting that enables it (`knowledge`): skipped, and left unrecorded,
    until that feature is on, so a database without the feature's extension still sets up.
    """

    version: int
    name: str
    sql: str
    concurrent: bool = False
    index: str | None = None
    contract_release: str | None = None
    feature: str | None = None


# Migration 25 ends with this: every Procrastinate function resolves names in the knowledge schema.
_PIN_QUEUE = """;
DO $do$
DECLARE
    f regprocedure;
BEGIN
    FOR f IN SELECT p.oid::regprocedure FROM pg_proc p
        WHERE p.pronamespace = 'knowledge'::regnamespace AND p.proname LIKE 'procrastinate%'
    LOOP
        EXECUTE format('ALTER FUNCTION %s SET search_path = knowledge, pg_catalog, pg_temp', f);
    END LOOP;
END
$do$
"""

MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="owner_index",
        # Serves the per-owner thread listing (`persistence/thread_index.py`) on the table
        # LangGraph owns.
        sql="""
CREATE INDEX CONCURRENTLY IF NOT EXISTS neuron_checkpoints_owner_idx
ON checkpoints ((metadata->>'owner'), thread_id)
WHERE checkpoint_ns = ''
""",
        concurrent=True,
        index="neuron_checkpoints_owner_idx",
    ),
    Migration(
        version=2,
        name="run_leases",
        # Shared run guard (`persistence/run_guard.py`, ADR 0008 decision 8). The unique
        # constraint on `thread_id` is what makes a second run on a thread fail; a NULL
        # `thread_id` (no persistence) never conflicts. `kind` separates runs, which count
        # against the per-owner cap, from a thread held for deletion, which does not.
        sql="""
CREATE TABLE IF NOT EXISTS neuron_run_leases (
    lease_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_key text NOT NULL,
    thread_id text UNIQUE,
    kind text NOT NULL DEFAULT 'run' CHECK (kind IN ('run', 'delete')),
    expires_at timestamptz NOT NULL
)
""",
    ),
    # Serve the per-owner count and listing, and the expiry sweep, on the table above.
    Migration(
        version=3,
        name="run_leases_owner_idx",
        sql="""
CREATE INDEX CONCURRENTLY IF NOT EXISTS neuron_run_leases_owner_idx
ON neuron_run_leases (owner_key)
""",
        concurrent=True,
        index="neuron_run_leases_owner_idx",
    ),
    Migration(
        version=4,
        name="run_leases_expires_idx",
        sql="""
CREATE INDEX CONCURRENTLY IF NOT EXISTS neuron_run_leases_expires_idx
ON neuron_run_leases (expires_at)
""",
        concurrent=True,
        index="neuron_run_leases_expires_idx",
    ),
    Migration(
        version=5,
        name="neuron_meta",
        # Key/value facts about the deployment; `setup` stores the identity key check value
        # here (ADR 0008 decision 16). No access for the app role (see `table_grant_statements`).
        sql="""
CREATE TABLE IF NOT EXISTS neuron_meta (
    key text PRIMARY KEY,
    value text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
)
""",
    ),
    Migration(
        version=6,
        name="token_ledger",
        # Shared token budget (`persistence/token_budget.py`, ADR 0008 decision 8): tokens
        # charged per owner per database-clock minute. Logged (not UNLOGGED): a budget must
        # survive a crash. The primary key is what the atomic upsert conflicts on.
        sql="""
CREATE TABLE IF NOT EXISTS neuron_token_ledger (
    owner_key text NOT NULL,
    minute timestamptz NOT NULL,
    tokens bigint NOT NULL DEFAULT 0 CHECK (tokens >= 0),
    PRIMARY KEY (owner_key, minute)
)
""",
    ),
    # Serves the retention job's delete of minutes outside the window.
    Migration(
        version=7,
        name="token_ledger_minute_idx",
        sql="""
CREATE INDEX CONCURRENTLY IF NOT EXISTS neuron_token_ledger_minute_idx
ON neuron_token_ledger (minute)
""",
        concurrent=True,
        index="neuron_token_ledger_minute_idx",
    ),
    Migration(
        version=8,
        name="token_settlements",
        # One row per settled reservation, written in the same transaction as the ledger
        # change, so a settlement replayed after an ambiguous COMMIT changes nothing.
        sql="""
CREATE TABLE IF NOT EXISTS neuron_token_settlements (
    reservation_id uuid PRIMARY KEY,
    settled_at timestamptz NOT NULL DEFAULT clock_timestamp()
)
""",
    ),
    # Serves the retention job's delete of old settlement rows.
    Migration(
        version=9,
        name="token_settlements_settled_idx",
        sql="""
CREATE INDEX CONCURRENTLY IF NOT EXISTS neuron_token_settlements_settled_idx
ON neuron_token_settlements (settled_at)
""",
        concurrent=True,
        index="neuron_token_settlements_settled_idx",
    ),
    Migration(
        version=10,
        name="rate_buckets",
        # Shared request rate limiter (`persistence/rate_limiter.py`, ADR 0008 decision 8):
        # one token bucket per key. UNLOGGED on purpose: no WAL for a write per request, and
        # empty after a crash, failover or restore, which grants a burst (ADR 0004). Keys are
        # `principal:<owner key>` or `ip:<HMAC>`, never a raw address.
        sql="""
CREATE UNLOGGED TABLE IF NOT EXISTS neuron_rate_buckets (
    key text PRIMARY KEY,
    tokens double precision NOT NULL CHECK (tokens >= 0),
    refilled_at timestamptz NOT NULL,
    allowed boolean NOT NULL
) WITH (fillfactor = 70, autovacuum_vacuum_scale_factor = 0.02)
""",
    ),
    # Served the delete of idle buckets until migration 38 dropped it.
    Migration(
        version=11,
        name="rate_buckets_refilled_idx",
        sql="""
CREATE INDEX CONCURRENTLY IF NOT EXISTS neuron_rate_buckets_refilled_idx
ON neuron_rate_buckets (refilled_at)
""",
        concurrent=True,
        index="neuron_rate_buckets_refilled_idx",
    ),
    Migration(
        version=12,
        name="identity_status_function",
        # Start-up identity key check (ADR 0008 decision 16). The app role has no access to
        # `neuron_meta`, so it asks this SECURITY DEFINER function (owned by the migrator, so it
        # can read the table) whether its candidate check value matches: 'match', 'mismatch' or
        # 'unset'. It never returns the stored value. `search_path` is pinned so no object the
        # caller can create is resolved in its place; the schema is the migrator's current one.
        sql="""
DO $do$
BEGIN
    EXECUTE format($f$
CREATE OR REPLACE FUNCTION %1$I.neuron_identity_status(candidate text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $body$
SELECT coalesce(
    (SELECT CASE WHEN value = candidate THEN 'match' ELSE 'mismatch' END
     FROM %1$I.neuron_meta WHERE key = 'identity_key_check'),
    'unset')
$body$
$f$, current_schema());
    EXECUTE format(
        'REVOKE ALL ON FUNCTION %I.neuron_identity_status(text) FROM PUBLIC', current_schema());
END
$do$
""",
    ),
    Migration(
        version=13,
        name="thread_meta",
        # Conversation titles (`persistence/thread_meta.py`, ADR 0011): content derived from the
        # user's first message, filed under the HMAC owner key and removed with the thread.
        sql="""
CREATE TABLE IF NOT EXISTS neuron_thread_meta (
    owner_key text NOT NULL,
    thread_id text NOT NULL,
    title text NOT NULL CHECK (char_length(title) <= 80),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_key, thread_id)
)
""",
    ),
    # Serves the delete by thread ID (thread deletion, erasure and retention know no owner).
    Migration(
        version=14,
        name="thread_meta_thread_idx",
        sql="""
CREATE INDEX CONCURRENTLY IF NOT EXISTS neuron_thread_meta_thread_idx
ON neuron_thread_meta (thread_id)
""",
        concurrent=True,
        index="neuron_thread_meta_thread_idx",
    ),
    Migration(
        version=15,
        name="feedback",
        # Answer ratings (`persistence/feedback.py`, ADR 0010 decision 6): a score and a fixed
        # reason per (owner, run), never text. The primary key makes a rating idempotent.
        sql="""
CREATE TABLE IF NOT EXISTS neuron_feedback (
    owner_key text NOT NULL,
    thread_id text NOT NULL,
    run_id text NOT NULL,
    score smallint NOT NULL CHECK (score IN (-1, 1)),
    reason text CHECK (reason IS NULL OR char_length(reason) <= 32),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_key, run_id)
)
""",
    ),
    # Serves the delete by thread ID (thread deletion, erasure and retention know no owner).
    Migration(
        version=16,
        name="feedback_thread_idx",
        sql="""
CREATE INDEX CONCURRENTLY IF NOT EXISTS neuron_feedback_thread_idx
ON neuron_feedback (thread_id)
""",
        concurrent=True,
        index="neuron_feedback_thread_idx",
    ),
    Migration(
        version=17,
        name="knowledge_schema",
        # Knowledge Engine (ADR 0014; RAG-01.01). pgvector is not a trusted extension, and the
        # migrator has no CREATE on the database, so the operator creates both first as a
        # superuser (OPERATIONS.md, "Database roles"; `run_setup` checks with stable codes).
        # Neither statement then needs a privilege: `CREATE SCHEMA IF NOT EXISTS` would, so the
        # schema is only created when missing. It belongs to the migrator, and no runtime role
        # gets CREATE on it: RAG-01.02 grants table rights only.
        sql="""
CREATE EXTENSION IF NOT EXISTS vector;
DO $do$
BEGIN
    IF to_regnamespace('knowledge') IS NULL THEN
        CREATE SCHEMA knowledge;
    END IF;
END
$do$
""",
        feature="knowledge",
    ),
    Migration(
        version=18,
        name="knowledge_tables",
        # Knowledge Engine tables (ADR 0014; RAG-01.02; the research report's section 8). Every
        # owner column holds the HMAC owner key (64 hex characters), never a raw subject. `kb_id`
        # is copied onto chunks and embeddings for filters and row-level security; composite
        # foreign keys keep each copy equal to its parent's. The RLS policy repeats the SQL
        # filters (RAG-04.01) and reads `neuron.kb_ids`, which callers set with `SET LOCAL`:
        # unset (NULL) or reset to '' after an earlier transaction, it matches no row. The
        # migrator owns the tables, so RLS binds the app and worker roles; foreign-key cascades
        # bypass it. `bases`, `grants` and `documents` have no RLS: the API finds them by owner
        # and grant before it knows the allowed KB ids. The HNSW index per profile is built by
        # `run_setup` once the profile's dimension is known.
        sql="""
CREATE TABLE IF NOT EXISTS knowledge.index_profiles (
    profile_id smallint PRIMARY KEY,
    provider text NOT NULL,
    model text NOT NULL,
    dimensions integer NOT NULL CHECK (dimensions BETWEEN 1 AND 4000),
    chunker text NOT NULL,
    status text NOT NULL CHECK (status IN ('building', 'active', 'retired')),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS knowledge.bases (
    kb_id uuid PRIMARY KEY,
    owner_key text NOT NULL CHECK (owner_key ~ '^[0-9a-f]{64}$'),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    processing text NOT NULL DEFAULT 'hosted' CHECK (processing IN ('hosted', 'self_hosted')),
    ts_config regconfig NOT NULL DEFAULT 'simple',
    profile_id smallint NOT NULL REFERENCES knowledge.index_profiles,
    created_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz
);
CREATE TABLE IF NOT EXISTS knowledge.grants (
    kb_id uuid NOT NULL REFERENCES knowledge.bases ON DELETE CASCADE,
    subject_type text NOT NULL CHECK (subject_type IN ('owner', 'role')),
    subject text NOT NULL CHECK (
        char_length(subject) BETWEEN 1 AND 200
        AND (subject_type <> 'owner' OR subject ~ '^[0-9a-f]{64}$')
    ),
    access text NOT NULL CHECK (access IN ('read', 'write', 'admin')),
    granted_by text NOT NULL CHECK (granted_by ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kb_id, subject_type, subject)
);
CREATE TABLE IF NOT EXISTS knowledge.documents (
    doc_id uuid PRIMARY KEY,
    kb_id uuid NOT NULL REFERENCES knowledge.bases ON DELETE CASCADE,
    uploaded_by text NOT NULL CHECK (uploaded_by ~ '^[0-9a-f]{64}$'),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 300),
    mime_type text NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    page_count integer,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    blob_key text NOT NULL,
    source_type text NOT NULL DEFAULT 'upload' CHECK (source_type IN ('upload', 'github', 'web')),
    source_ref text,
    idempotency_key text CHECK (char_length(idempotency_key) BETWEEN 1 AND 200),
    status text NOT NULL CHECK (
        status IN ('queued', 'parsing', 'embedding', 'ready', 'failed', 'deleting')
    ),
    error_code text,
    parser_version text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz,
    UNIQUE (doc_id, kb_id)
);
CREATE TABLE IF NOT EXISTS knowledge.chunks (
    chunk_id uuid PRIMARY KEY,
    doc_id uuid NOT NULL,
    kb_id uuid NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    text text NOT NULL,
    headings text[] NOT NULL DEFAULT '{}',
    page_start integer,
    page_end integer,
    bbox jsonb,
    token_count integer NOT NULL CHECK (token_count >= 0),
    ts_config regconfig NOT NULL,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector(ts_config, text)) STORED,
    UNIQUE (chunk_id, kb_id),
    FOREIGN KEY (doc_id, kb_id) REFERENCES knowledge.documents (doc_id, kb_id)
        ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS knowledge.embeddings (
    chunk_id uuid NOT NULL,
    profile_id smallint NOT NULL REFERENCES knowledge.index_profiles,
    kb_id uuid NOT NULL,
    embedding halfvec NOT NULL,
    PRIMARY KEY (chunk_id, profile_id),
    FOREIGN KEY (chunk_id, kb_id) REFERENCES knowledge.chunks (chunk_id, kb_id)
        ON DELETE CASCADE
);
ALTER TABLE knowledge.chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE knowledge.embeddings ENABLE ROW LEVEL SECURITY;
CREATE POLICY kb_scope ON knowledge.chunks
    USING (kb_id = ANY (string_to_array(current_setting('neuron.kb_ids', true), ',')::uuid[]))
    WITH CHECK (
        kb_id = ANY (string_to_array(current_setting('neuron.kb_ids', true), ',')::uuid[])
    );
CREATE POLICY kb_scope ON knowledge.embeddings
    USING (kb_id = ANY (string_to_array(current_setting('neuron.kb_ids', true), ',')::uuid[]))
    WITH CHECK (
        kb_id = ANY (string_to_array(current_setting('neuron.kb_ids', true), ',')::uuid[])
    )
""",
        feature="knowledge",
    ),
    *(
        Migration(
            version=version,
            name=name,
            sql=f"CREATE {unique}INDEX CONCURRENTLY IF NOT EXISTS {index} ON knowledge.{on}",
            concurrent=True,
            index=f"knowledge.{index}",
            feature="knowledge",
        )
        for version, name, unique, index, on in (
            # One live copy of a file per KB; a deleted one can be uploaded again.
            (
                19,
                "documents_sha_idx",
                "UNIQUE ",
                "documents_live_sha_idx",
                "documents (kb_id, sha256) WHERE deleted_at IS NULL",
            ),
            # Upload retries with the same key return the first document.
            (
                20,
                "documents_idempotency_idx",
                "UNIQUE ",
                "documents_idempotency_idx",
                "documents (uploaded_by, idempotency_key) WHERE idempotency_key IS NOT NULL",
            ),
            (21, "chunks_tsv_idx", "", "chunks_tsv_idx", "chunks USING gin (tsv)"),
            (22, "chunks_kb_idx", "", "chunks_kb_idx", "chunks (kb_id)"),
            # Serves the cascade when a document is deleted.
            (23, "chunks_doc_idx", "", "chunks_doc_idx", "chunks (doc_id)"),
            (
                24,
                "embeddings_profile_kb_idx",
                "",
                "embeddings_profile_kb_idx",
                "embeddings (profile_id, kb_id)",
            ),
        )
    ),
    Migration(
        version=25,
        name="knowledge_job_queue",
        # The ingestion job queue (ADR 0014 K4; RAG-02.01): Procrastinate's own schema at
        # `PROCRASTINATE_VERSION`, created in the knowledge schema, so the worker needs no rights
        # in `public` and operators no second superuser step. Its new, empty tables are indexed
        # here without CONCURRENTLY. Each function gets a pinned search_path, so the API can call
        # the schema-qualified defer function inside its own transaction (RAG-03.02) and the
        # triggers find the queue tables whatever the caller's search_path. An upgrade adds
        # Procrastinate's migration files as new migrations (`test_migrations_policy.py`).
        sql="".join(
            ("SET LOCAL search_path = knowledge, public;\n", SchemaManager.get_schema(), _PIN_QUEUE)
        ),
        feature="knowledge",
    ),
    # Serves the per-user quota sums at upload (RAG-02.05).
    Migration(
        version=26,
        name="documents_uploader_idx",
        sql="CREATE INDEX CONCURRENTLY IF NOT EXISTS documents_uploader_idx"
        " ON knowledge.documents (uploaded_by)",
        concurrent=True,
        index="knowledge.documents_uploader_idx",
        feature="knowledge",
    ),
    # Estimated embedding tokens spent on a document, added up over its ingestions (ADR 0014
    # K8 as amended by RAG-02.05): a durable record per uploader, not the windowed chat ledger.
    Migration(
        version=27,
        name="documents_embedding_tokens",
        sql="ALTER TABLE knowledge.documents"
        " ADD COLUMN IF NOT EXISTS embedding_tokens bigint NOT NULL DEFAULT 0",
        feature="knowledge",
    ),
    # At most one active and one building index profile (RAG-09.04, ADR 0014 amendment):
    # search, ingestion and new bases each take "the" active one.
    Migration(
        version=28,
        name="index_profiles_one_active",
        sql="CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS index_profiles_one_active"
        " ON knowledge.index_profiles ((true)) WHERE status = 'active'",
        concurrent=True,
        index="knowledge.index_profiles_one_active",
        feature="knowledge",
    ),
    Migration(
        version=29,
        name="index_profiles_one_building",
        sql="CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS index_profiles_one_building"
        " ON knowledge.index_profiles ((true)) WHERE status = 'building'",
        concurrent=True,
        index="knowledge.index_profiles_one_building",
        feature="knowledge",
    ),
    # Web pages (RAG-10.02, ADR 0014 amendment for RAG-E10): a page is queued with its URL and
    # no file; the worker fetches it, stores it as the document's blob and records when. Every
    # other document keeps its file and hash from the start.
    Migration(
        version=30,
        name="documents_web_pages",
        sql="ALTER TABLE knowledge.documents ALTER COLUMN blob_key DROP NOT NULL,"
        " ALTER COLUMN sha256 DROP NOT NULL,"
        " ADD COLUMN IF NOT EXISTS fetched_at timestamptz,"
        " ADD CONSTRAINT documents_file_or_url CHECK ((blob_key IS NOT NULL AND sha256 IS NOT NULL)"
        " OR (source_type = 'web' AND source_ref IS NOT NULL)) NOT VALID;\n"
        # The worker may record a page's file (RAG-10.02), but no role may change a file once
        # recorded: a document never moves to other content.
        "CREATE OR REPLACE FUNCTION knowledge.documents_file_set_once() RETURNS trigger"
        " LANGUAGE plpgsql SET search_path = pg_catalog AS $f$ BEGIN"
        " RAISE EXCEPTION 'a document''s file is set once' USING ERRCODE = 'check_violation';"
        " END $f$;\n"
        "CREATE TRIGGER documents_file_set_once BEFORE UPDATE OF blob_key, sha256, size_bytes"
        " ON knowledge.documents FOR EACH ROW WHEN (OLD.blob_key IS NOT NULL"
        " AND (NEW.blob_key, NEW.sha256, NEW.size_bytes)"
        " IS DISTINCT FROM (OLD.blob_key, OLD.sha256, OLD.size_bytes))"
        " EXECUTE FUNCTION knowledge.documents_file_set_once()",
        feature="knowledge",
    ),
    # Tables of XLSX and CSV uploads for `query_table` (RAG-11.01, ADR 0014 amendment
    # "tables"): stored once per document by the worker, bound by `kb_scope` like chunks, and
    # removed with the document.
    Migration(
        version=31,
        name="document_tables",
        sql="""
CREATE TABLE IF NOT EXISTS knowledge.document_tables (
    doc_id uuid NOT NULL,
    kb_id uuid NOT NULL,
    position smallint NOT NULL CHECK (position BETWEEN 0 AND 19),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 300),
    columns jsonb NOT NULL CHECK (jsonb_typeof(columns) = 'array'),
    rows jsonb NOT NULL CHECK (jsonb_typeof(rows) = 'array'),
    row_count integer NOT NULL CHECK (row_count >= 0),
    PRIMARY KEY (doc_id, position),
    FOREIGN KEY (doc_id, kb_id) REFERENCES knowledge.documents (doc_id, kb_id)
        ON DELETE CASCADE
);
ALTER TABLE knowledge.document_tables ENABLE ROW LEVEL SECURITY;
CREATE POLICY kb_scope ON knowledge.document_tables
    USING (kb_id = ANY (string_to_array(current_setting('neuron.kb_ids', true), ',')::uuid[]))
    WITH CHECK (
        kb_id = ANY (string_to_array(current_setting('neuron.kb_ids', true), ',')::uuid[])
    )
""",
        feature="knowledge",
    ),
    # One live document per web page in a base: two writers of a shared base adding the same
    # URL at once get the first document (`ON CONFLICT DO NOTHING`), not two to embed.
    Migration(
        version=32,
        name="documents_live_url_idx",
        sql="CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS documents_live_url_idx"
        " ON knowledge.documents (kb_id, source_ref)"
        " WHERE source_type = 'web' AND deleted_at IS NULL",
        concurrent=True,
        index="knowledge.documents_live_url_idx",
        feature="knowledge",
    ),
    # Full-text candidates for search (RAG-04.01). Under row-level security Postgres cannot use
    # `chunks_tsv_idx` for `@@`, which is not leakproof, so every search read every chunk of its
    # bases (`qa/retrieval_scale_benchmark.md`). This SECURITY DEFINER function, owned by the
    # migrator (which `kb_scope` does not bind), applies that policy's own filter as a plain
    # condition, so the index can serve the match. It returns ids only: the passages are still
    # read under RLS. EXECUTE plans each call for its query. Only the app role may run it.
    Migration(
        version=33,
        name="chunks_search_text_function",
        sql=f"""
CREATE OR REPLACE FUNCTION {SEARCH_TEXT_FUNCTION}
RETURNS TABLE (chunk_id uuid)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $f$
BEGIN
    RETURN QUERY EXECUTE $q${SEARCH_TEXT_QUERY}$q$ USING kbs, cfg, q, n;
END
$f$;
REVOKE ALL ON FUNCTION {SEARCH_TEXT_SIGNATURE} FROM PUBLIC
""",
        feature="knowledge",
    ),
    Migration(
        version=34,
        name="documents_blob_key_idx",
        sql="CREATE INDEX CONCURRENTLY IF NOT EXISTS documents_blob_key_idx"
        " ON knowledge.documents (blob_key) WHERE blob_key IS NOT NULL",
        concurrent=True,
        index="knowledge.documents_blob_key_idx",
        feature="knowledge",
    ),
    Migration(
        version=35,
        name="procrastinate_jobs_knowledge_doc_idx",
        sql="CREATE INDEX CONCURRENTLY IF NOT EXISTS procrastinate_jobs_knowledge_doc_idx"
        " ON knowledge.procrastinate_jobs ((args->>'doc_id'))"
        " WHERE task_name = 'ingest_document'",
        concurrent=True,
        index="knowledge.procrastinate_jobs_knowledge_doc_idx",
        feature="knowledge",
    ),
    # The bases a caller may use (`knowledge/authorization.py`), on every knowledge call: found
    # by grant subject, without reading the table.
    Migration(
        version=36,
        name="grants_subject_idx",
        sql="CREATE INDEX CONCURRENTLY IF NOT EXISTS grants_subject_idx"
        " ON knowledge.grants (subject, subject_type) INCLUDE (kb_id, access)",
        concurrent=True,
        index="knowledge.grants_subject_idx",
        feature="knowledge",
    ),
    # An owner's bases: the per-owner cap, erasure and the existence check.
    Migration(
        version=37,
        name="bases_owner_idx",
        sql="CREATE INDEX CONCURRENTLY IF NOT EXISTS bases_owner_idx"
        " ON knowledge.bases (owner_key)",
        concurrent=True,
        index="knowledge.bases_owner_idx",
        feature="knowledge",
    ),
    # Contract step (DB-06): with `refilled_at` indexed, no bucket update was HOT, though the
    # table keeps fillfactor 70 for it. Every release deletes idle buckets correctly without
    # the index: the inline sweep stops at its batch limit and the retention job runs daily.
    Migration(
        version=38,
        name="drop_rate_buckets_refilled_idx",
        sql="DROP INDEX CONCURRENTLY IF EXISTS neuron_rate_buckets_refilled_idx",
        concurrent=True,
        contract_release="1.4.0",
    ),
    Migration(
        version=39,
        name="audit_log",
        # The tamper-evident audit log (`persistence/audit_log.py`, ADR 0021). The app role gets
        # no right on the tables, only this SECURITY DEFINER function, which appends. The head
        # row's lock serialises writers; `base_*` is the last pruned entry. `payload` is text,
        # not jsonb, because the hash covers its exact bytes. As in migration 12, the function
        # is pinned to the migrator's schema.
        sql="""
CREATE TABLE IF NOT EXISTS neuron_audit_log (
    seq bigint PRIMARY KEY,
    recorded_at timestamptz NOT NULL,
    payload text NOT NULL,
    prev_hash text NOT NULL,
    hash text NOT NULL
);
CREATE TABLE IF NOT EXISTS neuron_audit_head (
    only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    seq bigint NOT NULL DEFAULT 0,
    hash text NOT NULL DEFAULT repeat('0', 64),
    base_seq bigint NOT NULL DEFAULT 0,
    base_hash text NOT NULL DEFAULT repeat('0', 64)
);
INSERT INTO neuron_audit_head DEFAULT VALUES ON CONFLICT DO NOTHING;
DO $do$
BEGIN
    EXECUTE format($f$
CREATE OR REPLACE FUNCTION %1$I.neuron_audit_append(
    payloads text[], OUT head_seq bigint, OUT head_hash text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $body$
DECLARE
    item text;
    written_at timestamptz;
    previous text;
BEGIN
    IF cardinality(payloads) > 1000 THEN
        RAISE EXCEPTION 'too many audit entries in one call';
    END IF;
    SELECT h.seq, h.hash INTO STRICT head_seq, head_hash
    FROM %1$I.neuron_audit_head h FOR UPDATE;
    FOREACH item IN ARRAY payloads LOOP
        IF item IS NULL OR octet_length(item) > 65536 THEN
            RAISE EXCEPTION 'an audit entry is null or too long';
        END IF;
        head_seq := head_seq + 1;
        written_at := clock_timestamp();
        previous := head_hash;
        head_hash := encode(sha256(convert_to(concat_ws(E'\n', previous, head_seq,
            (extract(epoch FROM written_at) * 1000000)::bigint, item), 'UTF8')), 'hex');
        INSERT INTO %1$I.neuron_audit_log (seq, recorded_at, payload, prev_hash, hash)
        VALUES (head_seq, written_at, item, previous, head_hash);
    END LOOP;
    UPDATE %1$I.neuron_audit_head SET seq = head_seq, hash = head_hash;
END
$body$
$f$, current_schema());
    EXECUTE format(
        'REVOKE ALL ON FUNCTION %I.neuron_audit_append(text[]) FROM PUBLIC', current_schema());
END
$do$
""",
    ),
    Migration(
        version=40,
        name="workspaces",
        # Companies and their members (ADR 0023; WS-01.01). A personal workspace has no row. The
        # member key files a person's private data in one company; it cannot be computed again
        # without their login, so a removed member keeps the row (`removed_at`) until that data
        # is deleted, and the foreign key refuses to delete a company that still has members.
        sql="""
CREATE TABLE IF NOT EXISTS neuron_workspaces (
    workspace_id uuid PRIMARY KEY,
    name text NOT NULL CHECK (char_length(name) <= 100 AND name ~ '[^[:space:]]'),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'deleting')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS neuron_workspace_members (
    workspace_id uuid NOT NULL REFERENCES neuron_workspaces (workspace_id),
    owner_key text NOT NULL CHECK (owner_key ~ '^[0-9a-f]{64}$'),
    member_key text NOT NULL UNIQUE CHECK (member_key ~ '^[0-9a-f]{64}$'),
    role text NOT NULL CHECK (role IN ('owner', 'admin', 'member')),
    display_name text NOT NULL
        CHECK (char_length(display_name) <= 100 AND display_name ~ '[^[:space:]]'),
    joined_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    removed_at timestamptz,
    PRIMARY KEY (workspace_id, owner_key),
    UNIQUE (owner_key, workspace_id),
    CHECK (member_key <> owner_key)
)
""",
    ),
    Migration(
        version=41,
        name="bases_workspace",
        # The company a base belongs to (ADR 0023 decision 5; WS-02.02); NULL is personal, as is
        # every base made before. A transaction sees personal bases and those of the company in
        # `neuron.workspace_id`; with nothing set, no company's. Between personal bases the owner
        # and grant filters choose, not this. The worker's all-rows policy names a configurable
        # role, so the grant step writes it (`_grant_worker_all_bases`).
        sql="""
ALTER TABLE knowledge.bases
    ADD COLUMN IF NOT EXISTS workspace_id uuid REFERENCES neuron_workspaces (workspace_id);
ALTER TABLE knowledge.bases ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_scope ON knowledge.bases
    USING (workspace_id IS NULL
        OR workspace_id = nullif(current_setting('neuron.workspace_id', true), '')::uuid)
    WITH CHECK (workspace_id IS NULL
        OR workspace_id = nullif(current_setting('neuron.workspace_id', true), '')::uuid)
""",
        feature="knowledge",
    ),
    Migration(
        version=42,
        name="embeddings_storage_plain",
        # pgvector stores a `halfvec` over about 2 kB out of line, so the exact scan read every
        # 1,024-dimension vector through the TOAST index. In line, that scan takes about half the
        # time at 10,000 chunks. The largest dimension the settings allow (4,000) still fits a
        # page. Instant: rows already stored move when the table is next rewritten (OPERATIONS.md).
        sql="ALTER TABLE knowledge.embeddings ALTER COLUMN embedding SET STORAGE PLAIN",
        feature="knowledge",
    ),
    Migration(
        version=43,
        name="workspace_last_owner",
        # A company always keeps an owner (ADR 0023 decision 6; WS-03.01), whoever makes the
        # change. The company's row is updated first, so two owners stepping down at once cannot
        # both pass: the second waits, or fails to serialize above READ COMMITTED (a lock alone
        # would not make it fail). The app role may not update that row, hence SECURITY DEFINER.
        # A company being deleted loses everyone, so it is exempt.
        sql="""
DO $do$
BEGIN
    EXECUTE format($f$
CREATE OR REPLACE FUNCTION %1$I.neuron_workspace_keeps_owner() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $body$
DECLARE
    state text;
BEGIN
    UPDATE %1$I.neuron_workspaces w SET updated_at = now()
    WHERE w.workspace_id = OLD.workspace_id RETURNING w.status INTO state;
    IF state <> 'deleting' AND NOT EXISTS (
        SELECT 1 FROM %1$I.neuron_workspace_members m
        WHERE m.workspace_id = OLD.workspace_id AND m.role = 'owner' AND m.removed_at IS NULL
    ) THEN
        RAISE EXCEPTION 'a company must keep an owner'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'neuron_workspace_last_owner';
    END IF;
    RETURN NULL;
END
$body$
$f$, current_schema());
    EXECUTE format(
        'REVOKE ALL ON FUNCTION %I.neuron_workspace_keeps_owner() FROM PUBLIC', current_schema());
END
$do$;
CREATE TRIGGER neuron_workspace_last_owner
    AFTER DELETE OR UPDATE ON neuron_workspace_members
    FOR EACH ROW WHEN (OLD.role = 'owner' AND OLD.removed_at IS NULL)
    EXECUTE FUNCTION neuron_workspace_keeps_owner()
""",
    ),
    Migration(
        version=44,
        name="workspace_member_id",
        # What the API calls a member (WS-03.02): random, so it tells nothing about their login or
        # the keys their data is filed under.
        sql="""
ALTER TABLE neuron_workspace_members
    ADD COLUMN IF NOT EXISTS member_id uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE
""",
    ),
    Migration(
        version=45,
        name="workspace_invitations",
        # Links that let someone join a company (ADR 0023 decision 9; WS-03.03). Only the SHA-256
        # of a link's token is stored: the token is 256 random bits, so it needs no salt.
        sql="""
CREATE TABLE neuron_workspace_invitations (
    invitation_id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES neuron_workspaces (workspace_id),
    token_hash text NOT NULL UNIQUE CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    role text NOT NULL CHECK (role IN ('admin', 'member')),
    sent_by text NOT NULL REFERENCES neuron_workspace_members (member_key),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT now() + interval '24 hours',
    used_at timestamptz,
    revoked_at timestamptz
);
CREATE INDEX neuron_workspace_invitations_company_idx
    ON neuron_workspace_invitations (workspace_id)
""",
    ),
    Migration(
        version=46,
        name="bases_workspace_access",
        # What everyone in a base's own company may do with it (ADR 0023 decision 8; WS-03.04);
        # NULL is not shared with everyone. Not a new kind of grant, whose allowed values an
        # older version still relies on. A personal base cannot have it.
        sql="""
ALTER TABLE knowledge.bases ADD COLUMN IF NOT EXISTS workspace_access text
    CHECK (workspace_access IS NULL
        OR (workspace_access IN ('read', 'write') AND workspace_id IS NOT NULL))
""",
        feature="knowledge",
    ),
    # A company's storage is counted at each upload (WS-04.01), deleted documents included, which
    # no other index on `kb_id` covers.
    Migration(
        version=47,
        name="documents_kb_size_idx",
        sql="CREATE INDEX CONCURRENTLY IF NOT EXISTS documents_kb_size_idx"
        " ON knowledge.documents (kb_id) INCLUDE (size_bytes)",
        concurrent=True,
        index="knowledge.documents_kb_size_idx",
        feature="knowledge",
    ),
    Migration(
        version=48,
        name="bases_workspace_idx",
        sql="CREATE INDEX CONCURRENTLY IF NOT EXISTS bases_workspace_idx"
        " ON knowledge.bases (workspace_id) WHERE workspace_id IS NOT NULL",
        concurrent=True,
        index="knowledge.bases_workspace_idx",
        feature="knowledge",
    ),
    Migration(
        version=49,
        name="workspace_deletion",
        # When an owner asked for the company's deletion, and when it was finished (WS-04.03). The
        # row stays for good, without its name: once a company has existed, sharing by role
        # between personal bases must not come back (ADR 0023 decision 8).
        sql="""
ALTER TABLE neuron_workspaces ADD COLUMN IF NOT EXISTS deletion_requested_at timestamptz;
ALTER TABLE neuron_workspaces ADD COLUMN IF NOT EXISTS deleted_at timestamptz
""",
    ),
    Migration(
        version=50,
        name="workspace_status_guard",
        # What the app role may do to a company's row (WS-04.03), beside its column rights: start a
        # deletion now, and finish one whose 30 days are over. It cannot reopen a company an
        # operator suspended, undo or backdate a deletion, or rename a company. Whoever owns the
        # table (the operator's commands and the last-owner trigger) is exempt.
        sql="""
DO $do$
BEGIN
    EXECUTE format($f$
CREATE OR REPLACE FUNCTION %1$I.neuron_workspace_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $body$
BEGIN
    IF pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid = TG_RELID), 'USAGE')
        OR (OLD.status = 'active' AND NEW.status = 'deleting' AND NEW.name = OLD.name
            AND NEW.deletion_requested_at = now() AND NEW.deleted_at IS NULL)
        OR (OLD.status = 'deleting' AND NEW.status = 'deleting' AND OLD.deleted_at IS NULL
            AND NEW.deletion_requested_at = OLD.deletion_requested_at
            AND OLD.deletion_requested_at <= now() - interval '30 days'
            AND NEW.deleted_at = now() AND NEW.name = 'deleted')
    THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'permission denied to change a company this way'
        USING ERRCODE = 'insufficient_privilege';
END
$body$
$f$, current_schema());
END
$do$;
CREATE TRIGGER neuron_workspace_guard BEFORE UPDATE ON neuron_workspaces
    FOR EACH ROW EXECUTE FUNCTION neuron_workspace_guard()
""",
    ),
    Migration(
        version=51,
        name="workspace_delete_guard",
        # The app role may delete members and invitations (WS-04.03) only once their company's 30
        # days are over. A member's row holds the only key to their private data, so losing it
        # early would strand that data.
        sql="""
DO $do$
BEGIN
    EXECUTE format($f$
CREATE OR REPLACE FUNCTION %1$I.neuron_workspace_delete_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $body$
BEGIN
    IF pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid = TG_RELID), 'USAGE')
        OR EXISTS (
            SELECT 1 FROM %1$I.neuron_workspaces w
            WHERE w.workspace_id = OLD.workspace_id AND w.status = 'deleting'
            AND w.deletion_requested_at <= now() - interval '30 days')
    THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'permission denied to delete this before its company'
        USING ERRCODE = 'insufficient_privilege';
END
$body$
$f$, current_schema());
END
$do$;
CREATE TRIGGER neuron_workspace_member_delete_guard BEFORE DELETE ON neuron_workspace_members
    FOR EACH ROW EXECUTE FUNCTION neuron_workspace_delete_guard();
CREATE TRIGGER neuron_workspace_invitation_delete_guard
    BEFORE DELETE ON neuron_workspace_invitations
    FOR EACH ROW EXECUTE FUNCTION neuron_workspace_delete_guard()
""",
    ),
    Migration(
        version=52,
        name="workspace_source_passwords",
        # Who typed a password for a company's data source, and when; never the password (ADR 0024
        # decision 11). Written before the Data Gateway is asked and named with the source after, so
        # any row says that the gateway may hold something of this company: its deletion then waits
        # for the gateway. Whoever typed a source's latest password knows it after they leave.
        sql="""
CREATE TABLE neuron_workspace_source_passwords (
    entry_id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES neuron_workspaces (workspace_id),
    member_key text NOT NULL REFERENCES neuron_workspace_members (member_key),
    source_id text CHECK (source_id ~ '^ws_[0-9a-f]{32}$'),
    typed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX neuron_workspace_source_passwords_company
    ON neuron_workspace_source_passwords (workspace_id);
CREATE TRIGGER neuron_workspace_source_password_delete_guard
    BEFORE DELETE ON neuron_workspace_source_passwords
    FOR EACH ROW EXECUTE FUNCTION neuron_workspace_delete_guard()
""",
    ),
    Migration(
        version=53,
        name="personal_sources",
        # Who may have a data source of their own (ADR 0024 decision 11), written before the Data
        # Gateway is asked. The gateway files it under the owner key, so while a row exists the
        # identity key is not rotated and an erase has to reach the gateway. Until `open_until` the
        # gateway may still be storing it.
        sql="""
CREATE TABLE neuron_personal_sources (
    entry_id uuid PRIMARY KEY,
    owner_key text NOT NULL CHECK (owner_key ~ '^[0-9a-f]{64}$'),
    source_id text,
    open_until timestamptz NOT NULL
);
CREATE INDEX neuron_personal_sources_owner ON neuron_personal_sources (owner_key);
""",
    ),
)
# The schema migration 17 creates, and the extension it needs.
KNOWLEDGE_SCHEMA = "knowledge"
VECTOR_EXTENSION = "vector"
# What each runtime role may do on the knowledge tables (RAG-01.02). The API manages bases,
# grants and documents and only reads chunks and embeddings; the worker (RAG-02.01) reads a
# document's metadata, records its progress and writes its chunks, embeddings and tables. Both
# are also bound by the `kb_scope` policy on chunks, embeddings and tables.
_READ = frozenset({"SELECT"})
_KNOWLEDGE_PRIVILEGES: dict[str, dict[str, frozenset[str]]] = {
    "app": {
        "index_profiles": _READ,
        "bases": _DML,
        "grants": _DML,
        "documents": _DML,
        "chunks": _READ,
        "embeddings": _READ,
        "document_tables": _READ,
        # Queues jobs only: the defer function inserts a job (RETURNING its id) and its trigger
        # an event.
        "procrastinate_jobs": frozenset({"SELECT", "INSERT"}),
        "procrastinate_events": frozenset({"INSERT"}),
        "procrastinate_workers": frozenset(),
        "procrastinate_periodic_defers": frozenset(),
    },
    "worker": {
        # Plus UPDATE on `status` for the re-index swap (RAG-09.04), which also lets ingestion
        # lock the profile rows it writes for (`FOR SHARE`).
        "index_profiles": _READ,
        # DELETE for the purge (RAG-03.03), which removes tombstoned rows only; grants, chunks
        # and embeddings go with them (ON DELETE CASCADE). Plus UPDATE on `profile_id`, for the
        # swap.
        "bases": frozenset({"SELECT", "DELETE"}),
        "grants": frozenset(),
        # Plus UPDATE on the progress columns and a fetched page's file: never `kb_id` or the
        # owner.
        "documents": frozenset({"SELECT", "DELETE"}),
        "chunks": frozenset({"SELECT", "INSERT", "DELETE"}),
        # DELETE also for the purge of retired profiles' vectors (RAG-09.04).
        "embeddings": frozenset({"SELECT", "INSERT", "DELETE"}),
        "document_tables": frozenset({"SELECT", "INSERT", "DELETE"}),
        # Procrastinate's worker fetches, finishes, retries and sweeps jobs and registers itself.
        "procrastinate_jobs": _DML,
        "procrastinate_events": _DML,
        "procrastinate_workers": _DML,
        "procrastinate_periodic_defers": _DML,
    },
}
# The queue tables take their ids from a sequence (`<table>_id_seq`); a role that inserts into
# one gets USAGE on it.
_SERIAL_TABLES = frozenset(
    {
        "procrastinate_jobs",
        "procrastinate_events",
        "procrastinate_workers",
        "procrastinate_periodic_defers",
    }
)
# The worker's column grants, beside `_KNOWLEDGE_PRIVILEGES`.
_WORKER_COLUMNS = {
    "documents": (
        "status",
        "error_code",
        "parser_version",
        "page_count",
        "embedding_tokens",
        "updated_at",
        # A web page's, set once when it is fetched (RAG-10.02).
        "blob_key",
        "sha256",
        "size_bytes",
        "fetched_at",
    ),
    "index_profiles": ("status",),
    "bases": ("profile_id",),
}
# Recorded in `index_profiles.chunker`: `knowledge/chunking.py`, which follows the parsed
# document's headings with its own token split (the E02 decision on #408, ADR 0014 amended by
# RAG-02.04). A different chunker means a new profile and a re-index.
CHUNKER = "neuron-headings-v1"
KNOWLEDGE_PROFILE_ID = 1


@dataclass(frozen=True)
class KnowledgeProfile:
    """The embedding model of index profile 1, seeded from settings by the first knowledge setup.

    A different model or dimension later needs a re-index into a new profile, so setup refuses
    one that differs from the stored row.
    """

    provider: str = "nvidia"
    model: str = "nvidia/nemotron-3.5-embed-1b"
    dimensions: int = 1024


async def run_setup(
    dsn: str,
    *,
    migrations: Sequence[Migration] | None = None,
    lock_timeout_ms: int | None = None,
    concurrent_lock_timeout_ms: int | None = None,
    lock_wait_seconds: float = LOCK_WAIT_SECONDS,
    app_role: str | None = None,
    require_app_role: bool = False,
    identity_hash_key: str | None = None,
    rotate_identity_key: bool = False,
    memory_store: bool = False,
    knowledge: bool = False,
    knowledge_profile: KnowledgeProfile | None = None,
    worker_role: str | None = None,
    knowledge_reindex_profile: KnowledgeProfile | None = None,
) -> list[int]:
    """Run LangGraph's `setup()`, then every unapplied migration. Returns the versions applied.

    One direct connection holds a session-level advisory lock for the whole run, so
    concurrent `setup` runs serialise and each migration is applied once. Raises on any
    failure; callers must not print the exception text, which can echo connection details.

    The connection's user is the migrator and owns what it creates. With `app_role`, the
    run also grants that role DML only (ADR 0008 decision 15), on every run, so tables a
    LangGraph upgrade adds are covered. A missing role, or the migrator itself (the
    single-role free-tier profile, decision 17), skips the grants with a log line, or raises
    `AppRoleError` with `require_app_role`. With `identity_hash_key`, the key's check value
    is stored the first time; a different stored value raises `IdentityKeyMismatch` unless
    `rotate_identity_key` is set. With `memory_store`, LangGraph's store tables are created too
    (per-user memory, ADR 0009); without it a database that never enabled memory gets none.
    With `knowledge`, the `knowledge` migrations run too, after checking that the `vector`
    extension and schema exist or this role can create them (`StartupCheckError` with a
    stable code); index profile 1 is seeded from `knowledge_profile` (required) and its HNSW index
    built.
    `worker_role`, when it exists, gets the worker's knowledge-table rights (skipped with a log
    line otherwise: the worker arrives in RAG-02.01).
    """
    if knowledge and knowledge_profile is None:
        # Seeded once and fixed afterwards, so it must come from settings, never a default here.
        raise ValueError("knowledge setup needs the knowledge_profile from settings")
    timeout_ms = DEFAULT_LOCK_TIMEOUT_MS if lock_timeout_ms is None else lock_timeout_ms
    concurrent_ms = (
        CONCURRENT_LOCK_TIMEOUT_MS
        if concurrent_lock_timeout_ms is None
        else concurrent_lock_timeout_ms
    )
    conn = await psycopg.AsyncConnection.connect(
        dsn, autocommit=True, row_factory=dict_row, prepare_threshold=None
    )
    try:
        await _acquire_lock(conn, lock_wait_seconds)
        await _set_lock_timeout(conn, timeout_ms)
        target = await _resolve_app_role(
            conn, app_role, require_app_role, worker_role if knowledge else None
        )
        await AsyncPostgresSaver(conn).setup()
        if memory_store:
            await AsyncPostgresStore(conn).setup()
        await conn.execute(_CREATE_TABLE_SQL)
        features = {"knowledge"} if knowledge else set()
        if knowledge:
            await _check_knowledge_prerequisites(conn)
            # Before the tables go in, too: an untrusted schema would otherwise fail them first.
            await _verify_knowledge_schema(conn, _runtime_roles(target), missing_ok=True)
            if target is None:
                logger.warning(
                    "knowledge_rls_not_enforced",
                    reason="no separate app role: the runtime role owns the knowledge tables",
                )
        # Tables made so far had no default privileges (first run) or are tightened here.
        # Later tables are tightened in the transaction that creates them.
        after_ddl = (lambda c: _grant(c, target)) if target is not None else None
        if after_ddl is not None:
            await after_ddl(conn)
        applied = await _apply(
            conn,
            MIGRATIONS if migrations is None else migrations,
            timeout_ms,
            concurrent_ms,
            after_ddl,
            features,
        )
        if knowledge and knowledge_profile is not None:
            await _verify_knowledge_schema(conn, _runtime_roles(target))
            await _verify_row_security(conn)
            await verify_bases_policy(
                conn, owner=True, worker_role=target.worker if target is not None else None
            )
            await _seed_profile(
                conn, knowledge_profile, knowledge_reindex_profile, timeout_ms, concurrent_ms
            )
        if identity_hash_key:
            await _check_identity(conn, identity_hash_key, rotate_identity_key)
        else:
            logger.info("identity_key_check_skipped", reason="no key configured")
        if target is not None:
            await _verify_role(conn, target, required=require_app_role)
            if await _verify_grants(conn, target, required=require_app_role):
                logger.info("app_role_grants_applied", app_role=target.name)
            await _warn_of_other_roles(conn, target)
        return applied
    finally:
        await conn.close()  # also releases the session advisory lock


@dataclass(frozen=True)
class _AppRole:
    name: str
    migrator: str
    schema: str
    worker: str | None = None


async def _resolve_app_role(
    conn: psycopg.AsyncConnection[dict[str, object]],
    app_role: str | None,
    required: bool,
    worker_role: str | None = None,
) -> _AppRole | None:
    """The role to grant to, or None to skip (logged) when there is none or it is the migrator."""
    if app_role is None:
        logger.info("app_role_grants_skipped", reason="no app role configured")
        return None
    cursor = await conn.execute(
        "SELECT current_user::text AS migrator, current_schema()::text AS schema,"
        " EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s) AS found",
        (app_role,),
    )
    row = await cursor.fetchone()
    assert row is not None  # nosec B101
    if row["migrator"] == app_role:
        reason = "the app role is the migration role (single-role profile, staging only)"
    elif not row["found"]:
        reason = "the app role does not exist"
    else:
        return _AppRole(
            name=app_role,
            migrator=str(row["migrator"]),
            schema=str(row["schema"]),
            worker=await _resolve_worker_role(
                conn, worker_role, str(row["migrator"]), app_role, required=required
            ),
        )
    if required:
        raise AppRoleError(f"cannot grant to the app role: {reason}")
    logger.warning("app_role_grants_skipped", reason=reason)
    return None


async def _resolve_worker_role(
    conn: psycopg.AsyncConnection[dict[str, object]],
    worker_role: str | None,
    migrator: str,
    app_role: str,
    *,
    required: bool = False,
) -> str | None:
    """The worker role to grant knowledge rights to, or None (logged) when it does not exist.

    Production (`required`) needs it: the worker must not fall back to the app role (RAG-02.01).
    """
    if worker_role is None:
        return None
    if worker_role in {migrator, app_role}:
        raise AppRoleError("the worker role must differ from the app and migration roles")
    cursor = await conn.execute(
        "SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %(worker)s) AS found,"
        " EXISTS (SELECT 1 FROM pg_roles w, pg_roles a WHERE w.rolname = %(worker)s"
        " AND a.rolname = %(app)s AND (pg_has_role(w.oid, a.oid, 'MEMBER')"
        " OR pg_has_role(a.oid, w.oid, 'MEMBER'))) AS shared",
        {"worker": worker_role, "app": app_role},
    )
    row = await cursor.fetchone()
    if row is not None and row["shared"]:
        # Membership would hand the worker the app role's rights in `public`, or the reverse.
        raise AppRoleError("the worker role must not be a member of the app role, or the reverse")
    if row is not None and row["found"]:
        return worker_role
    if required:
        raise AppRoleError("cannot grant to the worker role: the worker role does not exist")
    logger.warning("worker_role_grants_skipped", reason="the worker role does not exist")
    return None


def knowledge_grant_statements(
    roles: dict[str, str],
    present: Collection[str] | None = None,
    document_columns: Collection[str] | None = None,
) -> list[sql.Composed]:
    """Exact rights on the knowledge tables for each runtime role (`{"app": name, ...}`).

    REVOKE ALL first, so a right granted by hand is taken back on the next setup. Column grants
    name only `document_columns` when given: a grant runs after each migration, before a later
    one adds its column.
    """
    schema = sql.Identifier(KNOWLEDGE_SCHEMA)
    statements: list[sql.Composed] = []
    for kind, name in roles.items():
        role = sql.Identifier(name)
        statements.append(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema, role))
        for table, privileges in _KNOWLEDGE_PRIVILEGES[kind].items():
            if present is None or table in present:
                statements.extend(_table_grants(kind, table, privileges, role, document_columns))
        if present is None or SEARCH_TEXT_SIGNATURE in present:
            function = sql.SQL(SEARCH_TEXT_SIGNATURE)
            statements.append(sql.SQL("REVOKE ALL ON FUNCTION {} FROM {}").format(function, role))
            if kind == "app":
                statements.append(
                    sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(function, role)
                )
    return statements


def _table_grants(
    kind: str,
    table: str,
    privileges: frozenset[str],
    role: sql.Identifier,
    document_columns: Collection[str] | None = None,
) -> list[sql.Composed]:
    """One knowledge table's grants for one role, its id sequence's and its column grants."""
    target = sql.Identifier(KNOWLEDGE_SCHEMA, table)
    statements = [sql.SQL("REVOKE ALL ON {} FROM {}").format(target, role)]
    if privileges:
        statements.append(
            sql.SQL("GRANT {} ON {} TO {}").format(
                sql.SQL(", ").join(sql.SQL(p) for p in sorted(privileges)), target, role
            )
        )
    if table in _SERIAL_TABLES:
        sequence = sql.Identifier(KNOWLEDGE_SCHEMA, f"{table}_id_seq")
        statements.append(sql.SQL("REVOKE ALL ON SEQUENCE {} FROM {}").format(sequence, role))
        if "INSERT" in privileges:
            statements.append(sql.SQL("GRANT USAGE ON SEQUENCE {} TO {}").format(sequence, role))
    if kind == "worker" and table in _WORKER_COLUMNS:
        columns = [
            column
            for column in _WORKER_COLUMNS[table]
            if table != "documents" or document_columns is None or column in document_columns
        ]
        if columns:
            statements.append(
                sql.SQL("GRANT UPDATE ({}) ON {} TO {}").format(
                    sql.SQL(", ").join(map(sql.Identifier, columns)), target, role
                )
            )
    return statements


def default_privilege_statements(migrator: str, schema: str, app: str) -> list[sql.Composed]:
    """Default privileges: tables and sequences the migrator creates later reach the app role."""
    target = {
        "migrator": sql.Identifier(migrator),
        "schema": sql.Identifier(schema),
        "app": sql.Identifier(app),
    }
    return [
        sql.SQL(statement).format(**target)
        for statement in (
            "GRANT USAGE ON SCHEMA {schema} TO {app}",
            "ALTER DEFAULT PRIVILEGES FOR ROLE {migrator} IN SCHEMA {schema}"
            " GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {app}",
            "ALTER DEFAULT PRIVILEGES FOR ROLE {migrator} IN SCHEMA {schema}"
            " GRANT USAGE, SELECT ON SEQUENCES TO {app}",
        )
    ]


def table_grant_statements(
    schema: str, app: str, present: Collection[str] | None = None
) -> list[sql.Composed]:
    """Per-table grants, DML only: no CREATE, DROP, TRUNCATE, REFERENCES, TRIGGER or ownership.

    Idempotent and expand-only (the lint in `tests/unit/test_migrations_policy.py` runs on
    these statements too). They also take back what the default privileges gave the
    bookkeeping tables. `present` limits them to tables (and the identity function) that
    exist (None: all of them).
    """

    def names(*tables: str) -> sql.Composed | None:
        wanted = [t for t in tables if present is None or t in present]
        return sql.SQL(", ").join(sql.Identifier(schema, t) for t in wanted) if wanted else None

    role = sql.Identifier(app)
    dml = names("checkpoints", "checkpoint_blobs", "checkpoint_writes")
    leases = names("neuron_run_leases", "neuron_token_settlements")
    ledger = names("neuron_token_ledger", "neuron_rate_buckets", *USER_CONTENT_TABLES)
    memory = names(STORE_TABLE)
    workspaces = names("neuron_workspaces", "neuron_workspace_members")
    invitations = names("neuron_workspace_invitations")
    passwords = names("neuron_workspace_source_passwords")
    bookkeeping = names(
        "neuron_migrations",
        "checkpoint_migrations",
        "neuron_meta",
        "store_migrations",
        AUDIT_LOG_TABLE,
        "neuron_audit_head",
    )
    statements: list[sql.Composed] = []
    if present is None or _IDENTITY_FUNCTION in present:
        statements.append(
            sql.SQL("GRANT EXECUTE ON FUNCTION {}(text) TO {}").format(
                sql.Identifier(schema, _IDENTITY_FUNCTION), role
            )
        )
    if present is None or _AUDIT_FUNCTION in present:
        statements.append(
            sql.SQL("GRANT EXECUTE ON FUNCTION {}(text[]) TO {}").format(
                sql.Identifier(schema, _AUDIT_FUNCTION), role
            )
        )
    if dml is not None:
        statements.append(sql.SQL(_GRANT_DML).format(dml, role))
    if memory is not None:
        statements.append(sql.SQL(_GRANT_DML).format(memory, role))
    if leases is not None:
        statements.append(sql.SQL("GRANT SELECT, INSERT, DELETE ON {} TO {}").format(leases, role))
        statements.append(sql.SQL("REVOKE UPDATE ON {} FROM {}").format(leases, role))
    if ledger is not None:
        statements.append(sql.SQL(_GRANT_DML).format(ledger, role))
    if workspaces is not None:
        statements.append(sql.SQL("GRANT SELECT ON {} TO {}").format(workspaces, role))
        statements.append(
            sql.SQL("REVOKE INSERT, UPDATE, DELETE ON {} FROM {}").format(workspaces, role)
        )
        # After the REVOKE, which takes column rights back too.
        members = sql.Identifier(schema, "neuron_workspace_members")
        statements.append(sql.SQL("GRANT DELETE ON {} TO {}").format(members, role))
        statements.append(
            sql.SQL(
                "GRANT INSERT (workspace_id, owner_key, member_key, role, display_name),"
                " UPDATE (role, display_name, joined_at, updated_at, removed_at) ON {} TO {}"
            ).format(members, role)
        )
    if present is None or _DELETION_COLUMNS in present:
        statements.append(
            sql.SQL(
                "GRANT UPDATE (status, deletion_requested_at, deleted_at, name, updated_at)"
                " ON {} TO {}"
            ).format(sql.Identifier(schema, "neuron_workspaces"), role)
        )
    if invitations is not None:
        statements.append(sql.SQL("GRANT SELECT, DELETE ON {} TO {}").format(invitations, role))
        statements.append(sql.SQL("REVOKE INSERT, UPDATE ON {} FROM {}").format(invitations, role))
        # Not `expires_at`: how long a link lasts is the table's default.
        statements.append(
            sql.SQL(
                "GRANT INSERT (invitation_id, workspace_id, token_hash, role, sent_by),"
                " UPDATE (used_at, revoked_at) ON {} TO {}"
            ).format(invitations, role)
        )
    if passwords is not None:
        statements.append(sql.SQL("GRANT SELECT, DELETE ON {} TO {}").format(passwords, role))
        statements.append(sql.SQL("REVOKE INSERT, UPDATE ON {} FROM {}").format(passwords, role))
        statements.append(
            sql.SQL(
                "GRANT INSERT (entry_id, workspace_id, member_key), UPDATE (source_id) ON {} TO {}"
            ).format(passwords, role)
        )
    if bookkeeping is not None:
        statements.append(sql.SQL("REVOKE ALL ON {} FROM {}").format(bookkeeping, role))
    return statements


async def _grant(conn: psycopg.AsyncConnection[dict[str, object]], role: _AppRole) -> None:
    """Default privileges and the table grants for the tables that exist, in one transaction,
    so a crash cannot leave DML granted without the REVOKEs that follow it."""
    async with conn.transaction():
        cursor = await conn.execute(
            "SELECT tablename::text AS name FROM pg_tables WHERE schemaname = %s", (role.schema,)
        )
        present = {str(row["name"]) for row in await cursor.fetchall()}
        if await _identity_function_exists(conn, role.schema):
            present.add(_IDENTITY_FUNCTION)
        if await _function(conn, _audit_signature(conn, role.schema)):
            present.add(_AUDIT_FUNCTION)
        cursor = await conn.execute(
            "SELECT 1 FROM pg_attribute WHERE attname = 'deleted_at'"
            " AND attrelid = to_regclass(format('%%I.neuron_workspaces', %s::text))",
            (role.schema,),
        )
        if await cursor.fetchone():
            present.add(_DELETION_COLUMNS)
        cursor = await conn.execute(
            "SELECT tablename::text AS name FROM pg_tables WHERE schemaname = %s",
            (KNOWLEDGE_SCHEMA,),
        )
        knowledge = {str(row["name"]) for row in await cursor.fetchall()}
        if await _function(conn, SEARCH_TEXT_SIGNATURE):
            knowledge.add(SEARCH_TEXT_SIGNATURE)
        cursor = await conn.execute(
            "SELECT attname::text AS name FROM pg_attribute"
            " WHERE attrelid = to_regclass('knowledge.documents') AND attnum > 0"
            " AND NOT attisdropped"
        )
        columns = {str(row["name"]) for row in await cursor.fetchall()}
        runtime = {"app": role.name} | ({"worker": role.worker} if role.worker else {})
        statements = [
            *default_privilege_statements(role.migrator, role.schema, role.name),
            *table_grant_statements(role.schema, role.name, present),
            *(knowledge_grant_statements(runtime, knowledge, columns) if knowledge else []),
        ]
        for statement in statements:
            await conn.execute(statement)
        if role.worker is not None:
            await _grant_worker_all_bases(conn, role.worker)


async def _grant_worker_all_bases(
    conn: psycopg.AsyncConnection[dict[str, object]], worker: str
) -> None:
    """Let the worker role, and only it, see every company's bases (ADR 0023 decision 5).

    Its purge, reconcile and re-index jobs compare all bases, so a hidden one would look deleted.
    Written only when it is not already right, because that locks the table.
    """
    row = await bases_policy(conn)
    if row is None or not row["rls"] or row["worker"] == worker:
        return  # before migration 41, or nothing to change
    await conn.execute("DROP POLICY IF EXISTS worker_all_rows ON knowledge.bases")
    await conn.execute(
        sql.SQL(
            "CREATE POLICY worker_all_rows ON knowledge.bases TO {} USING (true) WITH CHECK (true)"
        ).format(sql.Identifier(worker))
    )


async def _identity_function_exists(
    conn: psycopg.AsyncConnection[dict[str, object]], schema: str
) -> bool:
    cursor = await conn.execute(
        "SELECT to_regprocedure(format('%%I.%%I(text)', %s::text, %s::text)) IS NOT NULL AS found",
        (schema, _IDENTITY_FUNCTION),
    )
    row = await cursor.fetchone()
    return bool(row and row["found"])


async def _verify_grants(
    conn: psycopg.AsyncConnection[dict[str, object]], role: _AppRole, *, required: bool
) -> bool:
    """Check the privilege matrix with `has_table_privilege`: a GRANT by a role that does not
    own the table only warns, so success of the statement proves nothing."""
    checks = [(role.name, role.schema, _APP_PRIVILEGES)]
    checks.append((role.name, KNOWLEDGE_SCHEMA, _KNOWLEDGE_PRIVILEGES["app"]))
    if role.worker is not None:
        checks.append((role.worker, KNOWLEDGE_SCHEMA, _KNOWLEDGE_PRIVILEGES["worker"]))
        # The worker parses untrusted files: it must not reach threads, checkpoints or memory.
        checks.append((role.worker, role.schema, dict.fromkeys(_APP_PRIVILEGES, frozenset())))
    wrong: list[str] = []
    for grantee, schema, matrix in checks:
        for table, expected in matrix.items():
            granted = await _table_privileges(conn, grantee, schema, table)
            if granted is not None and granted != expected:
                wrong.append(table if schema == role.schema else f"{schema}.{table}")
    identity = sql.Identifier(role.schema, _IDENTITY_FUNCTION).as_string(conn) + "(text)"
    if await _function(conn, identity) and not await _function_ok(conn, identity, role.name):
        wrong.append(_IDENTITY_FUNCTION)
    append = _audit_signature(conn, role.schema)
    if await _function(conn, append) and not await _function_ok(
        conn, append, role.name, denied=role.worker
    ):
        wrong.append(_AUDIT_FUNCTION)
    if await _function(conn, SEARCH_TEXT_SIGNATURE) and not await _function_ok(
        conn, SEARCH_TEXT_SIGNATURE, role.name, denied=role.worker
    ):
        wrong.append(SEARCH_TEXT_SIGNATURE)
    if wrong:
        logger.warning("app_role_grants_mismatch", tables=wrong)
        if required:
            raise AppRoleError("the app role's table privileges are not what setup grants")
        return False
    return True


def _audit_signature(conn: psycopg.AsyncConnection[dict[str, object]], schema: str) -> str:
    return sql.Identifier(schema, _AUDIT_FUNCTION).as_string(conn) + "(text[])"


async def _function(conn: psycopg.AsyncConnection[dict[str, object]], signature: str) -> bool:
    cursor = await conn.execute("SELECT to_regprocedure(%s) IS NOT NULL AS found", (signature,))
    row = await cursor.fetchone()
    return bool(row and row["found"])


async def _function_ok(
    conn: psycopg.AsyncConnection[dict[str, object]],
    signature: str,
    role: str,
    *,
    denied: str | None = None,
) -> bool:
    """`role` may run the function and `denied` may not, and it is hardened as its migration
    made it: SECURITY DEFINER, pinned search_path, no EXECUTE for PUBLIC."""
    cursor = await conn.execute(
        "SELECT has_function_privilege(%(role)s, p.oid, 'EXECUTE')"
        " AND NOT (%(denied)s::text IS NOT NULL"
        " AND has_function_privilege(%(denied)s::text, p.oid, 'EXECUTE'))"
        " AND p.prosecdef"
        " AND coalesce(p.proconfig, '{}') @> ARRAY['search_path=pg_catalog, pg_temp']"
        " AND NOT EXISTS (SELECT 1"
        " FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a"
        " WHERE a.grantee = 0) AS ok"
        " FROM pg_proc p WHERE p.oid = to_regprocedure(%(signature)s)",
        {"role": role, "denied": denied, "signature": signature},
    )
    row = await cursor.fetchone()
    return bool(row and row["ok"])


async def _warn_of_other_roles(
    conn: psycopg.AsyncConnection[dict[str, object]], role: _AppRole
) -> None:
    """Name any other role with rights on these tables, such as the one configured before.

    Only a warning: replicas may still use the old role, and a reporting role may be meant.
    """
    cursor = await conn.execute(
        "SELECT DISTINCT a.grantee::regrole::text AS name FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a"
        " WHERE (n.nspname = %s OR n.nspname = %s AND c.relname = ANY(%s))"
        " AND a.grantee NOT IN (0, c.relowner)"
        " AND a.grantee NOT IN (SELECT oid FROM pg_roles WHERE rolname = ANY(%s))"
        " ORDER BY name",
        (KNOWLEDGE_SCHEMA, role.schema, list(_APP_PRIVILEGES), [role.name, role.worker]),
    )
    if names := [str(row["name"]) for row in await cursor.fetchall()]:
        logger.warning("other_roles_hold_table_privileges", roles=names)


async def _table_privileges(
    conn: psycopg.AsyncConnection[dict[str, object]], role: str, schema: str, table: str
) -> set[str] | None:
    """What `role` holds on `schema.table` of the checked privileges; None when it is absent."""
    cursor = await conn.execute(
        "SELECT p AS priv FROM unnest(%(privs)s::text[]) AS p"
        " WHERE to_regclass(format('%%I.%%I', %(schema)s::text, %(table)s::text)) IS NOT NULL"
        " AND has_table_privilege(%(role)s, format('%%I.%%I', %(schema)s::text,"
        " %(table)s::text), p)",
        {"privs": list(_CHECKED_PRIVILEGES), "schema": schema, "table": table, "role": role},
    )
    granted = {str(row["priv"]) for row in await cursor.fetchall()}
    exists = await conn.execute(
        "SELECT to_regclass(format('%%I.%%I', %(schema)s::text, %(table)s::text)) IS NOT NULL"
        " AS found",
        {"schema": schema, "table": table},
    )
    found = await exists.fetchone()
    return granted if found and found["found"] else None


async def _verify_role(
    conn: psycopg.AsyncConnection[dict[str, object]], role: _AppRole, *, required: bool
) -> None:
    """After granting in production: the app role must not be able to undo the split."""
    if not required:
        return
    problems = await role_problems(conn, role.name, migrator=role.migrator)
    if problems:
        raise AppRoleError("the app role is too privileged: " + "; ".join(problems))
    if role.worker is not None:
        problems = await role_problems(conn, role.worker, migrator=role.migrator)
        if problems:
            raise AppRoleError("the worker role is too privileged: " + "; ".join(problems))


async def _check_identity(
    conn: psycopg.AsyncConnection[dict[str, object]], identity_hash_key: str, rotate: bool
) -> None:
    """Store the key's check value once; refuse a different one unless rotating."""
    value = identity_check_value(identity_hash_key)
    async with conn.transaction():
        cursor = await conn.execute(
            "INSERT INTO neuron_meta (key, value) VALUES (%s, %s)"
            " ON CONFLICT (key) DO NOTHING RETURNING value",
            (_IDENTITY_META_KEY, value),
        )
        if await cursor.fetchone() is not None:
            logger.info("identity_key_check_written")
            audit(
                "identity_key_check_written",
                outcome="allowed",
                action="identity_key:record",
                resource_type="identity_key",
            )
            return
        cursor = await conn.execute(
            "SELECT value FROM neuron_meta WHERE key = %s", (_IDENTITY_META_KEY,)
        )
        row = await cursor.fetchone()
        stored = str(row["value"]) if row else ""
        if hmac.compare_digest(stored, value):
            logger.info("identity_key_check_verified")
            return
        if not rotate:
            raise IdentityKeyMismatch(
                "APP_IDENTITY_HASH_KEY differs from the key this database was set up with;"
                " rotating it orphans existing threads (OPERATIONS.md), so pass"
                " --rotate-identity-key to replace the stored check value"
            )
        cursor = await conn.execute(
            "SELECT EXISTS (SELECT 1 FROM neuron_workspace_members) AS found"
        )
        row = await cursor.fetchone()
        if row is None or row["found"]:
            raise IdentityKeyMismatch(
                "APP_IDENTITY_HASH_KEY cannot be rotated while a company workspace exists: every"
                " member would lose access to it and to their data in it"
            )
        cursor = await conn.execute(
            "SELECT EXISTS (SELECT 1 FROM neuron_personal_sources) AS found"
        )
        row = await cursor.fetchone()
        if row is None or row["found"]:
            raise IdentityKeyMismatch(
                "APP_IDENTITY_HASH_KEY cannot be rotated while someone has a data source of their"
                " own: nobody could find or erase it (OPERATIONS.md)"
            )
        await conn.execute(
            "UPDATE neuron_meta SET value = %s, updated_at = now() WHERE key = %s",
            (value, _IDENTITY_META_KEY),
        )
        logger.warning("identity_key_check_rotated")
        audit(
            "identity_key_check_rotated",
            outcome="allowed",
            action="identity_key:rotate",
            resource_type="identity_key",
        )


async def _check_knowledge_prerequisites(
    conn: psycopg.AsyncConnection[dict[str, object]],
) -> None:
    """Refuse knowledge setup, with a stable code, when migration 17 would fail on privileges."""
    cursor = await conn.execute(
        "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = %(ext)s) AS installed,"
        " EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = %(ext)s) AS available,"
        " (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) AS superuser,"
        " to_regnamespace(%(schema)s) IS NOT NULL AS schema,"
        " has_database_privilege(current_database(), 'CREATE') AS can_create_schema",
        {"ext": VECTOR_EXTENSION, "schema": KNOWLEDGE_SCHEMA},
    )
    row = await cursor.fetchone()
    assert row is not None  # nosec B101
    if not row["installed"] and not row["available"]:
        raise StartupCheckError(
            "the vector extension is not available on this server; use a Postgres with "
            "pgvector (the pinned pgvector/pgvector:0.8.7-pg16 image)",
            VECTOR_EXTENSION_MISSING,
        )
    if not row["installed"] and not row["superuser"]:
        raise StartupCheckError(
            "the vector extension is not installed and the migration role cannot create it; "
            "run CREATE EXTENSION vector as a superuser first",
            VECTOR_EXTENSION_MISSING,
        )
    if not row["schema"] and not row["can_create_schema"]:
        raise StartupCheckError(
            "the knowledge schema does not exist and the migration role cannot create it; "
            "run CREATE SCHEMA knowledge AUTHORIZATION <migration role> as a superuser first",
            KNOWLEDGE_SCHEMA_MISSING,
        )


def _runtime_roles(target: _AppRole | None) -> list[str]:
    if target is None:
        return []
    return [target.name] + ([target.worker] if target.worker else [])


async def _verify_knowledge_schema(
    conn: psycopg.AsyncConnection[dict[str, object]],
    runtime_roles: Sequence[str],
    *,
    missing_ok: bool = False,
) -> None:
    """On every knowledge setup: the schema is this role's, and nobody else may create in it.

    A schema created earlier by another role is skipped by migration 17, so its owner or a CREATE
    grantee could plant objects beside the knowledge tables RAG-01.02 adds.
    """
    cursor = await conn.execute(
        "SELECT n.nspowner = (SELECT oid FROM pg_roles WHERE rolname = current_user) AS owned,"
        " EXISTS (SELECT 1 FROM aclexplode(coalesce(n.nspacl, acldefault('n', n.nspowner))) a"
        " WHERE a.grantee = 0 AND a.privilege_type = 'CREATE') AS public_create,"
        " EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = ANY(%(roles)s::text[])"
        " AND has_schema_privilege(r.oid, n.oid, 'CREATE')) AS app_create"
        " FROM pg_namespace n WHERE n.nspname = %(schema)s",
        {"schema": KNOWLEDGE_SCHEMA, "roles": list(runtime_roles)},
    )
    row = await cursor.fetchone()
    if row is None and missing_ok:
        return
    if row is None or not row["owned"] or row["public_create"] or row["app_create"]:
        raise StartupCheckError(
            "the knowledge schema must be owned by the migration role, and no other role may "
            "create objects in it; run ALTER SCHEMA knowledge OWNER TO <migration role> and "
            "REVOKE CREATE ON SCHEMA knowledge FROM PUBLIC as a superuser",
            KNOWLEDGE_SCHEMA_UNTRUSTED,
        )


_RLS_TABLES = ("chunks", "embeddings", "document_tables")
# Migration 18's `kb_scope` expression as PostgreSQL 16 deparses it (`pg_get_expr`); a Postgres
# major upgrade that deparses it differently fails the integration tests, not silently here.
_KB_SCOPE_EXPR = (
    "(kb_id = ANY ((string_to_array(current_setting('neuron.kb_ids'::text, true),"
    " ','::text))::uuid[]))"
)


async def _verify_row_security(conn: psycopg.AsyncConnection[dict[str, object]]) -> None:
    """RLS is on, the migrator owns the table, and its only permissive policy is `kb_scope`
    with migration 18's USING and WITH CHECK expressions.

    A table made by hand before migration 18 (skipped by `IF NOT EXISTS`), RLS disabled later,
    `kb_scope` rewritten, or another permissive policy (ORed with `kb_scope`) would otherwise let
    every knowledge base be read.
    """
    cursor = await conn.execute(
        "SELECT count(*) AS ok FROM pg_class c"
        " WHERE c.relnamespace = to_regnamespace(%(schema)s) AND c.relname = ANY(%(tables)s)"
        " AND c.relrowsecurity AND c.relowner = (SELECT oid FROM pg_roles"
        " WHERE rolname = current_user)"
        " AND (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid AND p.polpermissive) = 1"
        " AND EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid"
        " AND p.polname = 'kb_scope' AND p.polcmd = '*' AND p.polpermissive"
        " AND pg_get_expr(p.polqual, p.polrelid) = %(expr)s"
        " AND pg_get_expr(p.polwithcheck, p.polrelid) = %(expr)s)",
        {"schema": KNOWLEDGE_SCHEMA, "tables": list(_RLS_TABLES), "expr": _KB_SCOPE_EXPR},
    )
    row = await cursor.fetchone()
    if row is None or row["ok"] != len(_RLS_TABLES):
        raise StartupCheckError(
            "row-level security on knowledge.chunks, embeddings or document_tables is not as setup "
            "made it (enabled, owned by the migration role, kb_scope its only permissive policy)",
            KNOWLEDGE_SCHEMA_UNTRUSTED,
        )


async def _seed_profile(
    conn: psycopg.AsyncConnection[dict[str, object]],
    profile: KnowledgeProfile,
    reindex: KnowledgeProfile | None,
    timeout_ms: int,
    concurrent_ms: int,
) -> None:
    """Record index profile 1 once, refuse settings with no model for the active profile,
    build the HNSW index of every profile in use and drop those of retired profiles.

    After a re-index (RAG-09.04) the active profile may be the one the re-index settings name,
    until the operator moves them into the main ones. Each index casts to its profile's
    dimension (`halfvec` has no typmod in the table), so it is built here rather than in a
    migration. Concurrently: a rebuild after a failed build must not block writers.
    """
    cursor = await conn.execute(
        "INSERT INTO knowledge.index_profiles"
        " (profile_id, provider, model, dimensions, chunker, status)"
        " VALUES (%(id)s, %(provider)s, %(model)s, %(dimensions)s, %(chunker)s, 'active')"
        " ON CONFLICT (profile_id) DO NOTHING",
        {
            "id": KNOWLEDGE_PROFILE_ID,
            "provider": profile.provider,
            "model": profile.model,
            "dimensions": profile.dimensions,
            "chunker": CHUNKER,
        },
    )
    if cursor.rowcount:
        logger.info("knowledge_profile_seeded", profile_id=KNOWLEDGE_PROFILE_ID)
    cursor = await conn.execute(
        "SELECT profile_id, provider, model, dimensions, status FROM knowledge.index_profiles"
        " ORDER BY profile_id"
    )
    rows = await cursor.fetchall()
    active = [_profile(row) for row in rows if row["status"] == "active"]
    if not active or active[0] not in {profile, reindex}:
        raise StartupCheckError(
            "the embedding provider, model or dimensions differ from the active index "
            "profile, which this database uses; changing them needs a re-index",
            KNOWLEDGE_PROFILE_MISMATCH,
        )
    await _set_lock_timeout(conn, concurrent_ms)
    try:
        for row in rows:
            profile_id = int(str(row["profile_id"]))
            if row["status"] == "retired":  # never searched again (RAG-09.04)
                await conn.execute(
                    sql.SQL(_DROP_INDEX).format(
                        sql.Identifier(KNOWLEDGE_SCHEMA, f"embeddings_p{profile_id}_hnsw")
                    )
                )
            else:
                await _build_hnsw(conn, profile_id, int(str(row["dimensions"])))
    finally:
        await _set_lock_timeout(conn, timeout_ms)


def _profile(row: dict[str, object]) -> KnowledgeProfile:
    return KnowledgeProfile(str(row["provider"]), str(row["model"]), int(str(row["dimensions"])))


async def _build_hnsw(
    conn: psycopg.AsyncConnection[dict[str, object]],
    profile_id: int,
    dimensions: int,
) -> None:
    """The partial HNSW index of one profile, rebuilt if a concurrent build left it invalid."""
    index = f"embeddings_p{profile_id}_hnsw"
    if await _index_is_invalid(conn, f"{KNOWLEDGE_SCHEMA}.{index}"):
        logger.warning("invalid_index_rebuilt", index=index)
        await conn.execute(sql.SQL(_DROP_INDEX).format(sql.Identifier(KNOWLEDGE_SCHEMA, index)))
    await conn.execute(
        sql.SQL(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS {index} ON {table}"
            " USING hnsw ((embedding::halfvec({dims})) halfvec_cosine_ops)"
            " WHERE profile_id = {id}"
        ).format(
            index=sql.Identifier(index),
            table=sql.Identifier(KNOWLEDGE_SCHEMA, "embeddings"),
            dims=sql.Literal(dimensions),
            id=sql.Literal(profile_id),
        )
    )


async def _acquire_lock(conn: psycopg.AsyncConnection[dict[str, object]], wait: float) -> None:
    deadline = time.monotonic() + wait
    while True:
        cursor = await conn.execute("SELECT pg_try_advisory_lock(%s) AS ok", (_ADVISORY_LOCK_KEY,))
        row = await cursor.fetchone()
        if row is not None and row["ok"]:
            return
        if time.monotonic() >= deadline:
            raise LockWaitTimeout("another setup held the migration lock for too long")
        await asyncio.sleep(0.2)


async def _set_lock_timeout(conn: psycopg.AsyncConnection[dict[str, object]], ms: int) -> None:
    await conn.execute("SELECT set_config('lock_timeout', %s, false)", (f"{ms}ms",))


async def _apply(
    conn: psycopg.AsyncConnection[dict[str, object]],
    migrations: Sequence[Migration],
    timeout_ms: int,
    concurrent_ms: int,
    after_ddl: Callable[[psycopg.AsyncConnection[dict[str, object]]], Awaitable[None]]
    | None = None,
    features: Collection[str] = (),
) -> list[int]:
    cursor = await conn.execute("SELECT version FROM neuron_migrations")
    done = {row["version"] for row in await cursor.fetchall()}
    applied: list[int] = []
    for migration in migrations:
        if migration.feature is not None and migration.feature not in features:
            continue
        recorded = migration.version in done
        if migration.index and await _index_is_invalid(conn, migration.index):
            # `IF NOT EXISTS` would skip a leftover from a failed concurrent build.
            logger.warning("invalid_index_rebuilt", index=migration.index)
            # DROP INDEX CONCURRENTLY waits on older transactions too.
            await _set_lock_timeout(conn, concurrent_ms)
            try:
                await conn.execute(
                    sql.SQL(_DROP_INDEX).format(sql.Identifier(*migration.index.split(".")))
                )
            finally:
                await _set_lock_timeout(conn, timeout_ms)
            recorded = False
        if recorded:
            continue
        if migration.concurrent:
            await _set_lock_timeout(conn, concurrent_ms)
            try:
                await conn.execute(migration.sql)
            finally:
                await _set_lock_timeout(conn, timeout_ms)
            await _record(conn, migration)
        else:
            async with conn.transaction():
                await conn.execute(migration.sql)
                await _record(conn, migration)
                if after_ddl is not None:
                    # Same transaction: a table the migration made is tightened or not made.
                    await after_ddl(conn)
        applied.append(migration.version)
        logger.info("migration_applied", version=migration.version, name=migration.name)
    return applied


async def _index_is_invalid(conn: psycopg.AsyncConnection[dict[str, object]], name: str) -> bool:
    cursor = await conn.execute(
        "SELECT NOT i.indisvalid AS invalid FROM pg_index i WHERE i.indexrelid = to_regclass(%s)",
        (name,),
    )
    row = await cursor.fetchone()
    return bool(row and row["invalid"])


async def _record(conn: psycopg.AsyncConnection[dict[str, object]], migration: Migration) -> None:
    await conn.execute(
        "INSERT INTO neuron_migrations (version, name) VALUES (%s, %s) "
        "ON CONFLICT (version) DO NOTHING",
        (migration.version, migration.name),
    )
