-- The Data Gateway's audit table (DG-01.13, #690). Run once by an administrator, in a database
-- the gateway's data logins cannot reach. The gateway connects as `gateway_audit_writer`, which
-- may only insert: no record can be changed or removed through the gateway.
-- The writer's password is set separately and mounted as the secret file `_audit_password`.
-- A compromised gateway could still insert false rows; it cannot change or remove real ones.
--
-- `gateway_audit_reader` is for one operator command, `neuron-data-gateway draft-verified`
-- (DG-04.04, ADR 0016 amendment D39). It reads nothing: it may only call
-- `gateway_audit.answer_matches()`, which says whether one `ask` answer, by query id, ran this
-- SQL (by hash) on this source with an engine. It cannot list the audit. Its password is the
-- secret file `_audit_reader_password`, mounted only where the command runs, never in the
-- gateway's own container.
-- The reader can test guessed SQL against a real query id's hash, one yes or no at a time; and
-- a compromised writer could insert a row that confirms SQL never run. Both are accepted: the
-- draft only feeds a reviewed pull request. Run this script as the schema's owner, ideally not a
-- superuser: `answer_matches()` runs with its owner's rights.

CREATE SCHEMA IF NOT EXISTS gateway_audit;

CREATE TABLE IF NOT EXISTS gateway_audit.calls (
    query_id       text PRIMARY KEY CHECK (query_id ~ '^[0-9a-f]{32}$'),
    at             timestamptz NOT NULL,
    subject_hash   text CHECK (subject_hash ~ '^[0-9a-f]{64}$'),
    source_id      text CHECK (source_id ~ '^[a-z][a-z0-9_]{0,62}$'),
    tool           text NOT NULL
        CONSTRAINT calls_tool_check CHECK (tool IN (
            'list_sources', 'search_semantics', 'ask', 'query_metric', 'other',
            'list_managed_sources', 'connect_source', 'edit_source', 'list_source_tables',
            'save_source_tables', 'save_source_definitions', 'switch_source', 'turn_on_source',
            'turn_off_source', 'delete_source',
            'delete_workspace_sources', 'delete_own_sources')),
    engine         text CHECK (engine ~ '^[a-z0-9][a-z0-9_.-]{0,62}$'),
    engine_version text CHECK (engine_version ~ '^[a-z0-9][a-z0-9_.-]{0,62}$'),
    status         text NOT NULL CHECK (status IN
        ('ok', 'no_answer', 'needs_clarification', 'denied', 'disabled', 'error')),
    reason_code    text CHECK (reason_code ~ '^[a-z_]{1,40}$'),
    rejection      text CHECK (rejection ~ '^[a-z_]{1,40}$'),
    sql_sha256     text CHECK (sql_sha256 ~ '^[0-9a-f]{64}$'),
    tables         text[] NOT NULL DEFAULT '{}' CHECK (cardinality(tables) <= 128),
    row_count      integer CHECK (row_count >= 0),
    role           text CHECK (role ~ '^[a-z_][a-z0-9_]{0,62}$'),
    duration_ms    integer NOT NULL CHECK (duration_ms >= 0),
    passages_found boolean,
    users_words    boolean NOT NULL DEFAULT false,
    workspace_id   uuid
);
-- Added by DG-02.10, and `workspace_id` (the company that asked) by DG-05.06: a table made by an
-- earlier version of this script gains them here. Run
-- this before deploying a gateway that writes them; an older gateway keeps working after it.
-- `passages_found` is what the agent reported, not something the gateway checked;
-- `users_words` is false also when that check did not run.
SET lock_timeout = '5s';  -- never queue the gateway's inserts behind a long transaction
ALTER TABLE gateway_audit.calls ADD COLUMN IF NOT EXISTS passages_found boolean;
ALTER TABLE gateway_audit.calls
    ADD COLUMN IF NOT EXISTS users_words boolean NOT NULL DEFAULT false;
ALTER TABLE gateway_audit.calls ADD COLUMN IF NOT EXISTS workspace_id uuid;
-- Managing workspaces' own sources, added by DG-05.08, DG-05.12 and DG-05.30. Without this, a change is made but its
-- record is refused, and the caller gets an error.
ALTER TABLE gateway_audit.calls DROP CONSTRAINT IF EXISTS calls_tool_check;
ALTER TABLE gateway_audit.calls ADD CONSTRAINT calls_tool_check
    CHECK (tool IN ('list_sources', 'search_semantics', 'ask', 'query_metric', 'other',
            'list_managed_sources', 'connect_source', 'edit_source', 'list_source_tables',
            'save_source_tables', 'save_source_definitions', 'switch_source', 'turn_on_source',
            'turn_off_source', 'delete_source',
            'delete_workspace_sources', 'delete_own_sources')) NOT VALID;  -- every row already met a narrower list
CREATE INDEX IF NOT EXISTS calls_at ON gateway_audit.calls (at);

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gateway_audit_writer') THEN
        CREATE ROLE gateway_audit_writer LOGIN NOINHERIT CONNECTION LIMIT 10;
    END IF;
END $$;

DO $$
BEGIN
    EXECUTE format('REVOKE TEMP ON DATABASE %I FROM PUBLIC', current_database());
END $$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA gateway_audit FROM PUBLIC;
REVOKE ALL ON gateway_audit.calls FROM PUBLIC, gateway_audit_writer;
GRANT USAGE ON SCHEMA gateway_audit TO gateway_audit_writer;
GRANT INSERT ON gateway_audit.calls TO gateway_audit_writer;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gateway_audit_reader') THEN
        CREATE ROLE gateway_audit_reader LOGIN NOINHERIT CONNECTION LIMIT 2;
    END IF;
END $$;
-- Reset whatever an older role had. The grants below are the boundary; the two settings are
-- defaults the session could change.
ALTER ROLE gateway_audit_reader
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT LOGIN
    CONNECTION LIMIT 2;
ALTER ROLE gateway_audit_reader SET default_transaction_read_only = on;
ALTER ROLE gateway_audit_reader SET statement_timeout = '5s';

-- True only for an `ask` that ended `ok` on this source, answered by an engine (not a verified
-- query), whose SQL has this SHA-256. Runs as its owner, so the reader needs no table grant.
CREATE OR REPLACE FUNCTION gateway_audit.answer_matches(
    p_query_id text, p_source_id text, p_sql_sha256 text
) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT EXISTS (
        SELECT 1 FROM gateway_audit.calls
        WHERE query_id = p_query_id
          AND source_id = p_source_id
          AND sql_sha256 = p_sql_sha256
          AND tool = 'ask'
          AND status = 'ok'
          AND engine IS NOT NULL
          AND engine <> 'verified_query'
    )
$$;
REVOKE ALL ON FUNCTION gateway_audit.answer_matches(text, text, text) FROM PUBLIC;
REVOKE ALL ON gateway_audit.calls FROM gateway_audit_reader;
GRANT USAGE ON SCHEMA gateway_audit TO gateway_audit_reader;
GRANT EXECUTE ON FUNCTION gateway_audit.answer_matches(text, text, text) TO gateway_audit_reader;
